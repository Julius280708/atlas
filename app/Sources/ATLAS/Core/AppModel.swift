import SwiftUI

enum NavSection: String, CaseIterable, Identifiable, Hashable {
    case home, discover, learning, library, notebook, professor, exams, graph, settings
    var id: String { rawValue }

    var title: String {
        switch self {
        case .home: return "Start"
        case .discover: return "Entdecken"
        case .learning: return "Mein Studium"
        case .library: return "Bibliothek"
        case .notebook: return "Notizbuch"
        case .professor: return "KI-Professor"
        case .exams: return "Prüfungen"
        case .graph: return "Wissensgraph"
        case .settings: return "Einstellungen"
        }
    }

    var symbol: String {
        switch self {
        case .home: return "house"
        case .discover: return "safari"
        case .learning: return "graduationcap"
        case .library: return "books.vertical"
        case .notebook: return "note.text"
        case .professor: return "person.crop.circle.badge.questionmark"
        case .exams: return "checklist"
        case .graph: return "point.3.connected.trianglepath.dotted"
        case .settings: return "gearshape"
        }
    }

    var shortcut: KeyEquivalent {
        switch self {
        case .home: return "1"
        case .discover: return "2"
        case .learning: return "3"
        case .library: return "4"
        case .notebook: return "5"
        case .professor: return "6"
        case .exams: return "7"
        case .graph: return "8"
        case .settings: return "9"
        }
    }
}

/// Requests to open something in a section (e.g. "open programme 4").
enum Route: Equatable {
    case programme(Int)
    case note(Int)
    case exam(Int)
    case tutor(session: Int?, programme: Int?, module: Int?, concept: String?)
    case feynman(concept: String, programme: Int?)
    case resource(Int)
    case review
    case research(String)
    case concept(Int)
}

@MainActor
@Observable
final class AppModel {
    var section: NavSection = .home
    var route: Route?
    let engine = EngineProcess()
    var engineState: EngineProcess.State = .stopped
    var api: API?
    var ollamaOnline = true
    var searchText = ""
    var showInspector = false
    var toast: String?

    func boot() async {
        engineState = .starting
        await engine.start()
        engineState = engine.state
        if engine.state == .running {
            api = API(base: engine.baseURL, token: engine.token)
            API.current = api
            await refreshOllama()
            // keep the local-AI indicator honest while the app is open
            Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 20_000_000_000)
                    await self?.refreshOllama()
                }
            }
        }
    }

    func refreshOllama() async {
        guard let api else { return }
        struct S: Decodable { let ollama: Bool }
        if let s: S = try? await api.get("ai/status") { ollamaOnline = s.ollama }
    }

    func open(_ section: NavSection, _ route: Route? = nil) {
        self.section = section
        self.route = route
    }

    /// "section" or "section/route/id" — used only in inspection mode (see AppDelegate).
    func inspectNavigate(_ cmd: String) {
        if cmd.hasPrefix("debug/research/"), let api {
            // inspection/testing only: start a research report without UI input events
            let q = String(cmd.dropFirst(15)).removingPercentEncoding ?? String(cmd.dropFirst(15))
            Task { _ = try? await api.post("research", ["query": q], as: JSONValue.self) }
            return
        }
        if cmd.hasPrefix("debug/exam/"), let nid = Int(cmd.split(separator: "/").last ?? ""), let api {
            Task { _ = try? await api.post("exams", ["kind": "quick", "note_id": nid], as: ExamCreated.self) }
            return
        }
        if cmd.hasPrefix("module/"), let mid = Int(cmd.dropFirst(7)) {
            NotificationCenter.default.post(name: Notification.Name("atlasSelectModule"), object: mid)
            return
        }
        if cmd.hasPrefix("report/"), let rid = Int(cmd.dropFirst(7)) {
            NotificationCenter.default.post(name: Notification.Name("atlasSelectReport"), object: rid)
            return
        }
        if cmd.hasPrefix("equation/"), let i = Int(cmd.dropFirst(9)) {
            NotificationCenter.default.post(name: Notification.Name("atlasReviewEquation"), object: i)
            return
        }
        if cmd.hasPrefix("scroll/") {
            NotificationCenter.default.post(name: Notification.Name("atlasScrollTo"), object: String(cmd.dropFirst(7)))
            return
        }
        if cmd.hasPrefix("hwdoc/"), let id = Int(cmd.dropFirst(6)) {
            open(.notebook)                     // handwritten documents live in the Notizbuch
            NotificationCenter.default.post(name: Notification.Name("atlasHWOpen"), object: id)
            return
        }
        if cmd.hasPrefix("notebook-search/") {
            open(.notebook)
            NotificationCenter.default.post(name: Notification.Name("atlasNotebookSearch"), object: String(cmd.dropFirst(16)).removingPercentEncoding)
            return
        }
        if cmd.hasPrefix("notebook-scope/") {
            open(.notebook)
            NotificationCenter.default.post(name: Notification.Name("atlasNotebookScope"), object: String(cmd.dropFirst(15)))
            return
        }
        if cmd == "hwreport" {
            NotificationCenter.default.post(name: Notification.Name("atlasHWReport"), object: nil)
            return
        }
        if cmd == "hwprofile" {
            open(.notebook)
            NotificationCenter.default.post(name: Notification.Name("atlasHWOpen"), object: "profile")
            return
        }
        if cmd.hasPrefix("hwtab/") {
            NotificationCenter.default.post(name: Notification.Name("atlasHWTab"), object: String(cmd.dropFirst(6)))
            return
        }
        if cmd.hasPrefix("notetab/") {
            NotificationCenter.default.post(name: Notification.Name("atlasNoteTab"), object: String(cmd.dropFirst(8)))
            return
        }
        if cmd == "window/close" {
            NSApp.windows.first(where: { $0.isVisible && !$0.title.isEmpty })?.performClose(nil)
            return
        }
        let parts = cmd.split(separator: "/").map(String.init)
        // "handwriting" was a section of its own before V8; it is part of the Notizbuch now
        guard let sec = NavSection(rawValue: parts.first == "handwriting" ? "notebook" : (parts.first ?? "")) else { return }
        var route: Route?
        if parts.count >= 3, let id = Int(parts[2]) {
            switch parts[1] {
            case "programme": route = .programme(id)
            case "note": route = .note(id)
            case "exam": route = .exam(id)
            case "concept": route = .concept(id)
            case "resource": route = .resource(id)
            case "session": route = .tutor(session: id, programme: nil, module: nil, concept: nil)
            default: break
            }
        }
        if parts.count >= 2 && parts[1] == "review" { route = .review }
        if parts.count >= 2 && parts[1] == "research" { route = .research(parts.count > 2 ? parts[2] : "") }
        open(sec, route)
    }

    func flash(_ message: String) {
        toast = message
        Task {
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            if toast == message { toast = nil }
        }
    }

    func startOllama() {
        let candidates = ["/opt/homebrew/bin/ollama", "/usr/local/bin/ollama", "/Applications/Ollama.app/Contents/Resources/ollama"]
        if FileManager.default.fileExists(atPath: "/Applications/Ollama.app") {
            NSWorkspace.shared.open(URL(fileURLWithPath: "/Applications/Ollama.app"))
        } else if let bin = candidates.first(where: { FileManager.default.isExecutableFile(atPath: $0) }) {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: bin)
            p.arguments = ["serve"]
            p.standardOutput = FileHandle.nullDevice
            p.standardError = FileHandle.nullDevice
            try? p.run()
        }
        Task {
            for _ in 0..<20 {
                try? await Task.sleep(nanoseconds: 500_000_000)
                await refreshOllama()
                if ollamaOnline { break }
            }
        }
    }
}
