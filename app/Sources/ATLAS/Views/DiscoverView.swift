import SwiftUI

struct Category: Decodable, Hashable { let name: String; let programmes: Int }

struct DiscoverView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var categories: [Category] = []
    @State private var selectedCategory: String?
    @State private var query = ""
    @State private var results: [Discovery] = []
    @State private var history: [Discovery] = []
    @State private var job: Job?
    @State private var error: String?
    @State private var lastLabel = ""
    @State private var showLegacy = false
    @State private var showSupplementary = false

    private let symbols: [String: String] = [
        "Physics": "atom", "Mathematics": "function", "Computer Science": "cpu", "Artificial Intelligence": "brain",
        "Economics": "chart.line.uptrend.xyaxis", "Politics": "building.columns", "History": "scroll", "Philosophy": "books.vertical",
        "Psychology": "person.crop.circle.badge.questionmark", "Biology": "leaf", "Chemistry": "flask", "Engineering": "gearshape.2",
        "Geography": "globe.europe.africa", "Astronomy": "moon.stars", "Law": "scalemass", "Technology": "desktopcomputer",
        "Literature": "text.book.closed",
    ]

    var body: some View {
        Page(maxWidth: 940) {
            Text("Entdecken").font(Theme.display(28)).padding(.bottom, 4)
            Text("Fachgebiete, die sich lohnen – jede Empfehlung wird vor der Anzeige an einer echten akademischen Quelle geprüft.")
                .font(Theme.body).foregroundStyle(Theme.ink2).padding(.bottom, 20)

            HStack(spacing: 10) {
                HStack {
                    Image(systemName: "magnifyingglass").foregroundStyle(Theme.ink3)
                    TextField("Themen finden zu …", text: $query).textFieldStyle(.plain).onSubmit { run(query: query, category: nil) }
                }
                .padding(.horizontal, 12).padding(.vertical, 9)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Theme.separator, lineWidth: 0.5))
                Button("Überrasche mich") { run(query: nil, category: nil) }
                    .disabled(job != nil)
            }
            .padding(.bottom, 16)

            FlowLayout(spacing: 6) {
                ForEach(categories, id: \.name) { c in
                    Button { run(query: nil, category: c.name) } label: {
                        Label(Fmt.category(c.name), systemImage: symbols[c.name] ?? "circle")
                            .font(Theme.caption)
                            .padding(.horizontal, 10).padding(.vertical, 5)
                            .background(selectedCategory == c.name ? Theme.accentSoft : Theme.surface, in: Capsule())
                            .overlay(Capsule().strokeBorder(Theme.separator, lineWidth: 0.5))
                            .foregroundStyle(selectedCategory == c.name ? Theme.accent : Theme.ink)
                    }
                    .buttonStyle(.plain)
                    .disabled(job != nil)
                }
            }
            .padding(.bottom, 26)

            if let job {
                JobProgress(job: job, fallback: "Suche Themen – das lokale Modell schlägt Kandidaten vor, jeder wird an akademischen Quellen geprüft und nach Relevanz bewertet")
                    .padding(.bottom, 20)
            }
            if let error { ErrorBanner(message: error).padding(.bottom, 16) }

            if !results.isEmpty {
                let main = results.filter { $0.relevance == nil || $0.relevance == "sehr_hoch" || $0.relevance == "hoch" }
                let extra = results.filter { $0.relevance == "ergaenzend" }
                let grouped = results.contains { $0.assessment?["group"]?.string != nil }
                SectionLabel(text: lastLabel).padding(.bottom, 4)
                if results.contains(where: { $0.relevance != nil }) {
                    Text("Jede Empfehlung ist an einer Hochschulveranstaltung oder einem Lehrbuch geprüft. Die Relevanz folgt aus fachlichem Bezug, gemessener semantischer Nähe und Lernwert – Details beim Zeigen auf die Relevanzangabe.")
                        .font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true).padding(.bottom, 10)
                }
                if main.isEmpty {
                    Text("Keine Themen mit hoher Relevanz konnten an einer Quelle geprüft werden.").font(Theme.body).foregroundStyle(Theme.ink2).padding(.bottom, 10)
                } else if grouped {
                    // Direkte Treffer · Fachlich verwandte Themen · Sinnvolle Voraussetzungen (Ergänzende Themen below)
                    ForEach([("direkt", "Direkte Treffer", "Das Thema selbst und seine Teilgebiete."),
                             ("verwandt", "Fachlich verwandte Themen", "Vertiefungen, Anwendungen und Nachbargebiete mit engem fachlichem Bezug."),
                             ("voraussetzung", "Sinnvolle Voraussetzungen", "Grundlagen, die man für das Thema braucht.")], id: \.0) { key, title, sub in
                        let items = main.filter { $0.assessment?["group"]?.string == key }
                        if !items.isEmpty {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("\(title) (\(items.count))").font(Theme.heading)
                                Text(sub).font(Theme.caption).foregroundStyle(Theme.ink3)
                            }
                            .padding(.bottom, 8)
                            grid(items).padding(.bottom, 18)
                        }
                    }
                } else {
                    grid(main).padding(.bottom, 18)
                }
                if !extra.isEmpty {
                    DisclosureGroup(isExpanded: $showSupplementary) {
                        grid(extra).padding(.top, 8)
                    } label: {
                        Text("Ergänzende Themen (\(extra.count))").font(Theme.heading)
                    }
                    .padding(.bottom, 30)
                }
            }
            let past = history.filter { h in !results.contains { $0.id == h.id } }
            let checked = past.filter { $0.relevance != nil }
            let legacy = past.filter { $0.relevance == nil }
            if !checked.isEmpty {
                SectionLabel(text: "Frühere Vorschläge").padding(.bottom, 10)
                grid(Array(checked.prefix(12))).padding(.bottom, 18)
            }
            if !legacy.isEmpty {
                // suggestions from before ATLAS 2.0: kept, but not mixed with relevance-checked ones
                DisclosureGroup(isExpanded: $showLegacy) {
                    Text("Diese Vorschläge stammen aus einer früheren Version und wurden nicht nach den heutigen Kriterien (Relevanz, Quellenprüfung) bewertet.")
                        .font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true).padding(.vertical, 6)
                    grid(Array(legacy.prefix(12)))
                } label: {
                    Text("Ältere Vorschläge (\(legacy.count))").font(Theme.heading)
                }
                .padding(.bottom, 30)
            }
            if results.isEmpty && history.isEmpty && job == nil {
                EmptyState(symbol: "safari", title: "Womit beginnen?",
                           message: "Wähle ein Fachgebiet, suche nach etwas, das dich interessiert, oder lass dich von ATLAS mit Themen überraschen, die du noch nicht kennst.")
                    .frame(height: 260)
            }
        }
        .task {
            await load()
            if case .research(let q) = model.route {
                model.route = nil
                query = q
                run(query: q, category: nil)
            }
        }
    }

    private func grid(_ items: [Discovery]) -> some View {
        LazyVGrid(columns: [GridItem(.flexible(), spacing: 14), GridItem(.flexible(), spacing: 14)], alignment: .leading, spacing: 14) {
            ForEach(items, id: \.stableId) { DiscoveryCard(item: $0) }
        }
    }

    private func load() async {
        guard let api else { return }
        categories = (try? await api.get("discover/categories")) ?? []
        history = (try? await api.get("discover/history")) ?? []
    }

    private func run(query: String?, category: String?) {
        guard let api, job == nil else { return }
        selectedCategory = category
        error = nil
        lastLabel = category.map { "Vorschläge in \(Fmt.category($0))" } ?? query.map { "Passend zu „\($0)“" } ?? "Eine vielfältige Auswahl"
        Task {
            do {
                var body: [String: Any] = ["count": 8]
                if let category { body["category"] = category }
                if let q = query, !q.isEmpty { body["query"] = q }
                let r: JobRef = try await api.post("discover/suggest", body)
                let done = try await api.waitForJob(r.jobId) { j in job = j }
                job = nil
                results = done.result?["suggestions"]?.array.compactMap { v in
                    (try? JSONEncoder().encode(v)).flatMap { try? API.decoder.decode(Discovery.self, from: $0) }
                } ?? []
                if results.isEmpty { error = "Diesmal konnten keine neuen Themen verifiziert werden. Versuche ein anderes Fachgebiet oder eine andere Suche." }
                history = (try? await api.get("discover/history")) ?? []
            } catch {
                job = nil
                self.error = error.localizedDescription
            }
        }
    }
}
