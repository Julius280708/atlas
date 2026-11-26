import SwiftUI

struct ProfessorView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var sessions: [TutorSession] = []
    @State private var current: TutorSession?
    @State private var feynmanConcept: String?
    @State private var feynmanProgramme: Int?
    @State private var pendingQuestion: String?

    var body: some View {
        HStack(spacing: 0) {
            sessionList.frame(width: 240).background(Theme.surfaceSunken.opacity(0.5))
            Divider()
            if let concept = feynmanConcept {
                FeynmanView(concept: concept, programmeId: feynmanProgramme) { sid in
                    Task { await loadSessions(); await open(sid) }
                }
                .id(concept)
            } else if let s = current {
                ConversationView(session: s, initialQuestion: pendingQuestion) {
                    Task { await loadSessions() }
                }
                .id(s.id)
                .onAppear { pendingQuestion = nil }
            } else {
                EmptyState(symbol: "person.crop.circle.badge.questionmark", title: "Dein Professor ist bereit",
                           message: "Frag alles – von einer ersten Erklärung bis zur vollständigen Herleitung. Der Professor kennt deinen Lehrplan, deine Notizen und deine Schwierigkeiten.",
                           action: ("Neues Gespräch", { Task { await newSession() } }))
            }
        }
        .background(Theme.canvas)
        .task {
            await loadSessions()
            await consumeRoute()
        }
        .onChange(of: model.route) { Task { await consumeRoute() } }
        .onReceive(NotificationCenter.default.publisher(for: .atlasSessionsChanged)) { _ in Task { await loadSessions() } }
    }

    private var sessionList: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text("Gespräche").font(Theme.heading)
                Spacer()
                Button { Task { await newSession() } } label: { Image(systemName: "square.and.pencil") }
                    .buttonStyle(.borderless).help("Neues Gespräch")
            }
            .padding(12)
            Divider()
            List {
                ForEach(sessions) { s in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 4) {
                            if s.mode == "feynman" { Image(systemName: "lightbulb").font(.system(size: 10)).foregroundStyle(Theme.accent) }
                            Text(s.title ?? "Gespräch").font(Theme.body).lineLimit(1)
                        }
                        Text([s.programmeTitle, Fmt.relative(s.updatedAt)].compactMap { $0 }.joined(separator: " · "))
                            .font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1)
                    }
                    .padding(.vertical, 3)
                    .selectableRow(selected: current?.id == s.id && feynmanConcept == nil) { Task { await open(s.id) } }
                    .contextMenu {
                        Button("Löschen", role: .destructive) {
                            Task {
                                try? await api?.delete("tutor/sessions/\(s.id)")
                                if current?.id == s.id { current = nil }
                                await loadSessions()
                            }
                        }
                    }
                }
            }
            .listStyle(.sidebar)
            .scrollContentBackground(.hidden)
        }
    }

    private func consumeRoute() async {
        guard let route = model.route else { return }
        switch route {
        case .tutor(let sid, let pid, let mid, let concept):
            model.route = nil
            feynmanConcept = nil
            if let sid {
                pendingQuestion = concept
                await open(sid)
            } else {
                var body: [String: Any] = [:]
                if let pid { body["programme_id"] = pid }
                if let mid { body["module_id"] = mid }
                if let s: TutorSession = try? await api?.post("tutor/sessions", body) {
                    pendingQuestion = concept
                    current = s
                    await loadSessions()
                }
            }
        case .feynman(let concept, let pid):
            model.route = nil
            current = nil
            feynmanProgramme = pid
            feynmanConcept = concept
        default: break
        }
    }

    private func loadSessions() async {
        sessions = (try? await api?.get("tutor/sessions")) ?? []
    }

    private func open(_ id: Int) async {
        feynmanConcept = nil
        current = try? await api?.get("tutor/sessions/\(id)")
    }

    private func newSession() async {
        feynmanConcept = nil
        if let s: TutorSession = try? await api?.post("tutor/sessions", [:]) {
            current = s
            await loadSessions()
        }
    }
}

// MARK: - Conversation

struct ConversationView: View {
    let session: TutorSession
    var initialQuestion: String?
    var onChange: () -> Void
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var messages: [TutorMessage] = []
    @State private var draft = ""
    @State private var streaming: String?
    @State private var pendingUser: String?
    @State private var historyLoaded = false
    @State private var roomBelow = false                  // once a question was sent: space stays below the answer
    @State private var error: String?
    @State private var task: Task<Void, Never>?
    @State private var waitingFor: String?
    @FocusState private var focused: Bool

    private let actions: [(String, String)] = [
        ("simpler", "Einfacher"), ("advanced", "Anspruchsvoller"), ("derivation", "Herleitung"),
        ("example", "Beispiel"), ("connect", "Mit meinem Wissen verbinden"), ("why", "Warum es wichtig ist"), ("test", "Prüf mich"),
    ]

    var body: some View {
        VStack(spacing: 0) {
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 22) {
                        header
                        ForEach(messages) { m in messageView(m) }
                        if let u = pendingUser { userBlock(u).id("question") }
                        if let s = streaming {
                            if s.isEmpty, let w = waitingFor {
                                Label("Das lokale Modell beendet zuerst eine andere Aufgabe (\(w)). Deine Antwort beginnt direkt danach.", systemImage: "hourglass")
                                    .font(Theme.caption).foregroundStyle(Theme.ink2)
                            }
                            professorBlock(s.isEmpty ? "…" : s, live: true)
                        }
                        if let error { ErrorBanner(message: error) }
                        // while an answer is written: room below it, so the question can be scrolled to the top right
                        // when it is sent (otherwise the scroll only completes later, once the answer is long enough)
                        // (kept after the answer is complete — removing it made a short answer jump)
                        if roomBelow { Color.clear.frame(height: 640) }
                        Color.clear.frame(height: 1).id("bottom")
                    }
                    .frame(maxWidth: 760, alignment: .leading)
                    .padding(.horizontal, 32).padding(.vertical, 24)
                    .frame(maxWidth: .infinity)
                }
                // Scroll once when a question is sent (question at the top, the answer grows below it) — never while
                // the answer is being written, so it can be read at its own pace.
                .onChange(of: pendingUser) {
                    if pendingUser != nil { withAnimation(.easeOut(duration: 0.25)) { proxy.scrollTo("question", anchor: .top) } }
                }
                .onChange(of: historyLoaded) { if historyLoaded, !messages.isEmpty { proxy.scrollTo("bottom", anchor: .bottom) } }
            }
            Divider()
            composer
        }
        .task {
            messages = session.messages ?? []
            historyLoaded = true                              // an existing conversation opens at its end (once)
            if let q = initialQuestion, !q.isEmpty { send(q, action: nil) }
        }
        .onDisappear { task?.cancel() }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(session.title ?? "Gespräch").font(Theme.title(22))
            if let p = session.programmeTitle { Text(p).font(Theme.caption).foregroundStyle(Theme.ink3) }
        }
    }

    @ViewBuilder
    private func messageView(_ m: TutorMessage) -> some View {
        switch m.role {
        case "user": userBlock(m.content)
        case "evaluation": professorBlock(m.content, live: false, label: "Bewertung")
        default: professorBlock(m.content, live: false)
        }
    }

    private func userBlock(_ text: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("DU").font(Theme.eyebrow).foregroundStyle(Theme.ink3)
            Text(text).font(Theme.body).foregroundStyle(Theme.ink).textSelection(.enabled)
                .padding(.leading, 10)
                .overlay(alignment: .leading) { Rectangle().fill(Theme.separator).frame(width: 2) }
        }
    }

    private func professorBlock(_ text: String, live: Bool, label: String = "Professor") -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text(label.uppercased()).font(Theme.eyebrow).foregroundStyle(Theme.accent)
                if live { ProgressView().controlSize(.mini) }
            }
            RichText(markdown: text)
        }
        .contextMenu {
            Button("Kopieren") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(text, forType: .string) }
            Button("Im Notizbuch sichern") { saveToNotebook(text) }
        }
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 8) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 6) {
                    ForEach(actions, id: \.0) { a in
                        Button(a.1) { send(draft, action: a.0) }
                            .controlSize(.small)
                            .disabled(streaming != nil || messages.isEmpty && draft.isEmpty)
                    }
                }
            }
            HStack(alignment: .bottom, spacing: 8) {
                TextField("Stelle eine Frage oder erkläre, was du denkst…", text: $draft, axis: .vertical)
                    .textFieldStyle(.plain)
                    .lineLimit(1...8)
                    .focused($focused)
                    .onSubmit { send(draft, action: nil) }
                    .padding(10)
                    .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                    .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Theme.separator, lineWidth: 0.5))
                if streaming != nil {
                    Button { task?.cancel(); streaming = nil; pendingUser = nil } label: { Image(systemName: "stop.circle.fill").font(.system(size: 22)) }
                        .buttonStyle(.plain).help("Stopp")
                } else {
                    Button { send(draft, action: nil) } label: { Image(systemName: "arrow.up.circle.fill").font(.system(size: 22)) }
                        .buttonStyle(.plain).foregroundStyle(Theme.accent).disabled(draft.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            Text("Läuft lokal auf deinem Mac. Der Professor hat keinen Internetzugang – nutze die Recherche für aktuelle Quellen.")
                .font(.system(size: 10)).foregroundStyle(Theme.ink3)
        }
        .padding(.horizontal, 24).padding(.vertical, 12)
        .frame(maxWidth: 820)
        .frame(maxWidth: .infinity)
        .onAppear { focused = true }
    }

    private func send(_ text: String, action: String?) {
        guard let api, streaming == nil else { return }
        let t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty || action != nil else { return }
        draft = ""
        error = nil
        roomBelow = true
        streaming = ""
        waitingFor = nil
        Task {
            // If no token arrives quickly, say why: the single local model is busy with background work.
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            if streaming == "", let jobs: [Job] = try? await api.get("jobs"),
               let busy = jobs.first(where: { $0.kind != "catalogue_sync" }) {
                waitingFor = busy.message ?? busy.kind.replacingOccurrences(of: "_", with: " ")
            }
        }
        task = Task {
            var body: [String: Any] = ["text": t]
            if let action { body["action"] = action }
            do {
                for try await ev in api.stream("tutor/sessions/\(session.id)/ask", body) {
                    switch ev["type"] as? String {
                    case "start": pendingUser = ev["user_message"] as? String
                    case "delta": streaming = (streaming ?? "") + (ev["text"] as? String ?? "")
                    default: break
                    }
                }
                let s: TutorSession = try await api.get("tutor/sessions/\(session.id)")
                messages = s.messages ?? []
                onChange()
            } catch is CancellationError {
            } catch {
                self.error = (error as? APIError)?.isOllamaDown == true
                    ? "Die lokale KI läuft nicht. Starte Ollama über die Seitenleiste und versuche es erneut." : error.localizedDescription
            }
            streaming = nil
            pendingUser = nil
        }
    }

    private func saveToNotebook(_ text: String) {
        Task {
            var body: [String: Any] = ["title": session.title ?? "Erklärung des Professors", "body": text]
            if let p = session.programmeId { body["programme_id"] = p }
            if (try? await api?.post("notes", body, as: JSONValue.self)) != nil { model.flash("Im Notizbuch gesichert") }
        }
    }
}

// MARK: - Feynman exercise

struct FeynmanView: View {
    let concept: String
    let programmeId: Int?
    var onEvaluated: (Int) -> Void
    @Environment(\.api) private var api
    @State private var explanation = ""
    @State private var rounds: [(String, FeynmanResult)] = []
    @State private var sessionId: Int?
    @State private var working = false
    @State private var error: String?

    var body: some View {
        Page(maxWidth: 760) {
            Text("DIE FEYNMAN-ÜBUNG").font(Theme.eyebrow).kerning(0.6).foregroundStyle(Theme.accent).padding(.bottom, 6)
            Text(concept).font(Theme.display(28)).padding(.bottom, 8)
            Text("Erkläre das Konzept in eigenen Worten, als würdest du es einem klugen Menschen beibringen, der es nie studiert hat. Sag, was es ist, warum es funktioniert und wie es mit anderen Ideen zusammenhängt. Klare Sprache schlägt Fachjargon – Fachbegriffe zählen nur, wenn du sie erklärst.")
                .font(Theme.body).foregroundStyle(Theme.ink2).padding(.bottom, 20)

            ForEach(Array(rounds.enumerated()), id: \.offset) { i, r in
                VStack(alignment: .leading, spacing: 10) {
                    Text("RUNDE \(i + 1) · DEINE ERKLÄRUNG").font(Theme.eyebrow).foregroundStyle(Theme.ink3)
                    Text(r.0).font(Theme.body).foregroundStyle(Theme.ink2).textSelection(.enabled)
                    EvaluationCard(result: r.1)
                }
                .padding(.bottom, 24)
            }

            Text(rounds.isEmpty ? "Deine Erklärung" : "Beantworte die Nachfragen oder verbessere deine Erklärung")
                .font(Theme.heading).padding(.bottom, 6)
            TextEditor(text: $explanation)
                .font(.system(size: 14))
                .scrollContentBackground(.hidden)
                .padding(8)
                .frame(minHeight: 180)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Theme.separator, lineWidth: 0.5))
            HStack {
                Text("\(explanation.split(whereSeparator: \.isWhitespace).count) Wörter").font(Theme.caption).foregroundStyle(Theme.ink3)
                Spacer()
                if working { ProgressLine(label: "Dein Verständnis wird bewertet…") }
                Button("Bewerten") { evaluate() }
                    .buttonStyle(.borderedProminent)
                    .disabled(working || explanation.split(whereSeparator: \.isWhitespace).count < 5)
                    .keyboardShortcut(.return, modifiers: .command)
            }
            .padding(.top, 8)
            if let error { ErrorBanner(message: error).padding(.top, 10) }
        }
    }

    private func evaluate() {
        guard let api else { return }
        working = true
        error = nil
        let text = explanation
        Task {
            defer { working = false }
            var body: [String: Any] = ["concept": concept, "explanation": text]
            if let programmeId { body["programme_id"] = programmeId }
            if let sessionId { body["session_id"] = sessionId }
            do {
                let r: FeynmanResult = try await api.post("tutor/feynman", body)
                rounds.append((text, r))
                sessionId = r.sessionId
                explanation = ""
                onEvaluatedOnce(r.sessionId)
            } catch {
                self.error = error.localizedDescription
            }
        }
    }

    private func onEvaluatedOnce(_ sid: Int) {
        if rounds.count == 1 { onEvaluatedNoNavigate(sid) }
    }

    private func onEvaluatedNoNavigate(_ sid: Int) {
        // Refresh the conversation list without leaving the exercise.
        NotificationCenter.default.post(name: .atlasSessionsChanged, object: nil)
    }
}

extension Notification.Name {
    static let atlasSessionsChanged = Notification.Name("atlasSessionsChanged")
}

struct EvaluationCard: View {
    let result: FeynmanResult
    var body: some View {
        Panel {
            VStack(alignment: .leading, spacing: 14) {
                HStack(alignment: .firstTextBaseline) {
                    Text(Fmt.percent(result.overall)).font(.system(size: 28, design: .serif)).foregroundStyle(scoreColor(result.overall))
                    Text(result.verdict).font(Theme.body.weight(.medium))
                    Spacer()
                    Text("Konzept: \(result.mastery.label)").font(Theme.caption).foregroundStyle(Theme.ink2)
                }
                HStack(spacing: 18) {
                    dim("Genauigkeit", result.scores.accuracy)
                    dim("Verständnis", result.scores.understanding)
                    dim("Vollständigkeit", result.scores.completeness)
                    dim("Logik", result.scores.logic)
                }
                RichText(markdown: result.feedback, ui: true)
                list("Was richtig war", result.correctPoints, Theme.good)
                list("Fehler", result.errors, Theme.bad)
                list("Fehlvorstellungen", result.misconceptions, Theme.bad)
                list("Fehlende Zusammenhänge", result.missingRelationships, Theme.caution)
                list("Unerklärte Fachbegriffe", result.jargonWithoutExplanation, Theme.caution)
                list("Nachfragen", result.followUpQuestions, Theme.accent)
            }
        }
    }

    private func dim(_ name: String, _ v: Double) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(name).font(Theme.caption).foregroundStyle(Theme.ink2)
            ProgressView(value: v).frame(width: 110).tint(scoreColor(v))
        }
    }

    @ViewBuilder
    private func list(_ title: String, _ items: [String], _ color: Color) -> some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                Text(title.uppercased()).font(Theme.eyebrow).foregroundStyle(color)
                ForEach(items, id: \.self) { i in
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text("•").foregroundStyle(Theme.ink3)
                        if i.contains("$") { RichText(markdown: i, ui: true) } else { Text(i).font(Theme.body).fixedSize(horizontal: false, vertical: true) }
                    }
                }
            }
        }
    }
}

func scoreColor(_ v: Double) -> Color {
    v >= 0.8 ? Theme.good : v >= 0.55 ? Theme.caution : Theme.bad
}
