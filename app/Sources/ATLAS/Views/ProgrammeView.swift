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
                EmptyState(symbol: "exclamationmark.triangle", title: "Could not load programme", message: error)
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
                    } label: { Label("Ask the Professor", systemImage: "bubble.left.and.text.bubble.right") }
                    .help("Open a tutoring session for this module")
                    Menu {
                        if p.depth == "foundation" {
                            Button("Extend to Intermediate") { extend("intermediate") }
                        }
                        if p.depth != "advanced" {
                            Button("Extend to Advanced") { extend("advanced") }
                        }
                        if p.modules.contains(where: { $0.status == "pending" }) && job == nil {
                            Button("Resume Writing Modules") { resume() }
                        }
                    } label: { Label("More", systemImage: "ellipsis.circle") }
                }
            }
        }
        .task { await load() }
    }

    // MARK: outline column

    private func outline(_ p: Programme) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 2) {
                Button { selected = nil } label: {
                    VStack(alignment: .leading, spacing: 6) {
                        if let c = p.category { Text(c.uppercased()).font(Theme.eyebrow).kerning(0.5).foregroundStyle(Theme.accent) }
                        Text(p.title).font(Theme.title(18)).foregroundStyle(Theme.ink).multilineTextAlignment(.leading)
                        ProgressView(value: p.progress.fraction).tint(Theme.accent)
                        Text("\(p.progress.modulesDone) of \(p.progress.modulesTotal) modules · \(Fmt.hours(p.progress.hoursTotal)) total")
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
                    ProgressLine(label: job.message ?? "Working…", value: job.progress)
                        .font(Theme.caption)
                        .padding(.horizontal, 12).padding(.bottom, 8)
                }

                ForEach(p.modules) { m in
                    Button { selected = m.id } label: {
                        HStack(alignment: .top, spacing: 10) {
                            statusIcon(m.status).frame(width: 16).padding(.top, 2)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Module \(m.position)").font(Theme.caption).foregroundStyle(Theme.ink3)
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
            if let c = p.category { Text(c.uppercased()).font(Theme.eyebrow).kerning(0.6).foregroundStyle(Theme.accent).padding(.bottom, 6) }
            Text(p.title).font(Theme.display(30)).padding(.bottom, 10)
            HStack(spacing: 6) {
                Tag(text: p.depth.capitalized, color: difficultyColor(p.depth))
                Tag(text: "\(p.modules.count) modules")
                Tag(text: Fmt.hours(p.progress.hoursTotal) + " of study")
                Tag(text: p.language == "de" ? "Deutsch" : "English")
            }
            .padding(.bottom, 16)
            if let s = p.summary { Text(s).font(Theme.reading).foregroundStyle(Theme.ink).lineSpacing(4).padding(.bottom, 8) }
            if let g = p.goal, g != p.subject {
                Text("Your request: “\(g)”").font(Theme.caption).foregroundStyle(Theme.ink3).padding(.bottom, 20)
            }
            if p.status == "generating" && p.modules.isEmpty {
                ProgressLine(label: job?.message ?? "Designing the programme outline…", value: job?.progress).padding(.vertical, 20)
            }
            if let next = p.modules.first(where: { $0.id == p.currentModuleId }) ?? p.modules.first(where: { $0.status != "completed" && $0.status != "skipped" }) {
                Panel {
                    HStack {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(next.status == "in_progress" ? "Continue where you left off" : "Up next").font(Theme.caption).foregroundStyle(Theme.ink3)
                            Text("Module \(next.position): \(next.title)").font(Theme.title(16))
                            if let s = next.summary { Text(s).font(Theme.caption).foregroundStyle(Theme.ink2) }
                        }
                        Spacer()
                        Button(next.status == "in_progress" ? "Continue" : "Begin") { selected = next.id }
                            .buttonStyle(.borderedProminent)
                            .disabled(next.status == "pending")
                    }
                }
                .padding(.bottom, 24)
            }
            SectionLabel(text: "Curriculum").padding(.bottom, 8)
            VStack(alignment: .leading, spacing: 0) {
                ForEach(p.modules) { m in
                    Button { selected = m.id } label: {
                        HStack(alignment: .firstTextBaseline, spacing: 16) {
                            Text(String(format: "%02d", m.position)).font(.system(size: 20, weight: .light, design: .serif))
                                .foregroundStyle(Theme.ink3).monospacedDigit().frame(width: 30, alignment: .leading)
                            VStack(alignment: .leading, spacing: 3) {
                                HStack {
                                    Text(m.title).font(Theme.body.weight(.semibold)).foregroundStyle(Theme.ink)
                                    if let d = m.depth { Tag(text: d.capitalized, color: difficultyColor(d)) }
                                }
                                if let s = m.summary { Text(s).font(Theme.caption).foregroundStyle(Theme.ink2).multilineTextAlignment(.leading) }
                                if !m.concepts.isEmpty {
                                    Text(m.concepts.map(\.name).joined(separator: " · ")).font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1)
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
            Text("MODULE \(module.position)").font(Theme.eyebrow).kerning(0.6).foregroundStyle(Theme.accent).padding(.bottom, 6)
            Text(module.title).font(Theme.display(28)).padding(.bottom, 8)
            if let s = module.summary { Text(s).font(Theme.reading).foregroundStyle(Theme.ink2).padding(.bottom, 14) }
            HStack(spacing: 8) {
                if let d = module.depth { Tag(text: d.capitalized, color: difficultyColor(d)) }
                if let h = module.estimatedHours { Tag(text: "≈ " + Fmt.hours(h)) }
                Spacer()
                statusControls
            }
            .padding(.bottom, 24)

            if module.status == "pending" {
                ProgressLine(label: "This module is still being written…").padding(.vertical, 20)
            } else {
                content
            }
        }
    }

    @ViewBuilder
    private var statusControls: some View {
        switch module.status {
        case "completed":
            Label("Completed", systemImage: "checkmark.circle.fill").foregroundStyle(Theme.good).font(Theme.body)
            Button("Reopen") { setStatus("in_progress") }.controlSize(.small)
        case "skipped":
            Label("Skipped after placement", systemImage: "arrow.uturn.forward").foregroundStyle(Theme.ink2).font(Theme.body)
            Button("Reopen") { setStatus("in_progress") }.controlSize(.small)
        case "pending":
            EmptyView()
        default:
            Button("Already Know This? Take Placement Test") { startExam(kind: "placement") }
                .controlSize(.small)
                .help("Pass the placement test to skip this module")
            if module.status == "available" {
                Button("Start Module") { setStatus("in_progress") }.buttonStyle(.borderedProminent).controlSize(.small)
            } else {
                Button("Mark Complete") { setStatus("completed") }.buttonStyle(.borderedProminent).controlSize(.small)
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        block("Learning objectives") {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(module.objectives, id: \.self) { o in bullet(o) }
            }
        }
        if !module.prerequisites.isEmpty {
            block("Prerequisite knowledge") {
                if module.prerequisites.contains(where: { $0.count > 40 }) {
                    VStack(alignment: .leading, spacing: 6) { ForEach(module.prerequisites, id: \.self) { bullet($0) } }
                } else {
                    FlowTags(items: module.prerequisites)
                }
            }
        }
        block("Key concepts") {
            VStack(spacing: 0) {
                ForEach(module.concepts) { c in
                    ConceptRow(concept: c, programmeId: programme.id, moduleId: module.id)
                    if c.id != module.concepts.last?.id { Divider() }
                }
            }
        }
        block("Reading assignments") {
            VStack(alignment: .leading, spacing: 10) {
                ForEach(module.readings, id: \.self) { r in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(r.topic).font(Theme.body.weight(.medium))
                        Text(r.focus).font(Theme.caption).foregroundStyle(Theme.ink2)
                    }
                }
                Text("Matching chapters in verified books and lecture notes are listed under Resources below.")
                    .font(Theme.caption).foregroundStyle(Theme.ink3)
            }
        }
        ResourcesSection(programmeId: programme.id, moduleId: module.id, subject: "\(programme.subject): \(module.title)")
            .padding(.bottom, 26)
        block("Exercises") {
            VStack(alignment: .leading, spacing: 12) {
                ForEach(Array(module.exercises.enumerated()), id: \.offset) { i, e in
                    HStack(alignment: .top, spacing: 10) {
                        Text("\(i + 1).").font(Theme.body.weight(.semibold)).foregroundStyle(Theme.ink3)
                        VStack(alignment: .leading, spacing: 4) {
                            RichText(markdown: e.prompt, ui: true)
                            HStack(spacing: 6) {
                                if let k = e.kind { Tag(text: k.capitalized) }
                                if let d = e.difficulty { Tag(text: d.capitalized, color: difficultyColor(d)) }
                                Spacer()
                                Button("Work Through with Professor") {
                                    model.open(.professor, .tutor(session: nil, programme: programme.id, module: module.id,
                                                                  concept: "Help me work through this exercise without giving away the answer immediately:\n\n\(e.prompt)"))
                                }
                                .buttonStyle(.link).font(Theme.caption)
                            }
                        }
                    }
                }
            }
        }
        if !module.applications.isEmpty {
            block("Practical applications") {
                VStack(alignment: .leading, spacing: 6) { ForEach(module.applications, id: \.self) { bullet($0) } }
            }
        }
        block("Comprehension check") {
            VStack(alignment: .leading, spacing: 8) {
                ForEach(module.checkQuestions, id: \.self) { q in bullet(q) }
                HStack {
                    Button("Take Module Test") { startExam(kind: "chapter") }.buttonStyle(.borderedProminent).controlSize(.small)
                    Button("Explain a Concept (Feynman)") {
                        model.open(.professor, .feynman(concept: module.concepts.first?.name ?? module.title, programme: programme.id))
                    }
                    .controlSize(.small)
                }
                .padding(.top, 4)
            }
        }
        block("Revision schedule") {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(module.revisionPlan, id: \.offsetDays) { r in
                    HStack {
                        Text(r.date.map { Fmt.day($0) } ?? "+\(r.offsetDays) day\(r.offsetDays == 1 ? "" : "s")")
                            .font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink2).frame(width: 110, alignment: .leading)
                        Text(r.label).font(Theme.body)
                    }
                }
                Text(module.completedAt == nil ? "Revision begins once you complete the module. Intervals adapt to your results (FSRS)." :
                        "Dates are the planned schedule; actual reviews adapt to your recall (FSRS).")
                    .font(Theme.caption).foregroundStyle(Theme.ink3)
            }
        }
        block("Need more help?") {
            VStack(alignment: .leading, spacing: 10) {
                if let sup = module.supplementary {
                    ForEach(sup, id: \.round) { s in
                        VStack(alignment: .leading, spacing: 8) {
                            Text("Supplementary material \(s.round) · focus: \(s.focus.joined(separator: ", "))").font(Theme.caption).foregroundStyle(Theme.ink3)
                            RichText(markdown: s.explanation)
                            ForEach(s.workedExamples, id: \.self) { ex in
                                DisclosureGroup {
                                    RichText(markdown: ex.solution, ui: true).padding(.top, 4)
                                } label: {
                                    RichText(markdown: "**Worked example.** " + ex.problem, ui: true)
                                }
                            }
                            ForEach(s.exercises, id: \.self) { ex in
                                VStack(alignment: .leading, spacing: 2) {
                                    RichText(markdown: ex.prompt, ui: true)
                                    DisclosureGroup("Hint") { Text(ex.hint).font(Theme.caption).foregroundStyle(Theme.ink2) }.font(Theme.caption)
                                }
                            }
                        }
                        Divider()
                    }
                }
                HStack {
                    Text(module.supportLevel == 0 ? "If this module feels difficult, ATLAS writes extra explanations and graded exercises aimed at your weakest concepts."
                         : "Still difficult? Ask for another explanation from a different angle.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2)
                    Spacer()
                    Button(supportJob ? "Writing…" : (module.supportLevel == 0 ? "I'm Struggling" : "Explain Differently")) { requestSupport() }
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
            Text(concept.mastery?.label ?? "Not assessed").font(Theme.caption).foregroundStyle(Theme.ink3)
            Menu {
                Button("Explain This") { model.open(.professor, .tutor(session: nil, programme: programmeId, module: moduleId, concept: "Explain \(concept.name).")) }
                Button("Explain It Myself (Feynman)") { model.open(.professor, .feynman(concept: concept.name, programme: programmeId)) }
                if let id = concept.conceptId {
                    Button("Show in Knowledge Graph") { model.open(.graph, .concept(id)) }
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
            .help(level.capitalized)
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
