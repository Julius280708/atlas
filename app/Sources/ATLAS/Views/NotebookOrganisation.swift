import SwiftUI

// MARK: - Organisation of one document: subject path, topics, genre, confidence, relationships, details

struct OrganisationBar: View {
    let noteId: Int
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var info: JSONValue?
    @State private var editing = false
    @State private var showRelated = false
    @State private var showTopics = false
    @State private var showDetails = false
    @State private var newFolders: [String] = []
    @State private var confirms = false     // V8.2: the pending analysis only confirms the filing — nothing to decide

    var body: some View {
        let subs = info?["subjects"]?.array ?? []
        let primary = subs.first { $0["role"]?.string == "primary" }
        let topics = subs.filter { $0["role"]?.string != "primary" }
        let c = info?["classification"]
        HStack(spacing: 8) {
            Image(systemName: "folder").font(.system(size: 11)).foregroundStyle(Theme.ink3)
            if c?["decision"]?["outcome"]?.string == "version" || info?["versionOf"]?.int != nil {
                // V8.1.3: a further reading of another document is never filed on its own — not "Zu überprüfen"
                Text("Weitere Lesung eines anderen Dokuments – wird nicht getrennt eingeordnet")
                    .font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(1)
                    .help((c?["decision"]?["reasons"]?.array ?? []).compactMap { $0["text"]?.string }.joined(separator: "\n"))
            } else if let p = primary, p["state"]?.string != "suggested" {
                let pending = c?["pending"]?.bool == true
                Text(p["label"]?.string ?? "").font(Theme.caption.weight(.medium)).lineLimit(1)
                // the confidence stored WITH this filing. While a newer analysis is pending, that old confidence is
                // not repeated ("hohe Sicherheit" next to "Fach offen" contradicted itself) — the new verdict is shown
                Text(p["state"]?.string == "user" ? "von dir zugeordnet"
                     : (pending && !confirms ? "automatisch (frühere Analyse)" : "automatisch · \(filedConf(p["confidence"]?.double))"))
                    .font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1)
                    .help(c?["reason"]?.string ?? "")
                if pending, !confirms, let v = pendingVerdict(c) {
                    Text(v.text).font(Theme.caption).foregroundStyle(v.caution ? Theme.caution : Theme.ink3).lineLimit(1)
                        .help("Die neue Analyse ist noch nicht übernommen; die bestehende Einordnung bleibt, bis du sie bestätigst.\n"
                              + (c?["decision"]?["reasons"]?.array ?? []).compactMap { $0["text"]?.string }.joined(separator: "\n"))
                    proposalButtons(removes: c?["decision"]?["outcome"]?.string == "review")
                }
            } else if let p = primary {
                Text("Vorschlag: \(p["label"]?.string ?? "")").font(Theme.caption.weight(.medium)).foregroundStyle(Theme.caution).lineLimit(1)
                    .help((c?["reason"]?.string ?? "") + ((c?["notes"]?.strings ?? []).isEmpty ? "" : "\n" + (c?["notes"]?.strings ?? []).joined(separator: "; ")))
                Button("Übernehmen") { Task { info = try? await api?.post("notes/\(noteId)/subjects/accept"); model.flash("Zuordnung übernommen") } }
                    .controlSize(.small)
                Button("Ablehnen") { Task { info = try? await api?.post("notes/\(noteId)/subjects/reject") } }
                    .controlSize(.small)
            } else if c?["pending"]?.bool == true, let path = c?["path"]?.strings, !path.isEmpty {
                // V8.2: analysed, nothing filed — the proposal waits for the user
                Text("Vorschlag: " + path.joined(separator: " › ")).font(Theme.caption.weight(.medium)).foregroundStyle(Theme.caution).lineLimit(1)
                Text("wartet auf deine Bestätigung").font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1)
                    .help(c?["proposal"]?["reason"]?.string ?? "")
                proposalButtons(removes: false)
            } else if c?["status"] != nil {
                Text(c?["status"]?.string == "ok" ? "Zu überprüfen – Zuordnung unsicher" : "Zu überprüfen")
                    .font(Theme.caption).foregroundStyle(Theme.caution).help(c?["reason"]?.string ?? "")
            } else {
                Text(info?["recognitionStatus"]?.string == "processing" ? "Wird nach der Erkennung analysiert"
                                                                         : "Wird analysiert")
                    .font(Theme.caption).foregroundStyle(Theme.ink3)
            }
            if let g = info?["genreLabel"]?.string { Tag(text: g) }
            if !topics.isEmpty {
                Button("+\(topics.count) \(topics.count == 1 ? "Thema" : "Themen")") { showTopics.toggle() }
                    .buttonStyle(.atlasLink).font(Theme.caption)
                    .popover(isPresented: $showTopics, arrowEdge: .bottom) { topicsPopover(topics) }
            }
            Button(primary == nil ? "Zuordnen…" : "Ändern…") { editing = true }.buttonStyle(.atlasLink).font(Theme.caption)
            if let d = info?["duplicateTitle"]?.string, c?["decision"]?["outcome"]?.string != "version" {
                // (readings of one original are named by the line below — not twice in different words)
                Label("Mögliche Dublette von „\(d)“", systemImage: "doc.on.doc").font(Theme.caption).foregroundStyle(Theme.caution).lineLimit(1)
            }
            Spacer(minLength: 4)
            let rel = info?["related"]?.array ?? []
            if !rel.isEmpty {
                Button("Zusammenhänge (\(rel.count))") { showRelated.toggle() }.buttonStyle(.atlasLink).font(Theme.caption)
                    .popover(isPresented: $showRelated, arrowEdge: .bottom) { relatedPopover(rel) }
            }
            Button { showDetails.toggle() } label: { Image(systemName: "info.circle") }
                .buttonStyle(.plain).foregroundStyle(Theme.ink3).help("Details zur Einordnung")
                .popover(isPresented: $showDetails, arrowEdge: .bottom) { detailsPopover }
        }
        .task(id: noteId) { await load() }
        .onReceive(NotificationCenter.default.publisher(for: .atlasNoteChanged)) { obj in
            if (obj.object as? Int) == noteId { Task { try? await Task.sleep(for: .seconds(1)); await load() } }
        }
        .task(id: noteId) {
            // follow a running analysis (after import, recognition or an edit)
            for _ in 0..<60 {
                try? await Task.sleep(for: .seconds(5))
                if info?["classification"]?["status"] != nil, info?["recognitionStatus"]?.string != "processing" { break }
                await load()
            }
        }
        .sheet(isPresented: $editing) {
            SubjectEditor(noteId: noteId, info: info) { v in
                if let v { info = v }
                editing = false
            }
        }
    }

    private func topicsPopover(_ topics: [JSONValue]) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Weitere Themen in diesem Dokument").font(Theme.heading)
            ForEach(Array(topics.enumerated()), id: \.offset) { _, t in
                VStack(alignment: .leading, spacing: 1) {
                    Text(t["label"]?.string ?? "").font(Theme.body)
                    let pages = (t["pages"]?.array ?? []).compactMap { $0.int }
                    Text((t["role"]?.string == "secondary" ? "Nebenfach" : "Thema") + (pages.isEmpty ? "" : " · " + (pages.count == 1 ? "Seite " : "Seiten ") + pages.map(String.init).joined(separator: ", ")))
                        .font(Theme.caption).foregroundStyle(Theme.ink3)
                }
            }
            Text("Das Dokument erscheint auch unter diesen Themen – ohne Kopie.").font(Theme.caption).foregroundStyle(Theme.ink3)
        }
        .padding(14).frame(width: 340)
    }

    private func relatedPopover(_ rel: [JSONValue]) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                Text("Zusammenhänge").font(Theme.heading)
                Text("Nur mit Beleg: gemeinsames Konzept mit Textstelle, gleiches Thema mit Theorie/Übungen, gleiche Formel, Fortsetzung.")
                    .font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true)
                ForEach(Array(rel.enumerated()), id: \.offset) { _, r in
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            ForEach(Array((r["links"]?.array ?? []).enumerated()), id: \.offset) { _, l in Tag(text: l["label"]?.string ?? "", color: Theme.info) }
                        }
                        Button(r["title"]?.string ?? "") { showRelated = false; model.open(.notebook, .note(r["noteId"]?.int ?? 0)) }
                            .buttonStyle(.atlasLink).font(Theme.body)
                        Text(r["reasons"]?.strings.joined(separator: " · ") ?? "").font(Theme.caption).foregroundStyle(Theme.ink3)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .padding(14)
        }
        .frame(width: 400).frame(maxHeight: 460)
    }

    private var detailsPopover: some View {
        let c = info?["classification"]
        return VStack(alignment: .leading, spacing: 6) {
            Text("Einordnung").font(Theme.heading)
            detail("Typ", DocKind.label(info?["docType"]?.string))
            detail("Quellformat", info?["sourceFormat"]?.string.map { ["pdf": "PDF", "image": "Bild/Scan", "markdown": "Markdown", "text": "Text", "typed": "in ATLAS geschrieben"][$0] ?? $0 })
            if let files = info?["sourcePath"]?.strings, !files.isEmpty { detail("Original", files.joined(separator: ", ")) }
            // the same recognition level as the organiser and the version line (not the older "unvollständig")
            detail("Erkennung", recognitionText(c) ?? info?["recognitionStatus"]?.string.map { ["none": "nicht nötig", "processing": "läuft", "partial": "unvollständig – offene Stellen",
                                                                            "complete": "vollständig", "failed": "fehlgeschlagen"][$0] ?? $0 })
            if let v = info?["confidence"]?.double { detail("Sicherheit", "\(Int((v * 100).rounded())) %") }
            if let r = c?["reason"]?.string, !r.isEmpty { detail("Begründung", r) }
            if let n = c?["notes"]?.strings, !n.isEmpty { detail("Prüfung", n.joined(separator: "; ")) }
            if let p = c?["pages"]?.int, p > 0 { detail("Analysiert", "alle \(p) Seiten (\(c?["segments"]?.int ?? 0) Abschnitte)") }
            if let a = info?["analysedAt"]?.string { detail("Zuletzt", Fmt.relative(a)) }
            let concepts = info?["concepts"]?.array ?? []
            if !concepts.isEmpty { detail("Konzepte", concepts.prefix(8).compactMap { $0["name"]?.string }.joined(separator: ", ")) }
        }
        .padding(14).frame(width: 380, alignment: .leading)
    }

    @ViewBuilder
    private func detail(_ k: String, _ v: String?) -> some View {
        if let v, !v.isEmpty {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Text(k).font(Theme.caption).foregroundStyle(Theme.ink3).frame(width: 82, alignment: .leading)
                Text(v).font(Theme.caption).fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func filedConf(_ v: Double?) -> String {
        guard let v else { return "Sicherheit unbekannt" }
        return v >= 0.85 ? "hohe Sicherheit" : (v >= 0.5 ? "mittlere Sicherheit" : "geringe Sicherheit")
    }

    /// "eingeschränkt (offen: 1 Formel, 2 Seiten)" from the stored analysis
    private func recognitionText(_ c: JSONValue?) -> String? {
        let d = c?["recognitionDetail"]
        guard let level = d?["level"]?.string else { return nil }
        let label = ["nicht_noetig": "getippt – keine Erkennung nötig", "verifiziert": "von dir korrigiert", "gut": "gut",
                     "eingeschraenkt": "eingeschränkt", "schlecht": "schlecht", "ausstehend": "läuft noch"][level] ?? level
        let open = openItemsText(.object(["words": d?["uncertainWords"] ?? .null, "formulas": d?["uncertainMath"] ?? .null,
                                          "regions": d?["openRegions"] ?? .null, "pages": d?["pagesToCheck"] ?? .null]))
        return open.isEmpty ? label : "\(label) (offen: \(open))"
    }

    /// What the newer, not yet applied analysis would do — in the organiser's words.
    private func pendingVerdict(_ c: JSONValue?) -> (text: String, caution: Bool)? {
        guard let o = c?["decision"]?["outcome"]?.string else { return ("· neue Analyse noch nicht übernommen", false) }
        let path = (c?["path"]?.strings ?? []).joined(separator: " › ")
        switch o {
        case "review":
            if let open = c?["decision"]?["subjectOpen"]?.strings, open.count >= 2 {
                return ("· neue Analyse: Fach offen – \(open.joined(separator: " oder ")) (nicht übernommen)", true)
            }
            return ("· neue Analyse: zu überprüfen (nicht übernommen)", true)
        case "suggest": return ("· neue Analyse: Vorschlag\(path.isEmpty ? "" : " " + path) (nicht übernommen)", true)
        case "auto": return ("· neue Analyse: \(path.isEmpty ? "automatisch" : path) (nicht übernommen)", false)
        case "wait": return ("· neue Analyse wartet auf die Erkennung", false)
        default: return ("· neue Analyse noch nicht übernommen", false)
        }
    }

    private func conf(_ c: JSONValue?) -> String {
        switch c?["confidence"]?.string { case "hoch": return "hohe Sicherheit"; case "mittel": return "mittlere Sicherheit"; default: return "geringe Sicherheit" }
    }

    private func load() async {
        info = try? await api?.get("notes/\(noteId)/organisation")
        // V8.2: which folders "Übernehmen" would create — said on the button, exactly like the organiser
        if info?["classification"]?["pending"]?.bool == true {
            let f: JSONValue? = try? await api?.get("notebook/proposals/\(noteId)/folders")
            newFolders = f?["newFolders"]?.strings ?? []
            confirms = f?["confirms"]?.bool == true
        } else { newFolders = []; confirms = false }
    }

    /// V8.2: approve or reject this document's pending proposal (explicit; a restore point is taken on approval)
    private func proposalButtons(removes: Bool) -> some View {
        HStack(spacing: 4) {
            Button(removes ? "Einordnung entfernen" : (newFolders.isEmpty ? "Übernehmen" : "Übernehmen (Ordner anlegen)")) {
                Task {
                    do {
                        _ = try await api!.post("notebook/proposals/\(noteId)/approve", as: JSONValue.self)
                        model.flash(removes ? "Einordnung entfernt (Wiederherstellungspunkt angelegt)" : "Vorschlag übernommen (Wiederherstellungspunkt angelegt)")
                    } catch { model.flash(error.localizedDescription) }
                    await load()
                }
            }
            .controlSize(.small).fixedSize().help((newFolders.isEmpty ? "" : "Neue Ordner: " + newFolders.joined(separator: "; ") + "\n")
                                      + "Nur dieses Dokument, als deine Entscheidung. Rückgängig unter „Notizbuch ordnen“ → Wiederherstellungspunkte.")
            Button("Ablehnen") {
                Task { _ = try? await api?.post("notebook/proposals/\(noteId)/reject", as: JSONValue.self); model.flash("Abgelehnt – nichts geändert"); await load() }
            }
            .controlSize(.small).fixedSize().help("Die bestehende Ordnung bleibt genau so, wie sie ist.")
        }
    }
}

// MARK: - Manual assignment (verified feedback for future classification)

struct SubjectEditor: View {
    let noteId: Int
    let info: JSONValue?
    var done: (JSONValue?) -> Void
    @Environment(\.api) private var api
    @State private var all: [CategoryRef] = []
    @State private var primary: Int?
    @State private var newPath = ""
    @State private var topics: [Int] = []
    @State private var addTopic: Int?
    @State private var genre = ""
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Einordnen").font(Theme.title(18))
            Text("Deine Einordnung hat Vorrang und wird nicht mehr automatisch geändert. ATLAS lernt daraus für ähnliche Dokumente. Die Datei selbst bleibt unverändert.")
                .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
            Text("Hauptthema").font(Theme.eyebrow).foregroundStyle(Theme.ink3)
            Picker("", selection: $primary) {
                Text("Neue Kategorie…").tag(Int?.none)
                ForEach(all) { c in Text(c.label).tag(Int?.some(c.id)) }
            }
            .labelsHidden()
            if primary == nil {
                TextField("Fach › Gebiet › Thema, z. B. Mathematik › Analysis › Ableitungen", text: $newPath).textFieldStyle(.roundedBorder)
            }
            Text("Weitere Themen").font(Theme.eyebrow).foregroundStyle(Theme.ink3)
            FlowLayout(spacing: 6) {
                ForEach(topics, id: \.self) { t in
                    HStack(spacing: 3) {
                        Text(all.first { $0.id == t }?.label ?? "…").font(Theme.caption)
                        Button { topics.removeAll { $0 == t } } label: { Image(systemName: "xmark").font(.system(size: 8, weight: .bold)) }
                            .buttonStyle(.plain)
                    }
                    .padding(.horizontal, 6).padding(.vertical, 3)
                    .background(Theme.surfaceSunken, in: RoundedRectangle(cornerRadius: 5))
                }
                Picker("", selection: $addTopic) {
                    Text("Thema hinzufügen…").tag(Int?.none)
                    ForEach(all.filter { $0.id != primary && !topics.contains($0.id) }) { c in Text(c.label).tag(Int?.some(c.id)) }
                }
                .labelsHidden().fixedSize()
                .onChange(of: addTopic) { if let t = addTopic { topics.append(t); addTopic = nil } }
            }
            Text("Art des Dokuments").font(Theme.eyebrow).foregroundStyle(Theme.ink3)
            Picker("", selection: $genre) {
                Text("Automatisch").tag("")
                ForEach(DocKind.genres, id: \.self) { Text(DocKind.genre($0) ?? $0).tag($0) }
            }
            .labelsHidden().fixedSize()
            if let error { ErrorBanner(message: error) }
            HStack {
                Button("Abbrechen") { done(nil) }.keyboardShortcut(.cancelAction)
                Spacer()
                Button("Einordnen") { save() }.buttonStyle(.borderedProminent).keyboardShortcut(.defaultAction)
                    .disabled(primary == nil && newPath.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(20).frame(width: 520)
        .task {
            all = ((try? await api?.get("notebook/categories", as: CategoryList.self))?.all ?? [])
                .sorted { $0.label.localizedStandardCompare($1.label) == .orderedAscending }
            let subs = info?["subjects"]?.array ?? []
            primary = subs.first { $0["role"]?.string == "primary" }?["subjectId"]?.int
            topics = subs.filter { $0["role"]?.string != "primary" }.compactMap { $0["subjectId"]?.int }
            genre = info?["genre"]?.string ?? ""
        }
    }

    private func save() {
        var body: [String: Any] = ["topics": topics.map { ["subject_id": $0] }, "genre": genre]
        if let p = primary {
            body["primary"] = ["subject_id": p]
        } else {
            let parts = newPath.components(separatedBy: CharacterSet(charactersIn: "›>")).map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
            body["primary"] = ["path": parts]
        }
        Task {
            do {
                let v: JSONValue = try await api!.put("notes/\(noteId)/subjects", body)
                done(v)
            } catch { self.error = error.localizedDescription }
        }
    }
}

// MARK: - Reorganising the whole notebook: analyse → preview → apply → (undo)

struct NotebookOrganiser: View {
    var onDone: () -> Void
    var open: (Int) -> Void
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var inventory: JSONValue?
    @State private var overview: NotebookOverview?
    @State private var preview: JSONValue?
    @State private var learning: JSONValue?
    @State private var snapshots: [JSONValue] = []
    @State private var job: Job?
    @State private var loadingPreview = false
    @State private var confirmApply = false
    @State private var confirmRollback: JSONValue?
    @State private var result: String?
    @State private var error: String?

    var body: some View {
        ScrollViewReader { proxy in
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Notizbuch ordnen").font(Theme.title(22))
                    Text("ATLAS liest jedes Dokument vollständig (alle Seiten, vorhandene Handschrift-Erkennung, PDF-Text, Markdown), bestimmt Fach, Themen und Art und schlägt eine Ordnung vor. Nichts wird übernommen, bevor du die Vorschau gesehen hast; Dateien werden nie verschoben oder gelöscht.")
                        .font(Theme.body).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                }
                if let error { ErrorBanner(message: error) }
                if let result { Label(result, systemImage: "checkmark.circle").font(Theme.body).foregroundStyle(Theme.good) }
                inventoryPanel
                stepAnalyse
                if loadingPreview { HStack { ProgressView().controlSize(.small); Text("Vorschau wird berechnet…").font(Theme.caption) } }
                if let p = preview { previewPanel(p) }
                learningPanel
                snapshotsPanel.id("organise-snapshots")
            }
            .padding(24).frame(maxWidth: 900, alignment: .leading)
            .frame(maxWidth: .infinity)
        }
        // inspection only (ATLAS_INSPECT, scripts/ui_inspect.sh nav scroll/organise-…): no input events needed
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasScrollTo"))) { n in
            if let id = n.object as? String, id.hasPrefix("organise-") { withAnimation { proxy.scrollTo(id, anchor: .top) } }
        }
        }
        .task { await load(); if (overview?.pending ?? 0) > 0 { await loadPreview() } }
        .confirmationDialog("Vorgeschlagene Ordnung übernehmen?", isPresented: $confirmApply) {
            Button("Übernehmen") { Task { await apply() } }
        } message: {
            Text("Nur noch nicht eingeordnete Dokumente: sichere werden eingeordnet (nur die unter „Neue Ordner bei Ordnung übernehmen“ gezeigten Ordner werden angelegt), Vorschläge nur in vorhandene Ordner – ein Vorschlag legt nie einen Ordner an. Bestehende Einordnungen werden dabei nie geändert; Änderungen bestätigst du einzeln. Deine eigenen Zuordnungen bleiben. Vorher wird ein Wiederherstellungspunkt angelegt.")
        }
        .confirmationDialog("Zu diesem Stand zurückkehren?", isPresented: Binding(get: { confirmRollback != nil }, set: { if !$0 { confirmRollback = nil } })) {
            Button("Wiederherstellen", role: .destructive) { if let s = confirmRollback { Task { await rollback(s) } } }
        } message: {
            Text("Fächer, Zuordnungen und Zusammenhänge werden auf „\(confirmRollback?["label"]?.string ?? "")“ zurückgesetzt. Dokumente werden nicht gelöscht; der aktuelle Stand wird vorher gesichert.")
        }
    }

    private func newCategoryList(_ cats: [JSONValue]) -> some View {
        let titles = Dictionary((preview?["documents"]?.array ?? []).compactMap { d in d["noteId"]?.int.map { ($0, d["title"]?.string ?? "") } },
                                uniquingKeysWith: { a, _ in a })
        return VStack(alignment: .leading, spacing: 2) {
            ForEach(Array(cats.enumerated()), id: \.offset) { _, c in
                HStack {
                    Text(c["path"]?.string ?? "").font(Theme.body)
                    Spacer()
                    let ids = (c["noteIds"]?.array ?? []).compactMap(\.int)
                    Text(ids.isEmpty ? "\(c["documents"]?.int ?? 0) Dok." : ids.map { "#\($0)" }.joined(separator: ", "))
                        .font(Theme.caption).foregroundStyle(Theme.ink3)
                        .help(ids.compactMap { titles[$0] }.joined(separator: "\n"))
                }
            }
        }
    }

    private var inventoryPanel: some View {
        Panel {
            VStack(alignment: .leading, spacing: 8) {
                SectionLabel(text: "Bestand")
                if let inv = inventory {
                    let types = inv["byType"]
                    FlowLayout(spacing: 16) {
                        stat("\(inv["notes"]?.int ?? 0)", "Dokumente")
                        ForEach(["handwritten", "pdf", "typed", "markdown", "research", "import"], id: \.self) { t in
                            if let n = types?[t]?.int, n > 0 { stat("\(n)", DocKind.label(t == "import" ? "document" : t)) }
                        }
                        stat("\(overview?.neverAnalysed ?? 0)", "noch nicht analysiert")
                        stat("\(overview?.review ?? 0)", "zu überprüfen")
                    }
                } else { ProgressView().controlSize(.small) }
            }
        }
    }

    private var stepAnalyse: some View {
        Panel {
            VStack(alignment: .leading, spacing: 10) {
                SectionLabel(text: "1 · Analysieren")
                Text("Unveränderte, bereits analysierte Dokumente werden übersprungen – ein abgebrochener Lauf setzt dort fort, wo er aufgehört hat. Etwa 30–60 Sekunden pro Dokument mit der lokalen KI.")
                    .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                if let job {
                    JobProgress(job: job, fallback: "Analysiert…")
                    Button("Abbrechen") { Task { _ = try? await api?.post("notebook/reorganise/cancel", as: JSONValue.self) } }.controlSize(.small)
                } else {
                    Button("Alle Dokumente analysieren") { Task { await analyse() } }.buttonStyle(.borderedProminent).tint(Theme.accent)
                }
            }
        }
    }

    @ViewBuilder
    private func previewPanel(_ p: JSONValue) -> some View {
        let s = p["stats"]
        Panel {
            VStack(alignment: .leading, spacing: 12) {
                SectionLabel(text: "2 · Vorschau")
                AutoFileToggle()
                let changes = (p["documents"]?.array ?? []).filter { $0["approval"]?.string == "individual" }
                if !changes.isEmpty {
                    Text("Änderungen an bestehenden Einordnungen (\(changes.count)) – einzeln bestätigen").font(Theme.heading).id("organise-changes")
                    Text("Eine neue Analyse weicht von der bestehenden Einordnung ab. Die bestehende Einordnung bleibt, bis du hier „Übernehmen“ wählst; „Ablehnen“ lässt alles, wie es ist. „Ordnung übernehmen“ ändert diese Dokumente nie.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                    ForEach(Array(changes.enumerated()), id: \.offset) { _, d in changeRow(d) }
                    Divider()
                }
                FlowLayout(spacing: 16) {
                    stat("\(s?["analysed"]?.int ?? 0)", "analysiert")
                    stat("\(s?["confident"]?.int ?? 0)", "automatisch einordnen", Theme.good)
                    stat("\(s?["suggested"]?.int ?? 0)", "als Vorschlag", Theme.caution)
                    stat("\(s?["review"]?.int ?? 0)", "zu überprüfen", Theme.caution)
                    if (s?["changes"]?.int ?? 0) > 0 { stat("\(s?["changes"]?.int ?? 0)", "Änderungen – einzeln bestätigen", Theme.caution) }
                    if (s?["rejected"]?.int ?? 0) > 0 { stat("\(s?["rejected"]?.int ?? 0)", "abgelehnt (bleibt wie es ist)") }
                    if (s?["versions"]?.int ?? 0) > 0 { stat("\(s?["versions"]?.int ?? 0)", "weitere Lesungen") }
                    if (s?["stale"]?.int ?? 0) > 0 { stat("\(s?["stale"]?.int ?? 0)", "neu zu analysieren", Theme.caution) }
                    if (s?["userKept"]?.int ?? 0) > 0 { stat("\(s?["userKept"]?.int ?? 0)", "von dir zugeordnet (bleibt)") }
                }
                // the two measurements, separately: how reliable the text is, how clear the subject is
                let rec = s?["recognition"]
                let recParts = [("verifiziert", "von dir korrigiert"), ("nichtNoetig", "getippt"), ("gut", "gut"),
                                ("eingeschraenkt", "eingeschränkt"), ("schlecht", "schlecht")]
                    .compactMap { k, l in (rec?[k]?.int ?? 0) > 0 ? "\(rec?[k]?.int ?? 0) \(l)" : nil }
                if !recParts.isEmpty {
                    Text("Erkennung: " + recParts.joined(separator: " · ")).font(Theme.caption).foregroundStyle(Theme.ink2)
                }
                let groups = (p["duplicateGroups"]?.array ?? []).filter { $0["state"]?.string != "dismissed" }
                if !groups.isEmpty {
                    Text("Gleiches Original mehrfach im Notizbuch").font(Theme.heading).id("organise-duplicates")
                    Text("Mehrere Lesungen derselben Datei werden nicht getrennt eingeordnet. Zusammengefasst bleibt eine Lesung sichtbar; die anderen bleiben mit allen Korrekturen erhalten und sind im Dokument abrufbar.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                    ForEach(Array(groups.enumerated()), id: \.offset) { _, g in duplicateGroup(g) }
                }
                let allCats = p["newCategories"]?.array ?? []
                // V8.2: only the first list is created by "Ordnung übernehmen"; the second only when you confirm that
                // single document (a suggestion or a change to an existing filing)
                let newCats = allCats.filter { $0["onBulk"]?.bool != false }
                let laterCats = allCats.filter { $0["onBulk"]?.bool == false }
                if !newCats.isEmpty {
                    Text("Neue Ordner bei „Ordnung übernehmen“ (\(newCats.count))").font(Theme.heading).id("organise-new")
                    newCategoryList(newCats)
                }
                if !laterCats.isEmpty {
                    Text("Neue Ordner nur bei einzelner Bestätigung (\(laterCats.count))").font(Theme.heading)
                    Text("Diese Ordner entstehen nur, wenn du das jeweilige Dokument einzeln übernimmst – nie durch „Ordnung übernehmen“.")
                        .font(Theme.caption).foregroundStyle(Theme.ink3)
                    newCategoryList(laterCats)
                }
                let merges = p["mergeCandidates"]?.array ?? []
                if !merges.isEmpty {
                    Text("Möglicherweise doppelte Kategorien").font(Theme.heading)
                    ForEach(Array(merges.enumerated()), id: \.offset) { _, m in
                        HStack {
                            Text("\(m["aLabel"]?.string ?? "") ↔ \(m["bLabel"]?.string ?? "")").font(Theme.body)
                            Text(m["why"]?.string ?? "").font(Theme.caption).foregroundStyle(Theme.ink3)
                            Spacer()
                            Button("Zusammenführen") {
                                Task {
                                    _ = try? await api?.post("notebook/categories/\(m["a"]?.int ?? 0)/merge", ["into": m["b"]?.int ?? 0], as: JSONValue.self)
                                    await loadPreview(); onDone()
                                }
                            }.controlSize(.small)
                        }
                    }
                }
                let overlaps = p["newCategoryOverlaps"]?.array ?? []
                if !overlaps.isEmpty {
                    Text("Neue Kategorien, die einer anderen ähneln").font(Theme.heading).id("organise-overlaps")
                    Text("Würden beim Übernehmen getrennt angelegt. Danach im Notizbuch per Rechtsklick zusammenführen, falls es dasselbe Thema ist.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                    ForEach(Array(overlaps.enumerated()), id: \.offset) { _, m in
                        HStack {
                            Text("\(m["aLabel"]?.string ?? "")\(m["aNew"]?.bool == true ? " (neu)" : "") ↔ \(m["bLabel"]?.string ?? "")\(m["bNew"]?.bool == true ? " (neu)" : "")")
                                .font(Theme.body)
                            Text(m["why"]?.string ?? "").font(Theme.caption).foregroundStyle(Theme.ink3)
                            Spacer()
                        }
                    }
                }
                let all = (p["documents"]?.array ?? []).filter { $0["userAssigned"]?.bool != true && $0["approval"]?.string != "individual" }
                let review = all.filter { ["review", "wait", "stale"].contains($0["outcome"]?.string ?? "review") }
                if !review.isEmpty {
                    Text("Zur Überprüfung (\(review.count))").font(Theme.heading).id("organise-review")
                    ForEach(Array(review.prefix(40).enumerated()), id: \.offset) { _, d in docRow(d) }
                }
                let suggested = all.filter { $0["outcome"]?.string == "suggest" }
                if !suggested.isEmpty {
                    Text("Vorschläge (\(suggested.count))").font(Theme.heading).id("organise-suggested")
                    ForEach(Array(suggested.prefix(60).enumerated()), id: \.offset) { _, d in docRow(d) }
                }
                let versions = all.filter { $0["outcome"]?.string == "version" }
                if !versions.isEmpty {
                    DisclosureGroup("Weitere Lesungen – werden nicht getrennt eingeordnet (\(versions.count))") {
                        VStack(alignment: .leading, spacing: 0) { ForEach(Array(versions.enumerated()), id: \.offset) { _, d in docRow(d) } }
                    }
                    .font(Theme.heading)
                }
                let docs = all.filter { $0["outcome"]?.string == "auto" }
                if !docs.isEmpty {
                    DisclosureGroup("Automatisch einordnen (\(docs.count))") {
                        VStack(alignment: .leading, spacing: 0) { ForEach(Array(docs.enumerated()), id: \.offset) { _, d in docRow(d) } }
                    }
                    .font(Theme.heading)
                }
                HStack {
                    Spacer()
                    Button("3 · Ordnung übernehmen") { confirmApply = true }.id("organise-apply")
                        .buttonStyle(.borderedProminent).tint(Theme.accent)
                        .disabled(job != nil || (s?["newProposals"]?.int ?? 0) + (s?["confirmations"]?.int ?? 0) == 0)
                        .help((s?["newProposals"]?.int ?? 0) == 0 ? "Keine Vorschläge für neue Dokumente – Änderungen bestätigst du oben einzeln" : "")
                }
            }
        }
    }

    private func docRow(_ d: JSONValue) -> some View {
        let outcome = d["outcome"]?.string ?? "review"
        let color: Color = ["auto": Theme.good, "suggest": Theme.caution, "version": Theme.ink3][outcome] ?? Theme.caution
        return VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
                Button(d["title"]?.string ?? "") { open(d["noteId"]?.int ?? 0) }.buttonStyle(.atlasLink).font(Theme.body)
                Text(DocKind.label(d["docType"]?.string)).font(Theme.caption).foregroundStyle(Theme.ink3)
                if let g = DocKind.genre(d["genre"]?.string) { Tag(text: g) }
                Spacer()
                // V8.2: a document already filed this way is not "about to be filed" — nothing happens to it
                let settled = (d["pending"]?.bool == false || d["confirms"]?.bool == true) && !(d["current"]?.array ?? []).isEmpty
                Text(settled ? "bereits so eingeordnet" : (d["outcomeLabel"]?.string ?? ""))
                    .font(Theme.caption.weight(.semibold)).foregroundStyle(settled ? Theme.ink3 : color)
            }
            let path = (d["path"]?.strings ?? []).joined(separator: " › ")
            if let open = d["subjectOpen"]?.strings, !open.isEmpty {
                // the subject is left to the user: no folder is shown as if it were proposed
                Label("Fach offen: " + open.joined(separator: " oder "), systemImage: "arrow.triangle.branch")
                    .font(Theme.caption).foregroundStyle(Theme.caution)
            } else if outcome != "version" {
                HStack(spacing: 6) {
                    Image(systemName: "folder").foregroundStyle(Theme.ink3)
                    Text(path.isEmpty ? "keine Zuordnung" : path).foregroundStyle(path.isEmpty ? Theme.caution : Theme.accent)
                    if !path.isEmpty && outcome != "stale" {   // a stale (old-version) result does not know this
                        Text(d["existingPath"]?.bool == true ? "vorhanden" : "neu").foregroundStyle(Theme.ink3)
                    }
                    let t = d["topics"]?.strings ?? []
                    if !t.isEmpty { Text("+ " + t.map { $0.components(separatedBy: " › ").last ?? $0 }.joined(separator: ", ")).foregroundStyle(Theme.ink2) }
                }
                .font(Theme.caption).lineLimit(1)
            }
            // the two measurements side by side (not for results of an older version: they are re-analysed first)
            if outcome != "stale" {
            HStack(spacing: 10) {
                let rl = d["recognitionLevel"]?.string ?? ""
                let open = d["openItems"]
                let openText = openItemsText(open)
                Label("Erkennung: \(d["recognitionLabel"]?.string ?? "–")" + (openText.isEmpty ? "" : " (offen: \(openText))"),
                      systemImage: ["gut": "checkmark.circle", "verifiziert": "checkmark.seal", "nicht_noetig": "keyboard",
                                    "eingeschraenkt": "exclamationmark.circle", "schlecht": "xmark.octagon"][rl] ?? "hourglass")
                    .foregroundStyle(["eingeschraenkt": Theme.caution, "schlecht": Theme.bad][rl] ?? Theme.ink2)
                if let cl = d["classificationLevel"]?.string {
                    Label("Einordnung: " + (["hoch": "eindeutig", "mittel": "nicht eindeutig", "gering": "unklar"][cl] ?? cl),
                          systemImage: cl == "hoch" ? "scope" : "questionmark.circle")
                        .foregroundStyle(cl == "hoch" ? Theme.ink2 : Theme.caution)
                }
            }
            .font(Theme.caption)
            }
            let reasons = (d["decisionReasons"]?.array ?? []).filter { $0["cause"]?.string != "Erkennung" || outcome == "version" }
            ForEach(Array(reasons.prefix(3).enumerated()), id: \.offset) { _, r in
                let conflict = r["kind"]?.string == "conflict"
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Image(systemName: conflict ? "minus.circle" : "plus.circle").foregroundStyle(conflict ? Theme.caution : Theme.good)
                    Text(r["text"]?.string ?? "").foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                }
                .font(Theme.caption)
            }
            let norm = d["normalised"]?.strings ?? []
            if !norm.isEmpty {
                Text(norm.prefix(2).joined(separator: " · ")).font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(2)
            }
            if d["approval"]?.string == "bulk" { proposalActions(d) }
        }
        .padding(.vertical, 6)
    }

    /// V8.2: one proposal that would change an existing filing — before / after / why, approve or reject.
    private func changeRow(_ d: JSONValue) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 6) {
                Button(d["title"]?.string ?? "") { open(d["noteId"]?.int ?? 0) }.buttonStyle(.atlasLink).font(Theme.body)
                Text("#\(d["noteId"]?.int ?? 0)").font(Theme.caption).foregroundStyle(Theme.ink3)
                Text(DocKind.label(d["docType"]?.string)).font(Theme.caption).foregroundStyle(Theme.ink3)
                Spacer()
            }
            filingLine("Bisher", d["current"]?.array ?? [], empty: "nicht eingeordnet")
            filingLine("Vorschlag", d["proposed"]?.array ?? [],
                       empty: d["removesFiling"]?.bool == true ? "keine Einordnung – das Dokument käme nach „Zu überprüfen“" : "keine Einordnung")
            Label("Erkennung: \(d["recognitionLabel"]?.string ?? "–")", systemImage: "text.viewfinder").font(Theme.caption).foregroundStyle(Theme.ink2)
            ForEach(Array((d["explanation"]?.strings ?? []).prefix(6).enumerated()), id: \.offset) { _, e in
                HStack(alignment: .firstTextBaseline, spacing: 4) {
                    Image(systemName: "arrow.right.circle").foregroundStyle(Theme.caution)
                    Text(e).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                }
                .font(Theme.caption)
            }
            proposalActions(d)
        }
        .padding(10)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.separator))
    }

    private func filingLine(_ title: String, _ items: [JSONValue], empty: String) -> some View {
        let role = ["primary": "", "topic": " (Thema)", "secondary": " (weiteres Fach)"]
        let text = items.map { ($0["label"]?.string ?? "") + (role[$0["role"]?.string ?? ""] ?? "")
                               + ($0["new"]?.bool == true ? " – neuer Ordner" : "")
                               + ($0["state"]?.string == "suggested" ? " – Vorschlag" : "") }.joined(separator: " · ")
        return HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(title).font(Theme.caption.weight(.semibold)).foregroundStyle(Theme.ink3).frame(width: 70, alignment: .leading)
            Image(systemName: "folder").foregroundStyle(Theme.ink3)
            Text(items.isEmpty ? empty : text).foregroundStyle(items.isEmpty ? Theme.caution : Theme.accent).fixedSize(horizontal: false, vertical: true)
        }
        .font(Theme.caption)
    }

    /// Übernehmen / Ablehnen for one document (explicit approval; a restore point is taken before "Übernehmen").
    private func proposalActions(_ d: JSONValue) -> some View {
        let nid = d["noteId"]?.int ?? 0
        let removes = d["removesFiling"]?.bool == true
        let newFolders = (d["proposed"]?.array ?? []).contains { $0["new"]?.bool == true }
        return HStack(spacing: 8) {
            if let r = d["proposal"]?["reason"]?.string { Text(r).font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(2) }
            Spacer()
            Button(removes ? "Einordnung entfernen" : (newFolders ? "Übernehmen (Ordner anlegen)" : "Übernehmen")) {
                Task { await decide(nid, approve: true) }
            }
            .controlSize(.small).disabled(job != nil)
            .help("Nur dieses Dokument – als deine Entscheidung. Vorher wird ein Wiederherstellungspunkt angelegt.")
            Button("Ablehnen") { Task { await decide(nid, approve: false) } }
                .controlSize(.small).disabled(job != nil)
                .help("Die bestehende Ordnung bleibt genau so, wie sie ist.")
        }
        .font(.system(size: 11))     // same size everywhere (inside a disclosure group the heading font was inherited)
    }

    private func decide(_ nid: Int, approve: Bool) async {
        result = nil; error = nil
        do {
            _ = try await api!.post("notebook/proposals/\(nid)/\(approve ? "approve" : "reject")", as: JSONValue.self)
            result = approve ? "Vorschlag übernommen (Wiederherstellungspunkt angelegt)" : "Vorschlag abgelehnt – nichts geändert"
            await load(); await loadPreview(); onDone()     // restore points, learning counts and the badge too
        } catch { self.error = error.localizedDescription }
    }

    @ViewBuilder
    private func duplicateGroup(_ g: JSONValue) -> some View {
        let gid = g["id"]?.int ?? 0
        let canonical = g["canonicalNoteId"]?.int
        let confirmed = g["state"]?.string == "confirmed"
        VStack(alignment: .leading, spacing: 4) {
            Text((g["label"]?.string ?? "Dubletten") + (confirmed ? " – zusammengefasst" : "")).font(Theme.body.weight(.semibold))
            ForEach(Array((g["members"]?.array ?? []).enumerated()), id: \.offset) { _, m in
                HStack(spacing: 6) {
                    Image(systemName: m["id"]?.int == canonical ? "star.fill" : "doc.on.doc").foregroundStyle(m["id"]?.int == canonical ? Theme.accent : Theme.ink3)
                    Button(m["title"]?.string ?? "") { open(m["id"]?.int ?? 0) }.buttonStyle(.atlasLink)
                    // readings often share a title ("Test"): source and date tell them apart
                    Text("\(m["source"]?.string ?? "") · \(Fmt.day(m["recognisedAt"]?.string ?? m["createdAt"]?.string))")
                        .foregroundStyle(Theme.ink2)
                    let o = openItemsText(m["openItems"])
                    Text("Erkennung: " + (m["recognition"]?["label"]?.string ?? "–") + (o.isEmpty ? "" : " (offen: \(o))")).foregroundStyle(Theme.ink3)
                    if m["id"]?.int == canonical { Text("wird angezeigt").foregroundStyle(Theme.accent) }
                    else if !confirmed {
                        Button("Diese anzeigen") {
                            Task { _ = try? await api?.post("notebook/duplicates/\(gid)/canonical", ["note_id": m["id"]?.int ?? 0], as: JSONValue.self); await loadPreview() }
                        }.controlSize(.small)
                    }
                }
                .font(Theme.caption)
            }
            if let why = g["canonicalReason"]?.string, !why.isEmpty {
                Text(why).font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
            }
            HStack {
                if confirmed {
                    Button("Wieder trennen") { Task { _ = try? await api?.post("notebook/duplicates/\(gid)/split", ["dismiss": false], as: JSONValue.self); await loadPreview(); onDone() } }
                } else {
                    Button("Als Versionen zusammenfassen") { Task { _ = try? await api?.post("notebook/duplicates/\(gid)/confirm", as: JSONValue.self); await loadPreview(); onDone() } }
                        .buttonStyle(.borderedProminent).tint(Theme.accent)
                    Button("Sind verschiedene Dokumente") { Task { _ = try? await api?.post("notebook/duplicates/\(gid)/split", as: JSONValue.self); await loadPreview() } }
                }
            }
            .controlSize(.small)
        }
        .padding(10).frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surfaceSunken, in: RoundedRectangle(cornerRadius: 8))
    }

    private var learningPanel: some View {
        Panel {
            VStack(alignment: .leading, spacing: 6) {
                SectionLabel(text: "Lernen aus deiner Ordnung")
                let d = learning?["decisions"]
                Text("Getrennt vom Handschrift-Lernen: deine Zuordnungen, Bestätigungen, Umbenennungen und Zusammenführungen. Ähnliche neue Dokumente werden an deinen Entscheidungen gemessen; zusammengeführte oder gelöschte Namen werden nicht wieder angelegt.")
                    .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                FlowLayout(spacing: 16) {
                    stat("\(learning?["verifiedDocuments"]?.int ?? 0)", "von dir eingeordnet")
                    stat("\((d?["accept"]?.int ?? 0))", "Vorschläge bestätigt")
                    stat("\((d?["rename"]?.int ?? 0) + (d?["merge"]?.int ?? 0) + (d?["move"]?.int ?? 0) + (d?["delete"]?.int ?? 0))", "Kategorie-Änderungen")
                    stat("\(learning?["aliases"]?.int ?? 0)", "bekannte Synonyme")
                    if let n = learning?["compared"]?.int, n > 0 {
                        stat("\(learning?["automaticAgreed"]?.int ?? 0)/\(n)", "automatisch schon richtig")
                    }
                }
            }
        }
    }

    private var snapshotsPanel: some View {
        Panel {
            VStack(alignment: .leading, spacing: 6) {
                SectionLabel(text: "Wiederherstellungspunkte")
                if snapshots.isEmpty {
                    Text("Noch keine – sie entstehen vor jeder Neuordnung und jeder Kategorie-Änderung.").font(Theme.caption).foregroundStyle(Theme.ink3)
                }
                ForEach(Array(snapshots.prefix(10).enumerated()), id: \.offset) { _, s in
                    HStack {
                        Text(s["label"]?.string ?? "").font(Theme.body).lineLimit(1)
                        Text(Fmt.relative(s["createdAt"]?.string ?? "")).font(Theme.caption).foregroundStyle(Theme.ink3)
                        Spacer()
                        Button("Zurückkehren…") { confirmRollback = s }.controlSize(.small)
                    }
                }
            }
        }
    }

    private func stat(_ v: String, _ label: String, _ color: Color = Theme.ink) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(v).font(Theme.title(20)).foregroundStyle(color)
            Text(label).font(Theme.caption).foregroundStyle(Theme.ink3)
        }
    }

    private func load() async {
        guard let api else { return }
        inventory = try? await api.get("notebook/inventory")
        overview = try? await api.get("notebook/overview")
        learning = try? await api.get("notebook/learning")
        snapshots = (try? await api.get("notebook/snapshots")) ?? []
        if job == nil, let b = overview?.bulk {
            job = try? await api.get("jobs/\(b.id)")
            if let id = job?.id { await follow(id) }
        }
    }

    private func loadPreview() async {
        loadingPreview = true
        defer { loadingPreview = false }
        do { preview = try await api?.get("notebook/reorganise/preview") } catch { self.error = error.localizedDescription }
    }

    private func follow(_ id: Int) async {
        do {
            let j = try await api!.waitForJob(id) { self.job = $0 }
            job = nil
            if j.kind == "notebook_apply" {
                let r = j.result
                result = "Übernommen: \(r?["applied"]?["auto"]?.int ?? 0) eingeordnet, \(r?["applied"]?["suggested"]?.int ?? 0) als Vorschlag, \(r?["applied"]?["notFiled"]?.int ?? 0) zu überprüfen; \(r?["links"]?.int ?? 0) Zusammenhänge"
                model.flash("Neue Ordnung übernommen")
            } else if let r = j.result {
                result = (r["cancelled"]?.bool == true ? "Abgebrochen – " : "") + "\(r["analysed"]?.int ?? 0) analysiert, \(r["skipped"]?.int ?? 0) unverändert übersprungen" +
                    ((r["failed"]?.int ?? 0) > 0 ? ", \(r["failed"]?.int ?? 0) nicht lesbar" : "") +
                    (r["secondsPerDocument"]?.double.map { String(format: " · %.0f s pro Dokument", $0) } ?? "")
            }
        } catch { job = nil; self.error = error.localizedDescription }
        await load(); await loadPreview(); onDone()
    }

    private func analyse() async {
        result = nil; error = nil
        guard let r: JobRef = try? await api?.post("notebook/reorganise/analyse") else { return }
        await follow(r.jobId)
    }

    private func apply() async {
        result = nil; error = nil
        do {
            let r: JobRef = try await api!.post("notebook/reorganise/apply")
            await follow(r.jobId)
        } catch { self.error = error.localizedDescription }
    }

    private func rollback(_ s: JSONValue) async {
        do {
            let r: JSONValue = try await api!.post("notebook/snapshots/\(s["id"]?.int ?? 0)/rollback")
            result = "Wiederhergestellt: \(r["label"]?.string ?? "")"
            await load(); await loadPreview(); onDone()
        } catch { self.error = error.localizedDescription }
    }
}

// MARK: - V8.1: several readings of one original (version group)

/// "3 Lesungen desselben Originals" with links, or "weitere Lesung von …" on a folded reading. Nothing is shown for
/// documents without a group.
struct VersionsLine: View {
    let noteId: Int
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var group: JSONValue?

    var body: some View {
        Group {
            if let g = group, let members = g["members"]?.array, members.count > 1 {
                let canonical = g["canonicalNoteId"]?.int
                let confirmed = g["state"]?.string == "confirmed"
                HStack(spacing: 6) {
                    Image(systemName: "doc.on.doc").foregroundStyle(Theme.ink3)
                    if confirmed && canonical != noteId, let c = members.first(where: { $0["id"]?.int == canonical }) {
                        Text("Weitere Lesung von").foregroundStyle(Theme.ink2)
                        Button(c["title"]?.string ?? "") { model.open(.notebook, .note(canonical ?? 0)) }.buttonStyle(.atlasLink)
                    } else {
                        // V8.1.3: readings are named by their document number (as in the organiser and its reasons:
                        // "wie Dokument #3"), with source and date; the one on screen is marked, not a link
                        Text("\(members.count) Lesungen desselben Originals" + (confirmed ? "" : " (Vorschlag)") + ":").foregroundStyle(Theme.ink2)
                        ForEach(Array(members.enumerated()), id: \.offset) { i, m in
                            if i > 0 { Text("·").foregroundStyle(Theme.ink3) }
                            member(m, canonical: canonical)
                        }
                    }
                }
                .font(Theme.caption).lineLimit(1)
                .frame(maxWidth: .infinity, alignment: .leading)      // was centred in the studio header
            } else {
                // a view with no content never appears, so its .task would never load the group
                Color.clear.frame(height: 0)
            }
        }
        .task(id: noteId) { group = (try? await api?.get("notes/\(noteId)/versions", as: JSONValue.self))?["group"] }
    }
}

extension VersionsLine {
    /// "#6 Studio 23. Nov. 2026" — a link, or marked when it is the reading on screen
    @ViewBuilder
    func member(_ m: JSONValue, canonical: Int?) -> some View {
        let mid = m["id"]?.int ?? 0
        let label = Self.memberLabel(m, canonical: canonical)
        Group {
            if mid == noteId {
                Text(label + " (diese)").fontWeight(.semibold).foregroundStyle(Theme.ink)
            } else {
                Button(label) { model.open(.notebook, .note(mid)) }.buttonStyle(.atlasLink)
            }
        }
        .help(Self.memberHelp(m, canonical: canonical))
    }

    static func memberDate(_ m: JSONValue) -> String { Fmt.day(m["recognisedAt"]?.string ?? m["createdAt"]?.string) }

    static func memberLabel(_ m: JSONValue, canonical: Int?) -> String {
        let mid = m["id"]?.int ?? 0
        let src = m["source"]?.string == "Handschrift-Studio" ? "Studio" : "Import"
        return "#\(mid) \(src) \(memberDate(m))" + (mid == canonical ? " ★" : "")
    }

    static func memberHelp(_ m: JSONValue, canonical: Int?) -> String {
        let mid = m["id"]?.int ?? 0
        let reasons: [String] = m["recognition"]?["reasons"]?.strings ?? []
        var t = "#\(mid) „\(m["title"]?.string ?? "")“ · \(m["source"]?.string ?? "") · \(memberDate(m))"
        t += "\nErkennung: " + (m["recognition"]?["label"]?.string ?? "–")
        if !reasons.isEmpty { t += " – " + reasons.joined(separator: ", ") }
        if mid == canonical { t += "\n★ wird angezeigt, wenn du die Lesungen zusammenfasst" }
        return t
    }
}

/// "2 Formeln, 1 Seite" — open recognition items, singular and plural.
func openItemsText(_ open: JSONValue?) -> String {
    [("words", "Wort", "Wörter"), ("formulas", "Formel", "Formeln"), ("regions", "Bereich", "Bereiche"), ("pages", "Seite", "Seiten")]
        .compactMap { k, one, many in
            let n = open?[k]?.int ?? 0
            return n > 0 ? "\(n) \(n == 1 ? one : many)" : nil
        }
        .joined(separator: ", ")
}


/// V8.2: "Neue Dokumente automatisch einordnen" (default off) — persisted in the engine's settings.
struct AutoFileToggle: View {
    @Environment(\.api) private var api
    @State private var on = false
    @State private var loaded = false

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Toggle("Neue Dokumente automatisch einordnen", isOn: Binding(get: { on }, set: { v in
                on = v
                Task { if let r: JSONValue = try? await api?.put("notebook/settings", ["auto_file": v]) { on = r["autoFile"]?.bool ?? v } }
            }))
            .toggleStyle(.switch).controlSize(.small).disabled(!loaded)
            Text(on ? "An: sichere neue Dokumente mit zuverlässiger Erkennung kommen automatisch in vorhandene Ordner. Neue Ordner, Vorschläge und Änderungen an bestehenden Einordnungen warten hier auf deine Bestätigung."
                    : "Aus: neue Dokumente werden analysiert, aber nichts wird eingeordnet und kein Ordner angelegt – alles wartet hier auf deine Bestätigung.")
                .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
        }
        .task {
            if let r: JSONValue = try? await api?.get("notebook/settings") { on = r["autoFile"]?.bool ?? false }
            loaded = true
        }
    }
}
