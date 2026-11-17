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
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationWillTerminate(_ notification: Notification) {
        MainActor.assumeIsolated { model?.engine.stop() }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

extension Notification.Name {
    static let atlasImportNotes = Notification.Name("atlasImportNotes")
}
