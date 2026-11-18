import SwiftUI

struct ReportSummary: Decodable, Identifiable, Hashable {
    let id: Int
    let query: String
    let status: String
    let createdAt: String
    let finishedAt: String?
    let error: String?
}

struct ReportSource: Decodable, Hashable {
    struct Finding: Decodable, Hashable { let claim: String; let quote: String; let subQuestion: Int }
    let n: Int
    let title: String
    let url: String?
    let type: String
    let year: Int?
    let authors: String?
    let accessedAt: String?
    let abstractOnly: Bool
    let findings: [Finding]
    let limitations: String?
}

struct ReportDetail: Decodable {
    let id: Int
    let query: String
    let status: String
    let report: String?
    let sources: [ReportSource]
    let error: String?
    let createdAt: String
    let meta: JSONValue?
}

struct ResearchWorkspace: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var reports: [ReportSummary] = []
    @State private var selected: Int?
    @State private var detail: ReportDetail?
    @State private var query = ""
    @State private var job: Job?
    @State private var error: String?
    @State private var showEvidence = false

    var body: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 0) {
                Text("Reports").font(Theme.heading).padding(12)
                Divider()
                List {
                    ForEach(reports) { r in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(r.query).font(Theme.body).lineLimit(2)
                            Text(r.status == "done" ? Fmt.relative(r.finishedAt) : r.status.capitalized)
                                .font(Theme.caption).foregroundStyle(r.status == "failed" ? Theme.bad : Theme.ink3)
                        }
                        .selectableRow(selected: selected == r.id) { selected = r.id }
                        .contextMenu {
                            Button("Delete", role: .destructive) {
                                Task { try? await api?.delete("research/\(r.id)"); if selected == r.id { selected = nil; detail = nil }; await load() }
                            }
                        }
                    }
                }
                .listStyle(.sidebar).scrollContentBackground(.hidden)
            }
            .frame(width: 250)
            .background(Theme.surfaceSunken.opacity(0.5))
            Divider()
            Page(maxWidth: 780) {
                Text("Research").font(Theme.display(26)).padding(.bottom, 4)
                Text("ATLAS searches scholarly databases and the web, reads the accessible documents, and writes a report that cites only what it actually read. Requires an internet connection; all analysis runs locally.")
                    .font(Theme.caption).foregroundStyle(Theme.ink2).padding(.bottom, 14)
                HStack {
                    TextField("e.g. Find the best scientific sources about quantum computing", text: $query, axis: .vertical)
                        .textFieldStyle(.plain).lineLimit(1...3).onSubmit(start)
                        .padding(10)
                        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Theme.separator, lineWidth: 0.5))
                    Button("Research") { start() }.buttonStyle(.borderedProminent).disabled(query.count < 5 || job != nil)
                }
                .padding(.bottom, 16)
                if let job { JobProgress(job: job, fallback: "Working…").padding(.bottom, 16) }
                if let error { ErrorBanner(message: error).padding(.bottom, 16) }
                if let d = detail {
                    report(d)
                } else if reports.isEmpty && job == nil {
                    EmptyState(symbol: "doc.text.magnifyingglass", title: "Ask a research question",
                               message: "A report takes a few minutes: sources are retrieved and read before anything is written.")
                        .frame(height: 260)
                }
            }
        }
        .task { await load() }
        .onChange(of: selected) { Task { await open() } }
    }

    @ViewBuilder
    private func report(_ d: ReportDetail) -> some View {
        Text(d.query).font(Theme.title(20)).padding(.bottom, 4)
        Text(sourceLine(d)).font(Theme.caption).foregroundStyle(Theme.ink3).padding(.bottom, d.sources.count < 3 ? 6 : 14)
        if d.status == "done" && d.sources.count < 3 {
            Label(d.sources.count == 1 ? "Based on a single source — treat the conclusions as tentative and consider rephrasing the question."
                  : "Based on only \(d.sources.count) sources — treat the conclusions as tentative.", systemImage: "exclamationmark.triangle")
                .font(Theme.caption).foregroundStyle(Theme.caution).padding(.bottom, 14)
        }
        if d.status == "failed" {
            ErrorBanner(message: d.error ?? "The research failed.")
        } else if let r = d.report {
            HStack {
                Button("Save to Notebook") { saveToNotebook(d) }.controlSize(.small)
                Button("Copy Markdown") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(r, forType: .string) }.controlSize(.small)
                Toggle("Show extracted evidence", isOn: $showEvidence).toggleStyle(.checkbox).font(Theme.caption)
            }
            .padding(.bottom, 12)
            if showEvidence {
                Panel {
                    VStack(alignment: .leading, spacing: 10) {
                        ForEach(d.sources, id: \.n) { s in
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text("[\(s.n)] \(s.title)").font(Theme.body.weight(.medium))
                                    Tag(text: s.type.capitalized, color: s.type == "peer-reviewed" ? Theme.good : (s.type == "preprint" ? Theme.caution : Theme.ink2))
                                    if s.abstractOnly { Tag(text: "Abstract only", color: Theme.caution) }
                                }
                                ForEach(s.findings, id: \.self) { f in
                                    Text("• \(f.claim) — “\(f.quote)”").font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                                }
                            }
                        }
                    }
                }
                .padding(.bottom, 14)
            }
            RichText(markdown: r)
        }
    }

    private func sourceLine(_ d: ReportDetail) -> String {
        let n = d.sources.count
        var parts = ["\(n) source\(n == 1 ? "" : "s") used"]
        if let read = d.meta?["documents_read"]?.int { parts.append("\(read) documents read") }
        if let pr = d.meta?["peer_reviewed"]?.int, pr > 0 { parts.append("\(pr) peer-reviewed") }
        if let pp = d.meta?["preprints"]?.int, pp > 0 { parts.append("\(pp) preprint\(pp == 1 ? "" : "s")") }
        if let rej = d.meta?["rejected_findings"]?.int, rej > 0 { parts.append("\(rej) claims discarded (quote not found in the document)") }
        parts.append(Fmt.day(d.createdAt))
        return parts.joined(separator: " · ")
    }

    private func load() async {
        reports = (try? await api?.get("research")) ?? []
        if let running = (try? await api?.get("jobs", as: [Job].self))?.first(where: { $0.kind == "research" }) {
            await follow(running.id)
        }
    }

    private func open() async {
        guard let id = selected else { detail = nil; return }
        detail = try? await api?.get("research/\(id)")
    }

    private func start() {
        guard let api, query.count >= 5, job == nil else { return }
        error = nil
        Task {
            do {
                struct R: Decodable { let reportId: Int; let jobId: Int }
                let r: R = try await api.post("research", ["query": query])
                reports = (try? await api.get("research")) ?? reports
                await follow(r.jobId, report: r.reportId)
            } catch { self.error = error.localizedDescription }
        }
    }

    private func follow(_ jobId: Int, report: Int? = nil) async {
        guard let api else { return }
        do {
            _ = try await api.waitForJob(jobId) { j in job = j }
        } catch { self.error = error.localizedDescription }
        job = nil
        reports = (try? await api.get("research")) ?? reports
        if let report { selected = report; await open() }
    }

    private func saveToNotebook(_ d: ReportDetail) {
        Task {
            if (try? await api?.post("notes", ["title": "Research: \(d.query)", "body": d.report ?? ""], as: JSONValue.self)) != nil {
                model.flash("Saved to Notebook")
            }
        }
    }
}
