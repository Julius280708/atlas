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

    private let symbols: [String: String] = [
        "Physics": "atom", "Mathematics": "function", "Computer Science": "cpu", "Artificial Intelligence": "brain",
        "Economics": "chart.line.uptrend.xyaxis", "Politics": "building.columns", "History": "scroll", "Philosophy": "books.vertical",
        "Psychology": "person.crop.circle.badge.questionmark", "Biology": "leaf", "Chemistry": "flask", "Engineering": "gearshape.2",
        "Geography": "globe.europe.africa", "Astronomy": "moon.stars", "Law": "scalemass", "Technology": "desktopcomputer",
        "Literature": "text.book.closed",
    ]

    var body: some View {
        Page(maxWidth: 940) {
            Text("Discover").font(Theme.display(28)).padding(.bottom, 4)
            Text("Subjects worth your time, across every field — each one checked against a real source before it is suggested.")
                .font(Theme.body).foregroundStyle(Theme.ink2).padding(.bottom, 20)

            HStack(spacing: 10) {
                HStack {
                    Image(systemName: "magnifyingglass").foregroundStyle(Theme.ink3)
                    TextField("Find subjects related to…", text: $query).textFieldStyle(.plain).onSubmit { run(query: query, category: nil) }
                }
                .padding(.horizontal, 12).padding(.vertical, 9)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Theme.separator, lineWidth: 0.5))
                Button("Surprise Me") { run(query: nil, category: nil) }
                    .disabled(job != nil)
            }
            .padding(.bottom, 16)

            FlowLayout(spacing: 6) {
                ForEach(categories, id: \.name) { c in
                    Button { run(query: nil, category: c.name) } label: {
                        Label(c.name, systemImage: symbols[c.name] ?? "circle")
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
                ProgressLine(label: (job.message ?? "Finding subjects") + " — the local model proposes candidates, then each is verified on Wikipedia.")
                    .padding(.bottom, 20)
            }
            if let error { ErrorBanner(message: error).padding(.bottom, 16) }

            if !results.isEmpty {
                SectionLabel(text: lastLabel).padding(.bottom, 10)
                grid(results).padding(.bottom, 30)
            }
            if !history.isEmpty {
                SectionLabel(text: "Earlier suggestions").padding(.bottom, 10)
                grid(Array(history.filter { h in !results.contains { $0.id == h.id } }.prefix(12)))
            }
            if results.isEmpty && history.isEmpty && job == nil {
                EmptyState(symbol: "safari", title: "Where to begin?",
                           message: "Choose a field, search for something you are curious about, or let ATLAS surprise you with subjects you have not explored.")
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
        lastLabel = category.map { "Suggestions in \($0)" } ?? query.map { "Related to “\($0)”" } ?? "A diverse selection"
        Task {
            do {
                var body: [String: Any] = ["count": 6]
                if let category { body["category"] = category }
                if let q = query, !q.isEmpty { body["query"] = q }
                let r: JobRef = try await api.post("discover/suggest", body)
                let done = try await api.waitForJob(r.jobId) { j in job = j }
                job = nil
                results = done.result?["suggestions"]?.array.compactMap { v in
                    (try? JSONEncoder().encode(v)).flatMap { try? API.decoder.decode(Discovery.self, from: $0) }
                } ?? []
                if results.isEmpty { error = "No new subjects could be verified this time. Try another field or search." }
                history = (try? await api.get("discover/history")) ?? []
            } catch {
                job = nil
                self.error = error.localizedDescription
            }
        }
    }
}
