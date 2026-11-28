import SwiftUI
import UniformTypeIdentifiers

// MARK: - Models (V8: one Notizbuch)

struct NotebookOverview: Decodable {
    let all: Int
    let recent: Int
    let modified: Int
    let favorites: Int
    let review: Int
    let suggested: Int
    let processing: Int
    let tree: [SubjectNode]
    let pending: Int
    let neverAnalysed: Int
    let bulk: BulkJob?
    struct BulkJob: Decodable { let id: Int; let kind: String; let message: String?; let progress: Double? }
}

struct SearchHit: Decodable, Identifiable, Hashable {
    let noteId: Int
    let title: String
    let docType: String?
    let genre: String?
    let subject: String?
    let topic: String?
    let excerpt: String?
    let page: Int?
    let section: String?
    let matched: [String]
    var role: String? = nil           // V8.1: explains | exercises | solution | formulas | summary | mentions | similar
    var roleLabel: String? = nil
    var reading: ReadingInfo? = nil
    var id: Int { noteId }
}

struct SearchResponse: Decodable {
    struct Understood: Decodable { let query: String; let core: String; let genres: [String] }
    let understood: Understood
    let results: [SearchHit]
}

struct CategoryRef: Decodable, Identifiable, Hashable { let id: Int; let label: String; let depth: Int }
struct CategoryList: Decodable { let tree: [SubjectNode]; let all: [CategoryRef] }

/// Labels shared by list, cards, search and the document view.
enum DocKind {
    static func label(_ t: String?) -> String {
        switch t {
        case "handwritten": return "Handschrift"
        case "pdf": return "PDF"
        case "markdown": return "Markdown"
        case "research": return "Recherchebericht"
        case "typed": return "Notiz"
        default: return "Dokument"
        }
    }
    static func symbol(_ t: String?) -> String {
        switch t {
        case "handwritten": return "pencil.and.scribble"
        case "pdf": return "doc.richtext"
        case "markdown": return "number"
        case "research": return "magnifyingglass.circle"
        default: return "doc.text"
        }
    }
    static func genre(_ g: String?) -> String? {
        switch g {
        case "explanation": return "Erklärung"
        case "theory": return "Theorie"
        case "exercises": return "Übungen"
        case "solution": return "Lösung"
        case "formulas": return "Formelsammlung"
        case "summary": return "Zusammenfassung"
        case "reminder": return "Notiz"
        case "reference": return "Referenz"
        case "mixed": return "Gemischt"
        default: return nil
        }
    }
    static let genres = ["explanation", "theory", "exercises", "solution", "formulas", "summary", "reminder", "reference", "mixed"]
}

enum NoteScope: Hashable {
    case all, recent, modified, review, favorites, subject(Int, String)
    var label: String {
        switch self {
        case .all: return "Alle Notizen"
        case .recent: return "Zuletzt hinzugefügt"
        case .modified: return "Zuletzt geändert"
        case .review: return "Zu überprüfen"
        case .favorites: return "Favoriten"
        case .subject(_, let n): return n
        }
    }
    var symbol: String {
        switch self {
        case .all: return "books.vertical"
        case .recent: return "plus.circle"
        case .modified: return "clock.arrow.circlepath"
        case .review: return "tray"
        case .favorites: return "star"
        case .subject: return "folder"
        }
    }
}

// MARK: - The Notizbuch

struct NotebookView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var overview: NotebookOverview?
    @State private var notes: [NoteSummary] = []
    @State private var scope: NoteScope = .all
    @State private var mode: Mode = .browse
    @State private var query = ""
    @State private var searchSeq = 0          // V8.1.3: only the answer to the newest search is shown
    @State private var search: SearchResponse?
    @State private var searching = false
    @AppStorage("notebook.layout") private var layout = "list"
    @AppStorage("notebook.grouping") private var grouping = "subject"
    @State private var docType = ""
    @State private var genre = ""
    @State private var format = ""
    @State private var importJob: Job?
    @State private var error: String?
    @State private var dropTargeted = false
    @State private var categorySheet: CategorySheet?
    @State private var confirmDeleteCategory: SubjectNode?
    @FocusState private var searchFocused: Bool

    enum Mode: Hashable { case browse, document(Int), organise, profile }

    var body: some View {
        HStack(spacing: 0) {
            sidebar.frame(width: 250).background(Theme.surfaceSunken.opacity(0.5))
            Divider()
            Group {
                switch mode {
                case .document(let id): DocumentView(noteId: id, back: backLabel, onBack: { mode = .browse; Task { await load() } },
                                                     onChange: { Task { await load() } },
                                                     onDelete: { mode = .browse; Task { await load() } })
                    .id(id)
                case .organise: NotebookOrganiser(onDone: { Task { await load() } }, open: { open($0) })
                case .profile: HWProfileView()
                case .browse: browser
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Theme.canvas)
        .toolbar {
            ToolbarItemGroup {
                Button { newNote() } label: { Label("Neue Notiz", systemImage: "square.and.pencil") }.help("Neue Notiz (⌘N)")
                Button { importFiles() } label: { Label("Importieren", systemImage: "square.and.arrow.down") }
                    .help("Handschrift, Scans, PDFs, Markdown oder Text importieren – ATLAS erkennt und ordnet sie ein")
            }
        }
        .task { await load(); consumeRoute(); await poll() }
        .onChange(of: model.route) { consumeRoute() }
        .onReceive(NotificationCenter.default.publisher(for: .atlasImportNotes)) { _ in importFiles() }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasHWOpen"))) { n in
            if let id = n.object as? Int { openHandwriting(id) }
            if (n.object as? String) == "profile" { mode = .profile }
        }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasNotebookSearch"))) { n in
            if let q = n.object as? String { query = q; Task { await runSearch() } }
        }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasNotebookScope"))) { n in
            switch n.object as? String {
            case "review": setScope(.review)
            case "recent": setScope(.recent)
            case "organise": mode = .organise
            case let s? where s.hasPrefix("subject:"):
                if let id = Int(s.dropFirst(8)) { setScope(.subject(id, overview?.tree.flatMap { flatten($0) }.first { $0.id == id }?.name ?? "Fach")) }
            default: setScope(.all)
            }
        }
        .sheet(item: $categorySheet) { s in
            CategoryActionSheet(sheet: s) { changed in
                categorySheet = nil
                if changed { Task { await load() } }
            }
        }
        .confirmationDialog("Kategorie „\(confirmDeleteCategory?.name ?? "")“ löschen?", isPresented: Binding(
            get: { confirmDeleteCategory != nil }, set: { if !$0 { confirmDeleteCategory = nil } })) {
            Button("Kategorie löschen", role: .destructive) {
                if let c = confirmDeleteCategory {
                    Task {
                        try? await api?.delete("notebook/categories/\(c.id)")
                        if case .subject(let id, _) = scope, id == c.id { scope = .all }
                        await load()
                        model.flash("Kategorie gelöscht – die Dokumente sind erhalten")
                    }
                }
            }
        } message: {
            Text("Die Dokumente werden nicht gelöscht: sie wandern in die übergeordnete Kategorie (oder nach „Zu überprüfen“). ATLAS legt diese Kategorie nicht wieder automatisch an. Rückgängig unter „Notizbuch ordnen“.")
        }
    }

    private var backLabel: String {
        if search != nil { return "Suchergebnisse" }
        return scope.label
    }

    // MARK: sidebar

    private var sidebar: some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                Image(systemName: "magnifyingglass").foregroundStyle(Theme.ink3)
                TextField("Im Notizbuch suchen", text: $query)
                    .textFieldStyle(.plain).focused($searchFocused)
                    .onSubmit { Task { await runSearch() } }
                    .onChange(of: query) { if query.isEmpty { searchSeq += 1; search = nil } }
                if !query.isEmpty {
                    Button { searchSeq += 1; query = ""; search = nil } label: { Image(systemName: "xmark.circle.fill").foregroundStyle(Theme.ink3) }
                        .buttonStyle(.plain)
                }
            }
            .padding(.horizontal, 10).padding(.vertical, 7)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: 7))
            .padding(10)
            ScrollView {
                VStack(alignment: .leading, spacing: 1) {
                    libraryRow(.all, count: overview?.all)
                    libraryRow(.recent, count: overview?.recent)
                    libraryRow(.modified, count: overview?.modified)
                    libraryRow(.review, count: overview?.review, highlight: (overview?.review ?? 0) > 0)
                    libraryRow(.favorites, count: overview?.favorites)
                    HStack {
                        Text("Fächer").font(Theme.eyebrow).foregroundStyle(Theme.ink3)
                        Spacer()
                        Button { categorySheet = .create(parent: nil) } label: { Image(systemName: "plus") }
                            .buttonStyle(.plain).foregroundStyle(Theme.ink3).help("Neues Fach anlegen")
                    }
                    .padding(.horizontal, 14).padding(.top, 14).padding(.bottom, 4)
                    if let tree = overview?.tree, !tree.isEmpty {
                        ForEach(tree) { CategoryRow(node: $0, depth: 0, selected: selectedSubject, select: { n, label in setScope(.subject(n.id, label)) },
                                                    action: { categorySheet = $0 }, delete: { confirmDeleteCategory = $0 }) }
                    } else {
                        Text("Noch keine Fächer – ATLAS legt sie beim Einordnen deiner Dokumente an.")
                            .font(Theme.caption).foregroundStyle(Theme.ink3).padding(.horizontal, 14).padding(.vertical, 4)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.bottom, 10)
            }
            Divider()
            VStack(alignment: .leading, spacing: 6) {
                if let job = importJob { JobProgress(job: job, fallback: "Wird verarbeitet…", compact: true) }
                if let b = overview?.bulk {
                    Label(b.kind == "notebook_apply" ? "Wird eingeordnet…" : (b.message ?? "Wird analysiert…"), systemImage: "wand.and.stars")
                        .font(Theme.caption).foregroundStyle(Theme.accent).lineLimit(1)
                }
                if let error { ErrorBanner(message: error) }
                toolButton("Notizbuch ordnen", symbol: "wand.and.stars", selected: mode == .organise,
                           badge: (overview?.neverAnalysed ?? 0) + (overview?.pending ?? 0)) { mode = .organise }
                toolButton("Handschrift-Profil", symbol: "person.text.rectangle", selected: mode == .profile, badge: 0) { mode = .profile }
            }
            .padding(10)
        }
    }

    private var selectedSubject: Int? {
        if case .browse = mode, case .subject(let id, _) = scope, search == nil { return id }
        return nil
    }

    private func libraryRow(_ s: NoteScope, count: Int?, highlight: Bool = false) -> some View {
        let sel = mode == .browse && scope == s && search == nil
        return Button { setScope(s) } label: {
            HStack(spacing: 8) {
                Image(systemName: s.symbol).frame(width: 16).foregroundStyle(highlight ? Theme.caution : Theme.ink2)
                Text(s.label).foregroundStyle(Theme.ink)
                Spacer()
                if let count, count > 0 { Text("\(count)").font(Theme.caption).foregroundStyle(highlight ? Theme.caution : Theme.ink3) }
            }
            .font(Theme.body)
            .padding(.horizontal, 10).padding(.vertical, 5)
            .background(sel ? Theme.accentSoft : .clear, in: RoundedRectangle(cornerRadius: 6))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).padding(.horizontal, 4)
    }

    private func toolButton(_ title: String, symbol: String, selected: Bool, badge: Int, run: @escaping () -> Void) -> some View {
        Button(action: run) {
            HStack(spacing: 8) {
                Image(systemName: symbol).frame(width: 16)
                Text(title)
                Spacer()
                if badge > 0 { Text("\(badge)").font(Theme.caption).foregroundStyle(Theme.accent).help("Dokumente noch nicht (neu) eingeordnet") }
            }
            .font(Theme.body).foregroundStyle(Theme.ink)
            .padding(.horizontal, 8).padding(.vertical, 5)
            .background(selected ? Theme.accentSoft : .clear, in: RoundedRectangle(cornerRadius: 6))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    // MARK: main area

    @ViewBuilder
    private var browser: some View {
        VStack(spacing: 0) {
            browserHeader
            Divider()
            if let s = search {
                SearchResultsView(response: s, open: { open($0) })
            } else if notes.isEmpty {
                EmptyState(symbol: scope == .review ? "checkmark.circle" : "note.text",
                           title: scope == .review ? "Nichts zu überprüfen" : (scope == .all ? "Dein Notizbuch" : "Keine Dokumente"),
                           message: scope == .all ? "Lege handschriftliche Notizen, PDFs, Markdown- oder Textdateien hier ab – ATLAS liest sie, erkennt Fach und Themen und ordnet sie ein."
                                                  : (scope == .review ? "Alle Dokumente sind eingeordnet." : "Hier liegt noch nichts."),
                           action: scope == .all ? ("Dokumente importieren…", importFiles) : nil)
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0, pinnedViews: [.sectionHeaders]) {
                        ForEach(groups, id: \.0) { g in
                            Section {
                                if layout == "grid" {
                                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 210, maximum: 280), spacing: 12)], spacing: 12) {
                                        ForEach(g.1) { n in NoteCard(note: n).onTapGesture { open(n.id) }.contextMenu { menu(n) } }
                                    }
                                    .padding(.horizontal, 20).padding(.bottom, 14)
                                } else {
                                    // keyed by the whole row (V8.1.3): keyed by id, a document that moved into another
                                    // section kept its previous rendering ("hier über …" missing on the first visit)
                                    ForEach(g.1, id: \.self) { n in
                                        NoteListRow(note: n, favorite: { toggleFavorite(n) })
                                            .contentShape(Rectangle()).onTapGesture { open(n.id) }.contextMenu { menu(n) }
                                        Divider().padding(.leading, 52)
                                    }
                                }
                            } header: {
                                if !g.0.isEmpty {
                                    Text(g.0).font(Theme.eyebrow).foregroundStyle(Theme.ink3)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                        .padding(.horizontal, 20).padding(.vertical, 6).background(Theme.canvas)
                                }
                            }
                        }
                    }
                    .padding(.vertical, 6)
                }

            }
        }
        .background(dropTargeted ? Theme.accentSoft.opacity(0.4) : Theme.canvas)
        .onDrop(of: [.fileURL], isTargeted: $dropTargeted, perform: handleDrop)
    }

    private var browserHeader: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(search != nil ? "Suche" : scope.label).font(Theme.title(20)).lineLimit(1)
                Text(subtitle).font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1)
            }
            Spacer()
            if search == nil {
                Picker("", selection: $grouping) {
                    Text("Fach").tag("subject"); Text("Datum").tag("date"); Text("Typ").tag("type"); Text("Keine").tag("none")
                }
                .pickerStyle(.menu).labelsHidden().fixedSize().help("Gruppieren")
                Menu {
                    Picker("Dokumenttyp", selection: $docType) {
                        Text("Alle Typen").tag("")
                        ForEach(["handwritten", "pdf", "typed", "markdown", "research"], id: \.self) { Text(DocKind.label($0)).tag($0) }
                    }
                    Picker("Art", selection: $genre) {
                        Text("Alle Arten").tag("")
                        ForEach(DocKind.genres, id: \.self) { Text(DocKind.genre($0) ?? $0).tag($0) }
                    }
                    Picker("Quellformat", selection: $format) {
                        Text("Alle Formate").tag(""); Text("PDF").tag("pdf"); Text("Bild").tag("image"); Text("Markdown").tag("markdown")
                        Text("Text").tag("text"); Text("In ATLAS geschrieben").tag("typed")
                    }
                    if !(docType.isEmpty && genre.isEmpty && format.isEmpty) {
                        Divider()
                        Button("Filter zurücksetzen") { docType = ""; genre = ""; format = "" }
                    }
                } label: {
                    Image(systemName: docType.isEmpty && genre.isEmpty && format.isEmpty ? "line.3.horizontal.decrease.circle" : "line.3.horizontal.decrease.circle.fill")
                }
                .menuStyle(.borderlessButton).fixedSize().help("Nach Typ, Art und Format filtern")
                Picker("", selection: $layout) {
                    Image(systemName: "list.bullet").tag("list")
                    Image(systemName: "square.grid.2x2").tag("grid")
                }
                .pickerStyle(.segmented).labelsHidden().fixedSize().help("Liste oder Raster")
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 12)
        .onChange(of: docType) { Task { await load() } }
        .onChange(of: genre) { Task { await load() } }
        .onChange(of: format) { Task { await load() } }
    }

    private var subtitle: String {
        if let s = search {
            var t = "\(s.results.count) \(s.results.count == 1 ? "Treffer" : "Treffer") für „\(s.understood.core)“"
            if !s.understood.genres.isEmpty { t += " · bevorzugt: " + s.understood.genres.compactMap { DocKind.genre($0) }.joined(separator: ", ") }
            return t
        }
        if searching { return "Sucht…" }
        let n = notes.count
        return n == 1 ? "1 Dokument" : "\(n) Dokumente"
    }

    @ViewBuilder
    private func menu(_ n: NoteSummary) -> some View {
        Button("Öffnen") { open(n.id) }
        Button((n.favorite ?? 0) == 1 ? "Aus Favoriten entfernen" : "Zu Favoriten") { toggleFavorite(n) }
        Divider()
        Button("Neu einordnen") { Task { _ = try? await api?.post("notes/\(n.id)/organise/force", as: JSONValue.self); model.flash("Wird neu eingeordnet") } }
    }

    static let readingsGroup = "Weitere Lesungen – werden nicht getrennt eingeordnet"

    private var groups: [(String, [NoteSummary])] {
        switch grouping {
        case "none": return [("", notes)]
        case "type":
            let d = Dictionary(grouping: notes) { DocKind.label($0.docType) }
            return d.keys.sorted().map { ($0, d[$0]!) }
        case "date":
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
        default:
            // by subject: inside a category its next level, elsewhere the top level (Fach › Gebiet)
            let depth: Int = { if case .subject = scope { return 3 }; return 2 }()
            let d = Dictionary(grouping: notes) { n -> String in
                if let r = n.reading, !r.canonical { return Self.readingsGroup }
                if let s = n.inScopeAs { return s.label }
                let p = n.subjectPathFull ?? []
                if p.isEmpty { return n.subjectState == "suggested" ? "Mit Vorschlag – zu überprüfen" : "Zu überprüfen" }
                if n.subjectState == "suggested" { return "Mit Vorschlag – zu überprüfen" }
                return p.prefix(depth).joined(separator: " › ")
            }
            return d.keys.sorted { a, b in
                let ra = a.hasPrefix("Mit Vorschlag") || a == "Zu überprüfen", rb = b.hasPrefix("Mit Vorschlag") || b == "Zu überprüfen"
                if ra != rb { return !ra }
                if (a == Self.readingsGroup) != (b == Self.readingsGroup) { return b == Self.readingsGroup }
                return a.localizedStandardCompare(b) == .orderedAscending
            }.map { ($0, d[$0]!) }
        }
    }

    // MARK: actions

    private func setScope(_ s: NoteScope) {
        scope = s; searchSeq += 1; search = nil; query = ""; mode = .browse
        Task { await load() }
    }

    private func open(_ id: Int) { mode = .document(id) }

    private func openHandwriting(_ docId: Int) {
        Task {
            let all: [NoteSummary] = (try? await api?.get("notes")) ?? []
            if let n = all.first(where: { $0.hwDocId == docId }) { mode = .document(n.id) }
        }
    }

    private func flatten(_ n: SubjectNode) -> [SubjectNode] { [n] + n.children.flatMap { flatten($0) } }

    private func consumeRoute() {
        if case .note(let id) = model.route {
            model.route = nil
            if id == -1 { newNote() } else { mode = .document(id) }
        }
    }

    private func load() async {
        guard let api else { return }
        var q: [String: String] = [:]
        let iso = ISO8601DateFormatter()
        switch scope {
        case .all: break
        case .recent: q["since"] = iso.string(from: Date().addingTimeInterval(-14 * 86400)); q["order"] = "created"
        case .modified: q["modified_since"] = iso.string(from: Date().addingTimeInterval(-14 * 86400))
        case .review: q["unassigned"] = "true"
        case .favorites: q["favorites"] = "true"
        case .subject(let id, _): q["subject_id"] = String(id)
        }
        if !docType.isEmpty { q["doc_type"] = docType }
        if !genre.isEmpty { q["genre"] = genre }
        if !format.isEmpty { q["source_format"] = format }
        do {
            notes = try await api.get("notes", query: q)
            overview = try await api.get("notebook/overview")
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    /// Keeps counts, processing states and new categories current while documents are being recognised or organised.
    private func poll() async {
        while !Task.isCancelled {
            try? await Task.sleep(for: .seconds(4))
            guard case .browse = mode, search == nil else {
                if let o: NotebookOverview = try? await api?.get("notebook/overview") { overview = o }
                continue
            }
            let busy = (overview?.processing ?? 0) > 0 || overview?.bulk != nil || importJob != nil ||
                notes.contains { $0.status == "processing" || $0.recognitionStatus == "processing" }
            if busy { await load() } else if let o: NotebookOverview = try? await api?.get("notebook/overview") { overview = o }
        }
    }

    private func runSearch() async {
        let q = query.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty, let api else { search = nil; return }
        searchSeq += 1
        let seq = searchSeq
        searching = true
        mode = .browse
        defer { if seq == searchSeq { searching = false } }
        do {
            let r: SearchResponse = try await api.get("notebook/search", query: ["q": q])
            // an older, slower search must not replace the results of a newer one (seen: field "Angebot und
            // Nachfrage", list still "komplexe Zahlen")
            if seq == searchSeq { search = r }
        } catch { if seq == searchSeq { self.error = error.localizedDescription } }
    }

    private func toggleFavorite(_ n: NoteSummary) {
        Task {
            _ = try? await api?.post("notes/\(n.id)/favorite", ["favorite": (n.favorite ?? 0) == 0], as: JSONValue.self)
            await load()
        }
    }

    private func newNote() {
        Task {
            if let n: NoteDetail = try? await api?.post("notes", ["title": "Unbenannte Notiz", "body": ""]) {
                await load()
                mode = .document(n.id)
            }
        }
    }

    private func importFiles() {
        let panel = NSOpenPanel()
        var types: [UTType] = [.pdf, .png, .jpeg, .heic, .tiff, .image, .plainText]
        if let md = UTType(filenameExtension: "md") { types.append(md) }
        panel.allowedContentTypes = types
        panel.allowsMultipleSelection = true
        panel.message = "Handschrift (PDF, Fotos, Scans), getippte PDFs, Markdown- oder Textdateien. Mehrere Bilder werden zu Seiten eines Dokuments; jede Markdown-Datei wird eine eigene Notiz."
        guard panel.runModal() == .OK else { return }
        upload(panel.urls.sorted { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending })
    }

    private func upload(_ urls: [URL]) {
        guard let api, !urls.isEmpty else { return }
        error = nil
        Task {
            do {
                struct Created: Decodable { let noteId: Int; let jobId: Int?; let route: String }
                struct R: Decodable { let noteId: Int; let jobId: Int?; let documents: [Created]? }
                let r: R = try await api.upload("notes/import", files: urls)
                await load()
                let docs = r.documents ?? [Created(noteId: r.noteId, jobId: r.jobId, route: "notebook")]
                if docs.count == 1 { mode = .document(r.noteId) }
                model.flash(docs.count == 1 ? (docs[0].route == "handwriting" ? "Handschrift wird erkannt und danach eingeordnet"
                                                                               : "Wird gelesen und eingeordnet")
                                            : "\(docs.count) Dokumente werden gelesen und eingeordnet")
                if let jid = docs.first(where: { $0.route != "text" })?.jobId ?? r.jobId {
                    _ = try await api.waitForJob(jid) { j in importJob = j }
                }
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
            let ok = urls.filter { ["pdf", "png", "jpg", "jpeg", "heic", "heif", "tif", "tiff", "md", "markdown", "txt"].contains($0.pathExtension.lowercased()) }
            upload(ok.sorted { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending })
        }
        return true
    }
}

// MARK: - Category tree

struct CategoryRow: View {
    let node: SubjectNode
    let depth: Int
    let selected: Int?
    var select: (SubjectNode, String) -> Void
    var action: (CategorySheet) -> Void
    var delete: (SubjectNode) -> Void
    var parentLabel = ""
    @State private var expanded = false

    var body: some View {
        let label = parentLabel.isEmpty ? node.name : parentLabel + " › " + node.name
        VStack(alignment: .leading, spacing: 1) {
            HStack(spacing: 4) {
                if node.children.isEmpty {
                    Color.clear.frame(width: 14)
                } else {
                    Button { withAnimation(.easeOut(duration: 0.15)) { expanded.toggle() } } label: {
                        Image(systemName: "chevron.right").font(.system(size: 9, weight: .semibold))
                            .rotationEffect(.degrees(expanded ? 90 : 0)).frame(width: 14, height: 14)
                    }
                    .buttonStyle(.plain).foregroundStyle(Theme.ink3)
                }
                Image(systemName: depth == 0 ? "folder" : "folder").font(.system(size: 11))
                    .foregroundStyle(depth == 0 ? Theme.accent : Theme.ink3)
                Text(node.name).lineLimit(1)
                Spacer(minLength: 4)
                Text("\(node.total)").font(Theme.caption).foregroundStyle(Theme.ink3)
            }
            .font(Theme.body)
            .padding(.leading, 8 + CGFloat(depth) * 14).padding(.trailing, 10).padding(.vertical, 4)
            .background(selected == node.id ? Theme.accentSoft : .clear, in: RoundedRectangle(cornerRadius: 6))
            .contentShape(Rectangle())
            .onTapGesture { select(node, label); if !node.children.isEmpty { expanded = true } }
            .contextMenu {
                Button("Umbenennen…") { action(.rename(node)) }
                Button("Unterkategorie anlegen…") { action(.create(parent: node)) }
                Button("Zusammenführen mit…") { action(.merge(node)) }
                Button("Verschieben nach…") { action(.move(node)) }
                Divider()
                Button("Löschen…", role: .destructive) { delete(node) }
            }
            .padding(.horizontal, 4)
            if expanded {
                ForEach(node.children) { CategoryRow(node: $0, depth: depth + 1, selected: selected, select: select, action: action,
                                                     delete: delete, parentLabel: label) }
            }
        }
        .onAppear { if let s = selected, contains(node, s), s != node.id { expanded = true } }
    }

    private func contains(_ n: SubjectNode, _ id: Int) -> Bool { n.id == id || n.children.contains { contains($0, id) } }
}

enum CategorySheet: Identifiable {
    case create(parent: SubjectNode?), rename(SubjectNode), merge(SubjectNode), move(SubjectNode)
    var id: String {
        switch self {
        case .create(let p): return "c\(p?.id ?? 0)"
        case .rename(let n): return "r\(n.id)"
        case .merge(let n): return "m\(n.id)"
        case .move(let n): return "v\(n.id)"
        }
    }
}

struct CategoryActionSheet: View {
    let sheet: CategorySheet
    var done: (Bool) -> Void
    @Environment(\.api) private var api
    @State private var name = ""
    @State private var all: [CategoryRef] = []
    @State private var target: Int?
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(title).font(Theme.title(18))
            Text(explanation).font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
            switch sheet {
            case .create, .rename:
                TextField("Name", text: $name).textFieldStyle(.roundedBorder).onSubmit { save() }
            case .merge(let n), .move(let n):
                let isMove: Bool = { if case .move = sheet { return true }; return false }()
                Picker(isMove ? "Neuer Ort" : "Ziel", selection: $target) {
                    if isMove { Text("Oberste Ebene (als Fach)").tag(Int?.some(0)) }
                    ForEach(all.filter { $0.id != n.id && !$0.label.hasPrefix(selfLabel(n) + " › ") }) { c in
                        Text(c.label).tag(Int?.some(c.id))
                    }
                }
                .labelsHidden()
            }
            if let error { ErrorBanner(message: error) }
            HStack {
                Button("Abbrechen") { done(false) }.keyboardShortcut(.cancelAction)
                Spacer()
                Button(confirm) { save() }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction).disabled(!valid)
            }
        }
        .padding(20).frame(width: 460)
        .task {
            if case .rename(let n) = sheet { name = n.name }
            all = ((try? await api?.get("notebook/categories", as: CategoryList.self))?.all ?? []).sorted { $0.label.localizedStandardCompare($1.label) == .orderedAscending }
        }
    }

    private func selfLabel(_ n: SubjectNode) -> String { all.first { $0.id == n.id }?.label ?? n.name }

    private var title: String {
        switch sheet {
        case .create(let p): return p == nil ? "Neues Fach" : "Neue Unterkategorie in „\(p!.name)“"
        case .rename(let n): return "„\(n.name)“ umbenennen"
        case .merge(let n): return "„\(n.name)“ zusammenführen"
        case .move(let n): return "„\(n.name)“ verschieben"
        }
    }
    private var explanation: String {
        switch sheet {
        case .create: return "Leere Kategorien erscheinen erst, wenn ein Dokument darin liegt."
        case .rename: return "Der alte Name bleibt als Synonym bekannt: Dokumente, die später so eingeordnet würden, landen hier."
        case .merge: return "Alle Dokumente und Unterkategorien wandern ins Ziel. Der Name wird zum Synonym des Ziels und nicht wieder angelegt. Rückgängig unter „Notizbuch ordnen“."
        case .move: return "Die Kategorie behält ihre Dokumente und Unterkategorien."
        }
    }
    private var confirm: String {
        switch sheet { case .create: return "Anlegen"; case .rename: return "Umbenennen"; case .merge: return "Zusammenführen"; case .move: return "Verschieben" }
    }
    private var valid: Bool {
        switch sheet {
        case .create, .rename: return !name.trimmingCharacters(in: .whitespaces).isEmpty
        default: return target != nil
        }
    }

    private func save() {
        guard valid, let api else { return }
        Task {
            do {
                switch sheet {
                case .create(let p):
                    var body: [String: Any] = ["name": name]
                    if let p { body["parent_id"] = p.id }
                    _ = try await api.post("notebook/categories", body, as: JSONValue.self)
                case .rename(let n): _ = try await api.post("notebook/categories/\(n.id)/rename", ["name": name], as: JSONValue.self)
                case .merge(let n): _ = try await api.post("notebook/categories/\(n.id)/merge", ["into": target ?? 0], as: JSONValue.self)
                case .move(let n):
                    let body: [String: Any] = target == 0 ? ["parent_id": NSNull()] : ["parent_id": target ?? 0]
                    _ = try await api.post("notebook/categories/\(n.id)/move", body, as: JSONValue.self)
                }
                done(true)
            } catch { self.error = error.localizedDescription }
        }
    }
}

// MARK: - Document list and cards

struct NoteListRow: View {
    let note: NoteSummary
    var favorite: () -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: DocKind.symbol(note.docType)).font(.system(size: 15)).foregroundStyle(Theme.accent)
                .frame(width: 22).padding(.top, 2).help(DocKind.label(note.docType))
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text(note.title).font(Theme.body.weight(.medium)).lineLimit(1)
                    if note.reading == nil, note.duplicateOf != nil {
                        Image(systemName: "doc.on.doc").font(.system(size: 10)).foregroundStyle(Theme.caution).help("Mögliche Dublette")
                    }
                }
                NoteMetaLine(note: note)
                if let r = note.reading {
                    // V8.1.3: "Test" and "Test" were indistinguishable — number, source, date, which one is shown
                    Label(r.line(noteId: note.id), systemImage: "doc.on.doc").font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(1)
                }
                if let s = note.inScopeAs {
                    Text("hier über \(s.label)").font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1)
                        .help("Hauptsächlich eingeordnet unter \((note.subjectPathFull ?? []).joined(separator: " › ")); in dieser Kategorie über eine weitere Zuordnung")
                }
                if let p = note.preview, !p.isEmpty {
                    Text(plainLabel(p.replacingOccurrences(of: "\n", with: " ").replacingOccurrences(of: "#", with: ""), limit: 300))
                        .font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(2)
                }
            }
            Spacer(minLength: 8)
            VStack(alignment: .trailing, spacing: 4) {
                Text(Fmt.short(note.updatedAt)).font(Theme.caption).foregroundStyle(Theme.ink3)
                Button(action: favorite) {
                    Image(systemName: (note.favorite ?? 0) == 1 ? "star.fill" : "star")
                        .foregroundStyle((note.favorite ?? 0) == 1 ? Theme.caution : Theme.ink3.opacity(0.6))
                }
                .buttonStyle(.plain).help((note.favorite ?? 0) == 1 ? "Aus Favoriten entfernen" : "Zu Favoriten")
            }
        }
        .padding(.horizontal, 20).padding(.vertical, 9)
    }
}

struct NoteMetaLine: View {
    let note: NoteSummary
    var body: some View {
        HStack(spacing: 6) {
            Text(DocKind.label(note.docType)).foregroundStyle(Theme.ink2)
            if let p = note.subjectPathFull, !p.isEmpty {
                Text("·").foregroundStyle(Theme.ink3)
                Text(p.joined(separator: " › ")).foregroundStyle(note.subjectState == "suggested" ? Theme.caution : Theme.accent).lineLimit(1)
                if note.subjectState == "suggested" { Text("(Vorschlag)").foregroundStyle(Theme.caution) }
            }
            if let t = note.topicCount, t > 0 { Text("+\(t) \(t == 1 ? "Thema" : "Themen")").foregroundStyle(Theme.ink3).help("Weitere Themen in diesem Dokument") }
            if let g = DocKind.genre(note.genre) { Tag(text: g) }
            if note.recognitionStatus == "processing" || note.status == "processing" {
                Label("wird erkannt", systemImage: "hourglass").foregroundStyle(Theme.accent)
            } else if note.recognitionStatus == "failed" {
                Text("Erkennung fehlgeschlagen").foregroundStyle(Theme.bad)
            } else if note.reviewCount > 0 {
                Text("\(note.reviewCount) zu prüfen").foregroundStyle(Theme.caution)
            }
        }
        .font(Theme.caption).lineLimit(1)
    }
}

struct NoteCard: View {
    let note: NoteSummary
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Image(systemName: DocKind.symbol(note.docType)).foregroundStyle(Theme.accent)
                Text(DocKind.label(note.docType)).font(Theme.caption).foregroundStyle(Theme.ink2)
                Spacer()
                if (note.favorite ?? 0) == 1 { Image(systemName: "star.fill").font(.system(size: 10)).foregroundStyle(Theme.caution) }
            }
            Text(note.title).font(Theme.body.weight(.semibold)).lineLimit(2).frame(maxWidth: .infinity, alignment: .leading)
            if let p = note.subjectPathFull, !p.isEmpty {
                Text(p.joined(separator: " › ")).font(Theme.caption).foregroundStyle(note.subjectState == "suggested" ? Theme.caution : Theme.accent).lineLimit(2)
            } else {
                Text("Zu überprüfen").font(Theme.caption).foregroundStyle(Theme.caution)
            }
            if let pv = note.preview, !pv.isEmpty {
                Text(plainLabel(pv.replacingOccurrences(of: "\n", with: " ").replacingOccurrences(of: "#", with: ""), limit: 160))
                    .font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(3)
            }
            Spacer(minLength: 0)
            HStack {
                if let g = DocKind.genre(note.genre) { Tag(text: g) }
                Spacer()
                Text(Fmt.short(note.updatedAt)).font(Theme.caption).foregroundStyle(Theme.ink3)
            }
        }
        .padding(12)
        .frame(height: 170)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 10))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.separator))
        .contentShape(Rectangle())
    }
}

// MARK: - Search results

struct SearchResultsView: View {
    let response: SearchResponse
    var open: (Int) -> Void

    var body: some View {
        if response.results.isEmpty {
            EmptyState(symbol: "magnifyingglass", title: "Nichts gefunden",
                       message: "Weder Titel noch Text, Handschrift, Formeln, Fächer oder Konzepte passen zu „\(response.understood.core)“.")
        } else {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(response.results) { r in
                        HStack(alignment: .top, spacing: 12) {
                            Image(systemName: DocKind.symbol(r.docType)).foregroundStyle(Theme.accent).frame(width: 22).padding(.top, 2)
                            VStack(alignment: .leading, spacing: 4) {
                                Text(r.title).font(Theme.body.weight(.medium))
                                if let rd = r.reading {
                                    Label(rd.line(noteId: r.noteId), systemImage: "doc.on.doc").font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(1)
                                }
                                HStack(spacing: 6) {
                                    Text(DocKind.label(r.docType)).foregroundStyle(Theme.ink2)
                                    if let s = r.subject { Text("·").foregroundStyle(Theme.ink3); Text(s).foregroundStyle(Theme.accent).lineLimit(1) }
                                    if let t = r.topic { Text("· Thema: \(t.components(separatedBy: " › ").last ?? t)").foregroundStyle(Theme.ink2) }
                                    if let g = DocKind.genre(r.genre) { Tag(text: g) }
                                    if let p = r.page { Text("Seite \(p)").foregroundStyle(Theme.ink2) }
                                    if let rl = r.roleLabel {
                                        Text(rl).foregroundStyle(r.role == "similar" || r.role == "partial" ? Theme.ink3 : (r.role == "mentions" ? Theme.ink2 : Theme.accent))
                                    }
                                }
                                .font(Theme.caption).lineLimit(1)
                                if let e = r.excerpt, !e.isEmpty {
                                    // same readable form as the list previews: no Markdown markers, LaTeX as symbols
                                    Text(plainLabel(e.replacingOccurrences(of: "\n", with: " ").replacingOccurrences(of: "**", with: "")
                                                     .replacingOccurrences(of: "#", with: ""), limit: 400))
                                        .font(Theme.caption).foregroundStyle(Theme.ink).lineLimit(3)
                                        .padding(8).frame(maxWidth: .infinity, alignment: .leading)
                                        .background(Theme.surfaceSunken, in: RoundedRectangle(cornerRadius: 6))
                                }
                                if !r.matched.isEmpty {
                                    Text("gefunden über: " + r.matched.joined(separator: ", ")).font(.system(size: 10)).foregroundStyle(Theme.ink3)
                                }
                            }
                        }
                        .padding(.horizontal, 20).padding(.vertical, 10)
                        .contentShape(Rectangle())
                        .onTapGesture { open(r.noteId) }
                        Divider().padding(.leading, 54)
                    }
                }
            }
        }
    }
}

// MARK: - One document (handwritten documents open in the handwriting studio, inside the Notizbuch)

struct DocumentView: View {
    let noteId: Int
    let back: String
    var onBack: () -> Void
    var onChange: () -> Void
    var onDelete: () -> Void
    @Environment(\.api) private var api
    @State private var hwDoc: Int?
    @State private var loaded = false
    @State private var confirmDelete = false

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Button(action: onBack) { Label(back, systemImage: "chevron.left").lineLimit(1) }
                    .buttonStyle(.atlasLink).font(Theme.caption).keyboardShortcut("[", modifiers: .command)
                    .help("Zurück (⌘[)")
                Spacer()
                if hwDoc != nil {
                    Button(role: .destructive) { confirmDelete = true } label: { Image(systemName: "trash") }
                        .buttonStyle(.plain).foregroundStyle(Theme.ink3).help("Dokument löschen")
                }
            }
            .padding(.horizontal, 16).padding(.top, 8).padding(.bottom, 2)
            if !loaded {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let did = hwDoc {
                OrganisationBar(noteId: noteId).padding(.horizontal, 16).padding(.vertical, 6)
                VersionsLine(noteId: noteId).padding(.horizontal, 16).padding(.bottom, 4)
                Divider()
                HWWorkspace(docId: did, onChange: onChange).id(did)
            } else {
                NoteEditor(noteId: noteId, onChange: onChange, onDelete: onDelete)
            }
        }
        .task {
            struct N: Decodable { let hwDocId: Int? }
            let n: N? = try? await api?.get("notes/\(noteId)")
            hwDoc = n?.hwDocId
            loaded = true
        }
        .confirmationDialog("Dokument löschen?", isPresented: $confirmDelete) {
            Button("Löschen", role: .destructive) {
                Task { try? await api?.delete("notes/\(noteId)"); onDelete() }
            }
        } message: {
            Text("Das Dokument wird mit seiner Handschrift-Erkennung, dem LaTeX und den Seitenbildern aus ATLAS entfernt. Deine Originaldateien außerhalb von ATLAS bleiben unberührt.")
        }
    }
}
