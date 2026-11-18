import SwiftUI
import UniformTypeIdentifiers

struct LibraryResource: Decodable, Identifiable, Hashable {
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
    let favourite: Int
    let readingStatus: String
    let localPath: String?
    let tags: [String]
    let collections: [NamedRef]
    let programmes: [ProgrammeRef]
    let concepts: [NamedRef]
    let annotationCount: Int
    let annotations: [Annotation]?

    var asResource: Resource {
        Resource(id: id, kind: kind, title: title, authors: authors, url: url ?? localPath.map { URL(fileURLWithPath: $0).absoluteString },
                 source: source, institution: institution, year: year, publisher: publisher, description: description,
                 difficulty: difficulty, access: access, language: language, metadata: metadata, verification: verification,
                 accessedAt: accessedAt, rankScore: nil, rationale: nil, signals: nil, favourite: favourite,
                 readingStatus: readingStatus, moduleId: nil)
    }
}

struct NamedRef: Decodable, Hashable { let id: Int; let name: String }
struct ProgrammeRef: Decodable, Hashable { let id: Int; let title: String }
struct Annotation: Decodable, Hashable, Identifiable { let id: Int; let page: Int?; let body: String; let createdAt: String }
struct CollectionInfo: Decodable, Hashable, Identifiable { let id: Int; let name: String; let count: Int }
struct TagInfo: Decodable, Hashable { let name: String; let count: Int }
struct LibraryPayload: Decodable { let resources: [LibraryResource]; let collections: [CollectionInfo]; let tags: [TagInfo] }

enum LibraryFilter: Hashable {
    case all, favourites, kind(String), status(String), collection(Int), tag(String)
}

struct LibraryView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var tab = "library"
    @State private var data: LibraryPayload?
    @State private var filter: LibraryFilter = .all
    @State private var query = ""
    @State private var selected: Int?
    @State private var showAddLink = false
    @State private var error: String?
    @State private var dropTargeted = false

    var body: some View {
        VStack(spacing: 0) {
            if tab == "library" { libraryBody } else { ResearchWorkspace() }
        }
        .toolbar {
            ToolbarItem(placement: .principal) {
                Picker("", selection: $tab) {
                    Text("Bibliothek").tag("library")
                    Text("Recherche").tag("research")
                }
                .pickerStyle(.segmented).frame(width: 220)
            }
            if tab == "library" {
                ToolbarItem {
                    Menu {
                        Button("Link oder DOI hinzufügen…") { showAddLink = true }
                        Button("PDF importieren…") { importPDF() }
                    } label: { Label("Hinzufügen", systemImage: "plus") }
                }
            }
        }
        .sheet(isPresented: $showAddLink) { AddLinkSheet { Task { await load() } } }
        .task {
            await load()
            consumeRoute()
        }
        .onChange(of: model.route) { consumeRoute() }
    }

    private var libraryBody: some View {
        HStack(spacing: 0) {
            filters.frame(width: 210).background(Theme.surfaceSunken.opacity(0.5))
            Divider()
            VStack(spacing: 0) {
                HStack {
                    Image(systemName: "magnifyingglass").foregroundStyle(Theme.ink3)
                    TextField("Bibliothek durchsuchen", text: $query).textFieldStyle(.plain).onSubmit { Task { await load() } }
                }
                .padding(.horizontal, 12).padding(.vertical, 8)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: 7))
                .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(Theme.separator, lineWidth: 0.5))
                .padding(12)
                if let error { ErrorBanner(message: error).padding(.horizontal, 12) }
                list
            }
            .frame(minWidth: 380)
            .background(dropTargeted ? Theme.accentSoft.opacity(0.4) : Theme.canvas)
            .onDrop(of: [.fileURL, .url], isTargeted: $dropTargeted, perform: handleDrop)
            if let sel = selected {
                Divider()
                ResourceInspector(resourceId: sel, collections: data?.collections ?? [], onChange: { Task { await load() } },
                                  onDelete: { selected = nil; Task { await load() } })
                    .frame(width: 340)
                    .id(sel)
            }
        }
    }

    private var filters: some View {
        List {
            Section {
                Label("Alle Ressourcen", systemImage: "tray.full").selectableRow(selected: filter == LibraryFilter.all) { filter = LibraryFilter.all; Task { await load() } }
                Label("Favoriten", systemImage: "star").selectableRow(selected: filter == LibraryFilter.favourites) { filter = LibraryFilter.favourites; Task { await load() } }
            }
            Section("Art") {
                Label("Bücher", systemImage: "book.closed").selectableRow(selected: filter == LibraryFilter.kind("book")) { filter = LibraryFilter.kind("book"); Task { await load() } }
                Label("Vorlesungen & Videos", systemImage: "play.rectangle").selectableRow(selected: filter == LibraryFilter.kind("video")) { filter = LibraryFilter.kind("video"); Task { await load() } }
                Label("Universitätskurse", systemImage: "building.columns").selectableRow(selected: filter == LibraryFilter.kind("course")) { filter = LibraryFilter.kind("course"); Task { await load() } }
                Label("Publikationen", systemImage: "doc.text").selectableRow(selected: filter == LibraryFilter.kind("paper")) { filter = LibraryFilter.kind("paper"); Task { await load() } }
                Label("Interaktiv", systemImage: "slider.horizontal.below.square.and.square.filled").selectableRow(selected: filter == LibraryFilter.kind("interactive")) { filter = LibraryFilter.kind("interactive"); Task { await load() } }
                Label("PDFs", systemImage: "doc").selectableRow(selected: filter == LibraryFilter.kind("pdf")) { filter = LibraryFilter.kind("pdf"); Task { await load() } }
                Label("Webseiten", systemImage: "globe").selectableRow(selected: filter == LibraryFilter.kind("website")) { filter = LibraryFilter.kind("website"); Task { await load() } }
            }
            Section("Lese ich") {
                Label("Geplant", systemImage: "bookmark").selectableRow(selected: filter == LibraryFilter.status("planned")) { filter = LibraryFilter.status("planned"); Task { await load() } }
                Label("Lese ich", systemImage: "book").selectableRow(selected: filter == LibraryFilter.status("reading")) { filter = LibraryFilter.status("reading"); Task { await load() } }
                Label("Gelesen", systemImage: "checkmark.circle").selectableRow(selected: filter == LibraryFilter.status("finished")) { filter = LibraryFilter.status("finished"); Task { await load() } }
            }
            Section("Sammlungen") {
                ForEach(data?.collections ?? []) { c in
                    Label(c.name, systemImage: "folder").badge(c.count).selectableRow(selected: filter == LibraryFilter.collection(c.id)) { filter = LibraryFilter.collection(c.id); Task { await load() } }
                        .contextMenu {
                            Button("Sammlung löschen", role: .destructive) {
                                Task { try? await api?.delete("collections/\(c.id)"); filter = .all; await load() }
                            }
                        }
                }
                Button { newCollection() } label: { Label("Neue Sammlung…", systemImage: "plus") }
                    .buttonStyle(.plain).foregroundStyle(Theme.ink2)
            }
            if let tags = data?.tags, !tags.isEmpty {
                Section("Schlagwörter") {
                    ForEach(tags, id: \.name) { t in Label(t.name, systemImage: "tag").badge(t.count).selectableRow(selected: filter == LibraryFilter.tag(t.name)) { filter = LibraryFilter.tag(t.name); Task { await load() } } }
                }
            }
        }
        .listStyle(.sidebar)
        .scrollContentBackground(.hidden)
    }

    @ViewBuilder
    private var list: some View {
        let items = data?.resources ?? []
        if data != nil && items.isEmpty {
            EmptyState(symbol: "books.vertical", title: "Hier ist noch nichts",
                       message: "Hier erscheinen die Ressourcen, die ATLAS für deine Lernprogramme findet. Du kannst auch Links, DOIs und PDFs hinzufügen – oder sie auf dieses Fenster ziehen.")
        } else {
            List {
                ForEach(items) { r in
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: r.asResource.symbol).foregroundStyle(Theme.ink2).frame(width: 18).padding(.top, 2)
                        VStack(alignment: .leading, spacing: 3) {
                            HStack(spacing: 4) {
                                if r.favourite != 0 { Image(systemName: "star.fill").font(.system(size: 9)).foregroundStyle(Theme.caution) }
                                Text(r.title).font(Theme.body.weight(.medium)).lineLimit(2)
                            }
                            Text([r.authors, r.institution, r.metadata?["channel"]?.string, r.year.map(String.init)].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                                .font(Theme.caption).foregroundStyle(Theme.ink2).lineLimit(1)
                            HStack(spacing: 4) {
                                Tag(text: r.asResource.kindLabel)
                                if let a = r.asResource.accessLabel { Tag(text: a.0, color: a.1) }
                                if r.readingStatus != "none" { Tag(text: Fmt.de(r.readingStatus), color: Theme.info) }
                                ForEach(r.tags.prefix(3), id: \.self) { Tag(text: "#" + $0, color: Theme.accent) }
                                if r.annotationCount > 0 { Tag(text: "\(r.annotationCount) \(r.annotationCount == 1 ? "Anmerkung" : "Anmerkungen")") }
                            }
                        }
                    }
                    .padding(.vertical, 4)
                    .selectableRow(selected: selected == r.id) { selected = r.id }
                    .contextMenu {
                        if let u = r.url, let url = URL(string: u) { Button("Öffnen") { NSWorkspace.shared.open(url) } }
                        if let p = r.localPath { Button("PDF öffnen") { NSWorkspace.shared.open(URL(fileURLWithPath: p)) } }
                        Menu("Zur Sammlung hinzufügen") {
                            ForEach(data?.collections ?? []) { c in
                                Button(c.name) { Task { _ = try? await api?.post("collections/\(c.id)/items", ["resource_id": r.id], as: OK.self); await load() } }
                            }
                        }
                    }
                }
            }
            .listStyle(.inset)
            .scrollContentBackground(.hidden)
        }
    }

    private func consumeRoute() {
        if case .resource(let rid) = model.route { tab = "library"; selected = rid; model.route = nil }
        if case .research = model.route { tab = "research"; model.route = nil }
    }

    // MARK: actions

    private func load() async {
        guard let api else { return }
        var q: [String: String] = [:]
        switch filter {
        case .all: break
        case .favourites: q["favourite"] = "true"
        case .kind(let k): q["kind"] = k
        case .status(let s): q["status"] = s
        case .collection(let c): q["collection"] = String(c)
        case .tag(let t): q["tag"] = t
        }
        if !query.isEmpty { q["q"] = query }
        do { data = try await api.get("library", query: q); error = nil } catch { self.error = error.localizedDescription }
    }

    private func newCollection() {
        let a = NSAlert()
        a.messageText = "Neue Sammlung"
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 240, height: 24))
        a.accessoryView = field
        a.addButton(withTitle: "Erstellen"); a.addButton(withTitle: "Abbrechen")
        a.window.initialFirstResponder = field
        guard a.runModal() == .alertFirstButtonReturn, !field.stringValue.isEmpty else { return }
        Task { _ = try? await api?.post("collections", ["name": field.stringValue], as: JSONValue.self); await load() }
    }

    private func importPDF() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.pdf]
        panel.allowsMultipleSelection = true
        guard panel.runModal() == .OK else { return }
        upload(panel.urls)
    }

    private func upload(_ urls: [URL]) {
        guard let api, !urls.isEmpty else { return }
        Task {
            do {
                let _: [LibraryResource] = try await api.upload("library/files", files: urls)
                model.flash("\(urls.count) \(urls.count == 1 ? "Datei" : "Dateien") hinzugefügt")
                await load()
            } catch { self.error = error.localizedDescription }
        }
    }

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        for p in providers {
            if p.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                _ = p.loadObject(ofClass: URL.self) { url, _ in
                    guard let url, url.pathExtension.lowercased() == "pdf" else { return }
                    Task { @MainActor in upload([url]) }
                }
            } else if p.canLoadObject(ofClass: URL.self) {
                _ = p.loadObject(ofClass: URL.self) { url, _ in
                    guard let url else { return }
                    Task { @MainActor in
                        do {
                            let _: LibraryResource = try await api!.post("library/url", ["url": url.absoluteString])
                            await load()
                        } catch { self.error = error.localizedDescription }
                    }
                }
            }
        }
        return true
    }
}

struct AddLinkSheet: View {
    var onAdded: () -> Void
    @Environment(\.api) private var api
    @Environment(\.dismiss) private var dismiss
    @State private var url = ""
    @State private var working = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Zur Bibliothek hinzufügen").font(Theme.title(18))
            Text("Eine Webseite, ein YouTube-Video oder eine Playlist, ein PDF-Link oder eine DOI. ATLAS prüft, ob es existiert, und liest den Titel.")
                .font(Theme.caption).foregroundStyle(Theme.ink2)
            TextField("https://… or 10.xxxx/…", text: $url).textFieldStyle(.roundedBorder).onSubmit(add)
            if let error { ErrorBanner(message: error) }
            HStack {
                Spacer()
                Button("Abbrechen") { dismiss() }.keyboardShortcut(.cancelAction)
                Button(working ? "Wird geprüft…" : "Hinzufügen") { add() }.keyboardShortcut(.defaultAction).disabled(url.isEmpty || working)
            }
        }
        .padding(20).frame(width: 460)
    }

    private func add() {
        guard let api else { return }
        working = true
        Task {
            defer { working = false }
            do {
                let _: LibraryResource = try await api.post("library/url", ["url": url])
                onAdded(); dismiss()
            } catch { self.error = error.localizedDescription }
        }
    }
}

struct ResourceInspector: View {
    let resourceId: Int
    let collections: [CollectionInfo]
    var onChange: () -> Void
    var onDelete: () -> Void
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var r: LibraryResource?
    @State private var newNote = ""
    @State private var notePage = ""
    @State private var tagText = ""

    var body: some View {
        ScrollView {
            if let r {
                VStack(alignment: .leading, spacing: 14) {
                    Text(r.asResource.kindLabel.uppercased()).font(Theme.eyebrow).foregroundStyle(Theme.accent)
                    Text(r.title).font(Theme.title(18)).textSelection(.enabled)
                    if let a = r.authors, !a.isEmpty { Text(a).font(Theme.body).foregroundStyle(Theme.ink2) }
                    HStack {
                        if let u = r.url, let url = URL(string: u) { Button("Öffnen") { NSWorkspace.shared.open(url) } }
                        if let p = r.localPath { Button("PDF öffnen") { NSWorkspace.shared.open(URL(fileURLWithPath: p)) } }
                        Picker("", selection: Binding(get: { r.readingStatus }, set: { s in patch(["reading_status": s]) })) {
                            Text("Nicht begonnen").tag("none"); Text("Geplant").tag("planned"); Text("Lese ich").tag("reading"); Text("Gelesen").tag("finished")
                        }
                        .labelsHidden().frame(width: 120)
                        Button { patch(["favourite": r.favourite == 0 ? 1 : 0]) } label: {
                            Image(systemName: r.favourite != 0 ? "star.fill" : "star")
                        }
                        .foregroundStyle(r.favourite != 0 ? Theme.caution : Theme.ink3)
                    }
                    .controlSize(.small)
                    HStack(spacing: 5) {
                        Tag(text: r.asResource.kindLabel)
                        if let d = r.difficulty { Tag(text: Fmt.de(d), color: difficultyColor(d)) }
                        if let a = r.asResource.accessLabel { Tag(text: a.0, color: a.1) }
                        if r.metadata?["peer_reviewed"]?.bool == true { Tag(text: "Begutachtet (Peer Review)", color: Theme.good) }
                        if r.metadata?["preprint"]?.bool == true { Tag(text: "Preprint", color: Theme.caution) }
                    }
                    if let i = r.institution ?? r.publisher { Text([i, r.year.map(String.init)].compactMap { $0 }.joined(separator: " · ")).font(Theme.caption).foregroundStyle(Theme.ink2) }
                    ResourceDetailsView(resource: r.asResource).id(r.hashValue)
                    if !r.programmes.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            SectionLabel(text: "Verwendet in")
                            ForEach(r.programmes, id: \.id) { p in
                                Button(p.title) { model.open(.learning, .programme(p.id)) }.buttonStyle(.atlasLink).font(Theme.caption)
                            }
                        }
                    }
                    if !r.concepts.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            SectionLabel(text: "Konzepte")
                            FlowLayout(spacing: 4) {
                                ForEach(r.concepts, id: \.id) { c in
                                    Button { model.open(.graph, .concept(c.id)) } label: { Tag(text: c.name) }.buttonStyle(.plain)
                                }
                            }
                        }
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel(text: "Schlagwörter")
                        TextField("Schlagwörter, durch Komma getrennt", text: $tagText).textFieldStyle(.roundedBorder).font(Theme.caption)
                            .onSubmit { saveTags() }
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel(text: "Sammlungen")
                        ForEach(collections) { c in
                            Toggle(c.name, isOn: Binding(get: { r.collections.contains { $0.id == c.id } }, set: { on in
                                Task {
                                    if on { _ = try? await api?.post("collections/\(c.id)/items", ["resource_id": r.id], as: OK.self) }
                                    else { try? await api?.delete("collections/\(c.id)/items/\(r.id)") }
                                    await load(); onChange()
                                }
                            }))
                            .toggleStyle(.checkbox).font(Theme.caption)
                        }
                        if collections.isEmpty { Text("Noch keine Sammlungen.").font(Theme.caption).foregroundStyle(Theme.ink3) }
                    }
                    VStack(alignment: .leading, spacing: 8) {
                        SectionLabel(text: "Anmerkungen")
                        ForEach(r.annotations ?? []) { a in
                            VStack(alignment: .leading, spacing: 2) {
                                if let p = a.page { Text("Seite \(p)").font(Theme.caption).foregroundStyle(Theme.ink3) }
                                Text(a.body).font(Theme.body).textSelection(.enabled)
                            }
                            .contextMenu { Button("Löschen", role: .destructive) { Task { try? await api?.delete("annotations/\(a.id)"); await load() } } }
                        }
                        TextField("Anmerkung hinzufügen…", text: $newNote, axis: .vertical).textFieldStyle(.roundedBorder).lineLimit(2...6)
                        HStack {
                            TextField("Seite", text: $notePage).textFieldStyle(.roundedBorder).frame(width: 60)
                            Spacer()
                            Button("Anmerkung hinzufügen") { addNote() }.disabled(newNote.isEmpty)
                        }
                        .controlSize(.small)
                    }
                    Divider()
                    Button("Aus der Bibliothek entfernen", role: .destructive) {
                        Task { try? await api?.delete("resources/\(r.id)"); onDelete() }
                    }
                    .controlSize(.small)
                }
                .padding(16)
            } else {
                ProgressView().padding(40)
            }
        }
        .background(Theme.canvas)
        .task { await load() }
    }

    private func load() async {
        r = try? await api?.get("resources/\(resourceId)")
        tagText = r?.tags.joined(separator: ", ") ?? ""
    }

    private func patch(_ body: [String: Any]) {
        Task {
            _ = try? await api?.send("PATCH", "resources/\(resourceId)", json: body, as: JSONValue.self)
            await load(); onChange()
        }
    }

    private func saveTags() {
        let tags = tagText.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        Task { _ = try? await api?.put("resources/\(resourceId)/tags", ["tags": tags], as: JSONValue.self); await load(); onChange() }
    }

    private func addNote() {
        var body: [String: Any] = ["body": newNote]
        if let p = Int(notePage) { body["page"] = p }
        Task {
            _ = try? await api?.post("resources/\(resourceId)/annotations", body, as: JSONValue.self)
            newNote = ""; notePage = ""
            await load(); onChange()
        }
    }
}
