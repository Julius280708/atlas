import SwiftUI
import AppKit

@main
struct ATLASApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var delegate
    @State private var model = AppModel()

    var body: some Scene {
        Window("ATLAS", id: "main") {
            RootView()
                .environment(model)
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
                Button("New Note") { model.open(.notebook, .note(-1)) }
                    .keyboardShortcut("n")
                Button("Import Notes…") { model.open(.notebook); NotificationCenter.default.post(name: .atlasImportNotes, object: nil) }
                    .keyboardShortcut("i", modifiers: [.command, .shift])
                Button("Ask the Professor") { model.open(.professor, .tutor(session: nil, programme: nil, module: nil, concept: nil)) }
                    .keyboardShortcut("k", modifiers: [.command, .shift])
            }
            CommandMenu("Go") {
                ForEach(NavSection.allCases) { s in
                    Button(s.title) { model.open(s) }
                        .keyboardShortcut(s.shortcut, modifiers: .command)
                }
                Divider()
                Button("Start Revision") { model.open(.exams, .review) }
                    .keyboardShortcut("r", modifiers: [.command, .shift])
            }
            CommandGroup(after: .sidebar) {
                Button("Toggle Inspector") { model.showInspector.toggle() }
                    .keyboardShortcut("i", modifiers: [.command, .option])
            }
            CommandGroup(replacing: .appSettings) {
                Button("Settings…") { model.open(.settings) }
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
        alert.messageText = "ATLAS is still working"
        alert.informativeText = jobs.prefix(4).map { "• " + $0 }.joined(separator: "\n")
            + "\n\nIf you quit now, this work stops and continues automatically the next time you open ATLAS."
        alert.addButton(withTitle: "Quit")
        alert.addButton(withTitle: "Keep Working")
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
                    .map { ($0["message"] as? String) ?? (($0["kind"] as? String) ?? "Background task").replacingOccurrences(of: "_", with: " ") }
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
