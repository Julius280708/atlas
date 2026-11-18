import SwiftUI

struct ExamSummary: Decodable, Identifiable, Hashable {
    let id: Int
    let kind: String
    let title: String
    let status: String
    let createdAt: String
    let gradedAt: String?
    let overall: Double?
    let questionCount: Int
}
struct ExamList: Decodable { let exams: [ExamSummary]; let kinds: [String: String] }

struct ExamQuestion: Decodable, Identifiable, Hashable {
    struct Answer: Decodable, Hashable {
        let response: String?
        let confidence: Int?
        let score: Double?
        let scores: JSONValue?
        let feedback: String?
        let misconceptions: [String]?
    }
    let id: Int
    let position: Int
    let qtype: String
    let prompt: String
    let options: [String]
    let conceptName: String?
    let conceptId: Int?
    let difficulty: String?
    let sourceRef: JSONValue?
    let rubric: JSONValue?
    let correctOption: Int?
    let answer: Answer?
}

struct ExamDetail: Decodable {
    let id: Int
    let kind: String
    let title: String
    let status: String
    let programmeId: Int?
    let moduleId: Int?
    let noteId: Int?
    let result: JSONValue?
    let questions: [ExamQuestion]
    let job: Job?
}

struct ExamsView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var list: ExamList?
    @State private var selected: String? = "revision"
    @State private var showNew = false

    var body: some View {
        HStack(spacing: 0) {
            VStack(spacing: 0) {
                List {
                    Section {
                        Label("Revision", systemImage: "arrow.triangle.2.circlepath").selectableRow(selected: selected == "revision") { selected = "revision" }
                    }
                    Section("Examinations") {
                        ForEach(list?.exams ?? []) { e in
                            VStack(alignment: .leading, spacing: 2) {
                                Text(e.title).font(Theme.body).lineLimit(2)
                                HStack(spacing: 4) {
                                    Text(Fmt.day(e.createdAt)).font(Theme.caption).foregroundStyle(Theme.ink3)
                                    switch e.status {
                                    case "graded": Text("· \(Fmt.percent(e.overall))").font(Theme.caption).foregroundStyle(scoreColor(e.overall ?? 0))
                                    case "open": Text("· in progress").font(Theme.caption).foregroundStyle(Theme.accent)
                                    case "generating": Text("· preparing").font(Theme.caption).foregroundStyle(Theme.ink3)
                                    case "failed": Text("· failed").font(Theme.caption).foregroundStyle(Theme.bad)
                                    default: Text("· \(e.status)").font(Theme.caption).foregroundStyle(Theme.ink3)
                                    }
                                }
                            }
                            .selectableRow(selected: selected == "exam-\(e.id)") { selected = "exam-\(e.id)" }
                            .contextMenu {
                                Button("Delete", role: .destructive) { Task { try? await api?.delete("exams/\(e.id)"); await load() } }
                            }
                        }
                    }
                }
                .listStyle(.sidebar).scrollContentBackground(.hidden)
            }
            .frame(width: 260).background(Theme.surfaceSunken.opacity(0.5))
            Divider()
            Group {
                if selected == "revision" {
                    RevisionView(onExam: { id in Task { await load(); selected = "exam-\(id)" } })
                } else if let s = selected, s.hasPrefix("exam-"), let id = Int(s.dropFirst(5)) {
                    ExamTaking(examId: id, onChange: { Task { await load() } }, onOpen: { nid in Task { await load(); selected = "exam-\(nid)" } })
                        .id(id)
                } else {
                    EmptyState(symbol: "checklist", title: "Examinations", message: "Choose an examination or start a new one.")
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(Theme.canvas)
        .toolbar {
            ToolbarItem { Button { showNew = true } label: { Label("New Examination", systemImage: "plus") } }
        }
        .sheet(isPresented: $showNew) {
            NewExamSheet { id in showNew = false; Task { await load(); selected = "exam-\(id)" } }
        }
        .task {
            await load()
            consumeRoute()
        }
        .onChange(of: model.route) { Task { await load(); consumeRoute() } }
    }

    private func load() async { list = try? await api?.get("exams") }

    private func consumeRoute() {
        switch model.route {
        case .exam(let id): selected = "exam-\(id)"; model.route = nil
        case .review: selected = "revision"; model.route = nil
        default: break
        }
    }
}

// MARK: - New exam

struct NewExamSheet: View {
    var onCreated: (Int) -> Void
    @Environment(\.api) private var api
    @Environment(\.dismiss) private var dismiss
    @State private var kind = "quick"
    @State private var scope = "programme"
    @State private var programmes: [ProgrammeSummary] = []
    @State private var programmeId: Int?
    @State private var modules: [Module] = []
    @State private var moduleId: Int?
    @State private var notes: [NoteSummary] = []
    @State private var noteId: Int?
    @State private var error: String?
    @State private var working = false

    private let kinds: [(String, String, String)] = [
        ("quick", "Quick test", "5 questions, about 10 minutes"),
        ("chapter", "Chapter examination", "8 questions on one module"),
        ("subject", "Complete subject examination", "12 questions across the programme"),
        ("university", "University-level examination", "derivations, open problems, application"),
        ("difficult", "Difficult examination", "hard questions, mostly open"),
        ("revision", "Revision examination", "concepts due for review"),
    ]

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("New Examination").font(Theme.title(20))
            Picker("Type", selection: $kind) {
                ForEach(kinds, id: \.0) { k in Text("\(k.1) — \(k.2)").tag(k.0) }
            }
            if kind != "revision" {
                Picker("Based on", selection: $scope) {
                    Text("A learning programme").tag("programme")
                    Text("A module").tag("module")
                    Text("A note in my notebook").tag("note")
                }
                .pickerStyle(.radioGroup)
                if scope == "programme" || scope == "module" {
                    Picker("Programme", selection: $programmeId) {
                        Text("Choose…").tag(Int?.none)
                        ForEach(programmes) { Text($0.title).tag(Optional($0.id)) }
                    }
                    .onChange(of: programmeId) { Task { await loadModules() } }
                }
                if scope == "module" {
                    Picker("Module", selection: $moduleId) {
                        Text("Choose…").tag(Int?.none)
                        ForEach(modules.filter { $0.status != "pending" }) { Text("\($0.position). \($0.title)").tag(Optional($0.id)) }
                    }
                }
                if scope == "note" {
                    Picker("Note", selection: $noteId) {
                        Text("Choose…").tag(Int?.none)
                        ForEach(notes) { Text($0.title).tag(Optional($0.id)) }
                    }
                }
            }
            Text("Questions are written by the local model from your material, and each one shows the note page or module it is based on.")
                .font(Theme.caption).foregroundStyle(Theme.ink3)
            if let error { ErrorBanner(message: error) }
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction)
                Button(working ? "Preparing…" : "Create") { create() }.keyboardShortcut(.defaultAction).disabled(!valid || working)
            }
        }
        .padding(22).frame(width: 520)
        .task {
            programmes = (try? await api?.get("programmes")) ?? []
            notes = (try? await api?.get("notes")) ?? []
        }
    }

    private var valid: Bool {
        if kind == "revision" { return true }
        switch scope {
        case "programme": return programmeId != nil
        case "module": return moduleId != nil
        default: return noteId != nil
        }
    }

    private func loadModules() async {
        guard let pid = programmeId, let p: Programme = try? await api?.get("programmes/\(pid)") else { modules = []; return }
        modules = p.modules
    }

    private func create() {
        guard let api else { return }
        var body: [String: Any] = ["kind": scope == "module" && kind == "quick" ? "quick" : kind]
        if kind != "revision" {
            switch scope {
            case "programme": body["programme_id"] = programmeId!
            case "module": body["module_id"] = moduleId!
            default: body["note_id"] = noteId!
            }
        }
        working = true
        Task {
            defer { working = false }
            do {
                let r: ExamCreated = try await api.post("exams", body)
                onCreated(r.examId)
            } catch { self.error = error.localizedDescription }
        }
    }
}

// MARK: - Taking an exam

struct ExamTaking: View {
    let examId: Int
    var onChange: () -> Void
    var onOpen: (Int) -> Void
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var exam: ExamDetail?
    @State private var responses: [Int: String] = [:]
    @State private var confidence: [Int: Int] = [:]
    @State private var job: Job?
    @State private var error: String?

    var body: some View {
        Page(maxWidth: 780) {
            if let e = exam {
                Text(e.kind.uppercased()).font(Theme.eyebrow).kerning(0.6).foregroundStyle(Theme.accent).padding(.bottom, 4)
                Text(e.title).font(Theme.display(26)).padding(.bottom, 14)
                if let job { JobProgress(job: job, fallback: "Working…").padding(.bottom, 16) }
                if let error { ErrorBanner(message: error).padding(.bottom, 12) }
                if e.status == "graded" {
                    ExamResults(exam: e, onPractice: practice)
                } else if e.status == "failed" {
                    ErrorBanner(message: "No grounded questions could be generated from this material.")
                } else if e.status == "open" || e.status == "submitted" {
                    Text("Answer in your own words. Rate how sure you are — ATLAS uses this to check whether your confidence matches your knowledge.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2).padding(.bottom, 16)
                    ForEach(e.questions) { q in questionView(q).padding(.bottom, 28) }
                    HStack {
                        Text("\(answeredCount) of \(e.questions.count) answered").font(Theme.caption).foregroundStyle(Theme.ink2)
                        Spacer()
                        Button("Submit for Evaluation") { submit() }
                            .buttonStyle(.borderedProminent).disabled(job != nil || e.status != "open")
                    }
                }
            } else {
                ProgressView().padding(40)
            }
        }
        .task { await load() }
    }

    private var answeredCount: Int { responses.values.filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }.count }

    @ViewBuilder
    private func questionView(_ q: ExamQuestion) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                Text("Question \(q.position + 1)").font(Theme.heading)
                Tag(text: typeLabel(q.qtype))
                if let d = q.difficulty { Tag(text: d.capitalized, color: difficultyColor(d == "easy" ? "foundation" : d == "hard" ? "advanced" : "intermediate")) }
                if let c = q.conceptName, !c.isEmpty { Tag(text: c, color: Theme.info) }
                Spacer()
            }
            RichText(markdown: q.prompt)
            if q.qtype == "mcq" {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(Array(q.options.enumerated()), id: \.offset) { i, opt in
                        // (a WebKit view inside a Button label is not drawn, so the row handles the tap itself)
                        HStack(alignment: .top, spacing: 10) {
                            Image(systemName: responses[q.id] == String(i) ? "largecircle.fill.circle" : "circle")
                                .foregroundStyle(responses[q.id] == String(i) ? Theme.accent : Theme.ink3).padding(.top, 2)
                            OptionText(text: opt)
                        }
                        .padding(.vertical, 3).padding(.horizontal, 6)
                        .background(responses[q.id] == String(i) ? Theme.accentSoft : .clear, in: RoundedRectangle(cornerRadius: 6))
                        .contentShape(Rectangle())
                        .onTapGesture { responses[q.id] = String(i); save(q) }
                        .accessibilityAddTraits(.isButton)
                        .accessibilityLabel(opt)
                    }
                }
            } else {
                TextEditor(text: Binding(get: { responses[q.id] ?? "" }, set: { responses[q.id] = $0 }))
                    .font(.system(size: 13.5))
                    .scrollContentBackground(.hidden)
                    .padding(8)
                    .frame(minHeight: q.qtype == "math" || q.qtype == "open" ? 140 : 100)
                    .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Theme.separator, lineWidth: 0.5))
                    .onChange(of: responses[q.id]) { debounceSave(q) }
                Text("Use $…$ for mathematics, e.g. $E = mc^2$.").font(.system(size: 10)).foregroundStyle(Theme.ink3)
            }
            HStack {
                Text("How sure are you?").font(Theme.caption).foregroundStyle(Theme.ink2)
                Picker("", selection: Binding(get: { confidence[q.id] ?? 0 }, set: { confidence[q.id] = $0; save(q) })) {
                    Text("–").tag(0); Text("Guessing").tag(1); Text("Unsure").tag(2); Text("Fairly sure").tag(3); Text("Certain").tag(4)
                }
                .pickerStyle(.segmented).labelsHidden().frame(width: 380)
                Spacer()
                sourceLink(q)
            }
        }
    }

    @ViewBuilder
    private func sourceLink(_ q: ExamQuestion) -> some View {
        if let ref = q.sourceRef {
            if let nid = ref["note_id"]?.int {
                let page = ref["page_no"]?.int.map { ", p. \($0)" } ?? ""
                Button("Based on: \(ref["note_title"]?.string ?? "your note")\(page)") { model.open(.notebook, .note(nid)) }
                    .buttonStyle(.atlasLink).font(Theme.caption)
            } else if let m = ref["module_title"]?.string {
                Text("Based on: module “\(m)”\(ref["concept"]?.string.map { " — \($0)" } ?? "")").font(Theme.caption).foregroundStyle(Theme.ink3)
            }
        }
    }

    private func typeLabel(_ t: String) -> String {
        ["mcq": "Multiple choice", "open": "Open question", "definition": "Definition", "math": "Mathematical exercise",
         "explain": "Explain in your own words", "compare": "Compare", "apply": "Apply"][t] ?? t
    }

    private func load() async {
        guard let api else { return }
        do {
            let e: ExamDetail = try await api.get("exams/\(examId)")
            exam = e
            for q in e.questions {
                if responses[q.id] == nil, let a = q.answer?.response { responses[q.id] = a }
                if confidence[q.id] == nil, let c = q.answer?.confidence { confidence[q.id] = c }
            }
            if let j = e.job, j.status == "running" {
                job = j
                _ = try? await api.waitForJob(j.id) { job = $0 }
                job = nil
                await load()
                onChange()
            }
        } catch { self.error = error.localizedDescription }
    }

    @State private var saveTasks: [Int: Task<Void, Never>] = [:]

    private func debounceSave(_ q: ExamQuestion) {
        saveTasks[q.id]?.cancel()
        saveTasks[q.id] = Task {
            try? await Task.sleep(nanoseconds: 600_000_000)
            if !Task.isCancelled { save(q) }
        }
    }

    private func save(_ q: ExamQuestion) {
        var body: [String: Any] = ["response": responses[q.id] ?? ""]
        if let c = confidence[q.id], c > 0 { body["confidence"] = c }
        Task { _ = try? await api?.put("exams/\(examId)/answers/\(q.id)", body, as: OK.self) }
    }

    private func submit() {
        guard let api, let e = exam else { return }
        let unanswered = e.questions.count - answeredCount
        if unanswered > 0 {
            let a = NSAlert()
            a.messageText = "\(unanswered) question\(unanswered == 1 ? " is" : "s are") unanswered."
            a.informativeText = "Unanswered questions count as zero."
            a.addButton(withTitle: "Submit Anyway"); a.addButton(withTitle: "Keep Working")
            guard a.runModal() == .alertFirstButtonReturn else { return }
        }
        Task {
            for q in e.questions { save(q) }
            try? await Task.sleep(nanoseconds: 300_000_000)
            do {
                let r: JobRef = try await api.post("exams/\(examId)/submit")
                _ = try await api.waitForJob(r.jobId) { job = $0 }
                job = nil
                await load()
                onChange()
            } catch { job = nil; self.error = error.localizedDescription }
        }
    }

    private func practice() {
        Task {
            do {
                let r: ExamCreated = try await api!.post("exams/\(examId)/practice")
                onOpen(r.examId)
            } catch { self.error = error.localizedDescription }
        }
    }
}

// MARK: - Results

struct ExamResults: View {
    let exam: ExamDetail
    var onPractice: () -> Void
    @Environment(AppModel.self) private var model
    @Environment(\.api) private var api

    var body: some View {
        let r = exam.result
        VStack(alignment: .leading, spacing: 20) {
            Panel {
                VStack(alignment: .leading, spacing: 14) {
                    HStack(alignment: .firstTextBaseline, spacing: 14) {
                        Text(Fmt.percent(r?["overall"]?.double)).font(.system(size: 40, design: .serif)).foregroundStyle(scoreColor(r?["overall"]?.double ?? 0))
                        VStack(alignment: .leading) {
                            Text("\(r?["answered"]?.int ?? 0) of \(r?["total"]?.int ?? 0) answered").font(Theme.body)
                            if let p = r?["placement"]?.string { Text("Placement: \(p)").font(Theme.caption).foregroundStyle(Theme.ink2) }
                        }
                        Spacer()
                    }
                    if let dims = r?["dimensions"]?.object, !dims.isEmpty {
                        HStack(spacing: 16) {
                            ForEach(["accuracy", "completeness", "reasoning", "understanding", "application"], id: \.self) { d in
                                if let v = dims[d]?.double {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(d.capitalized).font(Theme.caption).foregroundStyle(Theme.ink2)
                                        ProgressView(value: v).frame(width: 100).tint(scoreColor(v))
                                        Text(Fmt.percent(v)).font(Theme.caption.monospacedDigit())
                                    }
                                }
                            }
                        }
                    }
                    if let c = r?["calibration"]?.double {
                        Text(c > 0.15 ? "You were more confident than your answers justified — slow down on the concepts below."
                             : c < -0.15 ? "You know more than you think: your answers were better than your confidence."
                             : "Your confidence matched your performance well.")
                            .font(Theme.caption).foregroundStyle(Theme.ink2)
                    }
                    HStack {
                        Button("Practise Weak Areas") { onPractice() }.buttonStyle(.borderedProminent)
                        if r?["struggling"]?.bool == true, let mid = exam.moduleId {
                            Button("Get Extra Help for This Module") {
                                Task { _ = try? await api?.post("modules/\(mid)/support", as: JobRef.self) }
                                if let pid = exam.programmeId { model.open(.learning, .programme(pid)) }
                            }
                        }
                        Button("Discuss with the Professor") {
                            let weak = (r?["weaknesses"]?.strings ?? []).joined(separator: ", ")
                            model.open(.professor, .tutor(session: nil, programme: exam.programmeId, module: exam.moduleId,
                                                           concept: "I just took “\(exam.title)” and struggled with: \(weak.isEmpty ? "some questions" : weak). Help me understand these better."))
                        }
                    }
                    .controlSize(.small)
                }
            }
            if let cs = r?["concepts"]?.array, !cs.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text("By concept").font(Theme.title(16))
                    ForEach(Array(cs.enumerated()), id: \.offset) { _, c in
                        HStack {
                            MasteryDot(level: c["mastery"]?["level"]?.string ?? "unassessed")
                            Text(c["name"]?.string ?? "").font(Theme.body)
                            Spacer()
                            Text(Fmt.percent(c["score"]?.double)).font(Theme.body.monospacedDigit()).foregroundStyle(scoreColor(c["score"]?.double ?? 0))
                            Text(c["mastery"]?["level"]?.string?.capitalized ?? "").font(Theme.caption).foregroundStyle(Theme.ink3).frame(width: 90, alignment: .trailing)
                        }
                    }
                    Text("Mastery combines all evidence over time (exams, explanations, revision) — not just this result.")
                        .font(Theme.caption).foregroundStyle(Theme.ink3)
                }
            }
            Text("Answers and feedback").font(Theme.title(16))
            ForEach(exam.questions) { q in feedback(q) }
        }
    }

    private func feedback(_ q: ExamQuestion) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Question \(q.position + 1)").font(Theme.heading)
                if let c = q.conceptName { Tag(text: c, color: Theme.info) }
                Spacer()
                Text(Fmt.percent(q.answer?.score)).font(Theme.body.weight(.semibold).monospacedDigit()).foregroundStyle(scoreColor(q.answer?.score ?? 0))
            }
            RichText(markdown: q.prompt, ui: true)
            if q.qtype == "mcq" {
                ForEach(Array(q.options.enumerated()), id: \.offset) { i, opt in
                    HStack(alignment: .top) {
                        Image(systemName: i == q.correctOption ? "checkmark.circle.fill" : (q.answer?.response == String(i) ? "xmark.circle.fill" : "circle"))
                            .foregroundStyle(i == q.correctOption ? Theme.good : (q.answer?.response == String(i) ? Theme.bad : Theme.ink3))
                        OptionText(text: opt)
                    }
                }
            } else {
                VStack(alignment: .leading, spacing: 3) {
                    Text("YOUR ANSWER").font(Theme.eyebrow).foregroundStyle(Theme.ink3)
                    RichText(markdown: (q.answer?.response).flatMap { $0.isEmpty ? nil : $0 } ?? "*No answer*", ui: true)
                }
            }
            if let f = q.answer?.feedback {
                VStack(alignment: .leading, spacing: 3) {
                    Text("FEEDBACK").font(Theme.eyebrow).foregroundStyle(Theme.accent)
                    RichText(markdown: f, ui: true)
                }
            }
            if let m = q.answer?.misconceptions, !m.isEmpty {
                Text("Misconception: " + m.joined(separator: "; ")).font(Theme.caption).foregroundStyle(Theme.bad)
            }
            if let miss = q.answer?.scores?["missing"]?.strings, !miss.isEmpty {
                Text("Missing: " + miss.joined(separator: "; ")).font(Theme.caption).foregroundStyle(Theme.caution)
            }
            if q.qtype != "mcq", let model_ = q.rubric?["model_answer"]?.string, !model_.isEmpty {
                DisclosureGroup("Model answer") { RichText(markdown: model_, ui: true).padding(.top, 4) }.font(Theme.caption)
            }
        }
        .padding(14)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius))
        .overlay(RoundedRectangle(cornerRadius: Theme.radius).strokeBorder(Theme.separator, lineWidth: 0.5))
    }
}

// MARK: - Revision

struct RevisionView: View {
    var onExam: (Int) -> Void
    @Environment(\.api) private var api
    @State private var due: [DueCard] = []
    @State private var upcoming: [DueCard] = []
    @State private var forecast: [ForecastDay] = []
    @State private var stats: JSONValue?
    @State private var index = 0
    @State private var revealed = false
    @State private var lastResult: String?
    @State private var creating = false

    var body: some View {
        Page(maxWidth: 760) {
            Text("Revision").font(Theme.display(28)).padding(.bottom, 4)
            Text("Spaced repetition (FSRS-5) schedules each concept just before you would forget it. Intervals adapt to your actual recall and examination results.")
                .font(Theme.body).foregroundStyle(Theme.ink2).padding(.bottom, 20)
            if forecast.contains(where: { $0.count > 0 }) { forecastChart.padding(.bottom, 24) }
            if due.isEmpty {
                Panel {
                    VStack(alignment: .leading, spacing: 6) {
                        Text("Nothing is due right now.").font(Theme.body.weight(.medium))
                        if let next = upcoming.first {
                            Text("Next review: \(next.name), \(Fmt.relative(next.due)).").font(Theme.caption).foregroundStyle(Theme.ink2)
                        } else {
                            Text("Concepts enter revision when you complete a module, explain a concept or answer examination questions.")
                                .font(Theme.caption).foregroundStyle(Theme.ink2)
                        }
                    }
                }
            } else {
                HStack {
                    Text("\(due.count) concept\(due.count == 1 ? "" : "s") due").font(Theme.title(17))
                    Spacer()
                    Button(creating ? "Preparing…" : "Revision Examination") { revisionExam() }.disabled(creating)
                }
                .padding(.bottom, 10)
                if index < due.count { card(due[index]) } else {
                    Panel { Text("Session complete. \(lastResult ?? "")").font(Theme.body) }
                }
            }
        }
        .task { await load() }
    }

    private var forecastChart: some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionLabel(text: "Next 14 days")
            let days = Array(forecast.prefix(14))
            let maxC = max(1, days.map(\.count).max() ?? 1)
            HStack(alignment: .bottom, spacing: 6) {
                ForEach(days, id: \.date) { d in
                    VStack(spacing: 3) {
                        Text(d.count > 0 ? "\(d.count)" : "").font(.system(size: 9).monospacedDigit()).foregroundStyle(Theme.ink3)
                        RoundedRectangle(cornerRadius: 2)
                            .fill(d.date == forecast.first?.date ? Theme.accent : Theme.ink3.opacity(0.35))
                            .frame(width: 26, height: max(2, CGFloat(d.count) / CGFloat(maxC) * 70))
                        Text(String(Fmt.date(d.date)?.formatted(.dateTime.weekday(.narrow)) ?? "")).font(.system(size: 9)).foregroundStyle(Theme.ink3)
                    }
                }
            }
            .frame(height: 100, alignment: .bottom)
        }
    }

    private func card(_ c: DueCard) -> some View {
        Panel(padding: 22) {
            VStack(alignment: .leading, spacing: 14) {
                HStack {
                    Text(c.programmeTitle ?? c.subject ?? "").font(Theme.caption).foregroundStyle(Theme.ink3)
                    Spacer()
                    Text("\(index + 1) / \(due.count)").font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink3)
                }
                Text(c.name).font(Theme.title(22))
                Text("Recall what this concept means, why it holds, and one example — before revealing.")
                    .font(Theme.caption).foregroundStyle(Theme.ink2)
                if revealed {
                    if let d = c.description { RichText(markdown: d) }
                    HStack(spacing: 8) {
                        rate("Forgot", 1, Theme.bad)
                        rate("Hard", 2, Theme.caution)
                        rate("Good", 3, Theme.good)
                        rate("Easy", 4, Theme.info)
                    }
                } else {
                    Button("Reveal") { revealed = true }.buttonStyle(.borderedProminent).keyboardShortcut(.space, modifiers: [])
                }
            }
        }
    }

    private func rate(_ label: String, _ r: Int, _ color: Color) -> some View {
        Button(label) {
            Task {
                struct R: Decodable { let intervalDays: Int }
                if let res: R = try? await api?.post("revision/rate", ["concept_id": due[index].conceptId, "rating": r]) {
                    lastResult = "Next review of “\(due[index].name)” in \(res.intervalDays) day\(res.intervalDays == 1 ? "" : "s")."
                }
                revealed = false
                index += 1
                if index >= due.count { await load() }
            }
        }
        .keyboardShortcut(KeyEquivalent(Character(String(r))), modifiers: [])
        .tint(color)
    }

    private func load() async {
        guard let api else { return }
        due = (try? await api.get("revision/due")) ?? []
        upcoming = (try? await api.get("revision/due", query: ["horizon_days": "60"])) ?? []
        struct F: Decodable { let forecast: [ForecastDay]; let stats: JSONValue }
        if let f: F = try? await api.get("revision/forecast", query: ["days": "30"]) { forecast = f.forecast; stats = f.stats }
        index = 0
    }

    private func revisionExam() {
        guard let api else { return }
        creating = true
        Task {
            defer { creating = false }
            if let r: ExamCreated = try? await api.post("exams", ["kind": "revision", "concept_ids": due.prefix(8).map(\.conceptId)]) {
                onExam(r.examId)
            }
        }
    }
}


/// Answer option text: native text unless it contains mathematics.
struct OptionText: View {
    let text: String
    var body: some View {
        if text.contains("$") || text.contains("\\(") {
            RichText(markdown: text, ui: true)
        } else {
            Text(text).font(Theme.body).foregroundStyle(Theme.ink).frame(maxWidth: .infinity, alignment: .leading)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}
