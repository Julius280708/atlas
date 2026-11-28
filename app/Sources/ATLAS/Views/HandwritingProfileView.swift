import SwiftUI

struct HWMisreading: Decodable, Hashable { let machine: String; let confirmed: String; let count: Int }
struct HWEvaluation: Decodable, Hashable {
    let at: String
    let n: Int
    let cerWithout: Double
    let cerWith: Double
    let werWithout: Double?
    let werWith: Double?
    let documents: Int?
    let errorRelevant: Double?
    let split: String?
}
struct HWContradiction: Decodable, Hashable { let kind: String; let machine: String }
struct HWConfusion: Decodable, Hashable { let machine: String; let confirmed: String }
struct HWCorrection: Decodable, Hashable, Identifiable {
    let id: Int
    let kind: String
    let machine: String?
    let text: String?
    let origin: String
    let source: String?
    let context: String?
    let why: String?
    let at: String?
}
struct HWProfileStats: Decodable {
    let confirmed: Int
    let pending: Int
    let rejected: Int
    let vocabulary: Int
    let misreadings: [HWMisreading]
    let symbolNotes: [HWMisreading]
    let confusions: [HWConfusion]?
    let examples: [Int]
    let corrections: [HWCorrection]?
    let evaluations: [HWEvaluation]
    let mode: String?
    let duplicates: Int?
    let contradictions: [HWContradiction]?
    let validation: HWValidation?
}
/// V4: whether the effect of personalisation has been measured on unseen documents (never claimed otherwise).
struct HWValidation: Decodable, Hashable {
    let status: String
    let samples: Int
    let documents: Int
    let ready: Bool?
    let note: String?
}
struct HWSample: Decodable, Identifiable, Hashable {
    let id: Int
    let kind: String
    let machine: String?
    let text: String?
    let status: String
    let origin: String
    let source: String?
    let confidence: Double?
}
struct HWFolderFile: Decodable, Hashable {
    let name: String
    let format: String
    let pages: Int?
    let subject: String?
    let date: String?
    let textLayer: Bool?
    let scanned: Bool?
    let producer: String?
}
struct HWFolderAnalysis: Decodable {
    let folder: String
    let files: [HWFolderFile]
    let formats: [String: Int]
    let pages: Int
    let scannedPages: Int
    let textLayerPages: Int
    let transcriptions: [String]
    let hasTranscriptions: Bool
    let subjects: [String: Int]
    let strokeWidthMean: Double?
    let strokeWidthCv: Double?
    let singleStyleLikely: Bool
    let mathFiles: Int
    let textFiles: Int
}

struct HWProfileView: View {
    @Environment(\.api) private var api
    @State private var stats: HWProfileStats?
    @State private var pending: [HWSample] = []
    @State private var confirmed: [HWSample] = []
    @State private var folder = "~/Downloads/handwritting"
    @State private var analysis: HWFolderAnalysis?
    @State private var analysing = false
    @State private var job: Job?
    @State private var evalJob: Job?
    @State private var maxLines = 60
    @State private var error: String?
    @State private var showConfirmed = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                VStack(alignment: .leading, spacing: 6) {
                    Text("Handschrift-Profil").font(Theme.title(20))
                    Text("ATLAS passt sich an deine Handschrift an, indem es deine Korrekturen nutzt: als persönlicher Wortschatz für unsichere Wörter, als Liste bekannter Fehllesungen und als bekannte Verwechslungen in Formeln. Bilder deiner Beispiele werden beim normalen Lesen nicht gezeigt (das Lesemodell übernahm sonst Text daraus). Eine Korrektur wird erst automatisch angewandt, wenn sie in mindestens zwei Dokumenten vorkam; widersprüchliche Korrekturen werden nicht verwendet. Das ist Personalisierung, kein Training der Modellgewichte. Unsichere Lesungen der KI werden nie automatisch als richtig übernommen; nur was du bestätigst oder korrigierst, zählt.")
                        .font(Theme.body).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                }
                if let error { ErrorBanner(message: error) }
                Toggle("Personalisierung beim Lesen verwenden", isOn: Binding(
                    get: { (stats?.mode ?? "text_math") != "off" },
                    set: { on in Task { await setMode(on ? "text_math" : "off") } }))
                    .toggleStyle(.switch).font(Theme.body)
                if let c = stats?.contradictions, !c.isEmpty {
                    Text("Nicht verwendet (widersprüchlich korrigiert): " + c.map { $0.machine }.joined(separator: ", "))
                        .font(Theme.caption).foregroundStyle(Theme.caution)
                }
                profileSummary
                datasetSection
                pendingSection
                evaluationSection
            }
            .padding(24).frame(maxWidth: 980, alignment: .leading)
        }
        .task { await load() }
    }

    private var profileSummary: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Stand").font(Theme.heading)
            if let s = stats {
                HStack(spacing: 22) {
                    stat("\(s.confirmed)", "bestätigte Beispiele")
                    stat("\(s.pending)", "warten auf Bestätigung")
                    stat("\(s.vocabulary)", "Wörter im Wortschatz")
                    stat("\(s.misreadings.count)", "bekannte Verwechslungen")
                }
                if !s.misreadings.isEmpty {
                    Text("Bekannte Verwechslungen (aus deinen Korrekturen)").font(Theme.caption).foregroundStyle(Theme.ink3).padding(.top, 4)
                    FlowLayout(spacing: 6) {
                        ForEach(s.misreadings, id: \.self) { m in
                            Text("„\(m.machine)“ → „\(m.confirmed)“" + (m.count > 1 ? " ×\(m.count)" : ""))
                                .font(Theme.caption).padding(.horizontal, 6).padding(.vertical, 2)
                                .background(Theme.surfaceSunken, in: Capsule())
                        }
                    }
                }
                if !s.symbolNotes.isEmpty {
                    Text("Formelzeichen: " + s.symbolNotes.map { "\($0.machine) → \($0.confirmed)" }.joined(separator: ", "))
                        .font(Theme.caption).foregroundStyle(Theme.ink2)
                }
                if let c = s.confusions, !c.isEmpty {
                    Text("Aktive Zeichen-Verwechslungen: Formeln mit " + c.map { "„\($0.machine)“ (oft eigentlich „\($0.confirmed)“)" }.joined(separator: ", ") + " werden auch dann zur Prüfung markiert, wenn beide Leser übereinstimmen.")
                        .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                }
                if let h = s.corrections, !h.isEmpty {
                    DisclosureGroup {
                        VStack(alignment: .leading, spacing: 8) {
                            ForEach(h) { c in correctionRow(c) }
                        }.padding(.top, 4)
                    } label: { Text("Verlauf deiner Korrekturen und Bestätigungen (\(h.count))").font(Theme.caption) }
                }
                if s.confirmed == 0 {
                    Text("Noch keine bestätigten Beispiele: ATLAS liest deine Handschrift derzeit ohne persönliche Anpassung. Bestätige unten vorbereitete Zeilen oder korrigiere unsichere Stellen im Reiter „Prüfen“ eines Dokuments.")
                        .font(Theme.caption).foregroundStyle(Theme.caution).fixedSize(horizontal: false, vertical: true)
                }
                DisclosureGroup(isExpanded: $showConfirmed) {
                    VStack(alignment: .leading, spacing: 6) {
                        ForEach(confirmed) { s in sampleRow(s, editable: false) }
                    }
                } label: { Text("Bestätigte Beispiele verwalten (\(s.confirmed))").font(Theme.caption) }
                .onChange(of: showConfirmed) { _, v in if v { Task { await loadConfirmed() } } }
            } else { ProgressView().controlSize(.small) }
        }
    }

    private func correctionRow(_ c: HWCorrection) -> some View {
        HStack(alignment: .top, spacing: 10) {
            HWImage(path: "hw/samples/\(c.id)/image", maxHeight: 44).frame(width: 160, alignment: .leading)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(c.origin == "correction" ? "korrigiert" : "bestätigt").font(Theme.eyebrow)
                        .foregroundStyle(c.origin == "correction" ? Theme.caution : Theme.good)
                    if let src = c.source { Text(src).font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1) }
                }
                if c.origin == "correction", let m = c.machine {
                    Text("gelesen: \(m)").font(Theme.mono).foregroundStyle(Theme.ink3).strikethrough().lineLimit(1)
                }
                Text(c.text ?? "").font(Theme.mono).lineLimit(2)
                if let w = c.why, !w.isEmpty { Text("markiert, weil: \(w)").font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(1) }
                if let ctx = c.context, !ctx.isEmpty { Text("Zusammenhang: \(ctx)").font(Theme.caption).foregroundStyle(Theme.ink3).lineLimit(2) }
            }
        }
    }

    private func stat(_ v: String, _ label: String) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(v).font(Theme.title(20)).monospacedDigit()
            Text(label).font(Theme.caption).foregroundStyle(Theme.ink3)
        }
    }

    private var datasetSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Beispielordner").font(Theme.heading)
            HStack {
                TextField("Ordner", text: $folder).textFieldStyle(.roundedBorder).font(Theme.mono)
                Button("Analysieren") { Task { await analyse() } }.disabled(analysing)
                if analysing { ProgressView().controlSize(.small) }
            }
            Text("Der Ordner wird nur gelesen; die Dateien werden nicht verändert.").font(Theme.caption).foregroundStyle(Theme.ink3)
            if let a = analysis {
                VStack(alignment: .leading, spacing: 4) {
                    Text("\(a.files.count) Dateien (\(a.formats.map { "\($0.value)× \($0.key)" }.sorted().joined(separator: ", "))), \(a.pages) Seiten, davon \(a.scannedPages) gescannt ohne Textebene.")
                    Text(a.hasTranscriptions ? "Transkriptionen vorhanden: \(a.transcriptions.joined(separator: ", "))" : "Keine Transkriptionen vorhanden – für ein Training fehlen damit bestätigte Texte. Sie entstehen, wenn du vorbereitete Zeilen bestätigst.")
                        .foregroundStyle(a.hasTranscriptions ? Theme.ink : Theme.caution)
                    Text("Fächer (aus den Dateinamen): " + a.subjects.map { "\($0.key) \($0.value)" }.sorted().joined(separator: ", ") + " · \(a.mathFiles) mit Mathematik, \(a.textFiles) überwiegend Text")
                    if let w = a.strokeWidthMean, let cv = a.strokeWidthCv {
                        Text("Strichstärke im Mittel \(String(format: "%.1f", locale: Fmt.locale, w)) px (Streuung \(Int(cv * 100)) %) – " +
                             (a.singleStyleLikely ? "einheitlich, vermutlich eine Handschrift." : "uneinheitlich, möglicherweise mehrere Stifte oder Schreiber."))
                    }
                }
                .font(Theme.caption).foregroundStyle(Theme.ink2)
            }
            HStack(spacing: 10) {
                Stepper("Zeilen vorbereiten: \(maxLines)", value: $maxLines, in: 10...300, step: 10).font(Theme.caption).frame(width: 220)
                Button("Zeilen zur Bestätigung vorbereiten") { Task { await prepare() } }.disabled(job != nil)
                if let job { JobProgress(job: job, fallback: "Bereite vor…").font(Theme.caption) }
            }
            Text("ATLAS schneidet Zeilen aus deinen Seiten aus und liest sie vor. Diese Lesungen sind Vorschläge: Erst wenn du sie bestätigst oder korrigierst, werden sie Teil deines Profils.")
                .font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true)
        }
    }

    private var pendingSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Zu bestätigen (\(pending.count))").font(Theme.heading)
            if pending.isEmpty {
                Text("Keine offenen Vorschläge.").font(Theme.caption).foregroundStyle(Theme.ink3)
            }
            ForEach(pending.prefix(40)) { s in sampleRow(s, editable: true) }
            if pending.count > 40 { Text("… und \(pending.count - 40) weitere").font(Theme.caption).foregroundStyle(Theme.ink3) }
        }
    }

    private func sampleRow(_ s: HWSample, editable: Bool) -> some View {
        HWSampleRow(sample: s, editable: editable, onDone: { Task { await load() } })
    }

    private var evaluationSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("Wirkung messen").font(Theme.heading)
                if let v = stats?.validation {
                    Text(v.status == "MEASURED" ? "gemessen" : "nicht belegt")
                        .font(Theme.caption).padding(.horizontal, 6).padding(.vertical, 2)
                        .foregroundStyle(v.status == "MEASURED" ? Theme.ink2 : Theme.caution)
                        .background((v.status == "MEASURED" ? Theme.ink3 : Theme.caution).opacity(0.12), in: Capsule())
                        .help(v.note ?? "")
                }
            }
            if let v = stats?.validation, v.status != "MEASURED" {
                Text((v.note ?? "Wirkung nicht gemessen.") + " Bisher: \(v.samples) " + (v.samples == 1 ? "Korrektur" : "Korrekturen") + " aus \(v.documents) " + (v.documents == 1 ? "Dokument." : "Dokumenten."))
                    .font(Theme.caption).foregroundStyle(Theme.caution).fixedSize(horizontal: false, vertical: true)
            }
            Text("Liest jede bestätigte Stelle dreimal: ohne Personalisierung, mit den Korrekturen aller anderen Dokumente und nur mit passenden Korrekturen (Text bzw. Formeln) anderer Dokumente. Eine Stelle hilft nie beim Lesen ihres eigenen Dokuments. Fehler: Zeichenfehlerrate (Text) bzw. Formelabstand gegenüber deiner Fassung. Braucht Korrekturen aus mindestens zwei Dokumenten.")
                .font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true)
            HStack {
                Button("Messung starten") { Task { await evaluate() } }.disabled(evalJob != nil || (stats?.confirmed ?? 0) < 6)
                if (stats?.confirmed ?? 0) < 6 { Text("Ab 6 bestätigten Zeilen möglich.").font(Theme.caption).foregroundStyle(Theme.ink3) }
                if let evalJob { JobProgress(job: evalJob, fallback: "Misst…").font(Theme.caption) }
            }
            if let ev = stats?.evaluations, !ev.isEmpty {
                Grid(alignment: .leading, horizontalSpacing: 18, verticalSpacing: 4) {
                    GridRow {
                        Text("Datum"); Text("Stellen"); Text("Fehler ohne → mit allen"); Text("nur passende")
                    }.font(Theme.caption).foregroundStyle(Theme.ink3)
                    ForEach(ev, id: \.self) { e in
                        GridRow {
                            Text(Fmt.date(e.at).map { $0.formatted(date: .abbreviated, time: .shortened) } ?? e.at)
                            Text("\(e.n)")
                            Text("\(pct(e.cerWithout)) → \(pct(e.cerWith))")
                            Text(e.errorRelevant.map { pct($0) } ?? (e.werWithout.map { "Wörter \(pct($0)) → \(pct(e.werWith ?? 0))" } ?? "–"))
                        }.font(Theme.caption.monospacedDigit())
                    }
                }
            }
        }
    }

    private func pct(_ v: Double) -> String { String(format: "%.1f %%", locale: Fmt.locale, v * 100) }

    // MARK: data

    func load() async {
        guard let api else { return }
        do {
            stats = try await api.get("hw/profile")
            pending = try await api.get("hw/samples", query: ["status": "pending", "limit": "300"])
            if showConfirmed { await loadConfirmed() }
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    private func loadConfirmed() async {
        confirmed = (try? await api?.get("hw/samples", query: ["status": "confirmed", "limit": "300"])) ?? []
    }

    private func analyse() async {
        guard let api else { return }
        analysing = true
        defer { analysing = false }
        do { analysis = try await api.get("hw/training/folder", query: ["path": folder]) } catch { self.error = error.localizedDescription }
    }

    private func prepare() async {
        guard let api else { return }
        do {
            struct R: Decodable { let jobId: Int }
            let r: R = try await api.post("hw/training/prepare", ["path": folder, "max_lines": maxLines])
            _ = try await api.waitForJob(r.jobId) { j in job = j }
            job = nil
            await load()
        } catch { job = nil; self.error = error.localizedDescription }
    }

    private func setMode(_ m: String) async {
        guard let api else { return }
        _ = try? await api.post("hw/settings", ["profile_mode": m], as: OK.self)
        await load()
    }

    private func evaluate() async {
        guard let api else { return }
        do {
            struct R: Decodable { let jobId: Int }
            let r: R = try await api.post("hw/training/evaluate")
            _ = try await api.waitForJob(r.jobId) { j in evalJob = j }
            evalJob = nil
            await load()
        } catch { evalJob = nil; self.error = error.localizedDescription }
    }
}

struct HWSampleRow: View {
    let sample: HWSample
    let editable: Bool
    var onDone: () -> Void
    @Environment(\.api) private var api
    @State private var text = ""
    @State private var busy = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HWImage(path: "hw/samples/\(sample.id)/image", maxHeight: 70)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(4).background(Color.white.opacity(0.92), in: RoundedRectangle(cornerRadius: 5))
            if editable {
                HStack(spacing: 8) {
                    TextField("Transkription", text: $text).textFieldStyle(.roundedBorder).font(Theme.mono)
                        .onSubmit { act("confirm") }
                    Button("Bestätigen") { act("confirm") }.disabled(busy || text.trimmingCharacters(in: .whitespaces).isEmpty)
                        .help("Der Text im Feld entspricht genau der Handschrift")
                    Button("Verwerfen") { act("reject") }.disabled(busy).help("Unlesbar oder kein sinnvolles Beispiel")
                }
                HStack(spacing: 8) {
                    if let c = sample.confidence { Text("Lesesicherheit \(Int(c * 100)) %").font(Theme.caption).foregroundStyle(Theme.ink3) }
                    if let s = sample.source { Text(s).font(Theme.caption).foregroundStyle(Theme.ink3) }
                }
            } else {
                HStack {
                    Text(sample.text ?? "").font(Theme.mono).textSelection(.enabled)
                    Spacer()
                    Text(sample.origin == "correction" ? "Korrektur" : sample.origin == "confirmation" ? "bestätigt" : "aus dem Beispielordner")
                        .font(Theme.caption).foregroundStyle(Theme.ink3)
                    Button(role: .destructive) { act("delete") } label: { Image(systemName: "trash") }.buttonStyle(.borderless)
                        .help("Beispiel aus dem Profil entfernen")
                }
            }
        }
        .padding(10)
        .background(Theme.surface, in: RoundedRectangle(cornerRadius: Theme.radius))
        .overlay(RoundedRectangle(cornerRadius: Theme.radius).stroke(Theme.separator))
        .onAppear { if text.isEmpty { text = sample.machine ?? "" } }
    }

    private func act(_ a: String) {
        guard let api else { return }
        busy = true
        Task {
            defer { busy = false }
            switch a {
            case "confirm": _ = try? await api.post("hw/samples/\(sample.id)/confirm", ["text": text], as: OK.self)
            case "reject": _ = try? await api.post("hw/samples/\(sample.id)/reject", as: OK.self)
            default: try? await api.delete("hw/samples/\(sample.id)")
            }
            onDone()
        }
    }
}
