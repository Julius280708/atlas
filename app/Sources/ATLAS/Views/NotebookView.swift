import SwiftUI
import UniformTypeIdentifiers

struct NoteSummary: Decodable, Identifiable, Hashable {
    let id: Int
    let title: String
    let subject: String?
    let chapter: String?
    let programmeId: Int?
    let origin: String
    let status: String
    let language: String?
    let latexStatus: String?
    let createdAt: String
    let updatedAt: String
    let preview: String?
    let programmeTitle: String?
    let pageCount: Int
    let reviewCount: Int
    let tags: [String]
    var docType: String? = nil
    var duplicateOf: Int? = nil
    var subjectPath: String? = nil
    var subjectState: String? = nil
}

struct SubjectNode: Decodable, Identifiable, Hashable {
    let id: Int
    let name: String
    let parentId: Int?
    let notes: Int
    let total: Int
    let children: [SubjectNode]
}

struct SubjectTree: Decodable { let tree: [SubjectNode]; let unassigned: Int; let suggested: Int }

/// What the note list shows.
enum NoteScope: Hashable {
    case all, recent, unassigned, subject(Int, String)
    var label: String {
        switch self {
        case .all: return "Alle Notizen"
        case .recent: return "Zuletzt hinzugefügt"
        case .unassigned: return "Noch nicht zugeordnet"
        case .subject(_, let n): return n
        }
    }
}

struct NotePage: Decodable, Identifiable, Hashable {
    let id: Int
    let pageNo: Int
    let sourceFile: String?
    let kind: String?
    let ocrConfidence: Double?
    let transcription: String?
    let transcriptionSource: String?
    let corrected: String?
    let needsReview: Int
    let reviewReasons: [String]
    let ocrLineCount: Int
    let mathChecks: JSONValue?
}

struct NoteDetail: Decodable {
    let id: Int
    let title: String
    let subject: String?
    let chapter: String?
    let programmeId: Int?
    let programmeTitle: String?
    let moduleTitle: String?
    let origin: String
    let status: String
    let body: String
    let document: JSONValue?
    let latex: String?
    let latexStatus: String?
    let latexLog: String?
    let language: String?
    let tags: [String]
    let pages: [NotePage]
    let concepts: [NamedRef]
    let validation: JSONValue?
    let updatedAt: String
}

struct NotebookView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var notes: [NoteSummary] = []
    @State private var selected: Int?
    @State private var query = ""
    @State private var grouping = "date"
    @State private var scope: NoteScope = .all
    @State private var subjects: SubjectTree?
    @State private var docType = ""
    @State private var period = 0
    @State private var importJob: Job?
    @State private var error: String?
    @State private var dropTargeted = false

    var body: some View {
        HStack(spacing: 0) {
            sidebar.frame(width: 280).background(Theme.surfaceSunken.opacity(0.5))
            Divider()
            if let id = selected {
                NoteEditor(noteId: id, onChange: { Task { await load() } }, onDelete: { selected = nil; Task { await load() } })
                    .id(id)
            } else {
                EmptyState(symbol: "note.text", title: "Dein akademisches Notizbuch",
                           message: "Importiere handschriftliche Notizen (Fotos, Scans, PDFs) oder schreibe direkt. ATLAS macht daraus strukturierte Dokumente und LaTeX.",
                           action: ("Notizen importieren…", importFiles))
                    .background(dropTargeted ? Theme.accentSoft.opacity(0.4) : Theme.canvas)
                    .onDrop(of: [.fileURL], isTargeted: $dropTargeted, perform: handleDrop)
            }
        }
        .background(Theme.canvas)
        .toolbar {
            ToolbarItemGroup {
                Button { newNote() } label: { Label("Neue Notiz", systemImage: "square.and.pencil") }.help("Neue Notiz")
                Button { importFiles() } label: { Label("Importieren", systemImage: "square.and.arrow.down") }.help("Handschriftliche Notizen, Scans oder PDFs importieren")
            }
        }
        .task {
            await load()
            consumeRoute()
        }
        .onChange(of: model.route) { consumeRoute() }
        .onReceive(NotificationCenter.default.publisher(for: .atlasImportNotes)) { _ in importFiles() }
    }

    private var sidebar: some View {
        VStack(spacing: 0) {
            HStack {
                Image(systemName: "magnifyingglass").foregroundStyle(Theme.ink3)
                TextField("Notizen durchsuchen", text: $query).textFieldStyle(.plain).onSubmit { Task { await load() } }
                    .onChange(of: query) { if query.isEmpty { Task { await load() } } }
            }
            .padding(.horizontal, 10).padding(.vertical, 7)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: 7))
            .padding(10)
            scopeBar.padding(.horizontal, 10).padding(.bottom, 6)
            Picker("", selection: $grouping) {
                Text("Datum").tag("date"); Text("Fach").tag("subject"); Text("Lernprogramm").tag("programme")
            }
            .pickerStyle(.segmented).labelsHidden().padding(.horizontal, 10).padding(.bottom, 6)
            if let s = subjects, s.unassigned > 0, scope != .unassigned {
                Button { scope = .unassigned; Task { await load() } } label: {
                    Label("\(s.unassigned) \(s.unassigned == 1 ? "Notiz" : "Notizen") noch nicht zugeordnet" + (s.suggested > 0 ? " · \(s.suggested) mit Vorschlag" : ""),
                          systemImage: "tray").font(Theme.caption)
                }
                .buttonStyle(.atlasLink).padding(.horizontal, 12).padding(.bottom, 4).frame(maxWidth: .infinity, alignment: .leading)
            }
            if let job = importJob {
                JobProgress(job: job, fallback: "Wird verarbeitet…").font(Theme.caption).padding(10)
            }
            if let error { ErrorBanner(message: error).padding(8) }
            List {
                ForEach(groups, id: \.0) { g in
                    Section(g.0) {
                        ForEach(g.1) { n in row(n).selectableRow(selected: selected == n.id) { selected = n.id } }
                    }
                }
            }
            .listStyle(.sidebar)
            .scrollContentBackground(.hidden)
            .background(dropTargeted ? Theme.accentSoft.opacity(0.5) : .clear)
            .onDrop(of: [.fileURL], isTargeted: $dropTargeted, perform: handleDrop)
        }
    }

    private var scopeBar: some View {
        HStack(spacing: 6) {
            Menu {
                Button("Alle Notizen") { setScope(.all) }
                Button("Zuletzt hinzugefügt") { setScope(.recent) }
                Button("Noch nicht zugeordnet\(subjects.map { " (\($0.unassigned))" } ?? "")") { setScope(.unassigned) }
                if let tree = subjects?.tree, !tree.isEmpty {
                    Divider()
                    ForEach(tree) { f in
                        if f.children.isEmpty {
                            Button("\(f.name) (\(f.total))") { setScope(.subject(f.id, f.name)) }
                        } else {
                            Menu("\(f.name) (\(f.total))") {
                                Button("Alle in \(f.name)") { setScope(.subject(f.id, f.name)) }
                                Divider()
                                ForEach(f.children) { t in Button("\(t.name) (\(t.total))") { setScope(.subject(t.id, "\(f.name) › \(t.name)")) } }
                            }
                        }
                    }
                }
            } label: {
                Label(scope.label, systemImage: scope == .unassigned ? "tray" : (scope == .all || scope == .recent) ? "books.vertical" : "folder")
                    .font(Theme.caption).lineLimit(1)
            }
            .menuStyle(.borderlessButton).help("Fächer und Teilgebiete durchsuchen")
            Spacer()
            Menu {
                Picker("Dokumenttyp", selection: $docType) {
                    Text("Alle Typen").tag(""); Text("Handschrift").tag("handwritten"); Text("PDF").tag("pdf")
                    Text("Notiz").tag("typed"); Text("Recherchebericht").tag("research")
                }
                Picker("Zeitraum", selection: $period) {
                    Text("Beliebig").tag(0); Text("Letzte 7 Tage").tag(7); Text("Letzte 30 Tage").tag(30); Text("Letztes Jahr").tag(365)
                }
            } label: {
                Image(systemName: docType.isEmpty && period == 0 ? "line.3.horizontal.decrease.circle" : "line.3.horizontal.decrease.circle.fill")
            }
            .menuStyle(.borderlessButton).fixedSize().help("Nach Dokumenttyp und Zeitraum filtern")
            .onChange(of: docType) { Task { await load() } }
            .onChange(of: period) { Task { await load() } }
        }
    }

    private func setScope(_ s: NoteScope) { scope = s; Task { await load() } }

    private func row(_ n: NoteSummary) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                if n.origin == "import" { Image(systemName: "pencil.and.scribble").font(.system(size: 10)).foregroundStyle(Theme.ink3) }
                Text(n.title).font(Theme.body.weight(.medium)).lineLimit(1)
                if n.duplicateOf != nil { Image(systemName: "doc.on.doc").font(.system(size: 10)).foregroundStyle(Theme.caution).help("Mögliche Dublette") }
            }
            if let sp = n.subjectPath { Text(sp).font(.system(size: 10.5)).foregroundStyle(Theme.accent).lineLimit(1) }
            HStack(spacing: 4) {
                Text(Fmt.short(n.updatedAt)).font(Theme.caption).foregroundStyle(Theme.ink3)
                if n.status == "processing" { Text("· wird verarbeitet").font(Theme.caption).foregroundStyle(Theme.accent) }
                if n.reviewCount > 0 { Text("· \(n.reviewCount) zu prüfen").font(Theme.caption).foregroundStyle(Theme.caution) }
                if n.latexStatus == "ok" { Text("· LaTeX ✓").font(Theme.caption).foregroundStyle(Theme.good) }
            }
            if let p = n.preview, !p.isEmpty {
                Text(plainLabel(p.replacingOccurrences(of: "\n", with: " ").replacingOccurrences(of: "#", with: ""), limit: 400))
                    .font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(2)
            }
        }
        .padding(.vertical, 3)
    }

    private var groups: [(String, [NoteSummary])] {
        switch grouping {
        case "subject":
            let d = Dictionary(grouping: notes) { n -> String in
                if let p = n.subjectPath { return p }
                return n.subjectState == "suggested" ? "Vorschlag offen" : "Noch nicht zugeordnet"
            }
            return d.keys.sorted().map { ($0, d[$0]!) }
        case "programme":
            let d = Dictionary(grouping: notes) { $0.programmeTitle ?? "Keinem Lernprogramm zugeordnet" }
            return d.keys.sorted().map { ($0, d[$0]!) }
        default:
            let cal = Calendar.current
            let d = Dictionary(grouping: notes) { n -> String in
                guard let date = Fmt.date(n.updatedAt) else { return "Früher" }
                if cal.isDateInToday(date) { return "Heute" }
                if let w = cal.date(byAdding: .day, value: -7, to: Date()), date > w { return "Diese Woche" }
                return date.formatted(.dateTime.month(.wide).year())
            }
            let order = ["Heute", "Diese Woche"]
            return d.keys.sorted { a, b in
                let ia = order.firstIndex(of: a) ?? 99, ib = order.firstIndex(of: b) ?? 99
                if ia != ib { return ia < ib }
                return (d[a]!.first?.updatedAt ?? "") > (d[b]!.first?.updatedAt ?? "")
            }.map { ($0, d[$0]!) }
        }
    }

    private func consumeRoute() {
        if case .note(let id) = model.route {
            model.route = nil
            if id == -1 { newNote() } else { selected = id }
        }
    }

    private func load() async {
        guard let api else { return }
        var q: [String: String] = [:]
        if !query.isEmpty { q["q"] = query }
        switch scope {
        case .all: break
        case .recent: q["since"] = ISO8601DateFormatter().string(from: Date().addingTimeInterval(-14 * 86400))
        case .unassigned: q["unassigned"] = "true"
        case .subject(let id, _): q["subject_id"] = String(id)
        }
        if !docType.isEmpty { q["doc_type"] = docType }
        if period > 0 { q["since"] = ISO8601DateFormatter().string(from: Date().addingTimeInterval(-Double(period) * 86400)) }
        do { notes = try await api.get("notes", query: q); error = nil } catch { self.error = error.localizedDescription }
        subjects = try? await api.get("subjects")
    }

    private func newNote() {
        Task {
            if let n: NoteDetail = try? await api?.post("notes", ["title": "Unbenannte Notiz", "body": ""]) {
                await load()
                selected = n.id
            }
        }
    }

    private func importFiles() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf, .png, .jpeg, .heic, .tiff, .image]
        panel.allowsMultipleSelection = true
        panel.message = "Wähle Fotos, Scans oder PDFs. Mehrere Dateien werden in der gezeigten Reihenfolge zu Seiten einer Notiz."
        guard panel.runModal() == .OK else { return }
        upload(panel.urls.sorted { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending })
    }

    private func upload(_ urls: [URL]) {
        guard let api, !urls.isEmpty else { return }
        error = nil
        Task {
            do {
                struct R: Decodable { let noteId: Int; let jobId: Int }
                let r: R = try await api.upload("notes/import", files: urls)
                await load()
                selected = r.noteId
                _ = try await api.waitForJob(r.jobId) { j in importJob = j }
                importJob = nil
                await load()
                NotificationCenter.default.post(name: .atlasNoteChanged, object: r.noteId)
            } catch {
                importJob = nil
                self.error = (error as? APIError)?.isOllamaDown == true ? "Die lokale KI läuft nicht – starte Ollama und wähle dann „Erneut verarbeiten“." : error.localizedDescription
            }
        }
    }

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        var urls: [URL] = []
        let group = DispatchGroup()
        for p in providers {
            group.enter()
            _ = p.loadObject(ofClass: URL.self) { url, _ in
                if let url { urls.append(url) }
                group.leave()
            }
        }
        group.notify(queue: .main) {
            let ok = urls.filter { ["pdf", "png", "jpg", "jpeg", "heic", "heif", "tif", "tiff"].contains($0.pathExtension.lowercased()) }
            upload(ok.sorted { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending })
        }
        return true
    }
}

extension Notification.Name {
    static let atlasNoteChanged = Notification.Name("atlasNoteChanged")
}

// MARK: - Note editor

struct NoteEditor: View {
    let noteId: Int
    var onChange: () -> Void
    var onDelete: () -> Void
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var note: NoteDetail?
    @State private var tab = "document"
    @State private var editing = false
    @State private var draft = ""
    @State private var title = ""
    @State private var job: Job?
    @State private var error: String?

    var body: some View {
        VStack(spacing: 0) {
            if let n = note {
                header(n)
                Divider()
                switch tab {
                case "pages": PagesReview(note: n, onRebuild: { id in follow(id) })
                case "latex": LatexPanel(note: n, rebuild: rebuildLatex)
                default: documentTab(n)
                }
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .background(Theme.canvas)
        .task { await load(); await followRunning() }
        .onReceive(NotificationCenter.default.publisher(for: .atlasNoteChanged)) { obj in
            if (obj.object as? Int) == noteId { Task { await load() } }
        }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasNoteTab"))) { obj in
            if let t = obj.object as? String { tab = t }
        }
    }

    private func header(_ n: NoteDetail) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline) {
                TextField("Titel", text: $title).textFieldStyle(.plain).font(Theme.title(22))
                    .onSubmit { patch(["title": title]) }
                Spacer()
                Picker("", selection: $tab) {
                    Text("Dokument").tag("document")
                    if !n.pages.isEmpty { Text("Seiten\(n.pages.contains { $0.needsReview != 0 } ? " •" : "")").tag("pages") }
                    Text("LaTeX").tag("latex")
                }
                .pickerStyle(.segmented).labelsHidden().frame(width: 250)
                Menu {
                    Button("Den Professor zu dieser Notiz fragen") {
                        model.open(.professor, .tutor(session: nil, programme: n.programmeId, module: nil,
                                                       concept: "Ich lerne gerade meine Notiz „\(n.title)“. Hilf mir, sie besser zu verstehen, und prüfe mein Verständnis."))
                    }
                    Button("Fragen aus dieser Notiz erzeugen") { startExam(n) }
                    Divider()
                    Button("KI-Erläuterungen hinzufügen") { run("notes/\(n.id)/clarify") }
                    Button("Mit Quellen abgleichen") { run("notes/\(n.id)/verify") }
                    Button("KI-Erläuterungen entfernen") {
                        Task { _ = try? await api?.post("notes/\(n.id)/remove-generated", ["origins": ["ai"]], as: JSONValue.self); await load() }
                    }
                    if n.origin == "import" {
                        Divider()
                        Button("Seiten erneut verarbeiten") { run("notes/\(n.id)/process") }
                    }
                    Divider()
                    Button("Notiz löschen…", role: .destructive) { confirmDelete(n) }
                } label: { Image(systemName: "ellipsis.circle") }
                    .menuStyle(.borderlessButton).fixedSize()
            }
            OrganisationBar(noteId: n.id)
            HStack(alignment: .top, spacing: 6) {
                // wrapping row: tags were squeezed and broken mid-word ("#Determinan te") in a single HStack
                FlowLayout(spacing: 6) {
                    if let p = n.programmeTitle { Tag(text: p.count > 42 ? String(p.prefix(40)) + "…" : p, color: Theme.accent).help(p) }
                    ForEach(n.tags, id: \.self) { Tag(text: "#" + $0, color: Theme.info) }
                    if !n.pages.isEmpty { Tag(text: "\(n.pages.count) \(n.pages.count == 1 ? "Seite" : "Seiten")") }
                    statusTag(n)
                }
                Text("Bearbeitet \(Fmt.relative(n.updatedAt))").font(Theme.caption).foregroundStyle(Theme.ink3)
                    .lineLimit(1).fixedSize()
            }
            if let job { JobProgress(job: job, fallback: "Arbeitet…") }
            if let error { ErrorBanner(message: error) }
        }
        .padding(.horizontal, 24).padding(.vertical, 14)
    }

    @ViewBuilder
    private func statusTag(_ n: NoteDetail) -> some View {
        switch n.status {
        case "processing": Tag(text: "In Verarbeitung", color: Theme.accent)
        case "needs_review":
            let k = n.pages.filter { $0.needsReview != 0 }.count
            Tag(text: k == 1 ? "1 Seite zu prüfen" : "\(k) Seiten zu prüfen", color: Theme.caution)
        case "failed": Tag(text: "Fehlgeschlagen", color: Theme.bad)
        default: EmptyView()
        }
    }

    private func documentTab(_ n: NoteDetail) -> some View {
        VStack(spacing: 0) {
            HStack {
                if n.document?["coverage"]?.double.map({ $0 < 0.9 }) == true {
                    Label("Ein Teil des Textes wurde möglicherweise nicht strukturiert – vergleiche mit dem Reiter „Seiten“.", systemImage: "exclamationmark.triangle")
                        .font(Theme.caption).foregroundStyle(Theme.caution)
                }
                provenanceLegend(n)
                Spacer()
                if editing {
                    Button("Abbrechen") { editing = false; draft = n.body }
                    Button("Sichern") { save() }.buttonStyle(.borderedProminent).keyboardShortcut("s")
                } else {
                    Button("Bearbeiten") { draft = n.body; editing = true }.keyboardShortcut("e")
                }
            }
            .controlSize(.small)
            .padding(.horizontal, 24).padding(.vertical, 8)
            if editing {
                HSplitView {
                    SourceEditor(text: $draft)
                        .padding(8)
                        .background(Theme.surface)
                        .frame(minWidth: 300)
                    ScrollView { RichText(markdown: draft).padding(24) }.frame(minWidth: 300)
                }
            } else if n.body.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                EmptyState(symbol: "square.and.pencil", title: n.status == "processing" ? "Deine Notizen werden gelesen…" : "Leere Notiz",
                           message: n.status == "processing" ? "Jede Seite wird lokal transkribiert und dann strukturiert." :
                            "Schreibe in Markdown. $…$ für Formeln im Text, $$…$$ für abgesetzte Gleichungen. Beginne eine Zeile mit „Definition:“, „Satz:“ oder „Beispiel:“, um Umgebungen zu erzeugen.",
                           action: n.status == "processing" ? nil : ("Mit dem Schreiben beginnen", { draft = ""; editing = true }))
            } else {
                ScrollView {
                    RichText(markdown: n.body)
                        .frame(maxWidth: 760)
                        .padding(.horizontal, 32).padding(.vertical, 20)
                        .frame(maxWidth: .infinity)
                }
            }
        }
    }

    @ViewBuilder
    private func provenanceLegend(_ n: NoteDetail) -> some View {
        let blocks = n.document?["blocks"]?.array ?? []
        let ai = blocks.filter { $0["origin"]?.string == "ai" }.count
        let ver = blocks.filter { $0["origin"]?.string == "verified" }.count
        if ai + ver > 0 {
            HStack(spacing: 10) {
                Text("Originalnotizen").font(Theme.caption).foregroundStyle(Theme.ink2)
                if ai > 0 { Label("\(ai) \(ai == 1 ? "KI-Erläuterung" : "KI-Erläuterungen")", systemImage: "sparkles").font(Theme.caption).foregroundStyle(Theme.caution) }
                if ver > 0 { Label("\(ver) \(ver == 1 ? "belegte Korrektur" : "belegte Korrekturen")", systemImage: "checkmark.seal").font(Theme.caption).foregroundStyle(Theme.good) }
            }
        }
    }

    // MARK: actions

    private func load() async {
        guard let api else { return }
        do {
            note = try await api.get("notes/\(noteId)")
            title = note?.title ?? ""
        } catch { self.error = error.localizedDescription }
    }

    private func followRunning() async {
        guard let api, let jobs: [Job] = try? await api.get("jobs") else { return }
        if let j = jobs.first(where: { $0.refType == "note" && $0.refId == noteId }) { follow(j.id) }
    }

    private func follow(_ id: Int) {
        guard let api else { return }
        Task {
            do { _ = try await api.waitForJob(id) { j in job = j } } catch { self.error = error.localizedDescription }
            job = nil
            await load()
            onChange()
        }
    }

    private func run(_ path: String) {
        guard let api else { return }
        error = nil
        Task {
            do {
                let r: JobRef = try await api.post(path)
                follow(r.jobId)
            } catch { self.error = error.localizedDescription }
        }
    }

    private func rebuildLatex() { run("notes/\(noteId)/latex") }

    private func patch(_ body: [String: Any]) {
        Task {
            _ = try? await api?.send("PATCH", "notes/\(noteId)", json: body, as: JSONValue.self)
            await load(); onChange()
        }
    }

    private func save() {
        Task {
            _ = try? await api?.send("PATCH", "notes/\(noteId)", json: ["body": draft], as: JSONValue.self)
            editing = false
            await load(); onChange()
            rebuildLatex()
        }
    }

    private func startExam(_ n: NoteDetail) {
        Task {
            do {
                let r: ExamCreated = try await api!.post("exams", ["kind": "quick", "note_id": n.id])
                model.open(.exams, .exam(r.examId))
            } catch { self.error = error.localizedDescription }
        }
    }

    private func confirmDelete(_ n: NoteDetail) {
        let a = NSAlert()
        a.messageText = "„\(n.title)“ löschen?"
        a.informativeText = "Die Notiz, ihre Seitenbilder und ihr LaTeX werden von diesem Mac entfernt."
        a.addButton(withTitle: "Löschen"); a.addButton(withTitle: "Abbrechen")
        guard a.runModal() == .alertFirstButtonReturn else { return }
        Task { try? await api?.delete("notes/\(n.id)"); onDelete() }
    }
}

// MARK: - Page review

struct PagesReview: View {
    let note: NoteDetail
    var onRebuild: (Int) -> Void
    @Environment(\.api) private var api
    @State private var current: Int = 0
    @State private var image: NSImage?
    @State private var draft = ""
    @State private var zoom: CGFloat = 1
    @State private var reviewing: Int?

    var body: some View {
        let pages = note.pages
        if pages.isEmpty {
            EmptyState(symbol: "doc", title: "Keine Seiten", message: "Diese Notiz wurde in ATLAS geschrieben.")
        } else {
            let p = pages[min(current, pages.count - 1)]
            VStack(spacing: 0) {
                HStack(spacing: 10) {
                    Button { go(-1) } label: { Image(systemName: "chevron.left") }.disabled(current == 0)
                    HStack(spacing: 4) {
                        ForEach(Array(pages.enumerated()), id: \.element.id) { i, pg in
                            Button { current = i } label: {
                                Text("\(pg.pageNo)")
                                    .font(Theme.caption.monospacedDigit().weight(i == current ? .semibold : .regular))
                                    .frame(minWidth: 20).padding(.vertical, 2)
                                    .background(i == current ? Theme.accentSoft : .clear, in: RoundedRectangle(cornerRadius: 4))
                                    .overlay(alignment: .topTrailing) {
                                        if pg.needsReview != 0 { Circle().fill(Theme.caution).frame(width: 5, height: 5).offset(x: 1, y: -1) }
                                    }
                            }
                            .buttonStyle(.plain)
                            .help(pg.needsReview != 0 ? "Seite \(pg.pageNo) muss geprüft werden" : "Seite \(pg.pageNo)")
                        }
                    }
                    Button { go(1) } label: { Image(systemName: "chevron.right") }.disabled(current >= pages.count - 1)
                    if p.needsReview != 0 { Tag(text: "Prüfen", color: Theme.caution) }
                    if let c = p.ocrConfidence { Text("Konfidenz \(Fmt.percent(c))").font(Theme.caption).foregroundStyle(Theme.ink2) }
                    Text(sourceLabel(p)).font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1)
                    Spacer()
                    Image(systemName: "minus.magnifyingglass").foregroundStyle(Theme.ink3)
                    Slider(value: $zoom, in: 0.5...3).frame(width: 90)
                    Image(systemName: "plus.magnifyingglass").foregroundStyle(Theme.ink3)
                    Button("Korrektur sichern") { save(p) }.buttonStyle(.borderedProminent).disabled(draft == (p.corrected ?? p.transcription ?? ""))
                }
                .controlSize(.small)
                .padding(.horizontal, 16).padding(.vertical, 8)
                if let checks = p.mathChecks?.array, !checks.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            Text("Gleichungen:").font(Theme.caption).foregroundStyle(Theme.ink3)
                            ForEach(Array(checks.enumerated()), id: \.offset) { i, c in
                                let st = EquationStatus(c["status"]?.string)
                                Button { reviewing = i } label: { Tag(text: "Gl. \(i + 1) · " + st.label, color: st.color) }
                                    .buttonStyle(.plain)
                                    .help(st.help + " Klicken, um mit der Handschrift zu vergleichen.")
                            }
                        }
                    }
                    .padding(.horizontal, 16).padding(.bottom, 6)
                    .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasReviewEquation"))) { n in
                        if let i = n.object as? Int, i < checks.count { reviewing = i }
                    }
                    .sheet(isPresented: Binding(get: { reviewing != nil }, set: { if !$0 { reviewing = nil } })) {
                        if let i = reviewing, i < checks.count {
                            EquationReview(pageId: p.id, index: i, check: checks[i]) { jobId in
                                reviewing = nil
                                if let jobId { onRebuild(jobId) }
                            }
                        }
                    }
                }
                if !p.reviewReasons.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(p.reviewReasons, id: \.self) { Text("• " + $0).font(Theme.caption) }
                        Text("Klicke oben auf eine Gleichung, um sie mit deiner Handschrift zu vergleichen und zu bestätigen oder zu korrigieren. Weitere Lesarten stehen als [?alt: …?]-Zeilen unter der Gleichung.")
                            .font(Theme.caption).foregroundStyle(Theme.ink2)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10).background(Theme.caution.opacity(0.08))
                }
                HSplitView {
                    GeometryReader { geo in
                        ScrollView([.horizontal, .vertical]) {
                            if let image {
                                Image(nsImage: image).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
                                    .frame(width: max(200, (geo.size.width - 24) * zoom))
                                    .shadow(color: .black.opacity(0.12), radius: 3, y: 1)
                                    .padding(12)
                            } else { ProgressView().padding(40) }
                        }
                        .defaultScrollAnchor(.topLeading)
                    }
                    .frame(minWidth: 320)
                    .background(Color.black.opacity(0.03))
                    VStack(spacing: 0) {
                        SourceEditor(text: $draft)
                        Divider()
                        ScrollView { RichText(markdown: draft, ui: true).padding(12) }
                            .frame(minHeight: 160)
                    }
                    .frame(minWidth: 320)
                }
            }
            .task(id: p.id) { await loadPage(p) }
        }
    }

    private func sourceLabel(_ p: NotePage) -> String {
        switch p.transcriptionSource {
        case "pdf_text": return "Aus der Textebene des PDFs"
        case "user": return "Von dir korrigiert"
        case "vlm": return "Bildmodell + Apple Vision"
        default: return ""
        }
    }

    private func go(_ d: Int) { current = max(0, min(note.pages.count - 1, current + d)) }

    private func loadPage(_ p: NotePage) async {
        draft = p.corrected ?? p.transcription ?? ""
        image = nil
        if let data = try? await api?.raw("notes/pages/\(p.id)/image") { image = NSImage(data: data) }
    }

    private func save(_ p: NotePage) {
        Task {
            if let r: JobRef = try? await api?.put("notes/pages/\(p.id)", ["text": draft]) { onRebuild(r.jobId) }
        }
    }
}

// MARK: - LaTeX

struct LatexPanel: View {
    let note: NoteDetail
    var rebuild: () -> Void
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                status
                Spacer()
                Button("LaTeX kopieren") {
                    NSPasteboard.general.clearContents(); NSPasteboard.general.setString(note.latex ?? "", forType: .string)
                    model.flash("LaTeX kopiert")
                }
                Menu("Exportieren") {
                    Button(".tex-Datei sichern…") { save("tex", ext: "tex") }
                    Button("ZIP-Projekt sichern…") { save("zip", ext: "zip") }
                    Button("PDF exportieren…") { save("pdf", ext: "pdf") }
                    Divider()
                    Button("In Overleaf öffnen") { openOverleaf() }
                }
                .fixedSize()
                Button("Neu erstellen") { rebuild() }
            }
            .controlSize(.small)
            .padding(.horizontal, 16).padding(.vertical, 8)
            if let reps = note.validation?["repairs"]?.array, !reps.isEmpty {
                VStack(alignment: .leading, spacing: 3) {
                    ForEach(Array(reps.enumerated()), id: \.offset) { _, r in
                        Text((r["action"]?.string == "repaired" ? "Repariert: " : "Zur Prüfung unverändert übernommen: ") + (r["error"]?.string ?? ""))
                            .font(Theme.caption).foregroundStyle(r["action"]?.string == "repaired" ? Theme.ink2 : Theme.caution)
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 6)
            }
            Divider()
            ScrollView([.vertical, .horizontal]) {
                Text(note.latex ?? "LaTeX wurde noch nicht erzeugt.")
                    .font(.system(size: 12, design: .monospaced))
                    .textSelection(.enabled)
                    .padding(16)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .background(Theme.surface)
        }
    }

    @ViewBuilder
    private var status: some View {
        switch note.latexStatus {
        case "ok":
            Label("Kompiliert mit pdflatex (lokal geprüft)", systemImage: "checkmark.seal.fill").foregroundStyle(Theme.good).font(Theme.caption)
        case "error":
            Label("Kompiliert nicht – siehe Protokoll", systemImage: "xmark.octagon").foregroundStyle(Theme.bad).font(Theme.caption)
                .help(note.latexLog ?? "")
        case "unavailable":
            Label("Nicht geprüft: keine TeX-Distribution installiert", systemImage: "questionmark.circle").foregroundStyle(Theme.caution).font(Theme.caption)
        default:
            Label("Noch nicht erstellt", systemImage: "circle.dashed").foregroundStyle(Theme.ink3).font(Theme.caption)
        }
    }

    private func save(_ fmt: String, ext: String) {
        guard let api else { return }
        let panel = NSSavePanel()
        panel.nameFieldStringValue = note.title.replacingOccurrences(of: "/", with: "-") + "." + ext
        guard panel.runModal() == .OK, let url = panel.url else { return }
        Task {
            do {
                let data = try await api.raw("notes/\(note.id)/export/\(fmt)")
                try data.write(to: url)
                model.flash("\(url.lastPathComponent) gesichert")
            } catch { model.flash(error.localizedDescription) }
        }
    }

    private func openOverleaf() {
        guard let api else { return }
        let a = NSAlert()
        a.messageText = "In Overleaf öffnen?"
        a.informativeText = "Der LaTeX-Quelltext dieser Notiz wird an overleaf.com gesendet und in deinem Browser als neues Projekt geöffnet. Bilder sind nicht enthalten – nutze „ZIP-Projekt sichern“ und lade es in Overleaf hoch, wenn die Notiz Seitenbilder enthält."
        a.addButton(withTitle: "In Overleaf öffnen"); a.addButton(withTitle: "Abbrechen")
        guard a.runModal() == .alertFirstButtonReturn else { return }
        Task {
            if let data = try? await api.raw("notes/\(note.id)/export/overleaf") {
                let url = FileManager.default.temporaryDirectory.appendingPathComponent("atlas-overleaf-\(note.id).html")
                try? data.write(to: url)
                NSWorkspace.shared.open(url)
            }
        }
    }
}


// MARK: - Equation review

/// Machine statuses never claim correctness; only the learner's confirmation does.
struct EquationStatus {
    let raw: String
    init(_ raw: String?) { self.raw = raw ?? "" }
    var label: String {
        switch raw {
        case "confirmed": return "von dir bestätigt"
        case "consistent": return "Leser stimmen überein"
        case "consistent_vlm_only": return "nur ein Leser"
        case "uncertain": return "uncertain"
        case "needs_correction": return "Korrektur nötig"
        default: return raw
        }
    }
    var color: Color {
        switch raw {
        case "confirmed": return Theme.good
        case "consistent": return Theme.accent
        case "uncertain": return Theme.caution
        case "needs_correction": return Theme.bad
        default: return Theme.ink2
        }
    }
    var help: String {
        switch raw {
        case "confirmed": return "Du hast diese Gleichung mit deiner Handschrift abgeglichen."
        case "consistent": return "TexTeller und das Bildmodell haben unabhängig denselben Ausdruck gelesen. Das ist ein Hinweis, kein Beweis: Bei 68 neu geschriebenen Testausdrücken waren Gleichungen mit diesem Status in 3 von 9 Fällen exakt richtig."
        case "consistent_vlm_only": return "Nur das Bildmodell hat diese Gleichung gelesen (kein Formelerkenner installiert)."
        case "uncertain": return "Die Leser sind uneinig. Der Formelerkenner ist sich sicher, aber prüfe es am Ausschnitt (im Test waren 4 von 22 solchen Gleichungen exakt richtig)."
        case "needs_correction": return "Geringe Erkennungssicherheit, fehlerhaftes LaTeX oder eine Matrix / mehrzeiliger Ausdruck (im Test wurde keine von 37 solchen Gleichungen exakt richtig gelesen). Bitte korrigieren."
        default: return ""
        }
    }
}

struct EquationReview: View {
    let pageId: Int
    let index: Int
    let check: JSONValue
    var done: (Int?) -> Void
    @Environment(\.api) private var api
    @State private var crop: NSImage?
    @State private var cropMissing = false
    @State private var latex = ""
    @State private var saving = false
    @State private var error: String?

    var body: some View {
        let st = EquationStatus(check["status"]?.string)
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Gleichung \(index + 1)").font(Theme.title(18))
                Tag(text: st.label, color: st.color)
                Spacer()
            }
            Text(st.help).font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Deine Handschrift").font(Theme.caption.weight(.semibold)).foregroundStyle(Theme.ink3)
                    Group {
                        if let crop {
                            Image(nsImage: crop).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
                        } else if cropMissing {
                            Text("Der Originalausschnitt ist für diese Seite nicht verfügbar (erkannt, bevor Ausschnitte gespeichert wurden). Vergleiche mit dem Seitenbild.")
                                .font(Theme.caption).foregroundStyle(Theme.ink3)
                        } else { ProgressView() }
                    }
                    .frame(maxWidth: .infinity, minHeight: 120)
                    .padding(8)
                    .background(Color.white, in: RoundedRectangle(cornerRadius: 6))
                    .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Theme.separator, lineWidth: 0.5))
                }
                .frame(width: 330)
                VStack(alignment: .leading, spacing: 6) {
                    Text("LaTeX (direkt in Overleaf einfügbar)").font(Theme.caption.weight(.semibold)).foregroundStyle(Theme.ink3)
                    SourceEditor(text: $latex).frame(height: 70)
                        .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Theme.separator, lineWidth: 0.5))
                    RichText(markdown: "$\\displaystyle " + latex + "$", style: .ui).frame(height: 72)
                }
            }
            Text("Lesarten").font(Theme.heading)
            ForEach(readings(), id: \.0) { name, value, extra in
                HStack(alignment: .center, spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(name).font(Theme.caption.weight(.semibold))
                        if let extra { Text(extra).font(Theme.caption).foregroundStyle(Theme.ink3) }
                    }
                    .frame(width: 150, alignment: .leading)
                    RichText(markdown: "$\\displaystyle " + value + "$", style: .ui).frame(maxWidth: .infinity, alignment: .leading).frame(height: 56)
                    Button("Übernehmen") { latex = value }.controlSize(.small)
                }
            }
            if let error { ErrorBanner(message: error) }
            HStack {
                Button("Abbrechen") { done(nil) }.keyboardShortcut(.cancelAction)
                Spacer()
                Button("LaTeX kopieren") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(latex, forType: .string) }
                Button(saving ? "Wird gesichert…" : "Gleichung bestätigen") { confirm() }
                    .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                    .disabled(latex.trimmingCharacters(in: .whitespaces).isEmpty || saving)
                    .help("Markiert die Gleichung als von dir geprüft und aktualisiert Dokument und LaTeX.")
            }
        }
        .padding(20)
        .frame(width: 760)
        .task {
            latex = check["userLatex"]?.string ?? check["chosen"]?.string ?? check["pageReading"]?.string ?? ""
            if let d = try? await api?.raw("notes/pages/\(pageId)/equations/\(index)/crop"), let img = NSImage(data: d) { crop = img } else { cropMissing = true }
        }
    }

    private func readings() -> [(String, String, String?)] {
        var out: [(String, String, String?)] = []
        if let f = check["formulaOcr"]?.string {
            let reader = check["formulaReader"]?.string == "texteller-3.0" ? "TexTeller 3.0" : "Pix2Text"
            let conf = check["formulaConfidence"]?.double.map { "Konfidenz \(Int($0 * 100)) %" }
            out.append((reader, f, conf))
        }
        if let v = check["secondReading"]?.string { out.append(("Bildmodell (Ausschnitt)", v, "qwen3.5, vergrößerter Ausschnitt")) }
        if let p = check["pageReading"]?.string { out.append(("Bildmodell (Seite)", p, "mit der ganzen Seite gelesen")) }
        var seen = Set<String>()
        return out.filter { seen.insert($0.1).inserted }
    }

    private func confirm() {
        guard let api else { return }
        saving = true
        Task {
            do {
                struct R: Decodable { let remaining: Int; let jobId: Int }
                let r: R = try await api.post("notes/pages/\(pageId)/equations/\(index)", ["latex": latex])
                done(r.jobId)
            } catch { self.error = error.localizedDescription; saving = false }
        }
    }
}


// MARK: - Automatic organisation

struct OrganisationBar: View {
    let noteId: Int
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var info: JSONValue?
    @State private var editing = false
    @State private var showRelated = false

    var body: some View {
        let subs = info?["subjects"]?.array ?? []
        let primary = subs.first { $0["role"]?.string == "primary" }
        let secondary = subs.filter { $0["role"]?.string == "secondary" }
        let c = info?["classification"]
        HStack(spacing: 8) {
            Image(systemName: "folder").font(.system(size: 11)).foregroundStyle(Theme.ink3)
            if let p = primary, p["state"]?.string != "suggested" {
                Text(p["label"]?.string ?? "").font(Theme.caption.weight(.medium))
                Text(p["state"]?.string == "user" ? "von dir zugeordnet" : "automatisch · \(conf(c))")
                    .font(Theme.caption).foregroundStyle(Theme.ink3)
                    .help(c?["reason"]?.string ?? "")
                ForEach(Array(secondary.enumerated()), id: \.offset) { _, s in Tag(text: s["label"]?.string ?? "") }
            } else if let p = primary {
                Text("Vorschlag: \(p["label"]?.string ?? "")").font(Theme.caption.weight(.medium)).foregroundStyle(Theme.caution)
                    .help(c?["reason"]?.string ?? "")
                Button("Übernehmen") { Task { info = try? await api?.post("notes/\(noteId)/subjects/accept"); model.flash("Zuordnung übernommen") } }
                    .controlSize(.small)
            } else if c?["status"] != nil {
                Text("Noch nicht zugeordnet").font(Theme.caption).foregroundStyle(Theme.ink2)
                    .help(c?["reason"]?.string ?? "")
            } else {
                Text("Wird nach dem Speichern automatisch einem Fach zugeordnet").font(Theme.caption).foregroundStyle(Theme.ink3)
            }
            Button(primary == nil ? "Zuordnen…" : "Ändern…") { editing = true }.buttonStyle(.atlasLink).font(Theme.caption)
            if let d = info?["duplicateTitle"]?.string {
                Label("Mögliche Dublette von „\(d)“", systemImage: "doc.on.doc").font(Theme.caption).foregroundStyle(Theme.caution)
            }
            Spacer()
            let rel = info?["related"]?.array ?? []
            if !rel.isEmpty {
                Button("Verwandte Dokumente (\(rel.count))") { showRelated.toggle() }.buttonStyle(.atlasLink).font(Theme.caption)
                    .popover(isPresented: $showRelated, arrowEdge: .bottom) {
                        VStack(alignment: .leading, spacing: 8) {
                            Text("Verwandte Dokumente").font(Theme.heading)
                            ForEach(Array(rel.enumerated()), id: \.offset) { _, r in
                                VStack(alignment: .leading, spacing: 1) {
                                    Button(r["title"]?.string ?? "") { showRelated = false; model.open(.notebook, .note(r["noteId"]?.int ?? 0)) }
                                        .buttonStyle(.atlasLink).font(Theme.body)
                                    Text(r["reasons"]?.strings.joined(separator: " · ") ?? "").font(Theme.caption).foregroundStyle(Theme.ink3)
                                }
                            }
                        }
                        .padding(14).frame(width: 360)
                    }
            }
        }
        .task(id: noteId) { await load() }
        .onReceive(NotificationCenter.default.publisher(for: .atlasNoteChanged)) { obj in
            if (obj.object as? Int) == noteId { Task { try? await Task.sleep(for: .seconds(1)); await load() } }
        }
        .sheet(isPresented: $editing) {
            SubjectEditor(noteId: noteId, current: primary?["label"]?.string, secondary: secondary.compactMap { $0["label"]?.string }) { v in
                info = v; editing = false
            }
        }
    }

    private func conf(_ c: JSONValue?) -> String {
        switch c?["confidence"]?.string { case "hoch": return "hohe Konfidenz"; case "mittel": return "mittlere Konfidenz"; default: return "geringe Konfidenz" }
    }

    private func load() async { info = try? await api?.get("notes/\(noteId)/organisation") }
}

struct SubjectEditor: View {
    let noteId: Int
    let current: String?
    let secondary: [String]
    var done: (JSONValue?) -> Void
    @Environment(\.api) private var api
    @State private var fach = ""
    @State private var teil = ""
    @State private var second = ""
    @State private var tree: [SubjectNode] = []

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Fach zuordnen").font(Theme.title(18))
            Text("Deine Zuordnung hat Vorrang: ATLAS ändert sie bei späteren Analysen nicht mehr. Das Dokument selbst bleibt unverändert.")
                .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
            HStack {
                TextField("Fach (z. B. Physik)", text: $fach).textFieldStyle(.roundedBorder)
                Menu("Vorhandene") {
                    ForEach(tree) { f in
                        Button(f.name) { fach = f.name; teil = "" }
                        ForEach(f.children) { t in Button("   \(f.name) › \(t.name)") { fach = f.name; teil = t.name } }
                    }
                }.fixedSize()
            }
            TextField("Teilgebiet (optional, z. B. Elektrodynamik)", text: $teil).textFieldStyle(.roundedBorder)
            TextField("Weitere Fächer (optional, z. B. Mathematik › Lineare Algebra; …)", text: $second).textFieldStyle(.roundedBorder)
            HStack {
                Button("Abbrechen") { done(nil) }.keyboardShortcut(.cancelAction)
                Spacer()
                Button("Zuordnen") { save() }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                    .disabled(fach.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(20).frame(width: 460)
        .task {
            if let cur = current {
                let parts = cur.components(separatedBy: " › ")
                fach = parts.first ?? ""; teil = parts.count > 1 ? parts[1] : ""
            }
            second = secondary.joined(separator: "; ")
            tree = ((try? await api?.get("subjects", as: SubjectTree.self))?.tree) ?? []
        }
    }

    private func save() {
        let sec: [[String: String]] = second.split(separator: ";").map { s in
            let p = s.components(separatedBy: "›").map { $0.trimmingCharacters(in: .whitespaces) }
            return ["fach": p.first ?? "", "teilgebiet": p.count > 1 ? p[1] : ""]
        }.filter { !($0["fach"] ?? "").isEmpty }
        Task {
            let v: JSONValue? = try? await api?.put("notes/\(noteId)/subjects", ["primary": ["fach": fach, "teilgebiet": teil], "secondary": sec])
            done(v)
        }
    }
}
