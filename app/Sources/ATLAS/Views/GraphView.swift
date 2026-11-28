import SwiftUI

struct GraphNode: Decodable, Identifiable, Hashable {
    let id: String
    let type: String
    let label: String
    let ref: Int?
    let level: String?
    let score: Double?
    let description: String?
    let category: String?
    let degree: Int
}
struct GraphEdge: Decodable, Hashable { let source: String; let target: String; let type: String; let weight: Double? }
struct GraphData: Decodable {
    struct Stats: Decodable { let concepts: Int; let programmes: Int; let bridges: Int }
    let nodes: [GraphNode]
    let edges: [GraphEdge]
    let stats: Stats
}

struct ConceptDetail: Decodable {
    struct Related: Decodable, Hashable { let id: Int; let name: String; let relation: String; let dir: String }
    struct Evidence: Decodable, Hashable { let at: String; let source: String; let score: Double }
    struct Ref: Decodable, Hashable { let id: Int; let title: String; var evidence: String? = nil }
    struct Res: Decodable, Hashable { let id: Int; let title: String; let kind: String; let url: String? }
    let id: Int
    let name: String
    let description: String?
    let programmeTitle: String?
    let programmeId: Int?
    let moduleTitle: String?
    let mastery: Mastery
    let evidence: [Evidence]
    let related: [Related]
    let notes: [Ref]
    let resources: [Res]
    let srs: JSONValue?
}

private let structural: Set<String> = ["contains", "covers", "teaches", "notes", "related", "prerequisite"]

struct GraphView: View {
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var data: GraphData?
    @State private var pos: [String: CGPoint] = [:]
    @State private var offset: CGSize = .zero
    @State private var dragStart: CGSize = .zero
    @State private var scale: CGFloat = 1
    @State private var scaleStart: CGFloat = 1
    @State private var selected: GraphNode?
    @State private var hovered: String?
    @State private var search = ""
    @State private var hidden: Set<String> = ["book", "paper", "course", "lecture", "resource"]
    @State private var job: Job?
    @State private var layoutTask: Task<Void, Never>?
    @State private var viewSize: CGSize = CGSize(width: 900, height: 700)

    var body: some View {
        HStack(spacing: 0) {
            VStack(spacing: 0) {
                controls
                Divider()
                if let d = data, !d.nodes.isEmpty {
                    GeometryReader { geo in
                        canvas(d, size: geo.size)
                            .onAppear { viewSize = geo.size }
                            .onChange(of: geo.size) { viewSize = geo.size }
                    }
                } else if data != nil {
                    EmptyState(symbol: "point.3.connected.trianglepath.dotted", title: "Dein Wissensgraph ist noch leer",
                               message: "Er wächst mit deinem Lernen: Jedes Lernprogramm, Konzept, jede Notiz und Ressource wird ein Knoten, verbunden mit dem, worauf sie sich bezieht.")
                } else {
                    ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
                }
            }
            if let s = selected {
                Divider()
                NodeInspector(node: s, onClose: { selected = nil }).frame(width: 320).id(s.id)
            }
        }
        .background(Theme.canvas)
        .task {
            await load()
            if case .concept(let cid) = model.route {
                model.route = nil
                selected = data?.nodes.first { $0.id == "c\(cid)" }
                hidden.remove("concept")
            }
        }
        .onDisappear { layoutTask?.cancel() }
        .onChange(of: model.route) {
            if case .concept(let cid) = model.route {
                model.route = nil
                hidden.remove("concept")
                selected = data?.nodes.first { $0.id == "c\(cid)" }
            }
        }
    }

    private var controls: some View {
        HStack(spacing: 10) {
            HStack {
                Image(systemName: "magnifyingglass").foregroundStyle(Theme.ink3)
                TextField("Konzept suchen", text: $search).textFieldStyle(.plain).frame(width: 170)
                    .onSubmit { focusSearch() }
            }
            .padding(.horizontal, 8).padding(.vertical, 5)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: 6))
            .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(Theme.separator, lineWidth: 0.5))
            Menu {
                ForEach([("subject", "Fächer"), ("programme", "Lernprogramme"), ("concept", "Konzepte"), ("note", "Notizen"),
                         ("book", "Bücher"), ("lecture", "Vorlesungen"), ("paper", "Publikationen"), ("course", "Kurse")], id: \.0) { t in
                    Toggle(t.1, isOn: Binding(get: { !hidden.contains(t.0) }, set: { on in
                        if on { hidden.remove(t.0) } else { hidden.insert(t.0) }
                        if let d = data { fit(d) }
                    }))
                }
            } label: { Label("Anzeigen", systemImage: "line.3.horizontal.decrease.circle") }
                .menuStyle(.borderlessButton).fixedSize()
            Spacer()
            if let job {
                JobProgress(job: job, fallback: "Suche Verbindungen…").font(Theme.caption)
            } else {
                Button("Verbindungen finden") { findBridges() }.controlSize(.small)
                    .help("Das lokale Modell nach Verbindungen zwischen deinen Fächern suchen lassen")
            }
            Button { if let d = data { fit(d) } } label: { Image(systemName: "arrow.up.left.and.down.right.magnifyingglass") }
                .buttonStyle(.borderless).help("Graph an Fenster anpassen")
        }
        .padding(.horizontal, 14).padding(.vertical, 8)
    }

    private func visible(_ d: GraphData) -> (nodes: [GraphNode], edges: [GraphEdge]) {
        let nodes = d.nodes.filter { !hidden.contains($0.type) }
        let ids = Set(nodes.map(\.id))
        return (nodes, d.edges.filter { ids.contains($0.source) && ids.contains($0.target) })
    }

    private func canvas(_ d: GraphData, size: CGSize) -> some View {
        let (nodes, edges) = visible(d)
        let center = CGPoint(x: size.width / 2 + offset.width, y: size.height / 2 + offset.height)
        let q = search.lowercased()
        return Canvas { ctx, canvasSize in
            func screen(_ p: CGPoint) -> CGPoint { CGPoint(x: center.x + p.x * scale, y: center.y + p.y * scale) }
            for e in edges {
                guard let a = pos[e.source], let b = pos[e.target] else { continue }
                var path = Path()
                path.move(to: screen(a)); path.addLine(to: screen(b))
                let isBridge = !structural.contains(e.type)
                let highlight = selected.map { $0.id == e.source || $0.id == e.target } ?? false
                ctx.stroke(path, with: .color(isBridge ? Theme.accent.opacity(0.75) : Theme.ink3.opacity(highlight ? 0.7 : 0.22)),
                           style: StrokeStyle(lineWidth: isBridge ? 1.4 : (highlight ? 1.2 : 0.6), dash: isBridge ? [4, 3] : []))
            }
            for n in nodes {
                guard let p = pos[n.id] else { continue }
                let s = screen(p)
                let r = radius(n) * max(0.6, min(scale, 1.6))
                let rect = CGRect(x: s.x - r, y: s.y - r, width: 2 * r, height: 2 * r)
                let isSel = selected?.id == n.id
                let match = !q.isEmpty && n.label.lowercased().contains(q)
                ctx.fill(Path(ellipseIn: rect), with: .color(fill(n)))
                ctx.stroke(Path(ellipseIn: rect), with: .color(isSel || match ? Theme.accent : Theme.ink.opacity(0.25)), lineWidth: isSel || match ? 2 : 0.5)
            }
            // Labels: most important first; skip any label that would overlap one already drawn.
            var placed: [CGRect] = []
            // the selected / hovered / searched node is labelled first, so other labels give way to it
            let isForced = { (n: GraphNode) in selected?.id == n.id || hovered == n.id || (!q.isEmpty && n.label.lowercased().contains(q)) }
            let ordered = nodes.sorted { (isForced($0) ? 1 : 0, labelPriority($0)) > (isForced($1) ? 1 : 0, labelPriority($1)) }
            for n in ordered {
                guard let p = pos[n.id] else { continue }
                let s = screen(p)
                let r = radius(n) * max(0.6, min(scale, 1.6))
                let forced = selected?.id == n.id || hovered == n.id || (!q.isEmpty && n.label.lowercased().contains(q))
                let label = n.type == "subject" ? Fmt.category(n.label) : plainLabel(n.label)
                let size: CGFloat = n.type == "subject" ? 12 : n.type == "programme" ? 11 : 10
                let w = min(CGFloat(label.count) * size * 0.62, 240) + 8
                // kept inside the canvas: labels near the edge were cut off ("lie-Hypothese")
                let bx = min(max(s.x - w / 2, 2), max(2, canvasSize.width - w - 2))
                let box = CGRect(x: bx, y: s.y + r + 2, width: w, height: size + 5)
                if !forced && placed.contains(where: { $0.intersects(box) }) { continue }
                placed.append(box)
                let font: Font = n.type == "subject" ? .system(size: 12, weight: .semibold) : n.type == "programme" ? .system(size: 11, weight: .semibold) : .system(size: 10)
                if forced {
                    ctx.fill(Path(roundedRect: box.insetBy(dx: -3, dy: -1), cornerRadius: 3), with: .color(Theme.surface.opacity(0.92)))
                }
                ctx.draw(Text(label).font(font).foregroundColor(Theme.ink), at: CGPoint(x: box.midX, y: box.midY), anchor: .center)
            }
        }
        .contentShape(Rectangle())
        .gesture(
            DragGesture(minimumDistance: 3)
                .onChanged { v in offset = CGSize(width: dragStart.width + v.translation.width, height: dragStart.height + v.translation.height) }
                .onEnded { _ in dragStart = offset }
        )
        .simultaneousGesture(
            MagnifyGesture()
                .onChanged { v in scale = max(0.2, min(4, scaleStart * v.magnification)) }
                .onEnded { _ in scaleStart = scale }
        )
        .onTapGesture { loc in
            selected = hit(nodes, at: loc, center: center)
        }
        .onContinuousHover { phase in
            if case .active(let loc) = phase { hovered = hit(nodes, at: loc, center: center)?.id } else { hovered = nil }
        }
        // leaves room for the zoom buttons on the right; wraps to two rows when the inspector narrows the canvas
        .overlay(alignment: .bottomLeading) { legend.padding(12).padding(.trailing, 70) }
        .overlay(alignment: .bottomTrailing) {
            HStack(spacing: 4) {
                Button { scale = max(0.2, scale / 1.25); scaleStart = scale } label: { Image(systemName: "minus.magnifyingglass") }
                Button { scale = min(4, scale * 1.25); scaleStart = scale } label: { Image(systemName: "plus.magnifyingglass") }
            }
            .buttonStyle(.borderless).padding(12)
        }
    }

    private func labelPriority(_ n: GraphNode) -> Double {
        let base: Double = n.type == "subject" ? 1000 : n.type == "programme" ? 900 : n.type == "note" ? 300 : 0
        let assessed: Double = (n.level != nil && n.level != "unassessed") ? 50 : 0
        return base + assessed + Double(n.degree)
    }

    private var legend: some View {
        let dots = Group {
            legendDot(Theme.accent, "Fach / Lernprogramm")
            legendDot(Theme.good, "Beherrscht")
            legendDot(Theme.caution, "Im Aufbau")
            legendDot(Theme.bad.opacity(0.8), "Eingeführt")
            legendDot(Theme.surfaceSunken, "Nicht bewertet")
            HStack(spacing: 3) {
                Rectangle().fill(Theme.accent).frame(width: 14, height: 1.5)
                Text("Vorgeschlagene Verbindung").font(.system(size: 10)).foregroundStyle(Theme.ink2).help("Fächerübergreifende Verbindung, vom lokalen Modell vorgeschlagen")
            }
        }
        let stats: Text? = data.map { d in
            Text("\(d.stats.concepts) Konzepte · \(d.stats.bridges) vorgeschlagene Verbindungen").font(.system(size: 10)).foregroundStyle(Theme.ink3)
        }
        return ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) {
                dots
                if let stats { Divider().frame(height: 10); stats }
            }
            .fixedSize()
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 10) { dots }.fixedSize()
                if let stats { stats.fixedSize() }
            }
        }
        .padding(8)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 6))
    }

    private func legendDot(_ c: Color, _ t: String) -> some View {
        HStack(spacing: 3) {
            Circle().fill(c).overlay(Circle().strokeBorder(Theme.ink.opacity(0.25), lineWidth: 0.5)).frame(width: 8, height: 8)
            Text(t).font(.system(size: 10)).foregroundStyle(Theme.ink2)
        }
    }

    private func radius(_ n: GraphNode) -> CGFloat {
        switch n.type {
        case "subject": return 16
        case "programme": return 12
        case "concept": return 5 + min(CGFloat(n.degree), 8) * 0.6
        default: return 5
        }
    }

    private func fill(_ n: GraphNode) -> Color {
        switch n.type {
        case "subject": return Theme.accent
        case "programme": return Theme.accent.opacity(0.55)
        case "note": return Theme.info.opacity(0.6)
        case "book", "paper", "course", "lecture", "resource": return Theme.ink3.opacity(0.5)
        default:
            switch n.level {
            case "mastered": return Theme.good
            case "proficient": return Theme.good.opacity(0.55)
            case "developing": return Theme.caution
            case "introduced": return Theme.bad.opacity(0.8)
            default: return Theme.surfaceSunken
            }
        }
    }

    private func hit(_ nodes: [GraphNode], at loc: CGPoint, center: CGPoint) -> GraphNode? {
        var best: (GraphNode, CGFloat)?
        for n in nodes {
            guard let p = pos[n.id] else { continue }
            let s = CGPoint(x: center.x + p.x * scale, y: center.y + p.y * scale)
            let d = hypot(s.x - loc.x, s.y - loc.y)
            if d < radius(n) * max(0.6, min(scale, 1.6)) + 6, best == nil || d < best!.1 { best = (n, d) }
        }
        return best?.0
    }

    private func focusSearch() {
        guard let d = data, let n = d.nodes.first(where: { $0.label.lowercased().contains(search.lowercased()) }), let p = pos[n.id] else { return }
        hidden.remove(n.type)
        selected = n
        withAnimation(.easeOut(duration: 0.3)) { offset = CGSize(width: -p.x * scale, height: -p.y * scale); dragStart = offset }
    }

    // MARK: data & layout

    private func load() async {
        guard let api else { return }
        guard let d: GraphData = try? await api.get("graph") else { data = GraphData(nodes: [], edges: [], stats: .init(concepts: 0, programmes: 0, bridges: 0)); return }
        data = d
        startLayout(d)
    }

    private func startLayout(_ d: GraphData) {
        layoutTask?.cancel()
        var p = initialPositions(d)
        pos = p
        let nodes = d.nodes.map(\.id)
        let edges = d.edges.map { ($0.source, $0.target, structural.contains($0.type) ? 1.0 : 0.6) }
        layoutTask = Task.detached(priority: .userInitiated) {
            let idx = Dictionary(uniqueKeysWithValues: nodes.enumerated().map { ($1, $0) })
            var xs = nodes.map { p[$0]!.x }, ys = nodes.map { p[$0]!.y }
            let n = nodes.count
            let k: Double = 46
            var deg = [Int](repeating: 0, count: n)
            for (s, t, _) in edges { if let i = idx[s] { deg[i] += 1 }; if let j = idx[t] { deg[j] += 1 } }
            for iter in 0..<260 {
                if Task.isCancelled { return }
                let temp = 18.0 * (1 - Double(iter) / 260) + 0.5
                var dx = [Double](repeating: 0, count: n), dy = [Double](repeating: 0, count: n)
                for i in 0..<n {
                    for j in (i + 1)..<n {
                        let ddx = xs[i] - xs[j], ddy = ys[i] - ys[j]
                        let dist2 = max(ddx * ddx + ddy * ddy, 1)
                        if dist2 > 250_000 { continue }
                        let f = k * k / dist2
                        dx[i] += ddx * f; dy[i] += ddy * f; dx[j] -= ddx * f; dy[j] -= ddy * f
                    }
                }
                for (s, t, w) in edges {
                    guard let i = idx[s], let j = idx[t] else { continue }
                    let ddx = xs[i] - xs[j], ddy = ys[i] - ys[j]
                    let dist = max(sqrt(ddx * ddx + ddy * ddy), 0.01)
                    let f = dist / k * w
                    dx[i] -= ddx / dist * f * dist * 0.02; dy[i] -= ddy / dist * f * dist * 0.02
                    dx[j] += ddx / dist * f * dist * 0.02; dy[j] += ddy / dist * f * dist * 0.02
                }
                for i in 0..<n {
                    let g = deg[i] == 0 ? 0.03 : 0.004                     // unconnected nodes stay near the centre
                    dx[i] -= xs[i] * g; dy[i] -= ys[i] * g
                    let len = max(sqrt(dx[i] * dx[i] + dy[i] * dy[i]), 0.01)
                    xs[i] += dx[i] / len * min(len, temp)
                    ys[i] += dy[i] / len * min(len, temp)
                }
                if iter % 20 == 0 || iter == 259 {
                    var out: [String: CGPoint] = [:]
                    for i in 0..<n { out[nodes[i]] = CGPoint(x: xs[i], y: ys[i]) }
                    let snapshot = out
                    let last = iter == 259
                    await MainActor.run {
                        p = snapshot
                        withAnimation(.easeOut(duration: 0.25)) { pos = snapshot }
                        if last { fit(d) }
                    }
                }
            }
        }
    }

    /// Centre the visible graph and scale it to fill the canvas.
    private func fit(_ d: GraphData) {
        let pts = visible(d).nodes.compactMap { pos[$0.id] }
        guard pts.count > 1 else { return }
        let minX = pts.map(\.x).min()!, maxX = pts.map(\.x).max()!
        let minY = pts.map(\.y).min()!, maxY = pts.map(\.y).max()!
        let w = max(maxX - minX, 1), h = max(maxY - minY, 1)
        let sc = min((viewSize.width - 120) / w, (viewSize.height - 140) / h, 2.0)
        withAnimation(.easeOut(duration: 0.35)) {
            scale = max(0.25, sc); scaleStart = scale
            offset = CGSize(width: -(minX + w / 2) * scale, height: -(minY + h / 2) * scale - 10)
            dragStart = offset
        }
    }

    private func initialPositions(_ d: GraphData) -> [String: CGPoint] {
        var out: [String: CGPoint] = [:]
        let progs = d.nodes.filter { $0.type == "programme" }
        let subjects = d.nodes.filter { $0.type == "subject" }
        for (i, s) in subjects.enumerated() {
            let a = Double(i) / Double(max(subjects.count, 1)) * 2 * .pi
            out[s.id] = CGPoint(x: cos(a) * 320, y: sin(a) * 320)
        }
        for (i, p) in progs.enumerated() {
            let a = Double(i) / Double(max(progs.count, 1)) * 2 * .pi + 0.3
            out[p.id] = CGPoint(x: cos(a) * 200, y: sin(a) * 200)
        }
        var rng = SystemRandomNumberGenerator()
        for n in d.nodes where out[n.id] == nil {
            let parent = d.edges.first { $0.target == n.id && out[$0.source] != nil }.flatMap { out[$0.source] } ?? .zero
            out[n.id] = CGPoint(x: parent.x + Double.random(in: -90...90, using: &rng), y: parent.y + Double.random(in: -90...90, using: &rng))
        }
        return out
    }

    private func findBridges() {
        guard let api else { return }
        Task {
            if let r: JobRef = try? await api.post("graph/bridges") {
                _ = try? await api.waitForJob(r.jobId) { job = $0 }
                job = nil
                await load()
            }
        }
    }
}

struct NodeInspector: View {
    let node: GraphNode
    var onClose: () -> Void
    @Environment(\.api) private var api
    @Environment(AppModel.self) private var model
    @State private var concept: ConceptDetail?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text(Fmt.de(node.type).uppercased()).font(Theme.eyebrow).foregroundStyle(Theme.accent)
                    Spacer()
                    Button { onClose() } label: { Image(systemName: "xmark") }.buttonStyle(.borderless)
                }
                Text(node.type == "subject" ? Fmt.category(node.label) : plainLabel(node.label, limit: 200)).font(Theme.title(19))
                if node.type == "concept" {
                    if let c = concept { conceptBody(c) } else { ProgressView() }
                } else {
                    Button(openLabel) { openNode() }.buttonStyle(.borderedProminent).controlSize(.small)
                }
            }
            .padding(16)
        }
        .background(Theme.canvas)
        .task {
            if node.type == "concept", let id = node.ref { concept = try? await api?.get("concepts/\(id)") }
        }
    }

    private var openLabel: String {
        switch node.type {
        case "programme": return "Lernprogramm öffnen"
        case "note": return "Notiz öffnen"
        case "subject": return "Mehr in diesem Fachgebiet entdecken"
        default: return "In der Bibliothek zeigen"
        }
    }

    private func openNode() {
        switch node.type {
        case "programme": if let id = node.ref { model.open(.learning, .programme(id)) }
        case "note": if let id = node.ref { model.open(.notebook, .note(id)) }
        case "subject": model.open(.discover, .research(node.label))
        default: if let id = node.ref { model.open(.library, .resource(id)) }
        }
    }

    @ViewBuilder
    private func conceptBody(_ c: ConceptDetail) -> some View {
        if let d = c.description { RichText(markdown: d, ui: true) }
        if let p = c.programmeTitle {
            Button("\(p)\(c.moduleTitle.map { " · \($0)" } ?? "")") { if let pid = c.programmeId { model.open(.learning, .programme(pid)) } }
                .buttonStyle(.atlasLink).font(Theme.caption)
        }
        HStack {
            MasteryDot(level: c.mastery.level)
            Text(c.mastery.label).font(Theme.body.weight(.medium))
            if let s = c.mastery.score { Text("· \(Fmt.percent(s)) aus \(c.mastery.evidenceCount ?? 0) \((c.mastery.evidenceCount ?? 0) == 1 ? "Bewertung" : "Bewertungen")").font(Theme.caption).foregroundStyle(Theme.ink2) }
        }
        if let due = c.srs?["due"]?.string {
            Text("Nächste Wiederholung \(Fmt.relative(due))").font(Theme.caption).foregroundStyle(Theme.ink2)
        }
        HStack {
            Button("Erklären") { model.open(.professor, .tutor(session: nil, programme: c.programmeId, module: nil, concept: "Erkläre \(c.name).")) }
            Button("Feynman") { model.open(.professor, .feynman(concept: c.name, programme: c.programmeId)) }
        }
        .controlSize(.small)
        if !c.related.isEmpty {
            SectionLabel(text: "Verbindungen")
            ForEach(c.related, id: \.self) { r in
                Text("\(r.dir == "out" ? "→" : "←") \(plainLabel(r.name, limit: 200))  ").font(Theme.caption) + Text(Fmt.de(r.relation)).font(Theme.caption).foregroundColor(Theme.ink3)
            }
        }
        if !c.notes.isEmpty {
            SectionLabel(text: "In deinen Notizen")
            ForEach(c.notes, id: \.self) { n in
                VStack(alignment: .leading, spacing: 1) {
                    Button(n.title) { model.open(.notebook, .note(n.id)) }.buttonStyle(.atlasLink).font(Theme.caption)
                    if let ev = n.evidence {
                        Text("„\(ev)“").font(.system(size: 10.5)).italic().foregroundStyle(Theme.ink3).lineLimit(3)
                            .help("Textstelle in der Notiz, die diese Verbindung belegt")
                    }
                }
            }
        }
        if !c.resources.isEmpty {
            SectionLabel(text: "Ressourcen")
            ForEach(c.resources, id: \.self) { r in Button(r.title) { model.open(.library, .resource(r.id)) }.buttonStyle(.atlasLink).font(Theme.caption).lineLimit(2) }
        }
        if !c.evidence.isEmpty {
            SectionLabel(text: "Verlauf")
            ForEach(c.evidence.suffix(8), id: \.self) { e in
                HStack {
                    Text(Fmt.day(e.at)).font(Theme.caption).foregroundStyle(Theme.ink3)
                    Text(Fmt.de(e.source)).font(Theme.caption)
                    Spacer()
                    Text(Fmt.percent(e.score)).font(Theme.caption.monospacedDigit()).foregroundStyle(scoreColor(e.score))
                }
            }
        }
    }
}


/// Concept names sometimes contain TeX ("$\\mathbb{R}^n$"); graph labels show readable Unicode instead.
func plainLabel(_ s: String, limit: Int = 34) -> String {
    var t = s
    // V8.1.3: structures whose meaning is lost when only their contents are kept ("|z| = a^2+b^2" for a root)
    t = t.replacingOccurrences(of: #"\\left\s*|\\right\s*"#, with: "", options: .regularExpression)
    t = t.replacingOccurrences(of: #"\\sqrt\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}"#, with: "√($1)", options: .regularExpression)
    t = t.replacingOccurrences(of: #"\\frac\{([^{}]*)\}\{([^{}]*)\}"#, with: "($1)/($2)", options: .regularExpression)
    t = t.replacingOccurrences(of: #"\^\{([^{}]{1,3})\}"#, with: "^$1", options: .regularExpression)
    t = t.replacingOccurrences(of: #"_\{([^{}]{1,3})\}"#, with: "_$1", options: .regularExpression)
    t = t.replacingOccurrences(of: #"\\[ ,;:!]"#, with: " ", options: .regularExpression)       // TeX spaces "\ " "\,"
    // Markdown emphasis and German quotes written the LaTeX way (,,Wort`` / ,,Wort'')
    t = t.replacingOccurrences(of: #"\*\*?([^*\n]+?)\*\*?"#, with: "$1", options: .regularExpression)
    t = t.replacingOccurrences(of: ",,", with: "„").replacingOccurrences(of: "``", with: "“").replacingOccurrences(of: "''", with: "“")
    let map: [(String, String)] = [("\\mathbb{R}", "ℝ"), ("\\mathbb{C}", "ℂ"), ("\\mathbb{N}", "ℕ"), ("\\mathbb{Z}", "ℤ"), ("\\mathbb{Q}", "ℚ"),
        ("\\alpha", "α"), ("\\beta", "β"), ("\\gamma", "γ"), ("\\delta", "δ"), ("\\epsilon", "ε"), ("\\lambda", "λ"),
        ("\\mu", "μ"), ("\\pi", "π"), ("\\sigma", "σ"), ("\\psi", "ψ"), ("\\phi", "φ"), ("\\omega", "ω"), ("\\hbar", "ħ"),
        ("\\Delta", "Δ"), ("\\Omega", "Ω"), ("\\infty", "∞"), ("\\int", "∫"), ("\\to", "→"), ("\\in", "∈"), ("\\cdot", "·"), ("\\times", "×"),
        ("\\langle", "⟨"), ("\\rangle", "⟩"), ("\\partial", "∂"), ("\\nabla", "∇"), ("^2", "²"), ("^3", "³"), ("^n", "ⁿ")]
    for (a, b) in map { t = t.replacingOccurrences(of: a, with: b) }
    t = t.replacingOccurrences(of: "$", with: "")
    t = t.replacingOccurrences(of: #"\\[a-zA-Z]+\{([^}]*)\}"#, with: "$1", options: .regularExpression)
    t = t.replacingOccurrences(of: #"\\[a-zA-Z]+"#, with: "", options: .regularExpression)
    t = t.replacingOccurrences(of: "{", with: "").replacingOccurrences(of: "}", with: "")
    return t.count > limit ? String(t.prefix(limit - 2)) + "…" : t
}
