import SwiftUI

struct ProgrammeView: View {
    let programmeId: Int
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var programme: Programme?
    @State private var selected: Int?
    @State private var job: Job?
    @State private var error: String?

    var body: some View {
        Group {
            if let p = programme {
                HStack(spacing: 0) {
                    outline(p)
                        .frame(width: 290)
                        .background(Theme.surfaceSunken.opacity(0.5))
                    Divider()
                    if let mid = selected, let m = p.modules.first(where: { $0.id == mid }) {
                        ModuleDetail(programme: p, module: m, reload: { await load() })
                            .id(m.id)
                    } else {
                        overview(p)
                    }
                }
            } else if let error {
                EmptyState(symbol: "exclamationmark.triangle", title: "Lernprogramm konnte nicht geladen werden", message: error)
            } else {
                ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .background(Theme.canvas)
        .navigationTitle(programme?.title ?? "")
        .toolbar {
            if let p = programme {
                ToolbarItemGroup {
                    Button {
                        model.open(.professor, .tutor(session: nil, programme: p.id, module: selected ?? p.currentModuleId, concept: nil))
                    } label: { Label("Den Professor fragen", systemImage: "bubble.left.and.text.bubble.right") }
                    .help("Tutorium zu diesem Modul öffnen")
                    Menu {
                        if p.depth == "foundation" {
                            Button("Auf Mittelstufe erweitern") { extend("intermediate") }
                        }
                        if p.depth != "advanced" {
                            Button("Auf Fortgeschritten erweitern") { extend("advanced") }
                        }
                        if p.modules.contains(where: { $0.status == "pending" }) && job == nil {
                            Button("Module weiter schreiben") { resume() }
                        }
                    } label: { Label("Mehr", systemImage: "ellipsis.circle") }
                }
            }
        }
        .task { await load() }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasSelectModule"))) { obj in
            if let mid = obj.object as? Int { selected = mid }
        }
    }

    // MARK: outline column

    private func outline(_ p: Programme) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 2) {
                Button { selected = nil } label: {
                    VStack(alignment: .leading, spacing: 6) {
                        if let c = p.category { Text(Fmt.category(c).uppercased()).font(Theme.eyebrow).kerning(0.5).foregroundStyle(Theme.accent) }
                        Text(p.title).font(Theme.title(18)).foregroundStyle(Theme.ink).multilineTextAlignment(.leading)
                        ProgressView(value: p.progress.fraction).tint(Theme.accent)
                        Text("\(p.progress.modulesDone) von \(p.progress.modulesTotal) Modulen · \(Fmt.hours(p.progress.hoursTotal)) insgesamt")
                            .font(Theme.caption).foregroundStyle(Theme.ink3)
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(selected == nil ? Theme.accentSoft : .clear, in: RoundedRectangle(cornerRadius: 6))
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.bottom, 8)

                if let job, job.status == "running" {
                    JobProgress(job: job, fallback: "Arbeitet…")
                        .font(Theme.caption)
                        .padding(.horizontal, 12).padding(.bottom, 8)
                }

                ForEach(p.modules) { m in
                    Button { selected = m.id } label: {
                        HStack(alignment: .top, spacing: 10) {
                            statusIcon(m.status).frame(width: 16).padding(.top, 2)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Modul \(m.position)").font(Theme.caption).foregroundStyle(Theme.ink3)
                                Text(m.title).font(Theme.body.weight(m.id == p.currentModuleId ? .semibold : .regular))
                                    .foregroundStyle(m.status == "pending" ? Theme.ink3 : Theme.ink)
                                    .multilineTextAlignment(.leading)
                            }
                            Spacer(minLength: 0)
                        }
                        .padding(.horizontal, 12).padding(.vertical, 8)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(selected == m.id ? Theme.accentSoft : .clear, in: RoundedRectangle(cornerRadius: 6))
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
            }
            .padding(10)
        }
    }

    @ViewBuilder
    private func statusIcon(_ s: String) -> some View {
        switch s {
        case "completed": Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.good)
        case "skipped": Image(systemName: "arrow.uturn.forward.circle").foregroundStyle(Theme.ink3)
        case "in_progress": Image(systemName: "circle.lefthalf.filled").foregroundStyle(Theme.accent)
        case "pending": ProgressView().controlSize(.mini)
        default: Image(systemName: "circle").foregroundStyle(Theme.ink3)
        }
    }

    // MARK: overview

    private func overview(_ p: Programme) -> some View {
        Page(maxWidth: 760) {
            if let c = p.category { Text(Fmt.category(c).uppercased()).font(Theme.eyebrow).kerning(0.6).foregroundStyle(Theme.accent).padding(.bottom, 6) }
            Text(p.title).font(Theme.display(30)).padding(.bottom, 10)
            HStack(spacing: 6) {
                Tag(text: Fmt.de(p.depth), color: difficultyColor(p.depth))
                Tag(text: "\(p.modules.count) Module")
                Tag(text: Fmt.hours(p.progress.hoursTotal) + " Lernzeit")
                Tag(text: p.language == "de" ? "Deutsch" : "English")
            }
            .padding(.bottom, 16)
            if let s = p.summary { Text(s).font(Theme.reading).foregroundStyle(Theme.ink).lineSpacing(4).padding(.bottom, 8) }
            if let g = p.goal, g != p.subject {
                Text("Deine Anfrage: „\(g)“").font(Theme.caption).foregroundStyle(Theme.ink3).padding(.bottom, 20)
            }
            if p.status == "generating" && p.modules.isEmpty {
                (job.map { AnyView(JobProgress(job: $0)) } ?? AnyView(ProgressLine(label: "Die Gliederung des Lernprogramms wird entworfen…"))).padding(.vertical, 20)
            }
            if let next = p.modules.first(where: { $0.id == p.currentModuleId }) ?? p.modules.first(where: { $0.status != "completed" && $0.status != "skipped" }) {
                Panel {
                    HStack {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(next.status == "in_progress" ? "Dort weitermachen, wo du aufgehört hast" : "Als Nächstes").font(Theme.caption).foregroundStyle(Theme.ink3)
                            Text("Modul \(next.position): \(next.title)").font(Theme.title(16))
                            if let s = next.summary { Text(s).font(Theme.caption).foregroundStyle(Theme.ink2) }
                        }
                        Spacer()
                        Button(next.status == "in_progress" ? "Weiter" : "Beginnen") { selected = next.id }
                            .buttonStyle(.borderedProminent)
                            .disabled(next.status == "pending")
                    }
                }
                .padding(.bottom, 24)
            }
            SectionLabel(text: "Lehrplan").padding(.bottom, 8)
            VStack(alignment: .leading, spacing: 0) {
                ForEach(p.modules) { m in
                    Button { selected = m.id } label: {
                        HStack(alignment: .firstTextBaseline, spacing: 16) {
                            Text(String(format: "%02d", m.position)).font(.system(size: 20, weight: .light, design: .serif))
                                .foregroundStyle(Theme.ink3).monospacedDigit().frame(width: 30, alignment: .leading)
                            VStack(alignment: .leading, spacing: 3) {
                                HStack {
                                    Text(m.title).font(Theme.body.weight(.semibold)).foregroundStyle(Theme.ink)
                                    if let d = m.depth { Tag(text: Fmt.de(d), color: difficultyColor(d)) }
                                }
                                if let s = m.summary { Text(s).font(Theme.caption).foregroundStyle(Theme.ink2).multilineTextAlignment(.leading) }
                                if !m.concepts.isEmpty {
                                    Text(m.concepts.map { plainLabel($0.name, limit: 200) }.joined(separator: " · ")).font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(2)
                                }
                            }
                            Spacer()
                            Text(Fmt.hours(m.estimatedHours)).font(Theme.caption).foregroundStyle(Theme.ink3)
                            statusIcon(m.status)
                        }
                        .padding(.vertical, 12)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .hairlineDivider()
                }
            }
            ResourcesSection(programmeId: p.id, moduleId: nil, subject: p.subject).padding(.top, 32)
        }
    }

    // MARK: actions

    private func load() async {
        guard let api else { return }
        do {
            let p: Programme = try await api.get("programmes/\(programmeId)")
            programme = p
            if let jobs: [Job] = try? await api.get("jobs") {
                job = jobs.first(where: { $0.refType == "programme" && $0.refId == programmeId })
            }
            let busy = p.status == "generating" || p.modules.contains { $0.status == "pending" }
            if busy && job != nil {
                try? await Task.sleep(nanoseconds: 3_000_000_000)
                if !Task.isCancelled { await load() }
            }
        } catch { self.error = error.localizedDescription }
    }

    private func extend(_ depth: String) {
        Task {
            if let r: JobRef = try? await api?.post("programmes/\(programmeId)/extend", ["depth": depth]) {
                job = try? await api?.get("jobs/\(r.jobId)")
                await load()
            }
        }
    }

    private func resume() {
        Task {
            if let _: JobRef = try? await api?.post("programmes/\(programmeId)/retry") { await load() }
        }
    }
}

// MARK: - Module detail

struct ModuleDetail: View {
    let programme: Programme
    let module: Module
    let reload: () async -> Void
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var supportJob = false
    @State private var placement = false

    var body: some View {
        Page(maxWidth: 760) {
            Text("MODUL \(module.position)").font(Theme.eyebrow).kerning(0.6).foregroundStyle(Theme.accent).padding(.bottom, 6)
            Text(module.title).font(Theme.display(28)).padding(.bottom, 8)
            if let s = module.summary { Text(s).font(Theme.reading).foregroundStyle(Theme.ink2).padding(.bottom, 14) }
            HStack(spacing: 8) {
                if let d = module.depth { Tag(text: Fmt.de(d), color: difficultyColor(d)) }
                if let h = module.estimatedHours { Tag(text: "≈ " + Fmt.hours(h)) }
                Spacer()
                statusControls
            }
            .padding(.bottom, 24)

            if module.status == "pending" {
                ProgressLine(label: "Dieses Modul wird noch geschrieben…").padding(.vertical, 20)
            } else {
                content
            }
        }
    }

    @ViewBuilder
    private var statusControls: some View {
        switch module.status {
        case "completed":
            Label("Abgeschlossen", systemImage: "checkmark.circle.fill").foregroundStyle(Theme.good).font(Theme.body)
            Button("Wieder öffnen") { setStatus("in_progress") }.controlSize(.small)
        case "skipped":
            Label("Nach Einstufung übersprungen", systemImage: "arrow.uturn.forward").foregroundStyle(Theme.ink2).font(Theme.body)
            Button("Wieder öffnen") { setStatus("in_progress") }.controlSize(.small)
        case "pending":
            EmptyView()
        default:
            Button("Schon bekannt? Einstufungstest machen") { startExam(kind: "placement") }
                .controlSize(.small)
                .help("Bestehe den Einstufungstest, um dieses Modul zu überspringen")
            if module.status == "available" {
                Button("Modul beginnen") { setStatus("in_progress") }.buttonStyle(.borderedProminent).controlSize(.small)
            } else {
                Button("Als abgeschlossen markieren") { setStatus("completed") }.buttonStyle(.borderedProminent).controlSize(.small)
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        block("Lernziele") {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(module.objectives, id: \.self) { o in bullet(o) }
            }
        }
        if !module.prerequisites.isEmpty {
            block("Vorkenntnisse") {
                if module.prerequisites.contains(where: { $0.count > 40 }) {
                    VStack(alignment: .leading, spacing: 6) { ForEach(module.prerequisites, id: \.self) { bullet($0) } }
                } else {
                    FlowTags(items: module.prerequisites)
                }
            }
        }
        block("Zentrale Konzepte") {
            VStack(spacing: 0) {
                ForEach(module.concepts) { c in
                    ConceptRow(concept: c, programmeId: programme.id, moduleId: module.id)
                    if c.id != module.concepts.last?.id { Divider() }
                }
            }
        }
        block("Lektüre") {
            VStack(alignment: .leading, spacing: 10) {
                ForEach(module.readings, id: \.self) { r in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(r.topic).font(Theme.body.weight(.medium))
                        Text(r.focus).font(Theme.caption).foregroundStyle(Theme.ink2)
                    }
                }
                Text("Passende Kapitel in verifizierten Büchern und Skripten stehen unten unter „Ressourcen“.")
                    .font(Theme.caption).foregroundStyle(Theme.ink3)
            }
        }
        ResourcesSection(programmeId: programme.id, moduleId: module.id, subject: "\(programme.subject): \(module.title)")
            .padding(.bottom, 26)
        block("Übungen") {
            VStack(alignment: .leading, spacing: 12) {
                ForEach(Array(module.exercises.enumerated()), id: \.offset) { i, e in
                    HStack(alignment: .top, spacing: 10) {
                        Text("\(i + 1).").font(Theme.body.weight(.semibold)).foregroundStyle(Theme.ink3)
                        VStack(alignment: .leading, spacing: 4) {
                            RichText(markdown: e.prompt, ui: true)
                            HStack(spacing: 6) {
                                if let k = e.kind { Tag(text: Fmt.de(k)) }
                                if let d = e.difficulty { Tag(text: Fmt.de(d), color: difficultyColor(d)) }
                                Spacer()
                                Button("Mit dem Professor durcharbeiten") {
                                    model.open(.professor, .tutor(session: nil, programme: programme.id, module: module.id,
                                                                  concept: "Hilf mir, diese Aufgabe durchzuarbeiten, ohne die Lösung sofort zu verraten:\n\n\(e.prompt)"))
                                }
                                .buttonStyle(.atlasLink).font(Theme.caption)
                            }
                        }
                    }
                }
            }
        }
        if !module.applications.isEmpty {
            block("Praktische Anwendungen") {
                VStack(alignment: .leading, spacing: 6) { ForEach(module.applications, id: \.self) { bullet($0) } }
            }
        }
        block("Verständnisprüfung") {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(module.checkQuestions, id: \.self) { q in bullet(q) }
                HStack {
                    Button("Modultest schreiben") { startExam(kind: "chapter") }.buttonStyle(.borderedProminent).controlSize(.small)
                    Button("Ein Konzept erklären (Feynman)") {
                        model.open(.professor, .feynman(concept: module.concepts.first?.name ?? module.title, programme: programme.id))
                    }
                    .controlSize(.small)
                }
                .padding(.top, 4)
            }
        }
        block("Wiederholungsplan") {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(module.revisionPlan, id: \.offsetDays) { r in
                    HStack {
                        Text(r.date.map { Fmt.day($0) } ?? "+\(r.offsetDays) \(r.offsetDays == 1 ? "Tag" : "Tage")")
                            .font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink2).frame(width: 110, alignment: .leading)
                        Text(r.label).font(Theme.body)
                    }
                }
                Text(module.completedAt == nil ? "Die Wiederholung beginnt, sobald du das Modul abschließt. Die Abstände passen sich an deine Ergebnisse an (FSRS)." :
                        "Die Daten sind der Plan; tatsächliche Wiederholungen passen sich an dein Erinnern an (FSRS).")
                    .font(Theme.caption).foregroundStyle(Theme.ink3)
            }
        }
        if let review = module.review, !review.isNull {
            ReviewSection(review: review, moduleId: module.id, reload: reload).padding(.bottom, 26).id("review")
        }
        block("Mehr Hilfe nötig?") {
            VStack(alignment: .leading, spacing: 10) {
                if let sup = module.supplementary {
                    ForEach(sup, id: \.round) { s in
                        VStack(alignment: .leading, spacing: 8) {
                            Text("Supplementary material \(s.round) · focus: \(s.focus.joined(separator: ", "))").font(Theme.caption).foregroundStyle(Theme.ink3)
                            RichText(markdown: s.explanation)
                            ForEach(s.workedExamples, id: \.self) { ex in WorkedExampleView(example: ex) }
                            ForEach(s.exercises, id: \.self) { ex in
                                VStack(alignment: .leading, spacing: 2) {
                                    RichText(markdown: ex.prompt, ui: true)
                                    DisclosureGroup("Hinweis") { Text(ex.hint).font(Theme.caption).foregroundStyle(Theme.ink2) }.font(Theme.caption)
                                }
                            }
                        }
                        Divider()
                    }
                }
                HStack {
                    Text(module.supportLevel == 0 ? "Wenn dir dieses Modul schwerfällt, schreibt ATLAS zusätzliche Erklärungen und gestufte Übungen zu deinen schwächsten Konzepten."
                         : "Immer noch schwierig? Bitte um eine Erklärung aus einem anderen Blickwinkel.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2)
                    Spacer()
                    Button(supportJob ? "Wird geschrieben…" : (module.supportLevel == 0 ? "Ich komme nicht weiter" : "Anders erklären")) { requestSupport() }
                        .disabled(supportJob).controlSize(.small)
                }
            }
        }
    }

    private func block<C: View>(_ title: String, @ViewBuilder _ c: () -> C) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(Theme.title(16))
            c()
        }
        .padding(.bottom, 26)
    }

    private func bullet(_ t: String) -> some View {
        BulletRow(text: t)
    }

    private func setStatus(_ s: String) {
        Task {
            _ = try? await api?.post("modules/\(module.id)/status", ["status": s], as: JSONValue.self)
            await reload()
        }
    }

    private func requestSupport() {
        guard let api else { return }
        supportJob = true
        Task {
            defer { supportJob = false }
            if let r: JobRef = try? await api.post("modules/\(module.id)/support") {
                _ = try? await api.waitForJob(r.jobId)
                await reload()
            }
        }
    }

    private func startExam(kind: String) {
        guard let api else { return }
        Task {
            do {
                let r: ExamCreated = try await api.post("exams", ["kind": kind, "programme_id": programme.id, "module_id": module.id])
                model.open(.exams, .exam(r.examId))
            } catch { model.flash(error.localizedDescription) }
        }
    }
}

struct ConceptRow: View {
    let concept: ConceptItem
    let programmeId: Int
    let moduleId: Int
    @Environment(AppModel.self) private var model

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            MasteryDot(level: concept.mastery?.level ?? "unassessed").padding(.top, 5)
            VStack(alignment: .leading, spacing: 2) {
                Text(concept.name).font(Theme.body.weight(.medium))
                if let d = concept.description {
                    if d.contains("$") || d.contains("\\(") { RichText(markdown: d, style: .caption) } else {
                        Text(d).font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            Spacer()
            Text(concept.mastery?.label ?? "Nicht bewertet").font(Theme.caption).foregroundStyle(Theme.ink3)
            Menu {
                Button("Erkläre das") { model.open(.professor, .tutor(session: nil, programme: programmeId, module: moduleId, concept: "Erkläre \(concept.name).")) }
                Button("Selbst erklären (Feynman)") { model.open(.professor, .feynman(concept: concept.name, programme: programmeId)) }
                if let id = concept.conceptId {
                    Button("Im Wissensgraph zeigen") { model.open(.graph, .concept(id)) }
                }
            } label: { Image(systemName: "ellipsis") }
                .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
        }
        .padding(.vertical, 8)
    }
}

struct MasteryDot: View {
    let level: String
    var body: some View {
        Circle()
            .fill(color)
            .overlay(Circle().strokeBorder(Theme.ink3.opacity(level == "unassessed" ? 0.8 : 0), lineWidth: 1))
            .frame(width: 8, height: 8)
            .help(Fmt.de(level))
    }
    var color: Color {
        switch level {
        case "mastered": return Theme.good
        case "proficient": return Theme.good.opacity(0.55)
        case "developing": return Theme.caution
        case "introduced": return Theme.bad.opacity(0.8)
        default: return .clear
        }
    }
}

struct FlowTags: View {
    let items: [String]
    var body: some View {
        FlowLayout(spacing: 6) {
            ForEach(items, id: \.self) { Tag(text: $0) }
        }
    }
}

/// Simple wrapping layout for tags.
struct FlowLayout: Layout {
    var spacing: CGFloat = 6
    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let maxW = proposal.width ?? 600
        var x: CGFloat = 0, y: CGFloat = 0, rowH: CGFloat = 0
        for s in subviews {
            let sz = s.sizeThatFits(.unspecified)
            if x + sz.width > maxW, x > 0 { x = 0; y += rowH + spacing; rowH = 0 }
            x += sz.width + spacing
            rowH = max(rowH, sz.height)
        }
        return CGSize(width: maxW, height: y + rowH)
    }
    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX, y = bounds.minY, rowH: CGFloat = 0
        for s in subviews {
            let sz = s.sizeThatFits(.unspecified)
            if x + sz.width > bounds.maxX, x > bounds.minX { x = bounds.minX; y += rowH + spacing; rowH = 0 }
            s.place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(sz))
            x += sz.width + spacing
            rowH = max(rowH, sz.height)
        }
    }
}

struct ExamCreated: Decodable { let examId: Int; let jobId: Int? }


/// A bullet line that renders mathematics when present, keeping the bullet aligned.
struct BulletRow: View {
    let text: String
    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Text("•").font(Theme.body).foregroundStyle(Theme.ink3).padding(.top, hasMath ? 1 : 0)
            if hasMath {
                RichText(markdown: text, ui: true)
            } else {
                Text(text).font(Theme.body).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
    private var hasMath: Bool { text.contains("$") || text.contains("\\(") }
}


/// What the grounded review checked and changed: terminology verdicts with evidence, corrections, reference sources.
struct ReviewSection: View {
    let review: JSONValue
    let moduleId: Int
    let reload: () async -> Void
    @Environment(\.api) private var api
    @State private var showValid = false
    @State private var rechecking = false

    var body: some View {
        let terms = review["terminology"]?.array ?? []
        let problems = terms.filter { ["incorrect", "uncertain_translation", "unverified"].contains($0["status"]?.string ?? "")
            || ($0["status"]?.string == "unusual" && ($0["reason"]?.string ?? "").contains("compound")) }
        let fine = terms.filter { $0["status"]?.string == "valid"
            || ($0["status"]?.string == "unusual" && !($0["reason"]?.string ?? "").contains("compound")) }
        let corrections = review["corrections"]?.array ?? []
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Mit Quellen abgeglichen").font(Theme.title(16))
                Spacer()
                if let at = review["at"]?.string { Text(Fmt.relative(at)).font(Theme.caption).foregroundStyle(Theme.ink3) }
                Button(rechecking ? "Wird geprüft…" : "Erneut prüfen") { recheck() }.controlSize(.small).disabled(rechecking)
            }
            Text(summary(terms: terms, corrections: corrections.count))
                .font(Theme.caption).foregroundStyle(Theme.ink2)
            if !problems.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(Array(problems.enumerated()), id: \.offset) { _, t in termRow(t) }
                }
            }
            if !corrections.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    SectionLabel(text: "Inhaltliche Korrekturen")
                    ForEach(Array(corrections.enumerated()), id: \.offset) { _, c in
                        VStack(alignment: .leading, spacing: 2) {
                            (Text(c["original"]?.string ?? "").strikethrough().foregroundColor(Theme.ink3) + Text("  →  ") + Text(c["corrected"]?.string ?? "").foregroundColor(Theme.ink))
                                .font(Theme.body)
                            Text(c["reason"]?.string ?? "").font(Theme.caption).foregroundStyle(Theme.ink2)
                            if let u = c["source"]?["url"]?.string, let url = URL(string: u) {
                                AtlasLink(c["source"]?["title"]?.string ?? u, destination: url).font(Theme.caption)
                            }
                        }
                    }
                }
            }
            let suggestions = review["suggestions"]?.array ?? []
            if !suggestions.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    SectionLabel(text: "Vorgeschlagen, nicht übernommen")
                    Text("Die Prüfung hat diese Änderungen vorgeschlagen, aber kein Referenzartikel enthält die neue Formulierung – der Text blieb daher unverändert. Prüfe sie selbst.")
                        .font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true)
                    ForEach(Array(suggestions.enumerated()), id: \.offset) { _, c in
                        VStack(alignment: .leading, spacing: 2) {
                            (Text(c["original"]?.string ?? "") + Text("  →  ") + Text(c["corrected"]?.string ?? "").italic())
                                .font(Theme.caption).foregroundStyle(Theme.ink2)
                            Text(c["reason"]?.string ?? "").font(.system(size: 10.5)).foregroundStyle(Theme.ink3)
                        }
                    }
                }
            }
            if !fine.isEmpty {
                DisclosureGroup(isExpanded: $showValid) {
                    VStack(alignment: .leading, spacing: 6) { ForEach(Array(fine.enumerated()), id: \.offset) { _, t in termRow(t) } }.padding(.top, 4)
                } label: {
                    Text("\(fine.count) \(fine.count == 1 ? "Begriff" : "Begriffe") bestätigt").font(Theme.caption).foregroundStyle(Theme.ink2)
                }
            }
            let srcs = review["sources"]?.array ?? []
            if !srcs.isEmpty {
                HStack(spacing: 6) {
                    Text("Referenzartikel:").font(Theme.caption).foregroundStyle(Theme.ink3)
                    ForEach(Array(srcs.prefix(5).enumerated()), id: \.offset) { _, s in
                        if let u = s["url"]?.string, let url = URL(string: u) { AtlasLink(s["title"]?.string ?? "", destination: url).font(Theme.caption) }
                    }
                }
            }
        }
        .padding(14)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius))
        .overlay(RoundedRectangle(cornerRadius: Theme.radius).strokeBorder(Theme.separator, lineWidth: 0.5))
    }

    private func summary(terms: [JSONValue], corrections: Int) -> String {
        if terms.isEmpty {
            return corrections == 0 ? "Keine Abweichungen von den Referenzartikeln gefunden." : "\(corrections) \(corrections == 1 ? "Korrektur" : "Korrekturen") übernommen."
        }
        let fixed = terms.filter { $0["status"]?.string == "incorrect" && $0["suggestion"]?.string != nil }.count
        return "\(terms.count) Fachbegriffe geprüft an IATE, Wikidata, dem TUM-Katalog, dem DWDS-Korpus und deutscher Fachliteratur"
            + (fixed > 0 ? " · \(fixed) korrigiert" : "") + (corrections > 0 ? " · \(corrections) inhaltliche \(corrections == 1 ? "Korrektur" : "Korrekturen")" : "") + "."
    }

    @ViewBuilder
    private func termRow(_ t: JSONValue) -> some View {
        let status = t["status"]?.string ?? ""
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 6) {
                Tag(text: label(status, reason: t["reason"]?.string ?? ""), color: color(status))
                if status == "incorrect", let s = t["suggestion"]?.string {
                    (Text(t["term"]?.string ?? "").strikethrough().foregroundColor(Theme.ink3) + Text("  →  ") + Text(s).bold())
                        .font(Theme.body)
                } else {
                    Text(t["term"]?.string ?? "").font(Theme.body.weight(.medium))
                }
                if let en = t["english"]?.string, !en.isEmpty { Text("(\(en))").font(Theme.caption).foregroundStyle(Theme.ink3) }
            }
            if let r = t["reason"]?.string, status != "valid" { Text(r).font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true) }
            let ev = (t["suggestion_evidence"]?.strings ?? []).isEmpty ? (t["evidence"]?.strings ?? []) : (t["suggestion_evidence"]?.strings ?? [])
            if !ev.isEmpty { Text(ev.joined(separator: " · ")).font(.system(size: 10.5)).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true) }
            HStack(spacing: 8) {
                ForEach(Array((t["sources"]?.array ?? []).enumerated()), id: \.offset) { _, s in
                    if let u = s["url"]?.string, let url = URL(string: u) { AtlasLink(s["title"]?.string ?? "", destination: url).font(.system(size: 10.5)) }
                }
            }
        }
    }

    private func label(_ s: String, reason: String) -> String {
        if s == "unusual" { return reason.contains("compound") ? "Ungewöhnliche Zusammensetzung" : "Selten, aber belegt" }
        return ["valid": "Gültig", "incorrect": "Korrigiert", "uncertain_translation": "Unsichere Übersetzung",
                "unverified": "Nicht verifiziert"][s] ?? s
    }

    private func color(_ s: String) -> Color {
        ["valid": Theme.good, "unusual": Theme.info, "incorrect": Theme.bad, "uncertain_translation": Theme.caution, "unverified": Theme.caution][s] ?? Theme.ink2
    }

    private func recheck() {
        guard let api else { return }
        rechecking = true
        Task {
            defer { rechecking = false }
            if let r: JobRef = try? await api.post("modules/\(moduleId)/review") {
                _ = try? await api.waitForJob(r.jobId)
                await reload()
            }
        }
    }
}


/// Problem always visible; solution revealed on request (rich text cannot live inside a button label).
struct WorkedExampleView: View {
    let example: WorkedExample
    @State private var open = false
    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            RichText(markdown: "**Durchgerechnetes Beispiel.** " + example.problem, ui: true)
            Button(open ? "Lösung verbergen" : "Lösung zeigen") { withAnimation(.easeOut(duration: 0.15)) { open.toggle() } }
                .buttonStyle(.atlasLink).font(Theme.caption)
            if open { RichText(markdown: example.solution, ui: true) }
        }
    }
}
