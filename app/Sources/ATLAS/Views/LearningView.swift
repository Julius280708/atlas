import SwiftUI

struct LearningView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var programmes: [ProgrammeSummary] = []
    @State private var openProgramme: Int?

    init(initialProgramme: Int? = nil) {
        _openProgramme = State(initialValue: initialProgramme)
    }
    @State private var loaded = false
    @State private var showNew = false
    @State private var showArchived = false

    var body: some View {
        // Explicit state instead of a NavigationStack path: a path set while the view is created was
        // ignored, so "Continue learning" opened the list instead of the programme.
        Group {
            if let pid = openProgramme {
                ProgrammeView(programmeId: pid)
                    .id(pid)
                    .toolbar {
                        ToolbarItem(placement: .navigation) {
                            Button { openProgramme = nil; Task { await load() } } label: { Label("All Programmes", systemImage: "chevron.left") }
                                .help("Back to all programmes")
                                .keyboardShortcut("[", modifiers: .command)
                        }
                    }
            } else if loaded && programmes.isEmpty {
                EmptyState(symbol: "graduationcap", title: "No learning programmes yet",
                           message: "Tell ATLAS what you want to understand and it will design a structured curriculum.",
                           action: ("New Programme", { showNew = true }))
            } else {
                list
            }
        }
        .toolbar {
            ToolbarItem {
                Button { showNew = true } label: { Label("New Programme", systemImage: "plus") }
                    .help("New learning programme")
            }
        }
        .sheet(isPresented: $showNew) {
            NewProgrammeSheet { pid in
                showNew = false
                openProgramme = pid
                Task { await load() }
            }
        }
        .task {
            await load()
            consumeRoute()
        }
        .onChange(of: model.route) { consumeRoute() }
    }

    private func consumeRoute() {
        if case .programme(let pid) = model.route {
            model.route = nil
            openProgramme = pid
        }
    }

    private var list: some View {
        Page {
            Text("My Learning").font(Theme.display(28)).padding(.bottom, 4)
            Text("Your programmes, from first principles to advanced study.").font(Theme.body).foregroundStyle(Theme.ink2)
                .padding(.bottom, 24)
            let active = programmes.filter { $0.status != "completed" }
            let done = programmes.filter { $0.status == "completed" }
            if !active.isEmpty {
                SectionLabel(text: "In progress").padding(.bottom, 8)
                programmeList(active).padding(.bottom, 28)
            }
            if !done.isEmpty {
                SectionLabel(text: "Completed").padding(.bottom, 8)
                programmeList(done).padding(.bottom, 28)
            }
            Toggle("Show archived", isOn: $showArchived).toggleStyle(.checkbox).font(Theme.caption)
                .onChange(of: showArchived) { Task { await load() } }
        }
    }

    private func programmeList(_ items: [ProgrammeSummary]) -> some View {
        Panel(padding: 0) {
            ForEach(Array(items.enumerated()), id: \.element.id) { i, p in
                Button { openProgramme = p.id } label: {
                    HStack(alignment: .center, spacing: 14) {
                        VStack(alignment: .leading, spacing: 4) {
                            HStack(spacing: 8) {
                                Text(p.title).font(Theme.title(16)).foregroundStyle(Theme.ink)
                                Tag(text: p.depth.capitalized, color: difficultyColor(p.depth))
                                if p.status == "archived" { Tag(text: "Archived") }
                            }
                            if let s = p.summary { Text(s).font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(2) }
                            if p.status == "generating" {
                                ProgressLine(label: "Designing curriculum…")
                            } else if let m = p.currentModule {
                                Text("Next: Module \(m.position) — \(m.title)").font(Theme.caption).foregroundStyle(Theme.accent)
                            }
                        }
                        Spacer()
                        VStack(alignment: .trailing, spacing: 4) {
                            ProgressView(value: p.progress.fraction).frame(width: 120).tint(Theme.accent)
                            Text("\(p.progress.modulesDone)/\(p.progress.modulesTotal) modules · \(Fmt.hours(p.progress.hoursLeft)) left")
                                .font(Theme.caption).foregroundStyle(Theme.ink3).monospacedDigit()
                        }
                    }
                    .padding(.horizontal, 16).padding(.vertical, 12)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .contextMenu {
                    Button(p.status == "archived" ? "Unarchive" : "Archive") {
                        Task {
                            _ = try? await api?.send("PATCH", "programmes/\(p.id)", json: ["status": p.status == "archived" ? "active" : "archived"], as: JSONValue.self)
                            await load()
                        }
                    }
                    Divider()
                    Button("Delete…", role: .destructive) { confirmDelete(p) }
                }
                if i < items.count - 1 { Divider().padding(.leading, 16) }
            }
        }
    }

    private func confirmDelete(_ p: ProgrammeSummary) {
        let a = NSAlert()
        a.messageText = "Delete “\(p.title)”?"
        a.informativeText = "The curriculum and its module plan are removed. Notes, examination results and concept history are kept."
        a.addButton(withTitle: "Delete"); a.addButton(withTitle: "Cancel")
        a.buttons.first?.hasDestructiveAction = true
        guard a.runModal() == .alertFirstButtonReturn else { return }
        Task { try? await api?.delete("programmes/\(p.id)"); await load() }
    }

    private func load() async {
        guard let api else { return }
        var q: [String: String] = [:]
        if showArchived { q["status"] = "archived" }
        let active: [ProgrammeSummary] = (try? await api.get("programmes")) ?? []
        let archived: [ProgrammeSummary] = showArchived ? ((try? await api.get("programmes", query: q)) ?? []) : []
        programmes = active + archived
        loaded = true
        if programmes.contains(where: { $0.status == "generating" }) {
            try? await Task.sleep(nanoseconds: 3_000_000_000)
            if !Task.isCancelled { await load() }
        }
    }
}

struct NewProgrammeSheet: View {
    var onCreated: (Int) -> Void
    @Environment(\.api) private var api
    @Environment(\.dismiss) private var dismiss
    @State private var subject = ""
    @State private var goal = ""
    @State private var depth = "foundation"
    @State private var working = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("New Learning Programme").font(Theme.title(20))
            Form {
                TextField("Subject", text: $subject, prompt: Text("e.g. Macroeconomics, Linear algebra, The Reformation"))
                TextField("Goal (optional)", text: $goal, prompt: Text("What do you want to be able to do or understand?"), axis: .vertical)
                    .lineLimit(2...4)
                Picker("Depth", selection: $depth) {
                    Text("Foundation — build intuition and core ideas").tag("foundation")
                    Text("Intermediate — a solid university course").tag("intermediate")
                    Text("Advanced — upper-undergraduate and beyond").tag("advanced")
                }
                .pickerStyle(.radioGroup)
            }
            .formStyle(.columns)
            if let error { ErrorBanner(message: error) }
            HStack {
                Text("The curriculum is written by the local model. The outline appears in about a minute; modules fill in as they are ready.")
                    .font(Theme.caption).foregroundStyle(Theme.ink3)
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button(working ? "Creating…" : "Create") { create() }
                    .keyboardShortcut(.defaultAction)
                    .disabled(subject.trimmingCharacters(in: .whitespaces).isEmpty || working)
            }
        }
        .padding(22)
        .frame(width: 560)
    }

    private func create() {
        guard let api else { return }
        working = true
        Task {
            defer { working = false }
            do {
                let r: CreatedProgramme = try await api.post("programmes", [
                    "subject": subject, "goal": goal.isEmpty ? "I want to understand \(subject)." : goal, "depth": depth,
                ])
                onCreated(r.programmeId)
            } catch { self.error = error.localizedDescription }
        }
    }
}
