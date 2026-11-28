import SwiftUI
import AppKit
import UniformTypeIdentifiers

// MARK: - Models

struct HWJob: Decodable, Hashable { let id: Int; let message: String?; let step: Int?; let steps: Int? }

struct HWDocSummary: Decodable, Identifiable, Hashable {
    let id: Int
    let title: String
    let name: String
    let subject: String?
    let lang: String
    let docDate: String?
    let pageCount: Int
    let status: String
    let stage: String?
    let confidence: Double?
    let reviewOpen: Int
    let figureCount: Int
    let figuresReconstructed: Int
    let compileOk: Int?
    let compiledAt: String?
    let sourceEditedAt: String?
    let createdAt: String
    let job: HWJob?
}

struct HWCompileError: Decodable, Hashable {
    let file: String?
    let line: Int?
    let message: String
    let context: String?
    let hint: String?
}

struct HWItem: Decodable, Identifiable, Hashable {
    let id: Int
    let page: Int?
    let kind: String
    let reading: String?
    let alternatives: [String]
    let crop: String?
    let status: String
    let corrected: String?
    let meta: JSONValue?
}

struct HWProblem: Decodable, Hashable { let type: String?; let description: String? }

struct HWGeometry: Decodable, Hashable { let precision: Double?; let recall: Double?; let f1: Double? }

struct HWFigure: Decodable, Hashable, Identifiable {
    let n: Int
    let page: Int?
    let status: String
    let score: Double?
    let similarity: Double?
    let kind: String?
    let rounds: Int?
    let problems: [HWProblem]?
    let preview: String?
    let method: String?
    let geometry: HWGeometry?
    let labels: [String]?
    var id: Int { n }
}

/// V2: every written region of the pages is tracked (read / only by the second reader / not read / empty).
struct HWCompleteness: Decodable, Hashable {
    let regions: Int?
    let read: Int?
    let secondOnly: Int?
    let unread: Int?
    let empty: Int?
    let formulas: Int?
    let formulasSecondOnly: Int?
    let lines: Int?
}

struct HWReaders: Decodable, Hashable { let primary: String?; let second: String? }

/// V3 conversion verification (verify.py): compilation is one input, not the verdict.
struct HWLedgerEntry: Decodable, Hashable, Identifiable {
    let fid: String
    let rid: String
    let page: Int?
    let tex: String
    let sources: [String]
    let status: String
    let how: String?
    let stage: String?
    var id: String { fid }
}
struct HWFormulaCoverage: Decodable, Hashable {
    let detected: Int
    let reconstructed: Int
    let uncertain: Int
    let unresolved: Int
    let missing: Int
    let coverage: Double?
    let preserved: Double?
}
struct HWTextCoverage: Decodable, Hashable { let regions: Int?; let inPdf: Int?; let notInPdf: [String]?; let coverage: Double? }
struct HWDiagramCheck: Decodable, Hashable { let total: Int; let tikz: Int; let originalImage: Int; let lost: Int }
struct HWSegmentationCheck: Decodable, Hashable {
    let status: String
    let multiLineRegions: [String]?
    let readingOrderInversions: Int?
}
/// V4 region-level verification: which written regions are confirmed (in the PDF, no open item, formulas typeset,
/// second reading agrees) and why the others are not.
struct HWRegionCheck: Decodable, Hashable, Identifiable {
    let rid: String
    let page: Int?
    let verified: Bool
    let agreement: Double?
    let reasons: [String]?
    let source: String?
    let kind: String?
    var id: String { rid }
    enum CodingKeys: String, CodingKey { case rid, page, verified, agreement, reasons, source, kind = "class" }
}
struct HWRegionChecks: Decodable, Hashable {
    let total: Int
    let verified: Int
    let share: Double?
    let lowAgreement: Int?
    let items: [HWRegionCheck]?
    let rule: String?
}
struct HWVerification: Decodable, Hashable {
    let regions: HWRegionChecks?
    let overall: String
    let reasons: [String]?
    let score: Int?
    let compilation: String?
    let formulas: HWFormulaCoverage?
    let formulaLedger: [HWLedgerEntry]?
    let text: HWTextCoverage?
    let diagrams: HWDiagramCheck?
    let segmentation: HWSegmentationCheck?
    let scoreNote: String?
}

struct HWRecognition: Decodable, Hashable {
    let model: String?
    let profileConfirmedSamples: Int?
    let seconds: Double?
    let figures: [HWFigure]?
    let repairedBands: Int?
    let failedBands: Int?
    let reading: String?
    let completeness: HWCompleteness?
    let readers: HWReaders?
    let verification: HWVerification?
}

struct HWVersion: Decodable, Hashable { let name: String; let size: Int }

struct HWDocDetail: Decodable {
    let id: Int
    let title: String
    let name: String
    let subject: String?
    let lang: String
    let docDate: String?
    let pageCount: Int
    let status: String
    let confidence: Double?
    let reviewOpen: Int
    let figureCount: Int
    let figuresReconstructed: Int
    let compileOk: Int?
    let compileErrors: [HWCompileError]
    let compiledAt: String?
    let items: [HWItem]
    let recognition: HWRecognition?
    let pages: [String]
    let texFile: String
    let pdfFile: String?
    let history: [HWVersion]
    let job: HWJob?
}

struct HWCompileResult: Decodable {
    let ok: Bool
    let errors: [HWCompileError]
    let warnings: [String]
    let seconds: Double
}

extension HWJob {
    var asJob: Job { Job(id: id, kind: "hw_process", status: "running", progress: 0, message: message, error: nil, refType: nil,
                         refId: nil, result: nil, step: step, steps: steps, stageStartedAt: nil) }
}

// MARK: - Drafts (never lose edits when switching documents)

@MainActor
@Observable
final class HWDrafts {
    static let shared = HWDrafts()
    var text: [Int: String] = [:]          // docId → current editor text
    var saved: [Int: String] = [:]         // docId → last text known to be on disk
    var saving: Set<Int> = []
    private var tasks: [Int: Task<Void, Never>] = [:]

    func isDirty(_ id: Int) -> Bool { text[id] != nil && text[id] != saved[id] }

    func edit(_ id: Int, _ value: String, api: API?) {
        text[id] = value
        tasks[id]?.cancel()
        tasks[id] = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 1_200_000_000)
            guard !Task.isCancelled else { return }
            await self?.flush(id, api: api)
        }
    }

    func flush(_ id: Int, api: API?) async {
        guard let api, let t = text[id], t != saved[id] else { return }
        saving.insert(id)
        defer { saving.remove(id) }
        do {
            _ = try await api.put("hw/documents/\(id)/source", ["text": t], as: OK.self)
            saved[id] = t
        } catch {}
    }
}

// MARK: - Workspace

struct HWWorkspace: View {
    let docId: Int
    var onChange: () -> Void = {}
    @Environment(\.api) private var api
    @State private var doc: HWDocDetail?
    @State private var pdf: Data?
    @State private var tab: Tab = .document
    @State private var jump: Int?
    @State private var lastCompile: HWCompileResult?
    @State private var compiling = false
    @State private var error: String?
    @State private var drafts = HWDrafts.shared
    @State private var showSource = true
    @State private var confirmReprocess = false
    @State private var startedAtBody = false

    enum Tab: String, CaseIterable { case document = "Dokument", review = "Prüfen", figures = "Zeichnungen", pages = "Originalseiten" }

    var body: some View {
        VStack(spacing: 0) {
            header
            Divider()
            if let doc, doc.job != nil || doc.status == "processing" {
                processing(doc)
            } else {
                switch tab {
                case .document: documentTab
                case .review: HWReviewList(docId: docId, items: doc?.items ?? [], onResolved: { r in Task { await afterResolve(r) } })
                case .figures: HWFigures(docId: docId, figures: doc?.recognition?.figures ?? [])
                case .pages: HWPages(docId: docId, pages: doc?.pages ?? [])
                }
            }
        }
        .task { await load(); await pollWhileProcessing() }
        .onDisappear { Task { await drafts.flush(docId, api: api) } }
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasHWTab"))) { n in
            if let s = n.object as? String, let t = Tab.allCases.first(where: { $0.rawValue.lowercased().hasPrefix(s.lowercased()) || "\($0)" == s }) { tab = t }
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 6) {
        HStack(alignment: .center, spacing: 14) {
            Text(doc?.title ?? "…").font(Theme.title(17)).lineLimit(1).truncationMode(.middle)
                .layoutPriority(1)
            Spacer(minLength: 8)
            Picker("", selection: $tab) {
                ForEach(Tab.allCases, id: \.self) { t in
                    if t == .review, let n = doc?.reviewOpen, n > 0 { Text("Prüfen (\(n))").tag(t) } else { Text(t.rawValue).tag(t) }
                }
            }
            .pickerStyle(.segmented).frame(minWidth: 360, idealWidth: 420, maxWidth: 420).labelsHidden()
            Menu {
                Button("Neu verarbeiten (Handschrift erneut lesen)…") { confirmReprocess = true }
                if let h = doc?.history, !h.isEmpty {
                    Menu("Frühere Fassung wiederherstellen") {
                        ForEach(h.prefix(15), id: \.self) { v in
                            Button(versionLabel(v.name)) { Task { await restore(v.name) } }
                        }
                    }
                }
                Divider()
                Button("PDF in Vorschau öffnen") { openExternally(pdf: true) }
                Button("LaTeX-Datei im Finder zeigen") { openExternally(pdf: false) }
            } label: { Image(systemName: "ellipsis.circle") }
            .menuStyle(.borderlessButton).frame(width: 30).padding(.leading, 4)
            .confirmationDialog("Handschrift neu lesen?", isPresented: $confirmReprocess) {
                Button("Neu verarbeiten") { Task { await reprocess() } }
                Button("Abbrechen", role: .cancel) {}
            } message: {
                Text("Der LaTeX-Quelltext wird aus der Handschrift neu erzeugt. Die bisherige Fassung (mit deinen Änderungen) bleibt unter „Frühere Fassung wiederherstellen“ erhalten.")
            }
        }
            HStack(spacing: 10) {
                    if let s = doc?.subject, !s.isEmpty { Text(s) }
                    if let d = doc?.docDate { Text(d) }
                    if let doc { Text(doc.pageCount == 1 ? "1 Seite" : "\(doc.pageCount) Seiten") }
                    if let c = doc?.confidence {
                        // V8.1.3: not the same measure as "Erkennung: eingeschränkt/schlecht" in the notebook — say so
                        Text("Modell-Lesesicherheit \(Int((c * 100).rounded())) %")
                            .help("Mittlere Wahrscheinlichkeit, die das Lesemodell seinen eigenen Wörtern gibt – ein Anhaltspunkt, keine gemessene Genauigkeit. "
                                  + "Die Erkennungsstufe im Notizbuch (gut / eingeschränkt / schlecht) zählt dagegen die noch offenen Stellen "
                                  + "(unsichere Wörter, Formeln, ungeprüfte Bereiche) und entscheidet, ob ein Dokument automatisch eingeordnet wird.")
                    }
                    if let doc, doc.figureCount > 0 { Text("Zeichnungen \(doc.figuresReconstructed)/\(doc.figureCount) als TikZ") }
                    if let c = doc?.recognition?.completeness, let n = c.regions, n > 0 {
                        let missing = (c.unread ?? 0) + (c.secondOnly ?? 0)
                        let l = c.lines ?? (n - (c.empty ?? 0))
                        Text((l == 1 ? "1 Zeile" : "\(l) Zeilen") + (missing == 0 ? " gelesen" : " · \(missing) " + (missing == 1 ? "Abschnitt" : "Abschnitte") + " nur teilweise gelesen"))
                            .foregroundStyle(missing == 0 ? Theme.ink3 : Theme.caution)
                            .help(completenessHelp(c))
                    }
                    if let v = doc?.recognition?.verification, let d = doc {
                        HWVerificationBadge(v: v, docId: d.id)
                    }
            }
            .font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1).fixedSize(horizontal: false, vertical: true)
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
    }

    private func completenessHelp(_ c: HWCompleteness) -> String {
        var parts = ["Jede geschriebene Zeile wird einzeln gelesen und verfolgt: \(c.read ?? 0) gelesen"]
        if let s = c.secondOnly, s > 0 { parts.append("\(s) nur vom zweiten Leser gelesen (markiert)") }
        if let u = c.unread, u > 0 { parts.append("\(u) nicht gelesen (als Ausschnitt des Originals eingefügt)") }
        if let f = c.formulas { parts.append("\(f) Formeln") }
        if let f = c.formulasSecondOnly, f > 0 { parts.append("\(f) Formeln nur vom zweiten Leser gefunden (markiert)") }
        if let r = doc?.recognition?.readers { parts.append("Leser: \(r.primary ?? "?")" + (r.second.map { " + \($0)" } ?? "")) }
        return parts.joined(separator: " · ")
    }

    private func processing(_ d: HWDocDetail) -> some View {
        VStack(spacing: 14) {
            if let j = d.job { JobProgress(job: j.asJob, fallback: "Wird verarbeitet…") } else { ProgressLine(label: "Wird verarbeitet…") }
            Text("ATLAS liest jede geschriebene Zeile einzeln mit zwei unabhängigen lokalen Lesemodellen, markiert Stellen, an denen sie sich uneinig sind, zeichnet Skizzen als TikZ nach und übersetzt das Dokument. Je Seite dauert das einige Minuten.")
                .font(Theme.caption).foregroundStyle(Theme.ink3).multilineTextAlignment(.center).frame(maxWidth: 460)
        }
        .padding(40).frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var errorLines: Set<Int> {
        Set((lastCompile?.errors ?? doc?.compileErrors ?? []).compactMap { $0.line })
    }

    private var documentTab: some View {
        HSplitView {
            VStack(spacing: 0) {
                if let doc, doc.compileOk == 0 || (lastCompile.map { !$0.ok } ?? false) {
                    HStack(spacing: 8) {
                        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.caution)
                        Text(pdf == nil ? "Das Dokument ließ sich nicht übersetzen." : "Letzte Übersetzung fehlgeschlagen – angezeigt wird das letzte funktionierende PDF.")
                            .font(Theme.caption)
                        Spacer()
                    }
                    .padding(8).background(Theme.caution.opacity(0.12))
                }
                PDFPane(data: pdf, placeholder: "Noch kein PDF – nach dem Übersetzen erscheint es hier.")
            }
            .frame(minWidth: 260, idealWidth: 560)
            if showSource { editorPane.frame(minWidth: 260, idealWidth: 520) }
        }
    }

    private var editorPane: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Text("\(doc?.name ?? "dokument").tex").font(Theme.mono).foregroundStyle(Theme.ink2)
                    .lineLimit(1).truncationMode(.middle)
                if drafts.saving.contains(docId) { Text("Speichert…").font(Theme.caption).foregroundStyle(Theme.ink3) }
                else if drafts.isDirty(docId) { Text("Ungespeichert").font(Theme.caption).foregroundStyle(Theme.caution) }
                else { Text("Gespeichert").font(Theme.caption).foregroundStyle(Theme.ink3) }
                Spacer()
                if compiling { ProgressView().controlSize(.small) }
                Button { Task { await compile() } } label: { Label("Übersetzen", systemImage: "arrow.triangle.2.circlepath") }
                    .keyboardShortcut("b", modifiers: .command)
                    .help("Quelltext speichern und PDF neu erzeugen (⌘B). Bei Fehlern bleibt das letzte PDF erhalten.")
                    .disabled(compiling)
            }
            .padding(.horizontal, 10).padding(.vertical, 6).background(.bar)
            Divider()
            LaTeXEditor(text: Binding(get: { drafts.text[docId] ?? "" }, set: { drafts.edit(docId, $0, api: api) }),
                        errorLines: errorLines, jumpToLine: $jump)
            if let errs = lastCompile?.errors ?? doc?.compileErrors, !errs.isEmpty {
                Divider()
                ScrollView {
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(Array(errs.enumerated()), id: \.offset) { _, e in
                            Button { if let l = e.line { jump = l } } label: {
                                VStack(alignment: .leading, spacing: 2) {
                                    HStack(spacing: 6) {
                                        Image(systemName: "xmark.octagon.fill").foregroundStyle(Theme.bad)
                                        Text(e.line.map { "Zeile \($0): " } ?? "").font(Theme.caption.monospacedDigit()).foregroundStyle(Theme.ink2)
                                            + Text(e.message).font(Theme.caption)
                                    }
                                    if let h = e.hint { Text(h).font(Theme.caption).foregroundStyle(Theme.ink2) }
                                    if let c = e.context, !c.isEmpty { Text(c).font(Theme.mono).foregroundStyle(Theme.ink3).lineLimit(2) }
                                }
                                .frame(maxWidth: .infinity, alignment: .leading)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                    .padding(10)
                }
                .frame(maxHeight: 150)
                .background(Theme.bad.opacity(0.06))
            } else if let w = lastCompile?.warnings, !w.isEmpty {
                Divider()
                Text(w.joined(separator: " · ")).font(Theme.caption).foregroundStyle(Theme.caution).padding(8)
                    .frame(maxWidth: .infinity, alignment: .leading)
            } else if let r = lastCompile, r.ok {
                Divider()
                Text("Übersetzt in \(String(format: "%.1f", locale: Fmt.locale, r.seconds)) s – PDF aktualisiert.").font(Theme.caption).foregroundStyle(Theme.good)
                    .padding(8).frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }

    // MARK: actions

    func load() async {
        guard let api else { return }
        do {
            let d: HWDocDetail = try await api.get("hw/documents/\(docId)")
            doc = d
            if drafts.text[docId] == nil || !drafts.isDirty(docId) {
                let src = try await api.raw("hw/documents/\(docId)/source")
                let s = String(decoding: src, as: UTF8.self)
                drafts.text[docId] = s
                drafts.saved[docId] = s
                if !startedAtBody, let i = s.components(separatedBy: "\n").firstIndex(where: { $0.hasPrefix("% ===== Originalseite") }) {
                    startedAtBody = true
                    jump = -(i + 1)                  // open at the recognised content, not at the preamble
                }
            }
            if d.pdfFile != nil { pdf = try? await api.raw("hw/documents/\(docId)/pdf") } else { pdf = nil }
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    private func pollWhileProcessing() async {
        while !Task.isCancelled {
            try? await Task.sleep(nanoseconds: 2_000_000_000)
            guard let d = doc, d.job != nil || d.status == "processing" else { continue }
            await load()
            if let d2 = doc, d2.job == nil, d2.status != "processing" {
                drafts.text[docId] = nil
                await load()
                onChange()
            }
        }
    }

    private func compile() async {
        guard let api else { return }
        compiling = true
        defer { compiling = false }
        await drafts.flush(docId, api: api)
        do {
            let r: HWCompileResult = try await api.post("hw/documents/\(docId)/compile", ["text": drafts.text[docId] ?? ""])
            lastCompile = r
            if r.ok { pdf = try? await api.raw("hw/documents/\(docId)/pdf") }
            if let d: HWDocDetail = try? await api.get("hw/documents/\(docId)") { doc = d }
            onChange()
        } catch { self.error = error.localizedDescription }
    }

    private func afterResolve(_ sourceChanged: Bool) async {
        if sourceChanged { drafts.text[docId] = nil }
        await load()
        onChange()
    }

    private func reprocess() async {
        guard let api else { return }
        await drafts.flush(docId, api: api)
        _ = try? await api.post("hw/documents/\(docId)/process", as: JSONValue.self)
        drafts.text[docId] = nil
        await load()
        onChange()
    }

    private func versionLabel(_ name: String) -> String {
        // 20261120-013005-123456-edit.tex → 20.11.2026 01:30:05 (Bearbeitung)
        let parts = name.replacingOccurrences(of: ".tex", with: "").split(separator: "-")
        guard parts.count >= 3, parts[0].count == 8, parts[1].count == 6 else { return name }
        let d = parts[0], t = parts[1]
        let reason = parts.count > 3 ? String(parts[3]) : ""
        let why = ["edit": "Bearbeitung", "recognition": "vor Neuerkennung", "review": "vor Korrektur"][reason] ?? (reason.hasPrefix("review") ? "vor Korrektur" : reason)
        return "\(d.suffix(2)).\(d.dropFirst(4).prefix(2)).\(d.prefix(4)) \(t.prefix(2)):\(t.dropFirst(2).prefix(2)):\(t.suffix(2)) (\(why))"
    }

    private func restore(_ name: String) async {
        guard let api, let data = try? await api.raw("hw/documents/\(docId)/history/\(name)") else { return }
        drafts.edit(docId, String(decoding: data, as: UTF8.self), api: api)
        tab = .document
    }

    private func openExternally(pdf: Bool) {
        guard let doc else { return }
        if pdf, let p = doc.pdfFile { NSWorkspace.shared.open(URL(fileURLWithPath: p)) }
        else { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: doc.texFile)]) }
    }
}

// MARK: - Images from the engine

struct HWImage: View {
    let path: String
    var maxHeight: CGFloat = 140
    @Environment(\.api) private var api
    @State private var image: NSImage?
    @State private var missing = false

    var body: some View {
        Group {
            if let image {
                Image(nsImage: image).resizable().interpolation(.high).aspectRatio(contentMode: .fit)
                    .frame(maxHeight: maxHeight)
            } else if missing {
                Text("Kein Ausschnitt").font(Theme.caption).foregroundStyle(Theme.ink3).frame(height: 40)
            } else {
                ProgressView().controlSize(.small).frame(height: 40)
            }
        }
        .task(id: path) {
            let parts = path.split(separator: "?", maxSplits: 1).map(String.init)
            var q: [String: String] = [:]
            if parts.count > 1 {
                for kv in parts[1].split(separator: "&") {
                    let p = kv.split(separator: "=", maxSplits: 1).map(String.init)
                    if p.count == 2 { q[p[0]] = p[1].removingPercentEncoding ?? p[1] }
                }
            }
            if let d = try? await api?.raw(parts[0], query: q), let img = NSImage(data: d) { image = img } else { missing = true }
        }
    }
}

// MARK: - Review

struct HWReviewList: View {
    let docId: Int
    let items: [HWItem]
    var onResolved: (Bool) -> Void
    @State private var showDone = false

    var body: some View {
        let open = items.filter { $0.status == "open" }
        let done = items.filter { $0.status != "open" }
        ScrollView {
            VStack(alignment: .leading, spacing: 12) {
                Text("Stellen, die ATLAS nicht sicher lesen konnte. Vergleiche die Lesung mit dem Ausschnitt aus deiner Handschrift: „Stimmt“ und „Korrigieren“ ändern den LaTeX-Quelltext und speichern das Beispiel in deinem Handschrift-Profil (nur bestätigte Beispiele werden dafür genutzt).")
                    .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                if open.isEmpty {
                    Text("Keine offenen Stellen.").font(Theme.body).foregroundStyle(Theme.ink3).padding(.vertical, 20)
                }
                ForEach(open) { it in HWReviewRow(docId: docId, item: it, onResolved: onResolved) }
                if !done.isEmpty {
                    DisclosureGroup(isExpanded: $showDone) {
                        ForEach(done) { it in
                            HStack {
                                Text(kindLabel(it.kind)).font(Theme.caption).foregroundStyle(Theme.ink3).frame(width: 90, alignment: .leading)
                                Text(it.corrected ?? it.reading ?? "").font(Theme.mono).lineLimit(1)
                                Spacer()
                                Text(statusLabel(it.status)).font(Theme.caption).foregroundStyle(Theme.ink3)
                            }
                        }
                    } label: { Text("Erledigt (\(done.count))").font(Theme.heading) }
                }
            }
            .padding(20).frame(maxWidth: 900, alignment: .leading)
        }
    }

    private func statusLabel(_ s: String) -> String {
        ["confirmed": "bestätigt", "corrected": "korrigiert", "dismissed": "ohne Prüfung entfernt"][s] ?? s
    }
}

func kindLabel(_ k: String) -> String {
    ["word": "Wort", "inline_math": "Formel im Text", "display_math": "Formel", "figure": "Zeichnung", "region": "Zeile"][k] ?? k
}

struct HWReviewRow: View {
    let docId: Int
    let item: HWItem
    var onResolved: (Bool) -> Void
    @Environment(\.api) private var api
    @State private var text = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text(kindLabel(item.kind)).font(Theme.eyebrow).foregroundStyle(Theme.caution)
                if let p = item.page { Text("Originalseite \(p)").font(Theme.caption).foregroundStyle(Theme.ink3) }
                Text(reason).font(Theme.caption).foregroundStyle(Theme.ink2)
            }
            if let c = item.crop {
                HWImage(path: "hw/documents/\(docId)/file?rel=\(c)", maxHeight: item.kind == "figure" ? 220 : 110)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(6).background(Color.white.opacity(0.9), in: RoundedRectangle(cornerRadius: 6))
            }
            if item.kind == "figure" {
                let probs = item.meta?["problems"]
                if let preview = item.meta?["preview"]?.string {
                    Text("Rekonstruktion:").font(Theme.caption).foregroundStyle(Theme.ink2)
                    HWImage(path: "hw/documents/\(docId)/file?rel=\(preview)", maxHeight: 220)
                }
                if case .array(let ps)? = probs {
                    ForEach(Array(ps.enumerated()), id: \.offset) { _, p in
                        Text("· " + (p["description"]?.string ?? "")).font(Theme.caption).foregroundStyle(Theme.ink2)
                    }
                }
                HStack {
                    Button("Rekonstruktion ist richtig") { resolve("confirm") }
                    Button("Zur Kenntnis genommen") { resolve("ignore") }
                }.disabled(busy)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text("Gelesen:").font(Theme.caption).foregroundStyle(Theme.ink3)
                    Text(item.reading ?? "").font(Theme.mono).textSelection(.enabled)
                }
                if let l = item.meta?["learned"], let n = l["samples"]?.array.count, n > 0 {
                    // V6: what verified corrections of other documents contributed to this reading
                    let docs = l["docs"]?.int ?? 1
                    let applied = l["decision"]?.string == "apply"
                    Label(applied
                          ? "Lesung verbessert mit \(n) bestätigten Beispiel\(n == 1 ? "" : "en") aus \(docs) Dokument\(docs == 1 ? "" : "en") (\(l["from"]?.string ?? "") → \(l["to"]?.string ?? ""))"
                          : "Vorschlag aus \(n) bestätigten Beispiel\(n == 1 ? "" : "en"): \(l["from"]?.string ?? "") → \(l["to"]?.string ?? "") – bitte prüfen",
                          systemImage: applied ? "sparkles" : "lightbulb")
                        .font(Theme.caption).foregroundStyle(Theme.accent)
                        .help("Aus deinen früheren Korrekturen gelernt (Einstellungen → Lernen aus Korrekturen): \(l["rule"]?.string ?? ""). Die ursprüngliche Lesung steht bei den Alternativen.")
                }
                if !item.alternatives.isEmpty {
                    HStack(spacing: 6) {
                        Text("Alternativen:").font(Theme.caption).foregroundStyle(Theme.ink3)
                        ForEach(item.alternatives.prefix(4), id: \.self) { a in
                            Button(a) { text = a }.controlSize(.small).font(Theme.mono)
                        }
                    }
                }
                HStack(spacing: 8) {
                    TextField(item.kind == "word" ? "Richtiges Wort" : item.kind == "region" ? "Richtiger Text der Zeile (LaTeX)" : "Richtige Formel (LaTeX)", text: $text)
                        .textFieldStyle(.roundedBorder).font(Theme.mono)
                        .onSubmit { if !text.isEmpty { resolve("correct") } }
                    Button("Korrigieren") { resolve("correct") }.disabled(text.trimmingCharacters(in: .whitespaces).isEmpty || busy)
                    Button("Stimmt") { resolve("confirm") }.disabled(busy || (item.reading ?? "").isEmpty).help("Die Lesung ist richtig (wird als bestätigtes Beispiel gespeichert)")
                    Button("Markierung entfernen") { resolve("ignore") }.disabled(busy).help("Ohne Prüfung entfernen – kein Trainingsbeispiel")
                    Menu("Typ") {
                        // V6: the content is of another kind than ATLAS thought — becomes a learning example too
                        Button("Ist eine Formel") { resolve("reclassify", kind: "formula") }
                            .disabled(item.kind == "inline_math" || item.kind == "display_math")
                        Button("Ist Text") { resolve("reclassify", kind: "text") }
                            .disabled(item.kind == "word" || item.kind == "region")
                    }
                    .menuStyle(.borderlessButton).fixedSize().disabled(busy)
                    .help("Typ ändern (Formel ↔ Text); der eingegebene Text oder die Lesung wird übernommen")
                }
            }
            if busy {
                HStack(spacing: 6) {
                    ProgressView().controlSize(.small)
                    Text("Wird übernommen und neu übersetzt…").font(Theme.caption).foregroundStyle(Theme.ink3)
                }
            }
            if let error { Text(error).font(Theme.caption).foregroundStyle(Theme.bad) }
        }
        .padding(12)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius))
        .overlay(RoundedRectangle(cornerRadius: Theme.radius).stroke(Theme.separator))
    }

    /// Why ATLAS marked this passage (several independent signals, see lines.py).
    private var reason: String {
        let why = item.meta?["why"]?.string
        switch item.meta?["source"]?.string ?? "" {
        case "texteller": return "Formel-Leser (TexTeller) liest anders"
        case "disagreement": return "Zweiter Leser liest anders"
        case "consensus": return why ?? "Leser uneinig"
        case "second_only": return item.kind == "region" ? "Nur vom zweiten Leser gelesen – bitte prüfen" : "Nur vom zweiten Leser gefunden"
        case "unread": return "Nicht gelesen – bitte abtippen"
        case "leak_example": return "Hauptleser hat Text aus einem Profil-Beispiel übernommen – zweite Lesung eingesetzt"
        case "leak_neighbour": return "Hauptleser hat die Nachbarzeile gelesen – zweite Lesung eingesetzt"
        case "leak_suspect": return "Text evtl. nicht aus dieser Zeile – bitte prüfen"
        case "line_order": return "Zeilenreihenfolge prüfen – die Leser geben die Zeilen unterschiedlich wieder"
        case "line_order_fixed": return "Zeilenreihenfolge nach dem zweiten Leser korrigiert – bitte kurz prüfen"
        case "unconfirmed": return "Nicht unabhängig bestätigt"
        case "reader": return "Lesemodell unsicher"
        default: return why ?? ""
        }
    }

    private func resolve(_ action: String, kind: String? = nil) {
        guard let api else { return }
        busy = true
        Task {
            defer { busy = false }
            do {
                await HWDrafts.shared.flush(docId, api: api)        // unsaved edits first, so the patch applies to them
                struct R: Decodable { let ok: Bool; let sourceChanged: Bool? }
                var body: [String: Any] = ["action": action]
                if action == "correct" || (action == "reclassify" && !text.isEmpty) { body["text"] = text }
                if let kind { body["kind"] = kind }
                let r: R = try await api.post("hw/items/\(item.id)/resolve", body)
                onResolved(r.sourceChanged ?? false)
            } catch { self.error = error.localizedDescription }
        }
    }
}

// MARK: - Figures

struct HWFigures: View {
    let docId: Int
    let figures: [HWFigure]
    @Environment(\.api) private var api
    @State private var redo: [Int: Job] = [:]
    @State private var redoResult: [Int: String] = [:]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                if figures.isEmpty {
                    Text("In diesem Dokument wurden keine Zeichnungen erkannt.").font(Theme.body).foregroundStyle(Theme.ink3).padding(.vertical, 20)
                }
                ForEach(figures) { f in
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            Text("Abbildung \(f.n)").font(Theme.heading)
                            if let p = f.page { Text("Originalseite \(p)").font(Theme.caption).foregroundStyle(Theme.ink3) }
                            statusBadge(f.status)
                            if let g = f.geometry, let f1 = g.f1 {
                                Text("Übereinstimmung \(Int((f1 * 100).rounded())) %").font(Theme.caption).foregroundStyle(Theme.ink3)
                                    .help("Gemessen: Anteil der Striche der Rekonstruktion, die auf Striche des Originals fallen, und umgekehrt (\(Int(((g.precision ?? 0) * 100).rounded())) % / \(Int(((g.recall ?? 0) * 100).rounded())) %)")
                            } else if let s = f.score { Text("Vergleich \(Int(s))/10").font(Theme.caption).foregroundStyle(Theme.ink3).help("Bewertung des Bildmodells beim Vergleich Original ↔ Rekonstruktion") }
                            if let m = f.method { Text(m == "trace" ? "Striche nachgezeichnet" : "aus Funktionsgleichungen").font(Theme.caption).foregroundStyle(Theme.ink3) }
                            Spacer()
                            if let j = redo[f.n] { JobProgress(job: j, fallback: "Wird rekonstruiert…").font(Theme.caption) }
                            else { Button("Neu rekonstruieren") { redoFigure(f.n) }.controlSize(.small) }
                        }
                        HStack(alignment: .top, spacing: 16) {
                            VStack(alignment: .leading) {
                                Text("Original").font(Theme.caption).foregroundStyle(Theme.ink3)
                                HWImage(path: "hw/documents/\(docId)/file?rel=figures/fig-\(f.n)-original.jpg", maxHeight: 260)
                            }
                            .frame(maxWidth: .infinity)
                            VStack(alignment: .leading) {
                                Text("TikZ-Rekonstruktion").font(Theme.caption).foregroundStyle(Theme.ink3)
                                if let p = f.preview {
                                    HWImage(path: "hw/documents/\(docId)/file?rel=figures/\(p)", maxHeight: 260)
                                        .padding(4).background(Color.white, in: RoundedRectangle(cornerRadius: 4))
                                } else {
                                    Text("Keine Rekonstruktion").font(Theme.caption).foregroundStyle(Theme.ink3).frame(height: 80)
                                }
                            }
                            .frame(maxWidth: .infinity)
                        }
                        if let ls = f.labels, !ls.isEmpty {
                            Text("Gelesene Beschriftungen: " + ls.map { plainLabel("$" + $0.trimmingCharacters(in: CharacterSet(charactersIn: "$")) + "$") }.joined(separator: ", ")).font(Theme.caption).foregroundStyle(Theme.ink2)
                        }
                        if let ps = f.problems, !ps.isEmpty, f.status != "ok" {
                            ForEach(Array(ps.enumerated()), id: \.offset) { _, p in
                                Text("· " + (p.description ?? "")).font(Theme.caption).foregroundStyle(Theme.ink2)
                            }
                        }
                        if let r = redoResult[f.n] { Text(r).font(Theme.caption).foregroundStyle(Theme.ink2) }
                    }
                    .padding(12)
                    .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius))
                    .overlay(RoundedRectangle(cornerRadius: Theme.radius).stroke(Theme.separator))
                }
                Text("Die TikZ-Zeichnungen stehen als bearbeitbarer Code im LaTeX-Quelltext (Reiter „Dokument“). Eine Zeichnung, die sich nicht zuverlässig rekonstruieren ließ, erscheint im PDF als deutlich markierter Ausschnitt des Originals („manuell rekonstruieren“); der TikZ-Entwurf steht dann als Kommentar im Quelltext.")
                    .font(Theme.caption).foregroundStyle(Theme.ink3)
            }
            .padding(20).frame(maxWidth: 1000, alignment: .leading)
        }
    }

    private func statusBadge(_ s: String) -> some View {
        let (label, color): (String, Color) = s == "ok" ? ("rekonstruiert", Theme.good) : s == "doubtful" ? ("rekonstruiert, prüfen", Theme.caution) : ("nicht rekonstruiert", Theme.bad)
        return Text(label).font(Theme.caption).padding(.horizontal, 6).padding(.vertical, 2)
            .background(color.opacity(0.14), in: Capsule()).foregroundStyle(color)
    }

    private func redoFigure(_ n: Int) {
        guard let api else { return }
        Task {
            do {
                struct R: Decodable { let jobId: Int }
                let r: R = try await api.post("hw/documents/\(docId)/figures/\(n)/redo")
                let job = try await api.waitForJob(r.jobId) { j in redo[n] = j }
                redo[n] = nil
                let status = job.result?["status"]?.string ?? "?"
                redoResult[n] = "Neue Rekonstruktion: \(status == "ok" ? "gelungen" : status == "doubtful" ? "mit Zweifeln" : "nicht gelungen"). Den neuen TikZ-Code findest du in figures/ im Dokumentordner; er ersetzt den Code im Quelltext nicht automatisch."
            } catch {
                redo[n] = nil
                redoResult[n] = error.localizedDescription
            }
        }
    }
}

// MARK: - Original pages

// V5: what ATLAS found on each original page (GET hw/documents/{id}/layout)
struct HWLayoutRegion: Decodable, Hashable {
    let rid: String; let box: [Int]?; let kind: String; let status: String?; let frame: String?
    let verified: Bool; let reasons: [String]?
    var reading: String? = nil; var second: String? = nil; var openItems: Int? = nil     // V8.1.3: shown when selected
}
struct HWLayoutFigure: Decodable, Hashable { let n: Int?; let box: [Int]?; let kind: String? }
struct HWLayoutShape: Decodable, Hashable { let fid: String?; let gid: String?; let box: [Int]? }
struct HWLayoutPage: Decodable, Hashable {
    let page: Int; let width: Int?; let height: Int?
    let regions: [HWLayoutRegion]; let figures: [HWLayoutFigure]; let frames: [HWLayoutShape]; let graphs: [HWLayoutShape]
    let segmentation: String?; let uncovered: [[Int]]?
}
struct HWLayout: Decodable { let pages: [HWLayoutPage] }

/// Original pages with the regions ATLAS detected: text (confirmed / not confirmed), formulas, mixed lines, unread
/// regions (kept as original image), hand-drawn frames, drawings and graphs, ink without a region.
struct HWPages: View {
    let docId: Int
    let pages: [String]
    @Environment(\.api) private var api
    @State private var layout: HWLayout?
    @State private var selected: HWLayoutRegion?
    @AppStorage("hw.showLayout") private var showLayout = true

    static func colour(_ kind: String, verified: Bool) -> Color {
        switch kind {
        case "formula": return .purple
        case "mixed": return .teal
        case "unread": return .red
        default: return verified ? .green : .blue
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                HStack(spacing: 14) {
                    Toggle("Erkannte Bereiche zeigen", isOn: $showLayout).toggleStyle(.switch).controlSize(.small)
                    if showLayout { legend }
                }
                ForEach(Array(pages.enumerated()), id: \.offset) { i, p in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack {
                            Text("Originalseite \(i + 1)").font(Theme.caption).foregroundStyle(Theme.ink3)
                            if let lp = layout?.pages.first(where: { $0.page == i + 1 }) { summary(lp) }
                        }
                        HWImage(path: "hw/documents/\(docId)/file?rel=pages/\(p)", maxHeight: 1100)
                            .overlay {
                                if showLayout, let lp = layout?.pages.first(where: { $0.page == i + 1 }) { overlay(lp) }
                            }
                    }
                }
            }
            .padding(20).frame(maxWidth: 900)
        }
        .task(id: docId) { layout = try? await api?.get("hw/documents/\(docId)/layout") }
    }

    static func kindLabel(_ k: String) -> String {
        ["formula": "Formel", "mixed": "Text + Formel", "unread": "nicht gelesen", "text": "Text"][k] ?? k
    }

    private func regionHelp(_ r: HWLayoutRegion) -> String {
        let reasons = (r.reasons ?? []).isEmpty ? "" : " · " + (r.reasons ?? []).joined(separator: ", ")
        return "\(r.rid) · \(Self.kindLabel(r.kind))" + (r.verified ? " · bestätigt" : "") + reasons + " – klicken für die Lesung"
    }

    private func regionBox(_ r: HWLayoutRegion, _ rc: CGRect) -> some View {
        let c = Self.colour(r.kind, verified: r.verified)
        let shown = Binding(get: { selected == r }, set: { if !$0, selected == r { selected = nil } })
        return Rectangle().fill(c.opacity(0.07))
            .overlay(Rectangle().stroke(c, lineWidth: 1.5))
            .overlay(Rectangle().stroke(Theme.ink, lineWidth: selected == r ? 3 : 0))
            .frame(width: rc.width, height: rc.height)
            .contentShape(Rectangle())
            .onTapGesture { selected = selected == r ? nil : r }
            .popover(isPresented: shown, arrowEdge: .trailing) { regionDetail(r).frame(width: 440) }
            .help(regionHelp(r))
            .offset(x: rc.minX, y: rc.minY)
    }

    /// V8.1.3: what ATLAS read in the selected region (the overlay only had a hover tooltip with its id)
    private func regionDetail(_ r: HWLayoutRegion) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                RoundedRectangle(cornerRadius: 2).stroke(Self.colour(r.kind, verified: r.verified), lineWidth: 2).frame(width: 12, height: 9)
                Text("Bereich \(r.rid)").font(Theme.caption.weight(.semibold))
                Text(Self.kindLabel(r.kind) + (r.verified ? " · bestätigt" : " · nicht bestätigt")
                     + (r.status == "second_only" ? " · nur vom zweiten Leser gelesen" : "")
                     + ((r.openItems ?? 0) > 0 ? " · \(r.openItems ?? 0) offen im Reiter Prüfen" : ""))
                    .font(Theme.caption).foregroundStyle(Theme.ink2)
                Spacer()
                Button { selected = nil } label: { Image(systemName: "xmark") }.buttonStyle(.plain).foregroundStyle(Theme.ink3).help("Schließen")
            }
            if let t = r.reading, !t.isEmpty {
                Text(t).font(.system(.caption, design: .monospaced)).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            } else {
                Text("Nicht gelesen – im Dokument steht ein Ausschnitt des Originals.").font(Theme.caption).foregroundStyle(Theme.caution)
            }
            if let s2 = r.second, !s2.isEmpty {
                Text("Zweiter Leser: " + s2).font(.system(.caption, design: .monospaced)).foregroundStyle(Theme.ink2)
                    .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            }
            if let rs = r.reasons, !rs.isEmpty { Text(rs.joined(separator: " · ")).font(Theme.caption).foregroundStyle(Theme.ink3) }
        }
        .padding(10).frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.separator))
    }

    private var legend: some View {
        HStack(spacing: 10) {
            ForEach([("Text bestätigt", Color.green), ("Text", Color.blue), ("Formel", Color.purple), ("Text + Formel", Color.teal),
                     ("nicht gelesen", Color.red), ("Rahmen", Color.brown), ("Zeichnung / Graph", Color(red: 0.75, green: 0.1, blue: 0.85))], id: \.0) { name, c in
                HStack(spacing: 4) {
                    RoundedRectangle(cornerRadius: 2).stroke(c, lineWidth: 2).frame(width: 12, height: 9)
                    Text(name).font(Theme.caption).foregroundStyle(Theme.ink2)
                }
            }
        }
    }

    private func summary(_ lp: HWLayoutPage) -> some View {
        let ok = lp.regions.filter(\.verified).count
        let un = lp.regions.filter { $0.kind == "unread" }.count
        return Text("· \(lp.regions.count) Bereiche, \(ok) bestätigt" + (un > 0 ? ", \(un) nicht gelesen" : "")
                    + (lp.frames.isEmpty ? "" : ", \(lp.frames.count) Rahmen") + (lp.figures.isEmpty ? "" : ", \(lp.figures.count) " + (lp.figures.count == 1 ? "Zeichnung" : "Zeichnungen")))
            .font(Theme.caption).foregroundStyle(Theme.ink3)
    }

    static func rect(_ b: [Int], _ sx: CGFloat, _ sy: CGFloat) -> CGRect {
        CGRect(x: CGFloat(b[0]) * sx, y: CGFloat(b[1]) * sy, width: CGFloat(b[2] - b[0]) * sx, height: CGFloat(b[3] - b[1]) * sy)
    }

    private func overlay(_ lp: HWLayoutPage) -> some View {
        GeometryReader { geo in
            let sx = geo.size.width / CGFloat(max(1, lp.width ?? 1)), sy = geo.size.height / CGFloat(max(1, lp.height ?? 1))
            ZStack(alignment: .topLeading) {
                ForEach(lp.frames, id: \.self) { f in
                    if let b = f.box, b.count == 4 {
                        RoundedRectangle(cornerRadius: 4).stroke(Color.brown, lineWidth: 3)
                            .frame(width: Self.rect(b, sx, sy).width + 8, height: Self.rect(b, sx, sy).height + 8).offset(x: Self.rect(b, sx, sy).minX - 4, y: Self.rect(b, sx, sy).minY - 4)
                            .help("Rahmen \(f.fid ?? "") – Inhalt wird als Kasten gesetzt")
                    }
                }
                ForEach(lp.figures, id: \.self) { f in
                    if let b = f.box, b.count == 4 {
                        Rectangle().stroke(Color(red: 0.75, green: 0.1, blue: 0.85), style: StrokeStyle(lineWidth: 2.5, dash: [7, 4]))
                            .frame(width: Self.rect(b, sx, sy).width, height: Self.rect(b, sx, sy).height).offset(x: Self.rect(b, sx, sy).minX, y: Self.rect(b, sx, sy).minY)
                            .help("Zeichnung \(f.n.map(String.init) ?? "") (\(f.kind ?? ""))")
                    }
                }
                ForEach(lp.regions, id: \.self) { r in
                    if let b = r.box, b.count == 4 { regionBox(r, Self.rect(b, sx, sy)) }
                }
                ForEach(Array((lp.uncovered ?? []).enumerated()), id: \.offset) { _, b in
                    if b.count == 4 {
                        Rectangle().stroke(Color.orange, style: StrokeStyle(lineWidth: 2, dash: [3, 3]))
                            .frame(width: Self.rect(b, sx, sy).width, height: Self.rect(b, sx, sy).height).offset(x: Self.rect(b, sx, sy).minX, y: Self.rect(b, sx, sy).minY)
                            .help("Tinte ohne Bereich – im Reiter Prüfen")
                    }
                }
            }
        }
        .allowsHitTesting(true)
    }
}


/// "Is this PDF trustworthy?" — the verdict of the conversion check, with its parts and the formulas that are not
/// typeset as reliable LaTeX (each with the original crop of its line).
struct HWVerificationBadge: View {
    let v: HWVerification
    let docId: Int
    @State private var open = false

    static func label(_ o: String) -> String {
        switch o {
        case "VERIFIED": return "Konvertierung geprüft"
        case "NEEDS REVIEW": return "Konvertierung: prüfen"
        case "UNRELIABLE": return "Konvertierung unzuverlässig"
        case "FAILED": return "Konvertierung fehlgeschlagen"
        default: return "Konvertierung nicht geprüft"
        }
    }
    static func color(_ o: String) -> Color {
        switch o {
        case "VERIFIED": return Theme.ink3
        case "NEEDS REVIEW": return Theme.caution
        default: return Color.red
        }
    }

    var body: some View {
        Button { open.toggle() } label: {
            HStack(spacing: 4) {
                Image(systemName: v.overall == "VERIFIED" ? "checkmark.seal" : "exclamationmark.triangle")
                Text(Self.label(v.overall) + (v.score.map { " · \($0)/100" } ?? ""))
            }
            .foregroundStyle(Self.color(v.overall))
        }
        .buttonStyle(.plain)
        .help((v.reasons ?? []).joined(separator: " · "))
        .popover(isPresented: $open, arrowEdge: .bottom) { HWVerificationReport(v: v, docId: docId) }
        // inspection only (ATLAS_INSPECT): open the report without input events
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("atlasHWReport"))) { _ in open = true }
    }
}

struct HWVerificationReport: View {
    let v: HWVerification
    let docId: Int

    private func pct(_ x: Double?) -> String { x.map { "\(Int(($0 * 100).rounded())) %" } ?? "–" }
    static func kindLabel(_ k: String) -> String {
        switch k {
        case "prose": return "Text"
        case "math": return "Formel"
        case "mixed": return "Text + Formel"
        default: return k
        }
    }
    private func statusLabel(_ s: String) -> String {
        switch s {
        case "uncertain": return "unsicher (markiert)"
        case "unresolved": return "nur als Original erhalten"
        case "missing": return "fehlt"
        default: return "gesetzt"
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 10) {
                Text(HWVerificationBadge.label(v.overall) + (v.score.map { " · \($0)/100" } ?? ""))
                    .font(Theme.heading).foregroundStyle(HWVerificationBadge.color(v.overall))
                if let r = v.reasons, !r.isEmpty {
                    Text(r.joined(separator: " · ")).font(Theme.caption).foregroundStyle(Theme.ink2)
                }
                Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 4) {
                    GridRow { Text("Übersetzung").foregroundStyle(Theme.ink3); Text(v.compilation == "PASS" ? "PDF erzeugt" : "fehlgeschlagen") }
                    if let t = v.text {
                        GridRow { Text("Text im PDF").foregroundStyle(Theme.ink3)
                            Text("\(pct(t.coverage)) der Zeilen (\(t.inPdf ?? 0)/\(t.regions ?? 0))") }
                    }
                    if let f = v.formulas, f.detected > 0 {
                        GridRow { Text("Formeln").foregroundStyle(Theme.ink3)
                            Text("\(f.detected) erkannt · \(f.reconstructed) gesetzt · \(f.uncertain) unsicher · \(f.unresolved) nur Original · \(f.missing) fehlen") }
                        GridRow { Text("Formelabdeckung").foregroundStyle(Theme.ink3)
                            Text("\(pct(f.coverage)) als LaTeX · \(pct(f.preserved)) erhalten") }
                    }
                    if let d = v.diagrams, d.total > 0 {
                        GridRow { Text("Zeichnungen").foregroundStyle(Theme.ink3)
                            Text("\(d.tikz) als TikZ · \(d.originalImage) als Originalbild" + (d.lost > 0 ? " · \(d.lost) fehlen" : "")) }
                    }
                    if let rg = v.regions, rg.total > 0 {
                        GridRow { Text("Bereiche").foregroundStyle(Theme.ink3)
                            Text("\(rg.verified) von \(rg.total) bestätigt (\(pct(rg.share)))"
                                 + ((rg.lowAgreement ?? 0) > 0 ? " · \(rg.lowAgreement ?? 0) mit stark abweichenden Lesungen" : "")) }
                    }
                    if let s = v.segmentation, (s.readingOrderInversions ?? 0) > 0 {
                        GridRow { Text("Reihenfolge").foregroundStyle(Theme.ink3)
                            Text("\(s.readingOrderInversions ?? 0) " + ((s.readingOrderInversions ?? 0) == 1 ? "Stelle" : "Stellen") + " außer der Reihe – prüfen") }
                    }
                }
                .font(Theme.caption)
                if let note = v.scoreNote { Text("Wert: " + note).font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true) }
                if let rule = v.regions?.rule { Text(rule).font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true) }
                let open = (v.regions?.items ?? []).filter { !$0.verified }
                if !open.isEmpty {
                    Divider()
                    Text("Nicht bestätigte Bereiche").font(Theme.eyebrow).foregroundStyle(Theme.caution)
                    ForEach(open) { r in
                        VStack(alignment: .leading, spacing: 3) {
                            HStack(spacing: 6) {
                                Text(r.rid).font(.system(.caption, design: .monospaced)).foregroundStyle(Theme.ink3)
                                if let k = r.kind { Text(Self.kindLabel(k)).font(Theme.caption).foregroundStyle(Theme.ink3) }
                                if let src = r.source { Text(src == "paragraph" ? "Absatzlesung" : "Blocklesung").font(Theme.caption).foregroundStyle(Theme.ink3) }
                            }
                            Text((r.reasons ?? []).joined(separator: " · ")).font(Theme.caption).foregroundStyle(Theme.ink2)
                            HWImage(path: "hw/documents/\(docId)/file?rel=review/region-\(r.rid).png", maxHeight: 60)
                                .padding(4).background(Color.white.opacity(0.9), in: RoundedRectangle(cornerRadius: 5))
                        }
                    }
                }
                let problems = (v.formulaLedger ?? []).filter { $0.status != "reconstructed" }
                if !problems.isEmpty {
                    Divider()
                    Text("Formeln, die nicht sicher gesetzt sind").font(Theme.eyebrow).foregroundStyle(Theme.caution)
                    ForEach(problems) { e in
                        VStack(alignment: .leading, spacing: 3) {
                            HStack(spacing: 6) {
                                Text(e.fid).font(.system(.caption, design: .monospaced)).foregroundStyle(Theme.ink3)
                                Text(statusLabel(e.status)).font(Theme.caption).foregroundStyle(e.status == "missing" ? Color.red : Theme.caution)
                                if let st = e.stage { Text(st == "recognition" ? "Erkennung" : "Übertragung").font(Theme.caption).foregroundStyle(Theme.ink3) }
                            }
                            Text(e.tex).font(.system(.caption, design: .monospaced)).foregroundStyle(Theme.ink2).lineLimit(2)
                            HWImage(path: "hw/documents/\(docId)/file?rel=review/region-\(e.rid).png", maxHeight: 70)
                                .padding(4).background(Color.white.opacity(0.9), in: RoundedRectangle(cornerRadius: 5))
                        }
                    }
                }
            }
            .frame(width: 492, alignment: .leading)
            .padding(14)
        }
        .frame(width: 520, height: 460)
        .lineLimit(nil)                 // the header row's single-line limit is inherited by the popover
        .background(Theme.surface)      // opaque: the translucent popover over a white PDF page left grey text unreadable
    }
}
