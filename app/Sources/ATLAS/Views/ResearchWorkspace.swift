import SwiftUI

/// Library → Research: literature research restricted to the LMU University Library and the
/// Bayerische Staatsbibliothek. Every report shows which institution answered, what was actually
/// read, and — when something fails — where and why, with a Retry action.

struct ReportSummary: Decodable, Identifiable, Hashable {
    let id: Int
    let query: String
    let status: String
    let createdAt: String
    let finishedAt: String?
    let error: String?
    let failureCode: String?
}

struct ReportDetail: Decodable {
    let id: Int
    let query: String
    let status: String
    let report: String?
    let sources: [JSONValue]          // JSONValue: reports from before the institutional restriction differ in shape
    let error: String?
    let createdAt: String
    let meta: JSONValue?
}

enum ResearchStage {
    static func label(_ s: String) -> String {
        switch s {
        case "queued": return "In Warteschlange"
        case "searching", "running": return "Suche läuft"
        case "reading": return "Dokumente werden gelesen"
        case "analysing": return "Analyse"
        case "completed", "done": return "Abgeschlossen"
        case "failed": return "Fehlgeschlagen"
        default: return Fmt.de(s)
        }
    }
    static func active(_ s: String) -> Bool { ["queued", "searching", "running", "reading", "analysing"].contains(s) }
}

struct ResearchWorkspace: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var reports: [ReportSummary] = []
    @State private var selected: Int?
    @State private var detail: ReportDetail?
    @State private var query = ""
    @State private var job: Job?
    @State private var runningReport: Int?
    @State private var error: String?
    @State private var showEvidence = false
    @State private var showDiagnostics = false
    @State private var creatingProgramme = false

    var body: some View {
        HStack(spacing: 0) {
            reportList
                .frame(width: 250)
                .background(Theme.surfaceSunken.opacity(0.5))
            Divider()
            Page(maxWidth: 780) {
                Text("Recherche").font(Theme.display(26)).padding(.bottom, 4)
                Text("Wissenschaftliche Literatur kommt ausschließlich aus der Universitätsbibliothek der LMU und der Bayerischen Staatsbibliothek (einschließlich ihrer digitalen Sammlungen). Dazu sucht ATLAS Universitätsvorlesungen, Online-Kurse, Lehrvideos und weitere Lernmaterialien auf Deutsch und Englisch, liest die frei zugänglichen Volltexte und zitiert nur, was es tatsächlich gelesen hat. Benötigt eine Internetverbindung; die Auswertung läuft lokal.")
                    .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true).padding(.bottom, 14)
                HStack {
                    TextField("z. B. Elektromagnetische Felder · Geschichte der Geldpolitik", text: $query, axis: .vertical)
                        .textFieldStyle(.plain).lineLimit(1...3).onSubmit(start)
                        .padding(10)
                        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                        .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(Theme.separator, lineWidth: 0.5))
                    Button("Recherche") { start() }.buttonStyle(.borderedProminent).disabled(query.trimmingCharacters(in: .whitespaces).count < 3 || job != nil)
                }
                .padding(.bottom, 16)
                if let error { ErrorBanner(message: error).padding(.bottom, 16) }
                if let d = detail {
                    report(d)
                } else if let job {
                    JobProgress(job: job, fallback: "Arbeitet…").padding(.bottom, 16)
                } else if reports.isEmpty {
                    EmptyState(symbol: "books.vertical", title: "Thema recherchieren",
                               message: "Gib ein Thema ein. ATLAS durchsucht die beiden Münchner Bibliotheken, Universitätskurse und Lehrvideos, bewertet die besten Ressourcen und schreibt einen belegten Bericht mit Lernempfehlung. Das dauert einige Minuten.")
                        .frame(height: 260)
                }
            }
        }
        .task { await load() }
        .onChange(of: selected) { Task { await open() } }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasSelectReport"))) { n in
            if let rid = n.object as? Int { selected = rid }
        }
    }

    // MARK: report list

    private var reportList: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Berichte").font(Theme.heading).padding(12)
            Divider()
            List {
                ForEach(reports) { r in
                    VStack(alignment: .leading, spacing: 3) {
                        Text(r.query).font(Theme.body).lineLimit(2)
                        HStack(spacing: 5) {
                            if ResearchStage.active(r.status) { ProgressView().controlSize(.mini) }
                            if r.status == "failed" { Image(systemName: "exclamationmark.circle.fill").font(.system(size: 10)).foregroundStyle(Theme.bad) }
                            Text(statusLine(r)).font(Theme.caption)
                                .foregroundStyle(r.status == "failed" ? Theme.bad : Theme.ink3)
                        }
                    }
                    .selectableRow(selected: selected == r.id) { selected = r.id }
                    .contextMenu {
                        if r.status == "failed" { Button("Erneut versuchen") { retry(r.id) } }
                        Button("Löschen", role: .destructive) {
                            Task { try? await api?.delete("research/\(r.id)"); if selected == r.id { selected = nil; detail = nil }; await load() }
                        }
                    }
                }
            }
            .listStyle(.sidebar).scrollContentBackground(.hidden)
        }
    }

    private func statusLine(_ r: ReportSummary) -> String {
        if r.status == "completed" || r.status == "done" { return "Abgeschlossen · " + Fmt.relative(r.finishedAt) }
        if r.status == "failed" { return r.failureCode == "interrupted" ? "Fehlgeschlagen · unterbrochen" : "Fehlgeschlagen" }
        return ResearchStage.label(r.status)
    }

    // MARK: report detail

    @ViewBuilder
    private func report(_ d: ReportDetail) -> some View {
        Text(d.query).font(Theme.title(20)).padding(.bottom, 8)
        if ResearchStage.active(d.status) || (runningReport == d.id && job != nil) {
            if let job, runningReport == d.id { JobProgress(job: job, fallback: ResearchStage.label(d.status)).padding(.bottom, 12) }
            institutionPanel(d).padding(.bottom, 14)
        } else if d.status == "failed" {
            failure(d)
        } else if let r = d.report {
            institutionPanel(d).padding(.bottom, 12)
            if d.meta?["recommendation"] != nil {
                recommendationCard(d).padding(.bottom, 14)
            }
            if d.sources.count < 3 {
                Label(d.sources.count == 1 ? "Beruht auf einem einzigen gelesenen Dokument – die Schlussfolgerungen sind vorläufig."
                      : "Beruht auf nur \(d.sources.count) gelesenen Dokumenten – die Schlussfolgerungen sind vorläufig.",
                      systemImage: "exclamationmark.triangle")
                    .font(Theme.caption).foregroundStyle(Theme.caution).padding(.bottom, 12)
            }
            HStack {
                if d.meta?["resources"] != nil {
                    if let pid = d.meta?["programmeId"]?.int {
                        Button("Lernprogramm öffnen") { model.open(.learning, .programme(pid)) }.controlSize(.small)
                    } else {
                        Button(creatingProgramme ? "Wird erstellt…" : "Lernprogramm aus Recherche erstellen") { createProgramme(d) }
                            .controlSize(.small).buttonStyle(.borderedProminent).disabled(creatingProgramme)
                            .help("Baut Module aus den hier gefundenen Büchern, Vorlesungen, Videos und Übungen – mit Lernzielen, Lernzeiten und Übungen.")
                    }
                }
                Button("Im Notizbuch sichern") { saveToNotebook(d) }.controlSize(.small)
                Button("Markdown kopieren") { NSPasteboard.general.clearContents(); NSPasteboard.general.setString(r, forType: .string) }.controlSize(.small)
                Toggle("Quellen und Belege zeigen", isOn: $showEvidence).toggleStyle(.checkbox).font(Theme.caption)
            }
            .padding(.bottom, 12)
            if showEvidence { sourcesPanel(d).padding(.bottom, 14).id("evidence") }
            // the report's own "# title" line repeats the heading above — show it from the first section on
            RichText(markdown: r.hasPrefix("# ") ? String(r.drop(while: { $0 != "\n" })) : r).id("report-body")
                // inspection mode: "scroll/evidence" opens the evidence panel before scrolling to it
                .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasScrollTo"))) { n in
                    if (n.object as? String) == "evidence" { showEvidence = true }
                }
        }
    }

    private func resource(_ d: ReportDetail, _ rid: String?) -> JSONValue? {
        guard let rid else { return nil }
        for (_, items) in d.meta?["resources"]?.object ?? [:] {
            if let r = items.array.first(where: { $0["rid"]?.string == rid }) { return r }
        }
        return nil
    }

    /// "Wenn ich dieses Thema wirklich verstehen möchte …" — the resources to start with, chosen from what was found.
    private func recommendationCard(_ d: ReportDetail) -> some View {
        let rec = d.meta?["recommendation"]
        let roles: [(String, String)] = [("primary", "Hauptquelle"), ("lecture", "Vorlesung / Kurs"), ("video", "Videoreihe"), ("practice", "Übungen")]
        return Panel(padding: 14) {
            VStack(alignment: .leading, spacing: 10) {
                Label("Wenn du dieses Thema wirklich verstehen möchtest, beginne hiermit", systemImage: "star")
                    .font(Theme.heading).foregroundStyle(Theme.accent)
                ForEach(roles, id: \.0) { key, label in
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Text(label).font(Theme.caption.weight(.semibold)).foregroundStyle(Theme.ink3).frame(width: 110, alignment: .leading)
                        if let r = resource(d, rec?[key]?.string) {
                            VStack(alignment: .leading, spacing: 2) {
                                if let u = r["url"]?.string.flatMap(URL.init(string:)) {
                                    AtlasLink(destination: u) { Text(r["title"]?.string ?? "").font(Theme.body.weight(.medium)) }
                                } else { Text(r["title"]?.string ?? "").font(Theme.body.weight(.medium)) }
                                Text([r["institution"]?.string, r["accessLabel"]?.string, r["languageLabel"]?.string].compactMap { $0 }.joined(separator: " · "))
                                    .font(Theme.caption).foregroundStyle(Theme.ink3)
                                if let why = r["rationale"]?.string { Text(why).font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true) }
                            }
                        } else {
                            Text("Keine geeignete Ressource gefunden").font(Theme.caption).foregroundStyle(Theme.ink3)
                        }
                    }
                }
            }
        }
    }

    private func createProgramme(_ d: ReportDetail) {
        guard let api else { return }
        creatingProgramme = true
        Task {
            defer { creatingProgramme = false }
            struct R: Decodable { let programmeId: Int; let jobId: Int }
            if let r: R = try? await api.post("research/\(d.id)/programme", ["depth": "foundation"]) {
                model.flash("Lernprogramm wird aus der Recherche erstellt")
                model.open(.learning, .programme(r.programmeId))
            }
        }
    }

    /// Per-institution status and counts — the same view while running and after completion.
    private func institutionPanel(_ d: ReportDetail) -> some View {
        let inst = d.meta?["institutions"]
        let counts = d.meta?["counts"]
        return Panel(padding: 12) {
            VStack(alignment: .leading, spacing: 8) {
                institutionRow("Universitätsbibliothek der LMU", inst?["lmu"], count: counts?["lmu"]?.int, running: ResearchStage.active(d.status))
                institutionRow("Bayerische Staatsbibliothek", inst?["bsb"], count: counts?["bsb"]?.int, running: ResearchStage.active(d.status))
                ForEach(Array((d.meta?["resourceSearch"]?.object ?? [:]).sorted { $0.key < $1.key }), id: \.key) { k, v in
                    HStack {
                        Image(systemName: "checkmark.circle").foregroundStyle(Theme.ink3).font(.system(size: 12))
                        Text(k).font(Theme.caption)
                        Spacer()
                        Text(v.string ?? "").font(Theme.caption).foregroundStyle(Theme.ink3)
                    }
                }
                if let c = counts, !c.object.isEmpty {
                    Divider()
                    HStack(spacing: 18) {
                        stat("relevante Einträge", c["unique"]?.int)
                        stat("freie Volltexte", c["accessible"]?.int)
                        stat("abgerufen", c["retrieved"]?.int)
                        stat("gelesen", c["read"]?.int)
                        stat("verwendet", c["used"]?.int)
                        stat("Lernressourcen", c["resourcesKept"]?.int)
                    }
                }
            }
        }
    }

    private func institutionRow(_ name: String, _ v: JSONValue?, count: Int?, running: Bool) -> some View {
        let status = v?["status"]?.string
        let (text, color): (String, Color) = {
            switch status {
            case "ok": return ("\(v?["results"]?.int ?? 0) Suchtreffer · \(count ?? 0) relevante Titel im Bestand", Theme.good)
            case "partial": return ("teilweise erreichbar · \(v?["results"]?.int ?? 0) Treffer", Theme.caution)
            case "no_results": return ("keine Treffer", Theme.ink3)
            case "unavailable": return ("nicht erreichbar", Theme.bad)
            default: return (running ? "suche…" : "nicht durchsucht", Theme.ink3)
            }
        }()
        return HStack(spacing: 8) {
            Image(systemName: status == "unavailable" ? "xmark.circle" : status == nil ? "circle.dotted" : "checkmark.circle")
                .foregroundStyle(color).font(.system(size: 12))
            Text(name).font(Theme.body.weight(.medium))
            Spacer()
            Text(text).font(Theme.caption).foregroundStyle(color)
        }
        .help(v?["errors"]?.strings.joined(separator: "\n") ?? "")
    }

    private func stat(_ label: String, _ n: Int?) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(n.map(String.init) ?? "–").font(Theme.body.weight(.semibold)).monospacedDigit()
            Text(label).font(Theme.caption).foregroundStyle(Theme.ink3)
        }
    }

    @ViewBuilder
    private func failure(_ d: ReportDetail) -> some View {
        let f = d.meta?["failure"]
        VStack(alignment: .leading, spacing: 10) {
            ErrorBanner(message: d.error ?? "Die Recherche ist fehlgeschlagen.", retry: { retry(d.id) })
            HStack(spacing: 6) {
                if let stage = f?["stage"]?.string { Tag(text: "Fehlgeschlagen bei: \(ResearchStage.label(stage))", color: Theme.bad) }
                if let code = f?["code"]?.string { Tag(text: failureKind(code), color: Theme.ink2) }
                Spacer()
            }
            if d.meta?["institutions"] != nil { institutionPanel(d) }
            if let detail = f?["detail"]?.string, !detail.isEmpty {
                DisclosureGroup("Diagnosedetails", isExpanded: $showDiagnostics) {
                    Text(detail).font(.system(size: 11, design: .monospaced)).foregroundStyle(Theme.ink2)
                        .textSelection(.enabled).fixedSize(horizontal: false, vertical: true).padding(.top, 4)
                }
                .font(Theme.caption)
            }
            let found = d.meta?["catalogue"]?.array ?? []
            if !found.isEmpty {
                Text("Vor dem Fehler gefunden (\(found.count))").font(Theme.heading).padding(.top, 6)
                ForEach(Array(found.prefix(20).enumerated()), id: \.offset) { _, e in entryRow(e) }
            }
        }
        .padding(.bottom, 16)
    }

    private func failureKind(_ code: String) -> String {
        switch code {
        case "offline": return "Keine Internetverbindung"
        case "both_unavailable": return "Beide Bibliotheken nicht erreichbar"
        case "no_results": return "Keine relevanten Treffer"
        case "no_fulltext": return "Volltexte nicht zugänglich"
        case "fulltext_failed": return "Volltextabruf fehlgeschlagen"
        case "no_findings": return "Nichts Belegbares in den Dokumenten"
        case "model_unavailable": return "Lokales KI-Modell läuft nicht"
        case "model_error": return "Fehler des lokalen KI-Modells"
        case "interrupted": return "Unterbrochen"
        default: return "Unerwarteter Fehler"
        }
    }

    private func sourcesPanel(_ d: ReportDetail) -> some View {
        Panel {
            VStack(alignment: .leading, spacing: 12) {
                Text("Gelesene Dokumente").font(Theme.heading)
                ForEach(Array(d.sources.enumerated()), id: \.offset) { _, s in
                    VStack(alignment: .leading, spacing: 4) {
                        entryRow(s, number: s["n"]?.int)
                        ForEach(Array(s["findings"]?.array.enumerated() ?? [].enumerated()), id: \.offset) { _, f in
                            Text("• \(f["claim"]?.string ?? "") — „\(f["quote"]?.string ?? "")“\(pageText(f))")
                                .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                let order: [(String, String)] = [("books", "Wissenschaftliche Bücher (LMU/BSB)"), ("lectures", "Universitäre Vorlesungen"),
                                                 ("onlineCourses", "Online-Kurse"), ("videos", "Lehrvideos"), ("extras", "Ergänzende Materialien")]
                ForEach(order, id: \.0) { key, title in
                    let items = d.meta?["resources"]?[key]?.array ?? []
                    if !items.isEmpty {
                        Divider()
                        Text("\(title) (\(items.count))").font(Theme.heading)
                        ForEach(Array(items.enumerated()), id: \.offset) { _, r in
                            VStack(alignment: .leading, spacing: 3) {
                                HStack(alignment: .firstTextBaseline) {
                                    Text("[\(r["rid"]?.string ?? "")] \(r["title"]?.string ?? "")").font(Theme.body.weight(.medium)).fixedSize(horizontal: false, vertical: true)
                                    Spacer()
                                    if let u = r["url"]?.string.flatMap(URL.init(string:)) { AtlasLink(destination: u) { Text("Öffnen").font(Theme.caption) } }
                                }
                                Text([r["institution"]?.string, r["accessLabel"]?.string, r["languageLabel"]?.string].compactMap { $0 }.joined(separator: " · "))
                                    .font(Theme.caption).foregroundStyle(Theme.ink3)
                                FlowLayout(spacing: 4) {
                                    ForEach(Array((r["evaluation"]?.object ?? [:]).sorted { $0.key < $1.key }), id: \.key) { k, v in
                                        Tag(text: "\(k): \(v.string ?? "")", color: v.string == "hoch" || v.string == "vollständiger Kurs" || v.string == "umfassend" ? Theme.good : Theme.ink2)
                                    }
                                }
                                if let why = r["rationale"]?.string { Text(why).font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true) }
                                // the resource's own words that name the topic — what the relevance judgement rests on
                                if let ev = r["topicEvidence"]?.string {
                                    Text("Beleg aus der Beschreibung: „\(ev)“").font(Theme.caption).italic().foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true)
                                }
                                if let note = r["evaluationNote"]?.string {
                                    Text(note).font(Theme.caption).foregroundStyle(Theme.caution).fixedSize(horizontal: false, vertical: true)
                                }
                            }
                        }
                    }
                }
                let cat = d.meta?["catalogue"]?.array ?? []
                if !cat.isEmpty {
                    Divider()
                    Text("Nicht gelesene Katalogeinträge (\(cat.count))").font(Theme.heading)
                    ForEach(Array(cat.prefix(25).enumerated()), id: \.offset) { _, e in entryRow(e) }
                }
            }
        }
    }

    private func pageText(_ f: JSONValue) -> String {
        guard let p = f["page"]?.int else { return "" }
        return f["pageKind"]?.string == "scan" ? " (Scan \(p))" : " (p. \(p))"
    }

    private func entryRow(_ e: JSONValue, number: Int? = nil) -> some View {
        let authors = e["authors"]?.array.isEmpty == false ? e["authors"]!.strings.prefix(2).joined(separator: "; ") : (e["authors"]?.string ?? "")
        let access = e["access"]?.string ?? ""
        return VStack(alignment: .leading, spacing: 3) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
                Text((number.map { "[\($0)] " } ?? "") + (e["title"]?.string ?? "")).font(Theme.body.weight(.medium))
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                ForEach(e["institutions"]?.strings ?? [], id: \.self) { i in Tag(text: i == "lmu" ? "LMU" : "BSB", color: Theme.accent) }
            }
            Text([authors, e["year"]?.string].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                .font(Theme.caption).foregroundStyle(Theme.ink3)
            HStack(spacing: 10) {
                if !access.isEmpty {
                    Tag(text: e["accessLabel"]?.string ?? access, color: access == "read" ? Theme.good : (access == "restricted" || access == "access_failed") ? Theme.caution : Theme.ink2)
                }
                ForEach(Array((e["catalogueLinks"]?.array ?? []).enumerated()), id: \.offset) { _, c in
                    if let s = c["url"]?.string, let u = URL(string: s) {
                        AtlasLink(destination: u) { Text(c["label"]?.string ?? "Katalog").font(Theme.caption) }
                    }
                }
                if let s = e["documentUrl"]?.string ?? e["url"]?.string, let u = URL(string: s) {
                    AtlasLink(destination: u) { Text("Dokument").font(Theme.caption) }
                }
            }
            if let err = e["error"]?.string { Text(err).font(Theme.caption).foregroundStyle(Theme.ink3) }
        }
    }

    // MARK: actions

    private func load() async {
        reports = (try? await api?.get("research")) ?? []
        if let running = (try? await api?.get("jobs", as: [Job].self))?.first(where: { $0.kind == "research" }) {
            await follow(running.id, report: running.refId)
        }
    }

    private func open() async {
        guard let id = selected else { detail = nil; return }
        showDiagnostics = false
        detail = try? await api?.get("research/\(id)")
    }

    private func start() {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let api, q.count >= 3, job == nil else { return }
        error = nil
        Task {
            do {
                struct R: Decodable { let reportId: Int; let jobId: Int }
                let r: R = try await api.post("research", ["query": q])
                query = ""
                reports = (try? await api.get("research")) ?? reports
                selected = r.reportId
                await follow(r.jobId, report: r.reportId)
            } catch { self.error = error.localizedDescription }
        }
    }

    private func retry(_ id: Int) {
        guard let api, job == nil else { return }
        error = nil
        Task {
            do {
                struct R: Decodable { let reportId: Int; let jobId: Int }
                let r: R = try await api.post("research/\(id)/retry")
                selected = id
                reports = (try? await api.get("research")) ?? reports
                await follow(r.jobId, report: r.reportId)
            } catch { self.error = error.localizedDescription }
        }
    }

    /// Follow the job; refresh the report row (institution status, counts) while it runs.
    private func follow(_ jobId: Int, report: Int? = nil) async {
        guard let api else { return }
        runningReport = report
        var lastRefresh = Date.distantPast
        do {
            _ = try await api.waitForJob(jobId) { j in
                job = j
                if let report, Date().timeIntervalSince(lastRefresh) > 2 {
                    lastRefresh = Date()
                    Task {
                        if selected == report { detail = try? await api.get("research/\(report)") }
                        reports = (try? await api.get("research")) ?? reports
                    }
                }
            }
        } catch {
            // a failed job is shown through the report itself (status, cause, retry) — not as a bare error
        }
        job = nil
        runningReport = nil
        reports = (try? await api.get("research")) ?? reports
        if let report, selected == report || selected == nil { selected = report; await open() }
    }

    private func saveToNotebook(_ d: ReportDetail) {
        Task {
            if (try? await api?.post("notes", ["title": "Recherche: \(d.query)", "body": d.report ?? ""], as: JSONValue.self)) != nil {
                model.flash("Im Notizbuch gesichert")
            }
        }
    }
}
