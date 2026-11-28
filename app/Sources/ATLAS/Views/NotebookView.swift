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
    var favorite: Int? = nil
    var genre: String? = nil
    var sourceFormat: String? = nil
    var hwDocId: Int? = nil
    var recognitionStatus: String? = nil
    var classConfidence: Double? = nil
    var subjectPathFull: [String]? = nil
    var topicCount: Int? = nil
    var reading: ReadingInfo? = nil       // V8.1.3: one of several readings of the same original
    var inScopeAs: InScope? = nil         // V8.1.3: in an opened category only through a further subject/topic
}

struct InScope: Decodable, Hashable {
    let path: [String]
    let role: String
    var label: String { path.joined(separator: " › ") + (role == "secondary" ? " (weiteres Fach)" : " (weiteres Thema)") }
}

/// V8.1.3: identifies one reading of an original that was read more than once ("Test", "Test" were indistinguishable).
/// Readings are named by their document number — the number the organiser and the decisions use ("#3", "#6").
struct ReadingInfo: Decodable, Hashable {
    let groupId: Int
    let state: String
    let canonicalNoteId: Int?
    let canonical: Bool
    let size: Int
    let source: String
    let date: String?

    /// "Handschrift-Studio · 23. Nov. 2026"
    var origin: String { [source, Fmt.day(date)].filter { !$0.isEmpty }.joined(separator: " · ") }

    /// "Lesung #6 · Handschrift-Studio · 23. Nov. 2026 · gleiches Original wie #3 (Vorschlag)"
    func line(noteId: Int) -> String {
        let of = canonical ? "\(size) Lesungen desselben Originals, diese wird angezeigt" : "weitere Lesung von #\(canonicalNoteId ?? 0)"
        return "#\(noteId) · \(origin) · \(of)" + (state == "confirmed" ? "" : " (Vorschlag)")
    }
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
                // long titles wrap (up to 3 lines) instead of being clipped by the tab picker
                TextField("Titel", text: $title, axis: .vertical).textFieldStyle(.plain).font(Theme.title(22))
                    .lineLimit(1...3)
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
            VersionsLine(noteId: n.id)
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


// MARK: - Automatic organisation (see NotebookOrganisation.swift)
