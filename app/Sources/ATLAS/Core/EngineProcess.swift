import Foundation
import Darwin

/// Launches and supervises the local Python engine (127.0.0.1, random port, random token).
@MainActor
final class EngineProcess {
    enum State: Equatable {
        case stopped, starting, running, failed(String)
    }

    private(set) var state: State = .stopped
    private var process: Process?
    private(set) var port: Int = 0
    let token: String = UUID().uuidString + UUID().uuidString
    private var logHandle: FileHandle?

    var baseURL: URL { URL(string: "http://127.0.0.1:\(port)")! }

    /// Resolve the engine directory: env override, app bundle, then the dev checkout.
    static func engineDirectory() -> URL? {
        let fm = FileManager.default
        if let env = ProcessInfo.processInfo.environment["ATLAS_ENGINE_DIR"] {
            return URL(fileURLWithPath: env)
        }
        if let res = Bundle.main.resourceURL?.appendingPathComponent("engine"),
           fm.fileExists(atPath: res.appendingPathComponent("atlas_engine").path) {
            return res
        }
        // Dev checkout: <repo>/app/Sources/ATLAS/Core/EngineProcess.swift → <repo>/engine
        let here = URL(fileURLWithPath: #filePath)
        let repo = here.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        let dev = repo.appendingPathComponent("engine")
        if fm.fileExists(atPath: dev.appendingPathComponent("atlas_engine").path) { return dev }
        return nil
    }

    static func visionHelper() -> URL? {
        let fm = FileManager.default
        let exeDir = Bundle.main.executableURL?.deletingLastPathComponent()
        if let c = exeDir?.appendingPathComponent("atlas-vision"), fm.isExecutableFile(atPath: c.path) { return c }
        return nil
    }

    func start() async {
        guard state != .running, state != .starting else { return }
        state = .starting
        guard let dir = Self.engineDirectory() else {
            state = .failed("Die ATLAS-Engine wurde nicht gefunden. Bitte ATLAS neu installieren.")
            return
        }
        let python = dir.appendingPathComponent(".venv/bin/python")
        guard FileManager.default.isExecutableFile(atPath: python.path) else {
            state = .failed("Die Python-Umgebung der Engine fehlt unter \(python.path). Baue die App mit scripts/build_app.sh neu (oder lege engine/.venv in einer Entwicklungskopie an).")
            return
        }
        port = Self.freePort()
        let p = Process()
        p.executableURL = python
        p.arguments = ["-m", "atlas_engine", "--port", String(port)]
        p.currentDirectoryURL = dir
        var env = ProcessInfo.processInfo.environment
        env["ATLAS_TOKEN"] = token
        env["ATLAS_PARENT_PID"] = String(getpid())
        env["PYTHONPATH"] = dir.path
        env["PYTHONUNBUFFERED"] = "1"
        // GUI apps get a minimal PATH; the engine needs TeX and Homebrew tools.
        env["PATH"] = "/Library/TeX/texbin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        if let helper = Self.visionHelper() { env["ATLAS_VISION_HELPER"] = helper.path }
        p.environment = env

        let logDir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("ATLAS/logs", isDirectory: true)
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let logURL = logDir.appendingPathComponent("engine-stdout.log")
        FileManager.default.createFile(atPath: logURL.path, contents: nil)
        logHandle = try? FileHandle(forWritingTo: logURL)
        p.standardOutput = logHandle
        p.standardError = logHandle
        p.terminationHandler = { [weak self] proc in
            Task { @MainActor in
                guard let self else { return }
                if self.process === proc, self.state == .running || self.state == .starting {
                    self.state = .failed("Die Engine wurde unerwartet beendet (Exit \(proc.terminationStatus)). Siehe ~/Library/Application Support/ATLAS/logs.")
                }
            }
        }
        do {
            try p.run()
        } catch {
            state = .failed("Die Engine konnte nicht gestartet werden: \(error.localizedDescription)")
            return
        }
        process = p

        let deadline = Date().addingTimeInterval(45)
        while Date() < deadline {
            if case .failed = state { return }
            if await healthy() {
                state = .running
                return
            }
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
        state = .failed("Die Engine hat nicht innerhalb von 45 Sekunden geantwortet.")
    }

    func stop() {
        process?.terminationHandler = nil
        process?.terminate()
        process = nil
        state = .stopped
    }

    private func healthy() async -> Bool {
        var req = URLRequest(url: baseURL.appendingPathComponent("health"))
        req.timeoutInterval = 1
        guard let (_, resp) = try? await URLSession.shared.data(for: req) else { return false }
        return (resp as? HTTPURLResponse)?.statusCode == 200
    }

    private static func freePort() -> Int {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        defer { close(fd) }
        var addr = sockaddr_in()
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, len) }
        }
        _ = withUnsafeMutablePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &len) }
        }
        let p = Int(UInt16(bigEndian: addr.sin_port))
        return p == 0 ? 8765 : p
    }
}
