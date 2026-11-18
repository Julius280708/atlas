import SwiftUI

struct AIStatus: Decodable {
    struct Model: Decodable, Identifiable, Hashable {
        var id: String { name }
        let name: String
        let size: Int?
        let family: String?
        let parameters: String?
        let quantization: String?
    }
    struct Loaded: Decodable, Identifiable {
        var id: String { name }
        let name: String
        let sizeVram: Int?
        let size: Int?
        let expiresAt: String?
        let contextLength: Int?
    }
    struct Hardware: Decodable {
        let chip: String
        let cores: Int
        let memoryTotal: Int
        let memoryAvailable: Int?
        let metal: Bool
    }
    struct Role: Decodable {
        let model: String
        let temperature: Double
        let numCtx: Int
        let think: Bool
        let keepAlive: String
        let effectiveCtx: Int?
    }
    struct CatalogEntry: Decodable, Identifiable {
        var id: String { name }
        let name: String
        let sizeGb: Double
        let kind: String
        let ramGb: Double
        let note: String
    }
    let ollama: Bool
    let ollamaVersion: String?
    let error: String?
    let models: [Model]
    let loaded: [Loaded]
    let hardware: Hardware
    let roles: [String: Role]?
    let catalog: [CatalogEntry]?
    let activeRequests: [String: Int]?
}

struct CatalogueStatus: Decodable {
    let tumCourses: Int
    let syncedAt: String?
    let terms: [String]
    let running: Job?
}

struct BackupInfo: Decodable {
    struct B: Decodable, Identifiable { var id: String { name }; let name: String; let size: Int; let mtime: Double }
    struct Integrity: Decodable { let ok: Bool; let detail: String; let schemaVersion: Int }
    let backups: [B]
    let integrity: Integrity
    let dataDir: String
}

struct SettingsView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var status: AIStatus?
    @State private var backups: BackupInfo?
    @State private var error: String?
    @State private var pulling: [String: Double] = [:]
    @State private var pullStatus: [String: String] = [:]
    @State private var confirmDelete: String?
    @State private var catalogue: CatalogueStatus?

    private let roleInfo: [(String, String, String)] = [
        ("tutor", "General Tutor", "Explains subjects, answers questions, generates examples."),
        ("research", "Research Assistant", "Analyses collected sources and writes research reports."),
        ("evaluator", "Learning Evaluator", "Writes examinations, grades answers, finds knowledge gaps."),
        ("document", "Document Assistant", "Structures notes and produces LaTeX."),
        ("vision", "Handwriting & Vision", "Transcribes handwritten pages and mathematics."),
        ("embedding", "Embeddings", "Indexes notes for semantic search, locally."),
    ]

    var body: some View {
        Page {
            Text("Settings").font(Theme.display(28)).padding(.bottom, 20)
            if let error { ErrorBanner(message: error) { Task { await load() } }.padding(.bottom, 16) }

            SectionLabel(text: "Appearance").padding(.bottom, 8)
            Panel {
                Picker("Appearance", selection: Binding(get: { AppearancePreference.current }, set: { AppearancePreference.apply($0) })) {
                    Text("System").tag("system"); Text("Light").tag("light"); Text("Dark").tag("dark")
                }
                .pickerStyle(.segmented).frame(width: 300)
            }
            .padding(.bottom, 24)

            SectionLabel(text: "Local AI").padding(.bottom, 8)
            aiPanel.padding(.bottom, 24)

            SectionLabel(text: "Model roles").padding(.bottom, 8)
            rolesPanel.padding(.bottom, 24)

            SectionLabel(text: "Downloaded models").padding(.bottom, 8)
            installedPanel.padding(.bottom, 24)

            SectionLabel(text: "Handwritten formula recognition").padding(.bottom, 8)
            TexTellerPanel().padding(.bottom, 10)
            FormulaModelPanel().padding(.bottom, 24)

            SectionLabel(text: "Download models").padding(.bottom, 8)
            catalogPanel.padding(.bottom, 24)

            SectionLabel(text: "University catalogues").padding(.bottom, 8)
            cataloguePanel.padding(.bottom, 24)

            SectionLabel(text: "Data & privacy").padding(.bottom, 8)
            dataPanel
        }
        .task { await load() }
        .task {
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 4_000_000_000)
                await loadStatus()
                await loadCatalogue()
            }
        }
        .confirmationDialog("Delete \(confirmDelete ?? "")?", isPresented: Binding(get: { confirmDelete != nil }, set: { if !$0 { confirmDelete = nil } })) {
            Button("Delete Model", role: .destructive) {
                if let n = confirmDelete { Task { try? await api?.delete("ai/models/\(n)"); await loadStatus() } }
            }
        } message: { Text("The model files are removed from disk. You can download it again later.") }
    }

    // MARK: panels

    private var aiPanel: some View {
        Panel {
            if let s = status {
                Grid(alignment: .leading, horizontalSpacing: 24, verticalSpacing: 8) {
                    GridRow {
                        Text("Runtime").foregroundStyle(Theme.ink2)
                        HStack(spacing: 6) {
                            Circle().fill(s.ollama ? Theme.good : Theme.bad).frame(width: 7, height: 7)
                            Text(s.ollama ? "Ollama \(s.ollamaVersion ?? "") — running" : "Ollama is not running")
                            if !s.ollama { Button("Start Ollama") { model.startOllama() }.controlSize(.small) }
                        }
                    }
                    GridRow {
                        Text("Hardware").foregroundStyle(Theme.ink2)
                        Text("\(s.hardware.chip) · \(s.hardware.cores) cores · Metal acceleration \(s.hardware.metal ? "available" : "unavailable")")
                    }
                    GridRow {
                        Text("Memory").foregroundStyle(Theme.ink2)
                        HStack(spacing: 10) {
                            let total = Double(s.hardware.memoryTotal)
                            let avail = Double(s.hardware.memoryAvailable ?? 0)
                            ProgressView(value: max(0, total - avail), total: total).frame(width: 160).tint(Theme.ink2)
                            Text("\(gb(avail)) available of \(gb(total))")
                        }
                    }
                    GridRow {
                        Text("Loaded now").foregroundStyle(Theme.ink2)
                        if s.loaded.isEmpty {
                            Text("No model in memory").foregroundStyle(Theme.ink2)
                        } else {
                            VStack(alignment: .leading, spacing: 4) {
                                ForEach(s.loaded) { l in
                                    HStack {
                                        Text(l.name).font(Theme.body.weight(.medium))
                                        Text("\(gb(Double(l.sizeVram ?? l.size ?? 0))) in GPU memory · context \(l.contextLength ?? 0)").foregroundStyle(Theme.ink2)
                                        Button("Unload") { Task { _ = try? await api?.post("ai/models/\(l.name)/unload", as: OK.self); await loadStatus() } }
                                            .controlSize(.small)
                                    }
                                }
                            }
                        }
                    }
                    GridRow {
                        Text("Inference").foregroundStyle(Theme.ink2)
                        let active = (s.activeRequests ?? [:]).filter { $0.value > 0 }
                        Text(active.isEmpty ? "Idle" : "Working: " + active.keys.sorted().joined(separator: ", "))
                    }
                }
                .font(Theme.body)
                Text("Inference runs entirely on this Mac. Models stay in memory for 10 minutes after use, then unload to free RAM.")
                    .font(Theme.caption).foregroundStyle(Theme.ink3).padding(.top, 10)
            } else {
                ProgressLine(label: "Checking local AI…")
            }
        }
    }

    private var rolesPanel: some View {
        Panel(padding: 0) {
            VStack(spacing: 0) {
                ForEach(Array(roleInfo.enumerated()), id: \.offset) { idx, info in
                    RoleRow(key: info.0, title: info.1, detail: info.2, role: status?.roles?[info.0],
                            models: (status?.models ?? []).map(\.name)) { change in
                        Task {
                            _ = try? await api?.put("ai/roles/\(info.0)", change, as: AIStatus.Role.self)
                            await loadStatus()
                        }
                    }
                    if idx < roleInfo.count - 1 { Divider().padding(.leading, 16) }
                }
            }
        }
    }

    private var installedPanel: some View {
        Panel(padding: 0) {
            VStack(spacing: 0) {
                let models = status?.models ?? []
                if models.isEmpty {
                    Text("No models downloaded yet.").font(Theme.body).foregroundStyle(Theme.ink2).padding(16)
                }
                ForEach(models) { m in
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(m.name).font(Theme.body.weight(.medium))
                            Text([m.family, m.parameters, m.quantization].compactMap { $0 }.joined(separator: " · "))
                                .font(Theme.caption).foregroundStyle(Theme.ink2)
                        }
                        Spacer()
                        Text(gb(Double(m.size ?? 0))).font(Theme.body).foregroundStyle(Theme.ink2).monospacedDigit()
                        Menu {
                            Button("Load into Memory") { Task { _ = try? await api?.post("ai/models/\(m.name)/load", as: OK.self); await loadStatus() } }
                            Button("Unload") { Task { _ = try? await api?.post("ai/models/\(m.name)/unload", as: OK.self); await loadStatus() } }
                            Divider()
                            Button("Delete…", role: .destructive) { confirmDelete = m.name }
                        } label: { Image(systemName: "ellipsis.circle") }
                            .menuStyle(.borderlessButton).fixedSize()
                    }
                    .padding(.horizontal, 16).padding(.vertical, 10)
                    if m.id != models.last?.id { Divider().padding(.leading, 16) }
                }
            }
        }
    }

    private var catalogPanel: some View {
        Panel(padding: 0) {
            VStack(spacing: 0) {
                let installed = Set((status?.models ?? []).map(\.name))
                let catalog = status?.catalog ?? []
                ForEach(catalog) { c in
                    HStack(alignment: .top, spacing: 12) {
                        VStack(alignment: .leading, spacing: 3) {
                            HStack(spacing: 6) {
                                Text(c.name).font(Theme.body.weight(.medium))
                                Tag(text: c.kind)
                            }
                            Text(c.note).font(Theme.caption).foregroundStyle(Theme.ink2)
                            Text(String(format: "%.1f GB download · needs about %.0f GB of memory", c.sizeGb, c.ramGb))
                                .font(Theme.caption).foregroundStyle(Theme.ink3)
                            if let p = pulling[c.name] {
                                HStack {
                                    ProgressView(value: p).frame(width: 200).tint(Theme.accent)
                                    Text(pullStatus[c.name] ?? "").font(Theme.caption).foregroundStyle(Theme.ink2)
                                }
                            }
                        }
                        Spacer()
                        if installed.contains(c.name) {
                            Text("Installed").font(Theme.caption).foregroundStyle(Theme.good)
                        } else if pulling[c.name] == nil {
                            Button("Download") { pull(c.name) }.controlSize(.small)
                        }
                    }
                    .padding(.horizontal, 16).padding(.vertical, 10)
                    if c.id != catalog.last?.id { Divider().padding(.leading, 16) }
                }
            }
        }
    }

    private var cataloguePanel: some View {
        Panel {
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("TUM course catalogue (TUMonline)").font(Theme.body.weight(.medium))
                        if let c = catalogue {
                            Text(c.tumCourses > 0 ? "\(c.tumCourses) courses · \(c.terms.joined(separator: ", ")) · synced \(Fmt.relative(c.syncedAt))"
                                 : "Not downloaded yet").font(Theme.caption).foregroundStyle(Theme.ink2)
                        }
                    }
                    Spacer()
                    if let r = catalogue?.running {
                        JobProgress(job: r, fallback: "Syncing…").font(Theme.caption)
                    } else {
                        Button("Sync Now") {
                            Task { _ = try? await api?.post("catalogue/sync", as: JobRef.self); await loadCatalogue() }
                        }
                        .controlSize(.small)
                    }
                }
                Divider().padding(.vertical, 4)
                OpenAlexKeyRow()
                Divider().padding(.vertical, 4)
                Text("TUM's public course catalogue is kept on this Mac and refreshed every 14 days, so course search works offline and quickly. LMU's catalogue (LSF) only answers inside the Munich Scientific Network; LMU material is found through LMU websites and LMU's official MOOCs.")
                    .font(Theme.caption).foregroundStyle(Theme.ink3)
            }
        }
    }

    private func loadCatalogue() async {
        catalogue = try? await api?.get("catalogue/status")
    }

    private var dataPanel: some View {
        Panel {
            VStack(alignment: .leading, spacing: 10) {
                if let b = backups {
                    HStack {
                        Text("Location").foregroundStyle(Theme.ink2).frame(width: 90, alignment: .leading)
                        Text(b.dataDir).textSelection(.enabled)
                        Button("Show in Finder") { NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: b.dataDir) }.controlSize(.small)
                    }
                    HStack {
                        Text("Integrity").foregroundStyle(Theme.ink2).frame(width: 90, alignment: .leading)
                        Text(b.integrity.ok ? "Database verified · schema v\(b.integrity.schemaVersion)" : "Problem: \(b.integrity.detail)")
                            .foregroundStyle(b.integrity.ok ? Theme.ink : Theme.bad)
                    }
                    HStack(alignment: .top) {
                        Text("Backups").foregroundStyle(Theme.ink2).frame(width: 90, alignment: .leading)
                        VStack(alignment: .leading, spacing: 4) {
                            Text("A backup is made automatically once a day; the newest 14 are kept.").foregroundStyle(Theme.ink2)
                            ForEach(b.backups.prefix(6)) { item in
                                HStack {
                                    Text(item.name).font(Theme.mono)
                                    Text(ByteCountFormatter.string(fromByteCount: Int64(item.size), countStyle: .file)).foregroundStyle(Theme.ink3)
                                    Button("Restore…") { restore(item.name) }.controlSize(.mini)
                                }
                            }
                            Button("Back Up Now") {
                                Task { _ = try? await api?.post("data/backups", as: [String: String].self); await loadBackups(); model.flash("Backup created") }
                            }.controlSize(.small).padding(.top, 4)
                        }
                    }
                }
                Divider()
                Text("Privacy").font(Theme.heading)
                Text("Notes, learning history, examinations and the knowledge graph are stored only on this Mac. All AI inference runs locally through Ollama; nothing is sent to an AI service. ATLAS uses the internet only when you search for new resources or research — those requests go to public sources (OpenAlex, arXiv, Crossref, Open Library, YouTube, university websites) and contain only your search terms, never your notes.")
                    .foregroundStyle(Theme.ink2)
            }
            .font(Theme.body)
        }
    }

    // MARK: actions

    private func load() async {
        await loadStatus()
        await loadBackups()
        await loadCatalogue()
    }

    private func loadStatus() async {
        guard let api else { return }
        do {
            status = try await api.get("ai/status")
            model.ollamaOnline = status?.ollama ?? false
            error = status?.error
        } catch { self.error = error.localizedDescription }
    }

    private func loadBackups() async {
        backups = try? await api?.get("data/backups")
    }

    private func restore(_ name: String) {
        let alert = NSAlert()
        alert.messageText = "Restore \(name)?"
        alert.informativeText = "Your current data will be replaced by this backup. A safety backup of the current state is made first."
        alert.addButton(withTitle: "Restore")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        Task {
            do {
                _ = try await api?.post("data/restore", ["name": name], as: OK.self)
                model.flash("Restored \(name)")
                await loadBackups()
            } catch { self.error = error.localizedDescription }
        }
    }

    private func pull(_ name: String) {
        guard let api else { return }
        pulling[name] = 0
        Task {
            do {
                for try await ev in api.stream("ai/models/pull", ["name": name]) {
                    let st = ev["status"] as? String ?? ""
                    if let total = ev["total"] as? Double, let done = ev["completed"] as? Double, total > 0 {
                        pulling[name] = done / total
                        pullStatus[name] = "\(st) · \(gb(done)) of \(gb(total))"
                    } else {
                        pullStatus[name] = st
                    }
                }
                pulling[name] = nil
                model.flash("\(name) downloaded")
            } catch {
                pulling[name] = nil
                self.error = "Download failed: \(error.localizedDescription)"
            }
            await loadStatus()
        }
    }

    private func gb(_ bytes: Double) -> String {
        String(format: "%.1f GB", bytes / 1_073_741_824)
    }
}

private struct RoleRow: View {
    let key: String
    let title: String
    let detail: String
    let role: AIStatus.Role?
    let models: [String]
    let onChange: ([String: Any]) -> Void
    @State private var expanded = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text(title).font(Theme.body.weight(.medium))
                    Text(detail).font(Theme.caption).foregroundStyle(Theme.ink2)
                }
                Spacer()
                if let role {
                    Picker("", selection: Binding(get: { role.model }, set: { onChange(["model": $0]) })) {
                        ForEach(Array(Set(models + [role.model])).sorted(), id: \.self) { Text($0).tag($0) }
                    }
                    .labelsHidden().frame(width: 220)
                    Button { withAnimation(.easeOut(duration: 0.15)) { expanded.toggle() } } label: {
                        Image(systemName: "slider.horizontal.3")
                    }
                    .buttonStyle(.borderless)
                    .help("Advanced parameters")
                }
            }
            if expanded, let role, key != "embedding" {
                VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 20) {
                    HStack {
                        Text("Temperature").foregroundStyle(Theme.ink2)
                        Slider(value: Binding(get: { role.temperature }, set: { onChange(["temperature": ($0 * 20).rounded() / 20]) }), in: 0...1.2)
                            .frame(width: 120)
                        Text(String(format: "%.2f", role.temperature)).monospacedDigit()
                    }
                    Picker("Context", selection: Binding(get: { role.numCtx }, set: { onChange(["num_ctx": $0]) })) {
                        ForEach([4096, 8192, 16384, 32768], id: \.self) { Text("\($0 / 1024)k tokens").tag($0) }
                    }
                    .frame(width: 170)
                    Toggle("Extended reasoning", isOn: Binding(get: { role.think }, set: { onChange(["think": $0]) }))
                        .help("Lets the model think before answering. Better on hard problems, several times slower.")
                }
                if let eff = role.effectiveCtx, eff != role.numCtx {
                    Text("Runs with \(eff / 1024)k tokens: roles that share a model use one context size, because Ollama reloads the model whenever it changes.")
                        .font(.system(size: 10.5)).foregroundStyle(Theme.ink3)
                }
                }
                .font(Theme.caption)
                .padding(.leading, 2)
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
    }
}


struct TexTellerPanel: View {
    struct Info: Decodable {
        let installed: Bool; let loaded: Bool; let sizeMb: Int; let name: String; let source: String
        let revision: String; let license: String; let memoryMb: Int; let unloadAfterS: Int
    }
    @Environment(\.api) private var api
    @State private var info: Info?
    @State private var job: Job?

    var body: some View {
        Panel {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Handwritten formula recognition — TexTeller 3.0").font(Theme.body.weight(.medium))
                    Text("Reads every handwritten equation from an enlarged crop; the vision model reads it independently. Agreement is shown as “readers agree”, never as verified — only you can confirm an equation. Runs locally on the CPU, uses about \((info?.memoryMb ?? 1780) / 100 * 100) MB while loaded and is unloaded after \((info?.unloadAfterS ?? 300) / 60) idle minutes.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                    if let info {
                        Text("\(info.license) · revision \(info.revision.prefix(8)) · \(info.sizeMb) MB")
                            .font(Theme.caption).foregroundStyle(Theme.ink3)
                        if let u = URL(string: info.source) { AtlasLink(destination: u) { Text("Model source").font(Theme.caption) } }
                    }
                    if let job { JobProgress(job: job, fallback: "Downloading…") }
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 6) {
                    if info?.installed == true {
                        Label(info?.loaded == true ? "Installed · in memory" : "Installed", systemImage: "checkmark.circle.fill")
                            .font(Theme.caption).foregroundStyle(Theme.good)
                        if info?.loaded == true {
                            Button("Free Memory") { Task { _ = try? await api?.post("ai/texteller/unload", as: JSONValue.self); await load() } }
                                .controlSize(.small)
                        }
                    } else if job == nil {
                        Button("Download (\(info?.sizeMb ?? 1260) MB)") { download() }.controlSize(.small)
                    }
                }
            }
        }
        .task { await load() }
    }

    private func load() async { info = try? await api?.get("ai/texteller") }

    private func download() {
        guard let api else { return }
        Task {
            if let r: JobRef = try? await api.post("ai/texteller/download") {
                _ = try? await api.waitForJob(r.jobId) { job = $0 }
                job = nil
                await load()
            }
        }
    }
}

struct FormulaModelPanel: View {
    struct Info: Decodable { let name: String; let installed: Bool; let sizeMb: Int; let license: String; let source: String; let running: Job? }
    @Environment(\.api) private var api
    @State private var info: Info?
    @State private var job: Job?

    var body: some View {
        Panel {
            HStack(alignment: .top) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Pix2Text MFR 1.5").font(Theme.body.weight(.medium))
                    Text("Smaller formula recogniser (\(info?.sizeMb ?? 120) MB, \(info?.license ?? "MIT") licence). Used only when TexTeller is not installed — measured on newly written expressions it added no reliable information next to TexTeller.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                    if let job { JobProgress(job: job, fallback: "Downloading…") }
                }
                Spacer()
                if info?.installed == true {
                    Label("Installed", systemImage: "checkmark.circle.fill").font(Theme.caption).foregroundStyle(Theme.good)
                } else if job == nil {
                    Button("Download (\(info?.sizeMb ?? 120) MB)") { download() }.controlSize(.small)
                }
            }
        }
        .task { await load() }
    }

    private func load() async { info = try? await api?.get("ai/formula-model") }

    private func download() {
        guard let api else { return }
        Task {
            if let r: JobRef = try? await api.post("ai/formula-model/download") {
                _ = try? await api.waitForJob(r.jobId) { job = $0 }
                job = nil
                await load()
            }
        }
    }
}


/// OpenAlex: keyless requests share a small free daily budget per network; a free personal key lifts it.
struct OpenAlexKeyRow: View {
    @Environment(\.api) private var api
    @State private var key = ""
    @State private var saved = false
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("OpenAlex (scholarly publications)").font(Theme.body.weight(.medium))
            Text("Without a key, OpenAlex shares a free daily budget among everyone on your network; when it runs out ATLAS uses Crossref until midnight UTC. A free personal key is available at openalex.org (it needs your email address, which ATLAS never sends anywhere itself).")
                .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
            HStack {
                SecureField("Optional API key", text: $key).textFieldStyle(.roundedBorder).frame(width: 280)
                Button(saved ? "Saved" : "Save") {
                    Task { _ = try? await api?.put("settings", ["openalex.api_key": key], as: JSONValue.self); saved = true }
                }
                .controlSize(.small).disabled(saved)
            }
        }
        .task {
            if let s: [String: JSONValue] = try? await api?.get("settings") { key = s["openalex.api_key"]?.string ?? "" }
        }
        .onChange(of: key) { saved = false }
    }
}
