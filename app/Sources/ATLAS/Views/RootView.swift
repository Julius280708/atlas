import SwiftUI

struct RootView: View {
    @Environment(AppModel.self) private var model
    @State private var columnVisibility: NavigationSplitViewVisibility = .all

    var body: some View {
        @Bindable var model = model
        NavigationSplitView(columnVisibility: $columnVisibility) {
            Sidebar()
                .navigationSplitViewColumnWidth(min: 190, ideal: 214, max: 280)
        } detail: {
            ZStack(alignment: .bottom) {
                detail
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(Theme.canvas)
                if let toast = model.toast {
                    Text(toast)
                        .font(Theme.body)
                        .padding(.horizontal, 14).padding(.vertical, 8)
                        .background(.regularMaterial, in: Capsule())
                        .padding(.bottom, 18)
                        .transition(.opacity.combined(with: .move(edge: .bottom)))
                }
            }
            .animation(.easeOut(duration: 0.2), value: model.toast)
        }
        .tint(Theme.accent)
        .accentColor(Theme.accent)     // SwiftUI Link views follow accentColor, not tint
    }

    @ViewBuilder
    private var detail: some View {
        switch model.engineState {
        case .stopped, .starting:
            VStack(spacing: 12) {
                ProgressView().controlSize(.small)
                Text("ATLAS startet…").font(Theme.body).foregroundStyle(Theme.ink2)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        case .failed(let msg):
            EmptyState(symbol: "exclamationmark.triangle", title: "ATLAS konnte nicht starten", message: msg,
                       action: ("Erneut versuchen", { Task { await model.boot() } }))
        case .running:
            if let api = model.api {
                SectionView(section: model.section, route: model.route)
                    .environment(\.api, api)
                    .id(model.section)
                    .navigationTitle(model.section.title)
                    .safeAreaInset(edge: .top, spacing: 0) {
                        if !model.ollamaOnline { offlineBanner }
                    }
            }
        }
    }
}

extension RootView {
    var offlineBanner: some View {
        HStack(spacing: 10) {
            Image(systemName: "bolt.horizontal.circle").foregroundStyle(Theme.caution)
            // (no fixedSize here: on the first layout pass it can request an unbounded height and push the window content up)
            Text("Die lokale KI (Ollama) läuft nicht. Lernprogramme, Notizen, LaTeX und Wiederholung funktionieren wie gewohnt; Professor, Prüfungen, neue Lehrpläne und Recherche benötigen sie.")
                .font(Theme.caption).foregroundStyle(Theme.ink).lineLimit(2)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button("Ollama starten") { model.startOllama() }.controlSize(.small)
            Button("Erneut prüfen") { Task { await model.refreshOllama() } }.controlSize(.small)
        }
        .padding(.horizontal, 16).padding(.vertical, 8)
        .frame(maxHeight: 64)
        .background(.bar)
        .overlay(alignment: .bottom) { Rectangle().fill(Theme.caution.opacity(0.5)).frame(height: 1) }
    }
}

struct SectionView: View {
    let section: NavSection
    let route: Route?
    var body: some View {
        switch section {
        case .home: HomeView()
        case .discover: DiscoverView()
        case .learning:
            // One view identity: LearningView consumes the route itself. (An if/else here replaced the view
            // with a fresh list as soon as the route was cleared, so "open programme" never stuck.)
            LearningView()
        case .library: LibraryView()
        case .notebook: NotebookView()
        case .handwriting: HandwritingView()
        case .professor: ProfessorView()
        case .exams: ExamsView()
        case .graph: GraphView()
        case .settings: SettingsView()
        }
    }
}

struct Sidebar: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        @Bindable var model = model
        List(selection: Binding(get: { model.section }, set: { if let s = $0 { model.open(s) } })) {
            Section {
                row(.home)
                row(.discover)
            }
            Section("Studium") {
                row(.learning)
                row(.professor)
                row(.exams)
            }
            Section("Wissen") {
                row(.library)
                row(.notebook)
                row(.handwriting)
                row(.graph)
            }
        }
        .listStyle(.sidebar)
        .safeAreaInset(edge: .bottom) {
            VStack(spacing: 0) {
                if model.engineState == .running && !model.ollamaOnline {
                    Button {
                        model.startOllama()
                    } label: {
                        Label("Lokale KI offline – starten", systemImage: "bolt.horizontal.circle")
                            .font(Theme.caption)
                            .foregroundStyle(Theme.caution)
                    }
                    .buttonStyle(.plain)
                    .padding(.horizontal, 16).padding(.vertical, 6)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                Button {
                    model.open(.settings)
                } label: {
                    Label("Einstellungen", systemImage: NavSection.settings.symbol)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, 10).padding(.vertical, 6)
                        .background(model.section == .settings ? Color.primary.opacity(0.08) : .clear, in: RoundedRectangle(cornerRadius: 6))
                }
                .buttonStyle(.plain)
                .padding(.horizontal, 10).padding(.bottom, 10)
            }
        }
    }

    private func row(_ s: NavSection) -> some View {
        Label(s.title, systemImage: s.symbol).tag(s)
    }
}

private struct APIKey: EnvironmentKey {
    // Falls back to the running engine's client: some presentation contexts
    // (navigation destinations, sheets) do not always inherit custom values.
    static var defaultValue: API? { API.current }
}

extension EnvironmentValues {
    var api: API? {
        get { self[APIKey.self] }
        set { self[APIKey.self] = newValue }
    }
}
