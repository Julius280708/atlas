import SwiftUI
import AppKit

@main
struct ATLASApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @State private var model = AppModel()

    init() {
        // ATLAS is a German application: system-provided texts (menus, standard dialogs) follow the app's
        // language. Only set when the user has not chosen a language for ATLAS themselves.
        if UserDefaults.standard.persistentDomain(forName: Bundle.main.bundleIdentifier ?? "")?["AppleLanguages"] == nil {
            UserDefaults.standard.set(["de-DE"], forKey: "AppleLanguages")
        }
    }

    var body: some Scene {
        Window("ATLAS", id: "main") {
            RootView()
                .environment(model)
                .environment(\.locale, Fmt.locale)
                .frame(minWidth: 980, minHeight: 640)
                .task {
                    delegate.model = model
                    await model.boot()
                }
        }
        .defaultSize(width: 1280, height: 820)
        .windowToolbarStyle(.unified)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("Neue Notiz") { model.open(.notebook, .note(-1)) }
                    .keyboardShortcut("n")
                Button("Notizen importieren…") { model.open(.notebook); NotificationCenter.default.post(name: .atlasImportNotes, object: nil) }
                    .keyboardShortcut("i", modifiers: [.command, .shift])
                Button("Den Professor fragen") { model.open(.professor, .tutor(session: nil, programme: nil, module: nil, concept: nil)) }
                    .keyboardShortcut("k", modifiers: [.command, .shift])
            }
            CommandMenu("Gehe zu") {
                ForEach(NavSection.allCases) { s in
                    Button(s.title) { model.open(s) }
                        .keyboardShortcut(s.shortcut, modifiers: .command)
                }
                Divider()
                Button("Wiederholung starten") { model.open(.exams, .review) }
                    .keyboardShortcut("r", modifiers: [.command, .shift])
            }
            CommandGroup(after: .sidebar) {
                Button("Inspektor ein-/ausblenden") { model.showInspector.toggle() }
                    .keyboardShortcut("i", modifiers: [.command, .option])
            }
            CommandGroup(replacing: .appSettings) {
                Button("Einstellungen…") { model.open(.settings) }
                    .keyboardShortcut(",")
            }
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    var model: AppModel?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        if let forced = ProcessInfo.processInfo.environment["ATLAS_APPEARANCE"] {
            AppearancePreference.apply(forced, persist: false)
        } else {
            AppearancePreference.apply(AppearancePreference.current, persist: false)
        }
        if ProcessInfo.processInfo.environment["ATLAS_INSPECT"] == "1" {
            // Inspection mode (development only): stay in the background and accept navigation
            // commands from scripts/tools, so screenshots never take focus from the user.
            DistributedNotificationCenter.default().addObserver(forName: Notification.Name("local.atlas.inspect.navigate"),
                                                                object: nil, queue: .main) { [weak self] n in
                guard let cmd = n.object as? String else { return }
                MainActor.assumeIsolated { self?.model?.inspectNavigate(cmd) }
            }
        } else {
            NSApp.activate(ignoringOtherApps: true)
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated { model?.engine.stop() }
    }

    /// Closing the window while ATLAS is working keeps it running (click the Dock icon to return).
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        runningJobs().isEmpty
    }

    /// Quitting during background work asks first; interrupted work resumes on the next start.
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        let jobs = runningJobs()
        guard !jobs.isEmpty else { return .terminateNow }
        let alert = NSAlert()
        alert.messageText = "ATLAS arbeitet noch"
        alert.informativeText = jobs.prefix(4).map { "• " + $0 }.joined(separator: "\n")
            + "\n\nWenn du ATLAS jetzt beendest, wird diese Arbeit unterbrochen und beim nächsten Start automatisch fortgesetzt."
        alert.addButton(withTitle: "Beenden")
        alert.addButton(withTitle: "Weiterarbeiten")
        return alert.runModal() == .alertFirstButtonReturn ? .terminateNow : .terminateCancel
    }

    /// Descriptions of background jobs (short synchronous call to the local engine).
    private func runningJobs() -> [String] {
        guard let api = MainActor.assumeIsolated({ model?.api }) else { return [] }
        var req = URLRequest(url: api.base.appendingPathComponent("jobs"))
        req.setValue("Bearer \(api.token)", forHTTPHeaderField: "Authorization")
        req.timeoutInterval = 1.5
        let sem = DispatchSemaphore(value: 0)
        var out: [String] = []
        URLSession.shared.dataTask(with: req) { data, _, _ in
            if let data, let arr = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] {
                out = arr.filter { ($0["kind"] as? String) != "catalogue_sync" && ($0["kind"] as? String) != "daily_discoveries" }
                    .map { ($0["message"] as? String) ?? (($0["kind"] as? String) ?? "Hintergrundaufgabe").replacingOccurrences(of: "_", with: " ") }
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 2)
        return out
    }
}

extension Notification.Name {
    static let atlasImportNotes = Notification.Name("atlasImportNotes")
}


/// Light / dark / follow the system. Stored per user; ATLAS_APPEARANCE overrides it (testing).
enum AppearancePreference {
    static var current: String { UserDefaults.standard.string(forKey: "appearance") ?? "system" }

    static func apply(_ mode: String, persist: Bool = true) {
        if persist { UserDefaults.standard.set(mode, forKey: "appearance") }
        switch mode {
        case "light": NSApp.appearance = NSAppearance(named: .aqua)
        case "dark": NSApp.appearance = NSAppearance(named: .darkAqua)
        default: NSApp.appearance = nil
        }
    }
}
