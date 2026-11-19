import SwiftUI

struct HomeView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var data: HomeData?
    @State private var query = ""
    @State private var working: String?
    @State private var error: String?
    @State private var loadingDiscoveries = false
    @FocusState private var focused: Bool

    private let examples = [
        "Ich möchte die Quantenmechanik verstehen.",
        "Bring mir Volkswirtschaftslehre von Grund auf bei.",
        "Finde interessante Themen, die ich lernen sollte.",
        "Ich möchte die Geschichte des Römischen Reiches verstehen.",
        "Erkläre mir, wie Halbleiterfertigung funktioniert.",
    ]

    var body: some View {
        Page {
            VStack(alignment: .leading, spacing: 6) {
                Text(greeting).font(Theme.display(34)).foregroundStyle(Theme.ink)
                Text("Was möchtest du verstehen?").font(Theme.title(20)).foregroundStyle(Theme.ink2)
            }
            .padding(.top, 24)

            askField.padding(.top, 22)
            if let working { ProgressLine(label: working).padding(.top, 12) }
            if let error { ErrorBanner(message: error).padding(.top, 12) }

            HStack(spacing: 14) {
                ForEach(examples.prefix(3), id: \.self) { ex in
                    Button(ex) { query = ex; submit() }
                        .buttonStyle(.atlasQuietLink)
                        .font(Theme.caption)
                        .foregroundStyle(Theme.ink2)
                }
            }
            .padding(.top, 10)

            if let data {
                if !data.continue.isEmpty {
                    header("Weiterlernen").padding(.top, 40)
                    continueList(data)
                }
                header("Dein Fortschritt").padding(.top, 36)
                stats(data.stats)

                HStack(alignment: .firstTextBaseline) {
                    header("Entdeckungen des Tages")
                    Spacer()
                    Button("Mehr unter Entdecken") { model.open(.discover) }.buttonStyle(.atlasLink).font(Theme.caption)
                }
                .padding(.top, 36)
                discoveries(data)

                if !data.revision.isEmpty {
                    HStack(alignment: .firstTextBaseline) {
                        header("Geplante Wiederholung")
                        Spacer()
                        Button("Wiederholung starten") { model.open(.exams, .review) }
                            .buttonStyle(.borderedProminent).controlSize(.small)
                    }
                    .padding(.top, 36)
                    revision(data)
                }
            } else {
                ProgressLine(label: "Lädt…").padding(.top, 40)
            }
        }
        .task { await load() }
    }

    private var greeting: String {
        let h = Calendar.current.component(.hour, from: Date())
        switch h {
        case 5..<12: return "Guten Morgen."
        case 12..<18: return "Guten Tag."
        default: return "Guten Abend."
        }
    }

    private var askField: some View {
        HStack(spacing: 10) {
            Image(systemName: "text.magnifyingglass").foregroundStyle(Theme.ink3).font(.system(size: 15))
            TextField("Ein Thema, eine Frage oder „überrasche mich“", text: $query, axis: .vertical)
                .textFieldStyle(.plain)
                .font(.system(size: 16))
                .lineLimit(1...4)
                .focused($focused)
                .onSubmit(submit)
            if !query.isEmpty {
                Button(action: submit) {
                    Image(systemName: "arrow.up.circle.fill").font(.system(size: 22)).foregroundStyle(Theme.accent)
                }
                .buttonStyle(.plain)
                .keyboardShortcut(.return, modifiers: .command)
                .disabled(working != nil)
            }
        }
        .padding(.horizontal, 16).padding(.vertical, 14)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 10, style: .continuous)
            .strokeBorder(focused ? Theme.accent.opacity(0.6) : Theme.separator, lineWidth: focused ? 1 : 0.5))
        .onAppear { focused = true }
    }

    private func header(_ t: String) -> some View {
        Text(t).font(Theme.title(17)).foregroundStyle(Theme.ink).padding(.bottom, 10)
    }

    private func continueList(_ d: HomeData) -> some View {
        Panel(padding: 0) {
            ForEach(Array(d.continue.enumerated()), id: \.element.id) { i, p in
                Button { model.open(.learning, .programme(p.id)) } label: {
                    HStack(spacing: 14) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(p.title).font(Theme.body.weight(.semibold)).foregroundStyle(Theme.ink)
                            if p.status == "generating" {
                                Text("Lehrplan wird vorbereitet…").font(Theme.caption).foregroundStyle(Theme.ink2)
                            } else if let m = p.currentModule {
                                Text("Modul \(m.position) · \(m.title)").font(Theme.caption).foregroundStyle(Theme.ink2)
                            } else {
                                Text("Abgeschlossen").font(Theme.caption).foregroundStyle(Theme.good)
                            }
                        }
                        Spacer()
                        VStack(alignment: .trailing, spacing: 4) {
                            ProgressView(value: p.progress.fraction).frame(width: 110).tint(Theme.accent)
                            Text("\(p.progress.modulesDone) von \(p.progress.modulesTotal) Modulen")
                                .font(Theme.caption).foregroundStyle(Theme.ink3).monospacedDigit()
                        }
                        Image(systemName: "chevron.right").font(.system(size: 11, weight: .semibold)).foregroundStyle(Theme.ink3)
                    }
                    .padding(.horizontal, 16).padding(.vertical, 12)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                if i < d.continue.count - 1 { Divider().padding(.leading, 16) }
            }
        }
    }

    private func stats(_ s: HomeStats) -> some View {
        HStack(spacing: 0) {
            stat("\(s.subjects)", "Studierte Fächer")
            stat(s.learningHours < 10 ? String(format: "%.1f", locale: Fmt.locale, s.learningHours) : "\(Int(s.learningHours))", "Lernstunden")
            stat("\(s.assessments)", "Bewertungen")
            stat("\(s.mastered)", "Beherrschte Konzepte")
            stat("\(s.needsRevision)", "Zu wiederholen", highlight: s.needsRevision > 0)
        }
        .padding(.vertical, 14)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius))
        .overlay(RoundedRectangle(cornerRadius: Theme.radius).strokeBorder(Theme.separator, lineWidth: 0.5))
    }

    private func stat(_ value: String, _ label: String, highlight: Bool = false) -> some View {
        VStack(spacing: 3) {
            Text(value).font(.system(size: 26, weight: .regular, design: .serif)).monospacedDigit()
                .foregroundStyle(highlight ? Theme.accent : Theme.ink)
            Text(label).font(Theme.caption).foregroundStyle(Theme.ink2)
        }
        .frame(maxWidth: .infinity)
    }

    @ViewBuilder
    private func discoveries(_ d: HomeData) -> some View {
        if d.discoveries.isEmpty {
            Panel {
                HStack {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Heute noch keine Entdeckungen.").font(Theme.body.weight(.medium))
                        Text("ATLAS wählt einige Themen aus Fachgebieten, die du noch nicht kennst – jedes an einer echten Quelle geprüft.")
                            .font(Theme.caption).foregroundStyle(Theme.ink2)
                    }
                    Spacer()
                    if loadingDiscoveries {
                        ProgressView().controlSize(.small)
                    } else {
                        Button("Entdeckungen finden") { Task { await generateDiscoveries() } }
                    }
                }
            }
        } else {
            LazyVGrid(columns: [GridItem(.flexible(), spacing: 12), GridItem(.flexible(), spacing: 12)], spacing: 12) {
                ForEach(d.discoveries.prefix(4), id: \.stableId) { s in
                    DiscoveryCard(item: s, compact: true)
                }
            }
        }
    }

    private func revision(_ d: HomeData) -> some View {
        Panel(padding: 0) {
            ForEach(Array(d.revision.prefix(6).enumerated()), id: \.element.id) { i, c in
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(c.name).font(Theme.body.weight(.medium))
                        Text(c.programmeTitle ?? c.subject ?? "").font(Theme.caption).foregroundStyle(Theme.ink2)
                    }
                    Spacer()
                    if let r = c.retrievability {
                        Text("Erinnerung ≈ \(Fmt.percent(r))").font(Theme.caption).foregroundStyle(r < 0.8 ? Theme.caution : Theme.ink2)
                    }
                    Text((c.overdueDays ?? 0) > 0 ? "Fällig" : Fmt.relative(c.due)).font(Theme.caption).foregroundStyle(Theme.ink3)
                }
                .padding(.horizontal, 16).padding(.vertical, 9)
                if i < min(d.revision.count, 6) - 1 { Divider().padding(.leading, 16) }
            }
        }
    }

    // MARK: actions

    private func load() async {
        guard let api else { return }
        do { data = try await api.get("home") } catch { self.error = error.localizedDescription }
    }

    private func generateDiscoveries() async {
        guard let api else { return }
        loadingDiscoveries = true
        defer { loadingDiscoveries = false }
        do {
            let ref: JobRef = try await api.post("discoveries/daily", [:])
            _ = try await api.waitForJob(ref.jobId)
            await load()
        } catch { self.error = error.localizedDescription }
    }

    private func submit() {
        let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, let api, working == nil else { return }
        working = "Deine Anfrage wird verstanden…"
        error = nil
        Task {
            defer { working = nil }
            do {
                let r: IntentResult = try await api.post("intent", ["text": text])
                switch r.action {
                case "programme":
                    if let pid = r.programmeId { model.open(.learning, .programme(pid)) }
                case "discover":
                    model.open(.discover, .research(r.query ?? text))
                default:
                    model.open(.professor, .tutor(session: r.sessionId, programme: nil, module: nil, concept: r.question ?? text))
                }
            } catch {
                self.error = error.localizedDescription
            }
        }
    }
}

/// A discovery suggestion. Used on Home (compact) and in Discover.
struct DiscoveryCard: View {
    let item: Discovery
    var compact = false
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var starting = false
    @State private var expanded = false

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 6) {
                if let rl = item.relevanceLabel {
                    Tag(text: rl, color: item.relevance == "sehr_hoch" ? Theme.good : item.relevance == "hoch" ? Theme.accent : Theme.ink2)
                        .help(relevanceHelp)
                } else if let c = item.category {
                    Text(Fmt.category(c).uppercased()).font(Theme.eyebrow).kerning(0.5).foregroundStyle(Theme.accent)
                }
                if let r = item.relationLabel { Tag(text: r) }
                Spacer()
                if let d = item.difficulty { Tag(text: Fmt.de(d), color: difficultyColor(d)) }
                if let h = item.estimatedHours, h > 0 { Tag(text: "≈ " + Fmt.hours(h)) }
            }
            VStack(alignment: .leading, spacing: 1) {
                Text(item.topic).font(Theme.title(17)).foregroundStyle(Theme.ink).fixedSize(horizontal: false, vertical: true)
                if let en = item.topicEn, !en.isEmpty, en.lowercased() != item.topic.lowercased() {
                    Text(en).font(Theme.caption).foregroundStyle(Theme.ink3)
                }
            }
            // the category reason is assembled from measured and verified facts; the model's own sentence is marked as such
            if let g = item.assessment?["groupReason"]?.string { labelled("Warum in dieser Kategorie", g) }
            if let why = item.whyInteresting, !why.isEmpty {
                labelled(item.relevance != nil ? "Einschätzung (KI)" : "Warum es sich lohnt", why)
            }
            if let intro = item.introduction, !intro.isEmpty, (!compact || expanded) {
                VStack(alignment: .leading, spacing: 2) {
                    Label("KI-Erläuterung", systemImage: "sparkles").font(Theme.eyebrow).foregroundStyle(Theme.ink3)
                        .help("Vom lokalen Modell geschrieben – nicht aus einer Quelle übernommen.")
                    Text(intro).font(Theme.body).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                }
            }
            if !compact || expanded {
                if let learn = item.whatYouLearn, !learn.isEmpty { labelled("Was du lernen würdest", learn) }
                if let apps = item.applications, !apps.isEmpty { labelled("Anwendungen", apps) }
            }
            sourcesList
            Spacer(minLength: 0)
            HStack {
                Spacer()
                if compact {
                    Button(expanded ? "Weniger" : "Mehr") { withAnimation(.easeOut(duration: 0.15)) { expanded.toggle() } }
                        .buttonStyle(.atlasLink).font(Theme.caption)
                }
                Button(starting ? "Startet…" : "Lernen beginnen") { start() }
                    .controlSize(.small).disabled(starting)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius))
        .overlay(RoundedRectangle(cornerRadius: Theme.radius).strokeBorder(Theme.separator, lineWidth: 0.5))
        .contextMenu {
            Button("Lernen beginnen") { start() }
            Button("Den Professor dazu fragen") {
                model.open(.professor, .tutor(session: nil, programme: nil, module: nil, concept: "Gib mir einen Überblick über \(item.topic)."))
            }
            if let id = item.id {
                Divider()
                Button("Kein Interesse") { Task { try? await api?.post("discoveries/\(id)/dismiss", as: OK.self) } }
            }
        }
    }

    private var relevanceHelp: String {
        var parts: [String] = []
        if let sim = item.assessment?["similarity"]?.double { parts.append("Semantische Nähe zur Suche: \(String(format: "%.2f", sim).replacingOccurrences(of: ".", with: ","))") }
        let c = item.assessment?["criteria"]
        let names = [("direct", "Direkter Bezug"), ("conceptual", "Fachlicher Zusammenhang"), ("academic", "Akademische Relevanz"),
                     ("learningValue", "Lernwert"), ("difficultyFit", "Schwierigkeit")]
        for (k, label) in names { if let v = c?[k]?.string { parts.append("\(label): \(v.replacingOccurrences(of: "_", with: " "))") } }
        return parts.joined(separator: "\n")
    }

    @ViewBuilder
    private var sourcesList: some View {
        let srcs = item.sources?.array ?? (item.startingResource.map { [$0] } ?? [])
        let verified = srcs.filter { $0["title"]?.string != nil }
        if !verified.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                Label("Geprüfte Quellen", systemImage: "checkmark.seal").font(Theme.eyebrow).foregroundStyle(Theme.good)
                ForEach(Array(verified.prefix(compact && !expanded ? 1 : 3).enumerated()), id: \.offset) { _, s in
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Image(systemName: s["kind"]?.string == "book" ? "book.closed" : s["kind"]?.string == "course" ? "graduationcap" : "link")
                            .font(.system(size: 10)).foregroundStyle(Theme.ink3)
                        VStack(alignment: .leading, spacing: 0) {
                            if let u = s["url"]?.string.flatMap(URL.init(string:)) {
                                AtlasLink(destination: u) { Text(s["title"]?.string ?? "").font(Theme.caption).lineLimit(2) }
                            } else {
                                Text(s["title"]?.string ?? "").font(Theme.caption).lineLimit(2)
                            }
                            Text([s["institution"]?.string, s["detail"]?.string].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                                .font(.system(size: 10.5)).foregroundStyle(Theme.ink3).lineLimit(3).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
            }
        }
    }

    private func labelled(_ title: String, _ text: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).font(Theme.eyebrow).foregroundStyle(Theme.ink3)
            Text(text).font(Theme.body).foregroundStyle(Theme.ink).fixedSize(horizontal: false, vertical: true)
        }
    }

    private func start() {
        guard let api else { return }
        starting = true
        Task {
            defer { starting = false }
            var body: [String: Any] = ["subject": item.topic, "goal": "Ich möchte \(item.topic) verstehen.",
                                       "depth": item.difficulty == "advanced" ? "intermediate" : "foundation"]
            if let c = item.category { body["category"] = c }
            if let id = item.id { body["discovery_id"] = id }
            if let r: CreatedProgramme = try? await api.post("programmes", body) {
                model.open(.learning, .programme(r.programmeId))
            }
        }
    }
}
