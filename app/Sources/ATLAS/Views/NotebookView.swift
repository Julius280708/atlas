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
                EmptyState(symbol: "note.text", title: "Your academic notebook",
                           message: "Import handwritten notes (photos, scans, PDFs) or write directly. ATLAS turns them into structured documents and LaTeX.",
                           action: ("Import Notes…", importFiles))
                    .background(dropTargeted ? Theme.accentSoft.opacity(0.4) : Theme.canvas)
                    .onDrop(of: [.fileURL], isTargeted: $dropTargeted, perform: handleDrop)
            }
        }
        .background(Theme.canvas)
        .toolbar {
            ToolbarItemGroup {
                Button { newNote() } label: { Label("New Note", systemImage: "square.and.pencil") }.help("New note")
                Button { importFiles() } label: { Label("Import", systemImage: "square.and.arrow.down") }.help("Import handwritten notes, scans or PDFs")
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
                TextField("Search notes", text: $query).textFieldStyle(.plain).onSubmit { Task { await load() } }
                    .onChange(of: query) { if query.isEmpty { Task { await load() } } }
            }
            .padding(.horizontal, 10).padding(.vertical, 7)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: 7))
            .padding(10)
            Picker("", selection: $grouping) {
                Text("Date").tag("date"); Text("Subject").tag("subject"); Text("Programme").tag("programme")
            }
            .pickerStyle(.segmented).labelsHidden().padding(.horizontal, 10).padding(.bottom, 6)
            if let job = importJob {
                JobProgress(job: job, fallback: "Processing…").font(Theme.caption).padding(10)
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

    private func row(_ n: NoteSummary) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                if n.origin == "import" { Image(systemName: "pencil.and.scribble").font(.system(size: 10)).foregroundStyle(Theme.ink3) }
                Text(n.title).font(Theme.body.weight(.medium)).lineLimit(1)
            }
            HStack(spacing: 4) {
                Text(Fmt.short(n.updatedAt)).font(Theme.caption).foregroundStyle(Theme.ink3)
                if n.status == "processing" { Text("· processing").font(Theme.caption).foregroundStyle(Theme.accent) }
                if n.reviewCount > 0 { Text("· \(n.reviewCount) to review").font(Theme.caption).foregroundStyle(Theme.caution) }
                if n.latexStatus == "ok" { Text("· LaTeX ✓").font(Theme.caption).foregroundStyle(Theme.good) }
            }
            if let p = n.preview, !p.isEmpty {
                Text(p.replacingOccurrences(of: "\n", with: " ").replacingOccurrences(of: "#", with: ""))
                    .font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(2)
            }
        }
        .padding(.vertical, 3)
    }

    private var groups: [(String, [NoteSummary])] {
        switch grouping {
        case "subject":
            let d = Dictionary(grouping: notes) { $0.subject?.isEmpty == false ? $0.subject! : "No subject" }
            return d.keys.sorted().map { ($0, d[$0]!) }
        case "programme":
            let d = Dictionary(grouping: notes) { $0.programmeTitle ?? "Not linked to a programme" }
            return d.keys.sorted().map { ($0, d[$0]!) }
        default:
            let cal = Calendar.current
            let d = Dictionary(grouping: notes) { n -> String in
                guard let date = Fmt.date(n.updatedAt) else { return "Earlier" }
                if cal.isDateInToday(date) { return "Today" }
                if let w = cal.date(byAdding: .day, value: -7, to: Date()), date > w { return "This week" }
                return date.formatted(.dateTime.month(.wide).year())
            }
            let order = ["Today", "This week"]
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
        do { notes = try await api.get("notes", query: q); error = nil } catch { self.error = error.localizedDescription }
    }

    private func newNote() {
        Task {
            if let n: NoteDetail = try? await api?.post("notes", ["title": "Untitled note", "body": ""]) {
                await load()
                selected = n.id
            }
        }
    }

    private func importFiles() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf, .png, .jpeg, .heic, .tiff, .image]
        panel.allowsMultipleSelection = true
        panel.message = "Choose photos, scans or PDFs. Several files become pages of one note, in the order shown."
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
                self.error = (error as? APIError)?.isOllamaDown == true ? "The local AI is not running — start Ollama, then use “Process Again”." : error.localizedDescription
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
                TextField("Title", text: $title).textFieldStyle(.plain).font(Theme.title(22))
                    .onSubmit { patch(["title": title]) }
                Spacer()
                Picker("", selection: $tab) {
                    Text("Document").tag("document")
                    if !n.pages.isEmpty { Text("Pages\(n.pages.contains { $0.needsReview != 0 } ? " •" : "")").tag("pages") }
                    Text("LaTeX").tag("latex")
                }
                .pickerStyle(.segmented).labelsHidden().frame(width: 250)
                Menu {
                    Button("Ask the Professor About This Note") {
                        model.open(.professor, .tutor(session: nil, programme: n.programmeId, module: nil,
                                                       concept: "I am studying my note “\(n.title)”. Help me understand it better and test my understanding."))
                    }
                    Button("Generate Questions from This Note") { startExam(n) }
                    Divider()
                    Button("Add AI Clarifications") { run("notes/\(n.id)/clarify") }
                    Button("Check Against Sources") { run("notes/\(n.id)/verify") }
                    Button("Remove AI Clarifications") {
                        Task { _ = try? await api?.post("notes/\(n.id)/remove-generated", ["origins": ["ai"]], as: JSONValue.self); await load() }
                    }
                    if n.origin == "import" {
                        Divider()
                        Button("Process Pages Again") { run("notes/\(n.id)/process") }
                    }
                    Divider()
                    Button("Delete Note…", role: .destructive) { confirmDelete(n) }
                } label: { Image(systemName: "ellipsis.circle") }
                    .menuStyle(.borderlessButton).fixedSize()
            }
            HStack(spacing: 6) {
                if let s = n.subject { Tag(text: s) }
                if let p = n.programmeTitle { Tag(text: p.count > 42 ? String(p.prefix(40)) + "…" : p, color: Theme.accent).help(p) }
                ForEach(n.tags, id: \.self) { Tag(text: "#" + $0, color: Theme.info) }
                if !n.pages.isEmpty { Tag(text: "\(n.pages.count) page\(n.pages.count == 1 ? "" : "s")") }
                statusTag(n)
                Spacer()
                Text("Edited \(Fmt.relative(n.updatedAt))").font(Theme.caption).foregroundStyle(Theme.ink3)
            }
            if let job { JobProgress(job: job, fallback: "Working…") }
            if let error { ErrorBanner(message: error) }
        }
        .padding(.horizontal, 24).padding(.vertical, 14)
    }

    @ViewBuilder
    private func statusTag(_ n: NoteDetail) -> some View {
        switch n.status {
        case "processing": Tag(text: "Processing", color: Theme.accent)
        case "needs_review": Tag(text: "\(n.pages.filter { $0.needsReview != 0 }.count) page(s) to review", color: Theme.caution)
        case "failed": Tag(text: "Failed", color: Theme.bad)
        default: EmptyView()
        }
    }

    private func documentTab(_ n: NoteDetail) -> some View {
        VStack(spacing: 0) {
            HStack {
                if n.document?["coverage"]?.double.map({ $0 < 0.9 }) == true {
                    Label("Some text may not have been structured — compare with the Pages tab.", systemImage: "exclamationmark.triangle")
                        .font(Theme.caption).foregroundStyle(Theme.caution)
                }
                provenanceLegend(n)
                Spacer()
                if editing {
                    Button("Cancel") { editing = false; draft = n.body }
                    Button("Save") { save() }.buttonStyle(.borderedProminent).keyboardShortcut("s")
                } else {
                    Button("Edit") { draft = n.body; editing = true }.keyboardShortcut("e")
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
                EmptyState(symbol: "square.and.pencil", title: n.status == "processing" ? "Reading your notes…" : "Empty note",
                           message: n.status == "processing" ? "Each page is transcribed locally, then structured." :
                            "Write in Markdown. Use $…$ for inline maths and $$…$$ for equations. Start a line with “Definition:”, “Satz:” or “Example:” to create environments.",
                           action: n.status == "processing" ? nil : ("Start Writing", { draft = ""; editing = true }))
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
                Text("Original notes").font(Theme.caption).foregroundStyle(Theme.ink2)
                if ai > 0 { Label("\(ai) AI clarification\(ai == 1 ? "" : "s")", systemImage: "sparkles").font(Theme.caption).foregroundStyle(Theme.caution) }
                if ver > 0 { Label("\(ver) verified correction\(ver == 1 ? "" : "s")", systemImage: "checkmark.seal").font(Theme.caption).foregroundStyle(Theme.good) }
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
        a.messageText = "Delete “\(n.title)”?"
        a.informativeText = "The note, its page images and its LaTeX are removed from this Mac."
        a.addButton(withTitle: "Delete"); a.addButton(withTitle: "Cancel")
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
            EmptyState(symbol: "doc", title: "No pages", message: "This note was written in ATLAS.")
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
                            .help(pg.needsReview != 0 ? "Page \(pg.pageNo) needs review" : "Page \(pg.pageNo)")
                        }
                    }
                    Button { go(1) } label: { Image(systemName: "chevron.right") }.disabled(current >= pages.count - 1)
                    if p.needsReview != 0 { Tag(text: "Needs review", color: Theme.caution) }
                    if let c = p.ocrConfidence { Text("Confidence \(Fmt.percent(c))").font(Theme.caption).foregroundStyle(Theme.ink2) }
                    Text(sourceLabel(p)).font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1)
                    Spacer()
                    Image(systemName: "minus.magnifyingglass").foregroundStyle(Theme.ink3)
                    Slider(value: $zoom, in: 0.5...3).frame(width: 90)
                    Image(systemName: "plus.magnifyingglass").foregroundStyle(Theme.ink3)
                    Button("Save Correction") { save(p) }.buttonStyle(.borderedProminent).disabled(draft == (p.corrected ?? p.transcription ?? ""))
                }
                .controlSize(.small)
                .padding(.horizontal, 16).padding(.vertical, 8)
                if let checks = p.mathChecks?.array, !checks.isEmpty {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 6) {
                            Text("Equations:").font(Theme.caption).foregroundStyle(Theme.ink3)
                            ForEach(Array(checks.enumerated()), id: \.offset) { i, c in
                                let st = EquationStatus(c["status"]?.string)
                                Button { reviewing = i } label: { Tag(text: "Eq. \(i + 1) · " + st.label, color: st.color) }
                                    .buttonStyle(.plain)
                                    .help(st.help + " Click to compare with the original handwriting.")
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
                        Text("Click an equation above to compare it with the original handwriting and confirm or correct it. Other readings also appear as [?alt: …?] lines under the equation.")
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
        case "pdf_text": return "From the PDF text layer"
        case "user": return "Corrected by you"
        case "vlm": return "Vision model + Apple Vision"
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
                Button("Copy LaTeX") {
                    NSPasteboard.general.clearContents(); NSPasteboard.general.setString(note.latex ?? "", forType: .string)
                    model.flash("LaTeX copied")
                }
                Menu("Export") {
                    Button("Save .tex File…") { save("tex", ext: "tex") }
                    Button("Save ZIP Project…") { save("zip", ext: "zip") }
                    Button("Export PDF…") { save("pdf", ext: "pdf") }
                    Divider()
                    Button("Open in Overleaf") { openOverleaf() }
                }
                .fixedSize()
                Button("Rebuild") { rebuild() }
            }
            .controlSize(.small)
            .padding(.horizontal, 16).padding(.vertical, 8)
            if let reps = note.validation?["repairs"]?.array, !reps.isEmpty {
                VStack(alignment: .leading, spacing: 3) {
                    ForEach(Array(reps.enumerated()), id: \.offset) { _, r in
                        Text((r["action"]?.string == "repaired" ? "Repaired: " : "Kept verbatim for review: ") + (r["error"]?.string ?? ""))
                            .font(Theme.caption).foregroundStyle(r["action"]?.string == "repaired" ? Theme.ink2 : Theme.caution)
                    }
                }
                .padding(.horizontal, 16).padding(.bottom, 6)
            }
            Divider()
            ScrollView([.vertical, .horizontal]) {
                Text(note.latex ?? "LaTeX has not been generated yet.")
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
            Label("Compiles with pdflatex (verified locally)", systemImage: "checkmark.seal.fill").foregroundStyle(Theme.good).font(Theme.caption)
        case "error":
            Label("Does not compile — see log", systemImage: "xmark.octagon").foregroundStyle(Theme.bad).font(Theme.caption)
                .help(note.latexLog ?? "")
        case "unavailable":
            Label("Not verified: no TeX distribution installed", systemImage: "questionmark.circle").foregroundStyle(Theme.caution).font(Theme.caption)
        default:
            Label("Not built yet", systemImage: "circle.dashed").foregroundStyle(Theme.ink3).font(Theme.caption)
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
                model.flash("Saved \(url.lastPathComponent)")
            } catch { model.flash(error.localizedDescription) }
        }
    }

    private func openOverleaf() {
        guard let api else { return }
        let a = NSAlert()
        a.messageText = "Open in Overleaf?"
        a.informativeText = "The LaTeX source of this note will be sent to overleaf.com and opened as a new project in your browser. Images are not included — use “Save ZIP Project” and upload it in Overleaf if the note contains page images."
        a.addButton(withTitle: "Open in Overleaf"); a.addButton(withTitle: "Cancel")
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
        case "confirmed": return "confirmed by you"
        case "consistent": return "readers agree"
        case "consistent_vlm_only": return "single reader"
        case "uncertain": return "uncertain"
        case "needs_correction": return "correction required"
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
        case "confirmed": return "You checked this equation against your handwriting."
        case "consistent": return "TexTeller and the vision model read the same expression independently. That is evidence, not proof: on 68 newly written test expressions, equations with this status were exactly right in 3 of 9 cases."
        case "consistent_vlm_only": return "Only the vision model read this equation (no formula recogniser installed)."
        case "uncertain": return "The readers disagree. The formula recogniser is confident, but check it against the crop (in testing, 4 of 22 such equations were exactly right)."
        case "needs_correction": return "Low recogniser confidence, malformed LaTeX, or a matrix / multi-line expression (in testing, none of 37 such equations were read exactly right). Please correct it."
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
                Text("Equation \(index + 1)").font(Theme.title(18))
                Tag(text: st.label, color: st.color)
                Spacer()
            }
            Text(st.help).font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Your handwriting").font(Theme.caption.weight(.semibold)).foregroundStyle(Theme.ink3)
                    Group {
                        if let crop {
                            Image(nsImage: crop).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
                        } else if cropMissing {
                            Text("The original crop is not available for this page (recognised before crops were kept). Compare with the page image.")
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
                    Text("LaTeX (pasteable into Overleaf)").font(Theme.caption.weight(.semibold)).foregroundStyle(Theme.ink3)
                    SourceEditor(text: $latex).frame(height: 70)
                        .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Theme.separator, lineWidth: 0.5))
                    RichText(markdown: "$\\displaystyle " + latex + "$", style: .ui).frame(height: 72)
                }
            }
            Text("Readings").font(Theme.heading)
            ForEach(readings(), id: \.0) { name, value, extra in
                HStack(alignment: .center, spacing: 10) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(name).font(Theme.caption.weight(.semibold))
                        if let extra { Text(extra).font(Theme.caption).foregroundStyle(Theme.ink3) }
                    }
                    .frame(width: 150, alignment: .leading)
                    RichText(markdown: "$\\displaystyle " + value + "$", style: .ui).frame(maxWidth: .infinity, alignment: .leading).frame(height: 56)
                    Button("Use") { latex = value }.controlSize(.small)
                }
            }
            if let error { ErrorBanner(message: error) }
            HStack {
                Button("Cancel") { done(nil) }.keyboardShortcut(.cancelAction)
                Spacer()
                Button("Copy LaTeX") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(latex, forType: .string) }
                Button(saving ? "Saving…" : "Confirm Equation") { confirm() }
                    .buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                    .disabled(latex.trimmingCharacters(in: .whitespaces).isEmpty || saving)
                    .help("Marks this equation as checked by you and updates the document and its LaTeX.")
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
            let conf = check["formulaConfidence"]?.double.map { "confidence \(Int($0 * 100)) %" }
            out.append((reader, f, conf))
        }
        if let v = check["secondReading"]?.string { out.append(("Vision model (crop)", v, "qwen3.5, enlarged crop")) }
        if let p = check["pageReading"]?.string { out.append(("Vision model (page)", p, "read with the whole page")) }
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
