import SwiftUI

struct Resource: Decodable, Identifiable, Hashable {
    let id: Int
    let kind: String
    let title: String
    let authors: String?
    let url: String?
    let source: String?
    let institution: String?
    let year: Int?
    let publisher: String?
    let description: String?
    let difficulty: String?
    let access: String?
    let language: String?
    let metadata: JSONValue?
    let verification: JSONValue?
    let accessedAt: String?
    let rankScore: Double?
    let rationale: String?
    let signals: JSONValue?
    let favourite: Int?
    let readingStatus: String?
    let moduleId: Int?

    var kindLabel: String {
        switch kind {
        case "book": return "Book"
        case "video": return "Video"
        case "playlist": return "Lecture series"
        case "course": return "Course"
        case "paper": return "Paper"
        case "interactive": return "Interactive"
        case "lecture": return "Lecture material"
        case "pdf": return "PDF"
        default: return "Website"
        }
    }

    var symbol: String {
        switch kind {
        case "book": return "book.closed"
        case "video": return "play.rectangle"
        case "playlist": return "play.square.stack"
        case "course": return "building.columns"
        case "paper": return "doc.text"
        case "interactive": return "slider.horizontal.below.square.and.square.filled"
        case "lecture": return "doc.richtext"
        case "pdf": return "doc"
        default: return "globe"
        }
    }

    var accessLabel: (String, Color)? {
        switch access {
        case "open": return ("Open access", Theme.good)
        case "free_online": return ("Free online", Theme.good)
        case "public_lecture": return ("Public lecture", Theme.good)
        case "mooc": return ("MOOC", Theme.info)
        case "registration": return ("Free registration required", Theme.caution)
        case "enrolment": return ("University enrolment required", Theme.bad)
        case "paid": return ("Purchase / library", Theme.ink2)
        default: return nil
        }
    }
}

struct ResourceList: Decodable {
    let resources: [Resource]
    let searchedAt: String?
    let job: Job?
}

/// Verified learning resources for a programme or one of its modules.
struct ResourcesSection: View {
    let programmeId: Int
    let moduleId: Int?
    let subject: String
    @Environment(\.api) private var api
    @State private var list: ResourceList?
    @State private var job: Job?
    @State private var error: String?
    @State private var filter = "all"

    private let filters: [(String, String)] = [("all", "All"), ("book", "Books"), ("video", "Lectures & videos"),
                                               ("course", "University courses"), ("paper", "Publications"), ("interactive", "Interactive")]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .firstTextBaseline) {
                Text(moduleId == nil ? "Resources" : "Recommended resources").font(Theme.title(16))
                Spacer()
                if let s = list?.searchedAt { Text("Verified \(Fmt.relative(s))").font(Theme.caption).foregroundStyle(Theme.ink3) }
                Button(list?.resources.isEmpty == false ? "Search Again" : "Find Resources") { find() }
                    .controlSize(.small).disabled(job != nil)
            }
            if let job {
                JobProgress(job: job, fallback: "Searching…")
            }
            if let error { ErrorBanner(message: error) }
            if let l = list, !l.resources.isEmpty {
                Picker("", selection: $filter) {
                    ForEach(filters, id: \.0) { Text($0.1).tag($0.0) }
                }
                .pickerStyle(.segmented).labelsHidden()
                let items = l.resources.filter { matches($0) }
                if items.isEmpty {
                    Text("Nothing in this category yet.").font(Theme.caption).foregroundStyle(Theme.ink3).padding(.vertical, 8)
                }
                VStack(spacing: 0) {
                    ForEach(items) { r in
                        ResourceRow(resource: r)
                        if r.id != items.last?.id { Divider() }
                    }
                }
            } else if job == nil && list != nil {
                Text("ATLAS searches open catalogues (Open Library, OpenAlex, arXiv), YouTube, and official TUM, LMU and other Bavarian university sites, then verifies every link before listing it. Requires an internet connection.")
                    .font(Theme.caption).foregroundStyle(Theme.ink2)
            }
        }
        .task { await load() }
    }

    private func matches(_ r: Resource) -> Bool {
        switch filter {
        case "all": return true
        case "video": return r.kind == "video" || r.kind == "playlist"
        case "course": return r.kind == "course" || r.kind == "lecture"
        default: return r.kind == filter
        }
    }

    private func load() async {
        guard let api else { return }
        var q: [String: String] = [:]
        if let moduleId { q["module_id"] = String(moduleId) }
        do {
            list = try await api.get("programmes/\(programmeId)/resources", query: q)
            if let j = list?.job, j.status == "running" { job = j; await poll(j.id) }
        } catch { self.error = error.localizedDescription }
    }

    private func find() {
        guard let api else { return }
        error = nil
        Task {
            do {
                var body: [String: Any] = [:]
                if let moduleId { body["module_id"] = moduleId }
                let r: JobRef = try await api.post("programmes/\(programmeId)/resources/find", body)
                await poll(r.jobId)
            } catch { self.error = error.localizedDescription }
        }
    }

    private func poll(_ id: Int) async {
        guard let api else { return }
        do {
            _ = try await api.waitForJob(id) { j in job = j }
        } catch { self.error = error.localizedDescription }
        job = nil
        var q: [String: String] = [:]
        if let moduleId { q["module_id"] = String(moduleId) }
        list = try? await api.get("programmes/\(programmeId)/resources", query: q)
    }
}

struct ResourceRow: View {
    let resource: Resource
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var expanded = false
    @State private var fav: Bool = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: resource.symbol).font(.system(size: 16)).foregroundStyle(Theme.ink2).frame(width: 22).padding(.top, 2)
                VStack(alignment: .leading, spacing: 3) {
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        if let u = resource.url, let url = URL(string: u) {
                            AtlasLink(resource.title, destination: url).font(Theme.body.weight(.semibold)).foregroundStyle(Theme.ink)
                        } else {
                            Text(resource.title).font(Theme.body.weight(.semibold))
                        }
                    }
                    Text(byline).font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(2)
                    HStack(spacing: 5) {
                        Tag(text: resource.kindLabel)
                        if let d = resource.difficulty { Tag(text: d.capitalized, color: difficultyColor(d)) }
                        if let a = resource.accessLabel { Tag(text: a.0, color: a.1) }
                        if resource.metadata?["peer_reviewed"]?.bool == true { Tag(text: "Peer-reviewed", color: Theme.good) }
                        if resource.metadata?["preprint"]?.bool == true { Tag(text: "Preprint — not peer-reviewed", color: Theme.caution) }
                        if let dur = resource.metadata?["duration"]?.string { Tag(text: dur) }
                        if let lang = resource.language { Tag(text: lang.uppercased()) }
                    }
                    if let r = resource.rationale {
                        Text(r).font(Theme.caption).foregroundStyle(Theme.ink).fixedSize(horizontal: false, vertical: true).padding(.top, 2)
                    }
                }
                Spacer()
                VStack(alignment: .trailing, spacing: 4) {
                    Button { toggleFav() } label: { Image(systemName: fav ? "star.fill" : "star") }
                        .buttonStyle(.borderless).foregroundStyle(fav ? Theme.caution : Theme.ink3)
                        .help("Add to favourites")
                    Button { withAnimation(.easeOut(duration: 0.15)) { expanded.toggle() } } label: {
                        Image(systemName: expanded ? "chevron.up" : "info.circle")
                    }
                    .buttonStyle(.borderless).foregroundStyle(Theme.ink3).help("Details and verification")
                }
            }
            if expanded { details.padding(.leading, 34) }
        }
        .padding(.vertical, 10)
        .onAppear { fav = (resource.favourite ?? 0) != 0 }
        .contextMenu {
            if let u = resource.url, let url = URL(string: u) {
                Button("Open") { NSWorkspace.shared.open(url) }
                Button("Copy Link") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(u, forType: .string) }
            }
            Button("Show in Library") { model.open(.library, .resource(resource.id)) }
            Menu("Reading Status") {
                ForEach(["planned", "reading", "finished", "none"], id: \.self) { s in
                    Button(s == "none" ? "None" : s.capitalized) {
                        Task { _ = try? await api?.send("PATCH", "resources/\(resource.id)", json: ["reading_status": s], as: JSONValue.self) }
                    }
                }
            }
        }
    }

    private var byline: String {
        var parts: [String] = []
        if let a = resource.authors, !a.isEmpty { parts.append(a) }
        if let i = resource.institution { parts.append(i) }
        if let p = resource.publisher { parts.append(p) }
        if let y = resource.year { parts.append(String(y)) }
        if let s = resource.metadata?["channel"]?.string, !parts.contains(s) { parts.append(s) }
        return parts.joined(separator: " · ")
    }

    private var details: some View { ResourceDetailsView(resource: resource) }

    private func toggleFav() {
        fav.toggle()
        Task { _ = try? await api?.send("PATCH", "resources/\(resource.id)", json: ["favourite": fav ? 1 : 0], as: JSONValue.self) }
    }
}


/// Facts about a resource: description, catalogue metadata, access, verification and ranking signals.
struct ResourceDetailsView: View {
    let resource: Resource

    var body: some View { details }

    @ViewBuilder
    private var details: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let d = resource.description, !d.isEmpty {
                Text(d).font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
            }
            let meta = resource.metadata?.object ?? [:]
            ForEach(["lecturer", "department", "semester", "materials", "chapters", "concepts", "free_version", "edition", "isbn", "venue", "citations", "registration"], id: \.self) { k in
                if let v = meta[k], !v.isNull {
                    let s = v.string ?? v.strings.joined(separator: ", ")
                    if !s.isEmpty {
                        HStack(alignment: .firstTextBaseline) {
                            Text(k.replacingOccurrences(of: "_", with: " ").capitalized).font(Theme.caption).foregroundStyle(Theme.ink3).frame(width: 100, alignment: .leading)
                            Text(s).font(Theme.caption).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
            }
            if let free = meta["free_url"]?.string, let u = URL(string: free) {
                AtlasLink("Legitimate free version", destination: u).font(Theme.caption)
            }
            if let v = resource.verification?.object, !v.isEmpty {
                Text("Verification: " + verificationText(v)).font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true)
            }
            if let sig = resource.signals?.object, !sig.isEmpty {
                Text("Ranking signals: " + sig.keys.sorted().compactMap { k in sig[k]?.string.map { "\(k.replacingOccurrences(of: "_", with: " ")) \($0)" } }.joined(separator: ", "))
                    .font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true)
            }
            if let a = resource.accessedAt { Text("Accessed \(Fmt.day(a))").font(Theme.caption).foregroundStyle(Theme.ink3) }
        }
    }

    private func verificationText(_ v: [String: JSONValue]) -> String {
        var parts: [String] = []
        if let m = v["method"]?.string { parts.append(m) }
        if let s = v["http_status"]?.int { parts.append("HTTP \(s)") }
        if let src = v["source"]?.string { parts.append("source: \(src)") }
        return parts.joined(separator: " · ")
    }

}
