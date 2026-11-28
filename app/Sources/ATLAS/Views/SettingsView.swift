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
        ("tutor", "Allgemeiner Tutor", "Erklärt Fächer, beantwortet Fragen, erzeugt Beispiele."),
        ("research", "Recherche-Assistent", "Wertet gesammelte Quellen aus und schreibt Rechercheberichte."),
        ("evaluator", "Lernbewertung", "Schreibt Prüfungen, bewertet Antworten, findet Wissenslücken."),
        ("document", "Dokument-Assistent", "Strukturiert Notizen und erzeugt LaTeX."),
        ("vision", "Handschrift & Bild", "Transkribiert handschriftliche Seiten und Mathematik."),
        ("embedding", "Einbettungen (Embeddings)", "Indiziert Notizen lokal für die semantische Suche."),
    ]

    var body: some View {
        Page {
            Text("Einstellungen").font(Theme.display(28)).padding(.bottom, 20)
            if let error { ErrorBanner(message: error) { Task { await load() } }.padding(.bottom, 16) }

            SectionLabel(text: "Darstellung").padding(.bottom, 8)
            Panel {
                Picker("Darstellung", selection: Binding(get: { AppearancePreference.current }, set: { AppearancePreference.apply($0) })) {
                    Text("System").tag("system"); Text("Hell").tag("light"); Text("Dunkel").tag("dark")
                }
                .pickerStyle(.segmented).frame(width: 300)
            }
            .padding(.bottom, 24)

            SectionLabel(text: "Notizbuch").padding(.bottom, 8)
            Panel {
                VStack(alignment: .leading, spacing: 8) {
                    AutoFileToggle()
                    Text("Unabhängig davon gilt immer: ein Vorschlag legt nie einen Ordner an, neue Ordner entstehen nur mit deiner Bestätigung, und eine bestehende Einordnung wird nie ohne deine Zustimmung ersetzt. Vorschläge bestätigst du unter Notizbuch → „Notizbuch ordnen“ oder im Dokument.")
                        .font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true)
                }
            }
            .padding(.bottom, 24)

            SectionLabel(text: "Lokale KI").padding(.bottom, 8)
            aiPanel.padding(.bottom, 24)

            SectionLabel(text: "Modellrollen").padding(.bottom, 8)
            rolesPanel.padding(.bottom, 24)

            SectionLabel(text: "Geladene Modelle").padding(.bottom, 8)
            installedPanel.padding(.bottom, 24)

            SectionLabel(text: "Erkennung handschriftlicher Formeln").padding(.bottom, 8)
            TexTellerPanel().padding(.bottom, 10)
            FormulaModelPanel().padding(.bottom, 24)

            SectionLabel(text: "Lernen aus Korrekturen").padding(.bottom, 8)
            LearningPanel().padding(.bottom, 24)

            SectionLabel(text: "Modelle herunterladen").padding(.bottom, 8)
            catalogPanel.padding(.bottom, 24)

            SectionLabel(text: "Hochschulkataloge").padding(.bottom, 8)
            cataloguePanel.padding(.bottom, 24)

            SectionLabel(text: "Daten & Datenschutz").padding(.bottom, 8)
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
            Button("Modell löschen", role: .destructive) {
                if let n = confirmDelete { Task { try? await api?.delete("ai/models/\(n)"); await loadStatus() } }
            }
        } message: { Text("Die Modelldateien werden von der Festplatte entfernt. Du kannst das Modell später erneut herunterladen.") }
    }

    // MARK: panels

    private var aiPanel: some View {
        Panel {
            if let s = status {
                Grid(alignment: .leading, horizontalSpacing: 24, verticalSpacing: 8) {
                    GridRow {
                        Text("Laufzeit").foregroundStyle(Theme.ink2)
                        HStack(spacing: 6) {
                            Circle().fill(s.ollama ? Theme.good : Theme.bad).frame(width: 7, height: 7)
                            Text(s.ollama ? "Ollama \(s.ollamaVersion ?? "") – läuft" : "Ollama läuft nicht")
                            if !s.ollama { Button("Ollama starten") { model.startOllama() }.controlSize(.small) }
                        }
                    }
                    GridRow {
                        Text("Hardware").foregroundStyle(Theme.ink2)
                        Text("\(s.hardware.chip) · \(s.hardware.cores) Kerne · Metal-Beschleunigung \(s.hardware.metal ? "verfügbar" : "nicht verfügbar")")
                    }
                    GridRow {
                        Text("Arbeitsspeicher").foregroundStyle(Theme.ink2)
                        HStack(spacing: 10) {
                            let total = Double(s.hardware.memoryTotal)
                            let avail = Double(s.hardware.memoryAvailable ?? 0)
                            ProgressView(value: max(0, total - avail), total: total).frame(width: 160).tint(Theme.ink2)
                            Text("\(gb(avail)) frei von \(gb(total))")
                        }
                    }
                    GridRow {
                        Text("Aktuell geladen").foregroundStyle(Theme.ink2)
                        if s.loaded.isEmpty {
                            Text("Kein Modell im Speicher").foregroundStyle(Theme.ink2)
                        } else {
                            VStack(alignment: .leading, spacing: 4) {
                                ForEach(s.loaded) { l in
                                    HStack {
                                        Text(l.name).font(Theme.body.weight(.medium))
                                        Text("\(gb(Double(l.sizeVram ?? l.size ?? 0))) im GPU-Speicher · Kontext \(l.contextLength ?? 0)").foregroundStyle(Theme.ink2)
                                        Button("Entladen") { Task { _ = try? await api?.post("ai/models/\(l.name)/unload", as: OK.self); await loadStatus() } }
                                            .controlSize(.small)
                                    }
                                }
                            }
                        }
                    }
                    GridRow {
                        Text("Inferenz").foregroundStyle(Theme.ink2)
                        let active = (s.activeRequests ?? [:]).filter { $0.value > 0 }
                        Text(active.isEmpty ? "Leerlauf" : "Arbeitet: " + active.keys.sorted().joined(separator: ", "))
                    }
                }
                .font(Theme.body)
                Text("Die Inferenz läuft vollständig auf diesem Mac. Sprachmodelle bleiben nach der Nutzung 10 Minuten im Speicher, das Embedding-Modell 1 Minute; danach werden sie entladen, um Arbeitsspeicher freizugeben.")
                    .font(Theme.caption).foregroundStyle(Theme.ink3).padding(.top, 10)
            } else {
                ProgressLine(label: "Lokale KI wird geprüft…")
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
                    Text("Noch keine Modelle heruntergeladen.").font(Theme.body).foregroundStyle(Theme.ink2).padding(16)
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
                            Button("In den Speicher laden") { Task { _ = try? await api?.post("ai/models/\(m.name)/load", as: OK.self); await loadStatus() } }
                            Button("Entladen") { Task { _ = try? await api?.post("ai/models/\(m.name)/unload", as: OK.self); await loadStatus() } }
                            Divider()
                            Button("Löschen…", role: .destructive) { confirmDelete = m.name }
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
                            Text(String(format: "%.1f GB Download · benötigt etwa %.0f GB Arbeitsspeicher", locale: Fmt.locale, c.sizeGb, c.ramGb))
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
                            Text("Installiert").font(Theme.caption).foregroundStyle(Theme.good)
                        } else if pulling[c.name] == nil {
                            Button("Herunterladen") { pull(c.name) }.controlSize(.small)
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
                        Text("TUM-Vorlesungsverzeichnis (TUMonline)").font(Theme.body.weight(.medium))
                        if let c = catalogue {
                            Text(c.tumCourses > 0 ? "\(c.tumCourses) Kurse · \(c.terms.joined(separator: ", ")) · abgeglichen \(Fmt.relative(c.syncedAt))"
                                 : "Noch nicht heruntergeladen").font(Theme.caption).foregroundStyle(Theme.ink2)
                        }
                    }
                    Spacer()
                    if let r = catalogue?.running {
                        JobProgress(job: r, fallback: "Wird abgeglichen…").font(Theme.caption)
                    } else {
                        Button("Jetzt abgleichen") {
                            Task { _ = try? await api?.post("catalogue/sync", as: JobRef.self); await loadCatalogue() }
                        }
                        .controlSize(.small)
                    }
                }
                Divider().padding(.vertical, 4)
                OpenAlexKeyRow()
                Divider().padding(.vertical, 4)
                Text("Das öffentliche Vorlesungsverzeichnis der TUM liegt auf diesem Mac und wird alle 14 Tage aktualisiert – die Kurssuche funktioniert so schnell und offline. Das LSF der LMU antwortet nur im Münchner Wissenschaftsnetz; LMU-Material findet ATLAS über LMU-Webseiten und die offiziellen MOOCs der LMU.")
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
                        Text("Speicherort").foregroundStyle(Theme.ink2).frame(width: 90, alignment: .leading)
                        Text(b.dataDir).textSelection(.enabled)
                        Button("Im Finder zeigen") { NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: b.dataDir) }.controlSize(.small)
                    }
                    HStack {
                        Text("Integrität").foregroundStyle(Theme.ink2).frame(width: 90, alignment: .leading)
                        Text(b.integrity.ok ? "Datenbank geprüft · Schema v\(b.integrity.schemaVersion)" : "Problem: \(b.integrity.detail)")
                            .foregroundStyle(b.integrity.ok ? Theme.ink : Theme.bad)
                    }
                    HStack(alignment: .top) {
                        Text("Sicherungen").foregroundStyle(Theme.ink2).frame(width: 90, alignment: .leading)
                        VStack(alignment: .leading, spacing: 4) {
                            Text("Einmal täglich wird automatisch gesichert; die neuesten 14 Sicherungen bleiben erhalten.").foregroundStyle(Theme.ink2)
                            ForEach(b.backups.prefix(6)) { item in
                                HStack {
                                    Text(item.name).font(Theme.mono)
                                    Text(ByteCountFormatter.string(fromByteCount: Int64(item.size), countStyle: .file)).foregroundStyle(Theme.ink3)
                                    Button("Wiederherstellen…") { restore(item.name) }.controlSize(.mini)
                                }
                            }
                            Button("Jetzt sichern") {
                                Task { _ = try? await api?.post("data/backups", as: [String: String].self); await loadBackups(); model.flash("Sicherung erstellt") }
                            }.controlSize(.small).padding(.top, 4)
                        }
                    }
                }
                Divider()
                Text("Datenschutz").font(Theme.heading)
                Text("Notizen, Lernverlauf, Prüfungen und Wissensgraph werden nur auf diesem Mac gespeichert. Die gesamte KI-Inferenz läuft lokal über Ollama; nichts wird an einen KI-Dienst gesendet. ATLAS nutzt das Internet nur, wenn du nach Ressourcen suchst oder recherchierst – diese Anfragen gehen an öffentliche Quellen (Bibliothekskataloge, OpenAlex, Open Library, YouTube, Hochschulseiten) und enthalten nur deine Suchbegriffe, nie deine Notizen.")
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
        alert.messageText = "\(name) wiederherstellen?"
        alert.informativeText = "Deine aktuellen Daten werden durch diese Sicherung ersetzt. Vorher wird eine Sicherheitskopie des aktuellen Stands angelegt."
        alert.addButton(withTitle: "Wiederherstellen")
        alert.addButton(withTitle: "Abbrechen")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        Task {
            do {
                _ = try await api?.post("data/restore", ["name": name], as: OK.self)
                model.flash("\(name) wiederhergestellt")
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
                        pullStatus[name] = "\(st) · \(gb(done)) von \(gb(total))"
                    } else {
                        pullStatus[name] = st
                    }
                }
                pulling[name] = nil
                model.flash("\(name) heruntergeladen")
            } catch {
                pulling[name] = nil
                self.error = "Download fehlgeschlagen: \(error.localizedDescription)"
            }
            await loadStatus()
        }
    }

    private func gb(_ bytes: Double) -> String {
        String(format: "%.1f GB", locale: Fmt.locale, bytes / 1_073_741_824)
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
                    .help("Erweiterte Parameter")
                }
            }
            if expanded, let role, key != "embedding" {
                VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 20) {
                    HStack {
                        Text("Temperatur").foregroundStyle(Theme.ink2)
                        Slider(value: Binding(get: { role.temperature }, set: { onChange(["temperature": ($0 * 20).rounded() / 20]) }), in: 0...1.2)
                            .frame(width: 120)
                        Text(String(format: "%.2f", locale: Fmt.locale, role.temperature)).monospacedDigit()
                    }
                    Picker("Kontext", selection: Binding(get: { role.numCtx }, set: { onChange(["num_ctx": $0]) })) {
                        ForEach([4096, 8192, 16384, 32768], id: \.self) { Text("\($0 / 1024)k Tokens").tag($0) }
                    }
                    .frame(width: 170)
                    Toggle("Erweitertes Nachdenken", isOn: Binding(get: { role.think }, set: { onChange(["think": $0]) }))
                        .help("Lässt das Modell vor der Antwort nachdenken. Besser bei schweren Aufgaben, aber um ein Mehrfaches langsamer.")
                }
                if let eff = role.effectiveCtx, eff != role.numCtx {
                    Text("Läuft mit \(eff / 1024)k Tokens: Rollen mit demselben Modell teilen eine Kontextgröße, weil Ollama das Modell bei jeder Änderung neu lädt.")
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
                    Text("Erkennung handschriftlicher Formeln – TexTeller 3.0").font(Theme.body.weight(.medium))
                    Text("Liest jede handschriftliche Gleichung aus einem vergrößerten Ausschnitt; das Bildmodell liest sie unabhängig davon. Übereinstimmung erscheint als „Leser stimmen überein“, nie als verifiziert – nur du kannst eine Gleichung bestätigen. Läuft lokal auf der CPU, belegt geladen etwa \((info?.memoryMb ?? 1780) / 100 * 100) MB und wird nach \((info?.unloadAfterS ?? 300) / 60) Minuten ohne Nutzung entladen.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                    if let info {
                        Text("\(info.license) · revision \(info.revision.prefix(8)) · \(info.sizeMb) MB")
                            .font(Theme.caption).foregroundStyle(Theme.ink3)
                        if let u = URL(string: info.source) { AtlasLink(destination: u) { Text("Modellquelle").font(Theme.caption) } }
                    }
                    if let job { JobProgress(job: job, fallback: "Wird heruntergeladen…") }
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 6) {
                    if info?.installed == true {
                        Label(info?.loaded == true ? "Installiert · im Speicher" : "Installiert", systemImage: "checkmark.circle.fill")
                            .font(Theme.caption).foregroundStyle(Theme.good)
                        if info?.loaded == true {
                            Button("Speicher freigeben") { Task { _ = try? await api?.post("ai/texteller/unload", as: JSONValue.self); await load() } }
                                .controlSize(.small)
                        }
                    } else if job == nil {
                        Button("Herunterladen (\(info?.sizeMb ?? 1260) MB)") { download() }.controlSize(.small)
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
                    Text("Kleinerer Formelerkenner (\(info?.sizeMb ?? 120) MB, Lizenz \(info?.license ?? "MIT"). Wird nur verwendet, wenn TexTeller nicht installiert ist – gemessen an neu geschriebenen Ausdrücken lieferte er neben TexTeller keine verlässliche Zusatzinformation.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                    if let job { JobProgress(job: job, fallback: "Wird heruntergeladen…") }
                }
                Spacer()
                if info?.installed == true {
                    Label("Installiert", systemImage: "checkmark.circle.fill").font(Theme.caption).foregroundStyle(Theme.good)
                } else if job == nil {
                    Button("Herunterladen (\(info?.sizeMb ?? 120) MB)") { download() }.controlSize(.small)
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
            Text("OpenAlex (wissenschaftliche Publikationen)").font(Theme.body.weight(.medium))
            Text("Ohne Schlüssel teilt OpenAlex ein kostenloses Tageskontingent mit allen in deinem Netzwerk; ist es aufgebraucht, nutzt ATLAS bis Mitternacht UTC Crossref. Einen kostenlosen persönlichen Schlüssel gibt es bei openalex.org (dafür ist deine E-Mail-Adresse nötig, die ATLAS selbst nirgendwohin sendet).")
                .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
            HStack {
                SecureField("Optionaler API-Schlüssel", text: $key).textFieldStyle(.roundedBorder).frame(width: 280)
                Button(saved ? "Gesichert" : "Sichern") {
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
