import Foundation

struct APIError: LocalizedError {
    let status: Int
    let message: String
    let code: String?
    var errorDescription: String? { message }
    var isOllamaDown: Bool { code == "ollama_unavailable" }
}

/// Thin JSON client for the local engine.
final class API: @unchecked Sendable {
    nonisolated(unsafe) static var current: API?
    let base: URL
    let token: String
    private let session: URLSession

    init(base: URL, token: String) {
        self.base = base
        self.token = token
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 900
        cfg.timeoutIntervalForResource = 3600
        session = URLSession(configuration: cfg)
    }

    static let decoder: JSONDecoder = {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }()

    static let encoder: JSONEncoder = {
        let e = JSONEncoder()
        e.keyEncodingStrategy = .convertToSnakeCase
        return e
    }()

    private func request(_ method: String, _ path: String, query: [String: String] = [:], body: Data? = nil, contentType: String = "application/json") -> URLRequest {
        var comps = URLComponents(url: base.appendingPathComponent(path), resolvingAgainstBaseURL: false)!
        if !query.isEmpty { comps.queryItems = query.map { URLQueryItem(name: $0.key, value: $0.value) } }
        var r = URLRequest(url: comps.url!)
        r.httpMethod = method
        r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        if let body {
            r.httpBody = body
            r.setValue(contentType, forHTTPHeaderField: "Content-Type")
        }
        return r
    }

    private func check(_ data: Data, _ resp: URLResponse) throws {
        guard let http = resp as? HTTPURLResponse else { return }
        if http.statusCode >= 400 {
            var msg = HTTPURLResponse.localizedString(forStatusCode: http.statusCode)
            var code: String?
            if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
                if let d = obj["detail"] as? String { msg = d }
                else if let d = obj["detail"] { msg = "\(d)" }
                code = obj["code"] as? String
            }
            throw APIError(status: http.statusCode, message: msg, code: code)
        }
    }

    func get<T: Decodable>(_ path: String, query: [String: String] = [:], as: T.Type = T.self) async throws -> T {
        let (data, resp) = try await session.data(for: request("GET", path, query: query))
        try check(data, resp)
        return try API.decode(T.self, data, path)
    }

    /// Decode with a readable error (logged, and surfaced to the caller) instead of a silent failure.
    static func decode<T: Decodable>(_ t: T.Type, _ data: Data, _ path: String) throws -> T {
        do {
            return try decoder.decode(T.self, from: data)
        } catch let DecodingError.keyNotFound(key, ctx) {
            throw report(path, "missing field '\(key.stringValue)' at \(ctx.codingPath.map(\.stringValue).joined(separator: "."))")
        } catch let DecodingError.typeMismatch(type, ctx) {
            throw report(path, "type mismatch (\(type)) at \(ctx.codingPath.map(\.stringValue).joined(separator: "."))")
        } catch let DecodingError.valueNotFound(type, ctx) {
            throw report(path, "null \(type) at \(ctx.codingPath.map(\.stringValue).joined(separator: "."))")
        } catch {
            throw report(path, "\(error)")
        }
    }

    private static func report(_ path: String, _ msg: String) -> APIError {
        FileHandle.standardError.write("ATLAS decode error [\(path)]: \(msg)\n".data(using: .utf8)!)
        return APIError(status: 0, message: "Die Engine hat Daten gesendet, die diese ATLAS-Version nicht lesen konnte (\(path): \(msg)).", code: "decode")
    }

    @discardableResult
    func send<T: Decodable>(_ method: String, _ path: String, json: [String: Any]? = nil, as: T.Type = T.self) async throws -> T {
        let body = try json.map { try JSONSerialization.data(withJSONObject: $0) }
        let (data, resp) = try await session.data(for: request(method, path, body: body ?? (method == "GET" ? nil : Data("{}".utf8))))
        try check(data, resp)
        return try API.decode(T.self, data, path)
    }

    func post<T: Decodable>(_ path: String, _ json: [String: Any] = [:], as: T.Type = T.self) async throws -> T {
        try await send("POST", path, json: json, as: T.self)
    }

    func put<T: Decodable>(_ path: String, _ json: [String: Any] = [:], as: T.Type = T.self) async throws -> T {
        try await send("PUT", path, json: json, as: T.self)
    }

    func delete(_ path: String) async throws {
        let (data, resp) = try await session.data(for: request("DELETE", path))
        try check(data, resp)
    }

    func raw(_ path: String, query: [String: String] = [:]) async throws -> Data {
        let (data, resp) = try await session.data(for: request("GET", path, query: query))
        try check(data, resp)
        return data
    }

    /// Upload files as multipart/form-data.
    func upload<T: Decodable>(_ path: String, files: [URL], fields: [String: String] = [:], as: T.Type = T.self) async throws -> T {
        let boundary = "atlas-\(UUID().uuidString)"
        var body = Data()
        for (k, v) in fields {
            body.append("--\(boundary)\r\nContent-Disposition: form-data; name=\"\(k)\"\r\n\r\n\(v)\r\n".data(using: .utf8)!)
        }
        for url in files {
            let data = try Data(contentsOf: url)
            let name = url.lastPathComponent.replacingOccurrences(of: "\"", with: "")
            body.append("--\(boundary)\r\nContent-Disposition: form-data; name=\"files\"; filename=\"\(name)\"\r\nContent-Type: application/octet-stream\r\n\r\n".data(using: .utf8)!)
            body.append(data)
            body.append("\r\n".data(using: .utf8)!)
        }
        body.append("--\(boundary)--\r\n".data(using: .utf8)!)
        let (data, resp) = try await session.data(for: request("POST", path, body: body, contentType: "multipart/form-data; boundary=\(boundary)"))
        try check(data, resp)
        return try API.decode(T.self, data, path)
    }

    /// Stream newline-delimited JSON objects.
    func stream(_ path: String, _ json: [String: Any]) -> AsyncThrowingStream<[String: Any], Error> {
        AsyncThrowingStream { cont in
            let task = Task {
                do {
                    let body = try JSONSerialization.data(withJSONObject: json)
                    let (bytes, resp) = try await session.bytes(for: request("POST", path, body: body))
                    if let http = resp as? HTTPURLResponse, http.statusCode >= 400 {
                        var data = Data()
                        for try await b in bytes { data.append(b) }
                        try check(data, resp)
                    }
                    for try await line in bytes.lines {
                        guard let d = line.data(using: .utf8),
                              let obj = try? JSONSerialization.jsonObject(with: d) as? [String: Any] else { continue }
                        if let err = obj["error"] as? String {
                            throw APIError(status: 500, message: err, code: nil)
                        }
                        cont.yield(obj)
                    }
                    cont.finish()
                } catch {
                    cont.finish(throwing: error)
                }
            }
            cont.onTermination = { _ in task.cancel() }
        }
    }

    /// Poll a background job until it finishes.
    func waitForJob(_ id: Int, progress: ((Job) -> Void)? = nil) async throws -> Job {
        while true {
            let job: Job = try await get("jobs/\(id)")
            progress?(job)
            if job.status == "done" { return job }
            if job.status == "failed" { throw APIError(status: 500, message: job.error ?? "Die Aufgabe ist fehlgeschlagen.", code: nil) }
            try await Task.sleep(nanoseconds: 600_000_000)
        }
    }
}

struct Job: Decodable, Identifiable {
    let id: Int
    let kind: String
    let status: String
    let progress: Double
    let message: String?
    let error: String?
    let refType: String?
    let refId: Int?
    let result: JSONValue?
    let step: Int?
    let steps: Int?
    let stageStartedAt: String?
}

struct JobRef: Decodable { let jobId: Int; let refId: Int? }
struct OK: Decodable { let ok: Bool? }
