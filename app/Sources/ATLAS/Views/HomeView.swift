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
        "I want to understand quantum mechanics.",
        "Teach me economics from the beginning.",
        "Find interesting subjects I should learn.",
        "Ich möchte die Geschichte des Römischen Reiches verstehen.",
        "Teach me how semiconductor manufacturing works.",
    ]

    var body: some View {
        Page {
            VStack(alignment: .leading, spacing: 6) {
                Text(greeting).font(Theme.display(34)).foregroundStyle(Theme.ink)
                Text("What would you like to understand?").font(Theme.title(20)).foregroundStyle(Theme.ink2)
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
                    header("Continue learning").padding(.top, 40)
                    continueList(data)
                }
                header("Your progress").padding(.top, 36)
                stats(data.stats)

                HStack(alignment: .firstTextBaseline) {
                    header("Today's discoveries")
                    Spacer()
                    Button("More in Discover") { model.open(.discover) }.buttonStyle(.atlasLink).font(Theme.caption)
                }
                .padding(.top, 36)
                discoveries(data)

                if !data.revision.isEmpty {
                    HStack(alignment: .firstTextBaseline) {
                        header("Scheduled revision")
                        Spacer()
                        Button("Start Revision") { model.open(.exams, .review) }
                            .buttonStyle(.borderedProminent).controlSize(.small)
                    }
                    .padding(.top, 36)
                    revision(data)
                }
            } else {
                ProgressLine(label: "Loading…").padding(.top, 40)
            }
        }
        .task { await load() }
    }

    private var greeting: String {
        let h = Calendar.current.component(.hour, from: Date())
        switch h {
        case 5..<12: return "Good morning."
        case 12..<18: return "Good afternoon."
        default: return "Good evening."
        }
    }

    private var askField: some View {
        HStack(spacing: 10) {
            Image(systemName: "text.magnifyingglass").foregroundStyle(Theme.ink3).font(.system(size: 15))
            TextField("A subject, a question, or “surprise me”", text: $query, axis: .vertical)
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
                                Text("Preparing curriculum…").font(Theme.caption).foregroundStyle(Theme.ink2)
                            } else if let m = p.currentModule {
                                Text("Module \(m.position) · \(m.title)").font(Theme.caption).foregroundStyle(Theme.ink2)
                            } else {
                                Text("Completed").font(Theme.caption).foregroundStyle(Theme.good)
                            }
                        }
                        Spacer()
                        VStack(alignment: .trailing, spacing: 4) {
                            ProgressView(value: p.progress.fraction).frame(width: 110).tint(Theme.accent)
                            Text("\(p.progress.modulesDone) of \(p.progress.modulesTotal) modules")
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
            stat("\(s.subjects)", "Subjects studied")
            stat(s.learningHours < 10 ? String(format: "%.1f", s.learningHours) : "\(Int(s.learningHours))", "Learning hours")
            stat("\(s.assessments)", "Assessments")
            stat("\(s.mastered)", "Concepts mastered")
            stat("\(s.needsRevision)", "Need revision", highlight: s.needsRevision > 0)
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
                        Text("No discoveries yet today.").font(Theme.body.weight(.medium))
                        Text("ATLAS picks a few subjects across fields you haven't explored, each checked against a real source.")
                            .font(Theme.caption).foregroundStyle(Theme.ink2)
                    }
                    Spacer()
                    if loadingDiscoveries {
                        ProgressView().controlSize(.small)
                    } else {
                        Button("Find Discoveries") { Task { await generateDiscoveries() } }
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
                        Text("Recall ≈ \(Fmt.percent(r))").font(Theme.caption).foregroundStyle(r < 0.8 ? Theme.caution : Theme.ink2)
                    }
                    Text((c.overdueDays ?? 0) > 0 ? "Due" : Fmt.relative(c.due)).font(Theme.caption).foregroundStyle(Theme.ink3)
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
        working = "Understanding your request…"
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
                if let c = item.category { Text(c.uppercased()).font(Theme.eyebrow).kerning(0.5).foregroundStyle(Theme.accent) }
                Spacer()
                if let d = item.difficulty { Tag(text: d.capitalized, color: difficultyColor(d)) }
                if let h = item.estimatedHours { Tag(text: "≈ " + Fmt.hours(h)) }
            }
            Text(item.topic).font(Theme.title(17)).foregroundStyle(Theme.ink).fixedSize(horizontal: false, vertical: true)
            if let intro = item.introduction {
                Text(intro).font(Theme.body).foregroundStyle(Theme.ink2).lineLimit(compact && !expanded ? 3 : nil)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !compact || expanded {
                if let why = item.whyInteresting { labelled("Why it matters", why) }
                if let learn = item.whatYouLearn { labelled("What you would learn", learn) }
                if let apps = item.applications { labelled("Applications", apps) }
            }
            Spacer(minLength: 0)
            HStack {
                if let res = item.startingResource, let url = res["url"]?.string, let u = URL(string: url) {
                    AtlasLink(destination: u) {
                        Label(res["title"]?.string ?? "Starting resource", systemImage: "arrow.up.right.square")
                            .font(Theme.caption).lineLimit(1)
                    }
                    .help("Verified starting resource")
                }
                Spacer()
                if compact {
                    Button(expanded ? "Less" : "More") { withAnimation(.easeOut(duration: 0.15)) { expanded.toggle() } }
                        .buttonStyle(.atlasLink).font(Theme.caption)
                }
                Button(starting ? "Starting…" : "Start Learning") { start() }
                    .controlSize(.small).disabled(starting)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius))
        .overlay(RoundedRectangle(cornerRadius: Theme.radius).strokeBorder(Theme.separator, lineWidth: 0.5))
        .contextMenu {
            Button("Start Learning") { start() }
            Button("Ask the Professor About This") {
                model.open(.professor, .tutor(session: nil, programme: nil, module: nil, concept: "Give me an overview of \(item.topic)."))
            }
            if let id = item.id {
                Divider()
                Button("Not Interested") { Task { try? await api?.post("discoveries/\(id)/dismiss", as: OK.self) } }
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
            var body: [String: Any] = ["subject": item.topic, "goal": "I want to understand \(item.topic).",
                                       "depth": item.difficulty == "advanced" ? "intermediate" : "foundation"]
            if let c = item.category { body["category"] = c }
            if let id = item.id { body["discovery_id"] = id }
            if let r: CreatedProgramme = try? await api.post("programmes", body) {
                model.open(.learning, .programme(r.programmeId))
            }
        }
    }
}
