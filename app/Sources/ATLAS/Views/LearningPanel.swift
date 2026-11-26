import SwiftUI

/// V6 — learning from verified corrections (GET hw/learning): what ATLAS has learned from the corrections you saved in
/// the review, how often it was used, and whether it measurably helps on other documents.
struct HWLearningRecent: Decodable, Hashable, Identifiable {
    let id: Int
    let machine: String?
    let text: String?
    let category: String?
    let uses: Int
    let helped: Int
    let hurt: Int
    let active: Bool
    let pattern: String?
}

struct HWLearningRates: Decodable, Hashable {
    let textCerA: Double?; let textCerB: Double?
    let formulaExactA: Double?; let formulaExactB: Double?
    let symbolAccA: Double?; let symbolAccB: Double?
}

struct HWLearningSnapshot: Decodable, Hashable {
    let at: String; let corrections: Int?; let documents: Int?; let status: String?; let rates: HWLearningRates?
}

struct HWLearningDictionary: Decodable, Hashable {
    let text: [String: Int]; let math: [String: Int]; let contradictions: Int
}

struct HWLearningEvaluation: Decodable, Hashable {
    let status: String
    let rates: HWLearningRates?
    let note: String?
    let corrections: Int
    let documents: Int
    let fixedApplied: Int
    let fixedSuggested: Int
    let wrong: Int
    let none: Int
    let regressions: Int
}

struct HWLearningReport: Decodable, Hashable {
    let mode: String
    let verified: Int
    let corrections: Int
    let text: Int
    let math: Int
    let byCategory: [String: Int]?
    let patterns: Int
    let disabled: Int
    let recent: [HWLearningRecent]
    let uses: [String: Int]?
    let helped: Int
    let hurt: Int
    let evaluation: HWLearningEvaluation
    let words: Int?
    let charExamples: Int?
    let dictionary: HWLearningDictionary?
    let harmful: Int?
    let history: [HWLearningSnapshot]?
}

struct LearningPanel: View {
    @Environment(\.api) private var api
    @State private var report: HWLearningReport?
    @State private var error: String?

    static func categoryLabel(_ c: String) -> String {
        ["text": "Text", "word": "Wörter", "math": "Formeln", "symbol": "Symbole", "greek": "griechische Buchstaben",
         "subsup": "Hoch-/Tiefstellung", "number_set": "Zahlbereiche", "operator": "Operatoren", "structure": "Brüche, Wurzeln …",
         "heading": "Überschriften", "label": "Beschriftungen", "order": "Reihenfolge", "classification": "Typ (Formel/Text)"][c] ?? c
    }

    var body: some View {
        Panel {
            VStack(alignment: .leading, spacing: 10) {
                Text("ATLAS lernt aus den Korrekturen, die du im Reiter „Prüfen“ speicherst: Bild der Handschrift und richtige Lesung werden zusammen gespeichert. Bei neuen Dokumenten vergleicht ATLAS unsichere Stellen mit diesen Beispielen – nie mit Beispielen aus demselben Dokument. Das ist Abruf aus Beispielen, kein Nachtrainieren des Modells.")
                    .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                if let r = report {
                    Picker("Lernen aus Korrekturen", selection: Binding(get: { r.mode }, set: { m in Task { await setMode(m) } })) {
                        Text("Aus").tag("off"); Text("Text").tag("text"); Text("Text + Formeln").tag("text_math")
                    }
                    .pickerStyle(.segmented).frame(width: 360)
                    Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 4) {
                        GridRow { Text("Bestätigte Beispiele").foregroundStyle(Theme.ink3); Text("\(r.verified) (davon \(r.corrections) Korrekturen)") }
                        GridRow { Text("Text / Formeln").foregroundStyle(Theme.ink3); Text("\(r.text) / \(r.math)") }
                        GridRow { Text("Gelernte Muster").foregroundStyle(Theme.ink3); Text("\(r.patterns)" + (r.disabled > 0 ? " · \(r.disabled) abgeschaltet" : "")) }
                        GridRow { Text("Wörter / Zeichen").foregroundStyle(Theme.ink3)
                            Text("Wörter: \(r.words ?? 0) · einzelne Zeichen: \(r.charExamples ?? 0) (nur wo ihre Grenzen sicher waren)") }
                        GridRow { Text("Schädlich").foregroundStyle(Theme.ink3)
                            Text("\(r.harmful ?? r.hurt) (verworfen, falsch vorgeschlagen oder richtige Lesung verändert)") }
                        GridRow { Text("Verwendet").foregroundStyle(Theme.ink3)
                            Text("\(r.uses?.filter { $0.key.hasPrefix("apply") }.map(\.value).reduce(0, +) ?? 0) übernommen · \(r.uses?.filter { $0.key.hasPrefix("suggest") }.map(\.value).reduce(0, +) ?? 0) vorgeschlagen · \(r.helped) bestätigt · \(r.hurt) verworfen") }
                        GridRow { Text("Wirksamkeit").foregroundStyle(Theme.ink3)
                            Text(r.evaluation.status == "MEASURED"
                                 ? "gemessen: \(r.evaluation.fixedApplied + r.evaluation.fixedSuggested) von \(r.evaluation.corrections) Korrekturen auf anderen Dokumenten getroffen, \(r.evaluation.wrong) falsch, \(r.evaluation.regressions) Verschlechterungen"
                                 : "nicht belegt").foregroundStyle(r.evaluation.status == "MEASURED" ? Theme.ink : Theme.caution) }
                    }
                    .font(Theme.caption)
                    if r.evaluation.status == "MEASURED", let ra = r.evaluation.rates {
                        // measured on other documents only (leave-one-document-out); A = without, B = with learning
                        Text(Self.ratesLine(ra)).font(Theme.caption).foregroundStyle(Theme.ink)
                    }
                    if r.evaluation.status != "MEASURED", let n = r.evaluation.note {
                        Text(n).font(Theme.caption).foregroundStyle(Theme.caution).fixedSize(horizontal: false, vertical: true)
                    }
                    if let cats = r.byCategory, !cats.isEmpty {
                        Text(cats.sorted { $0.value > $1.value }.map { "\(Self.categoryLabel($0.key)) \($0.value)" }.joined(separator: " · "))
                            .font(Theme.caption).foregroundStyle(Theme.ink2)
                    }
                    if let d = r.dictionary, !(d.text.isEmpty && d.math.isEmpty) {
                        Text("Zeichen-Wörterbuch: " + (d.text.merging(d.math) { $0 + $1 }).sorted { $0.key < $1.key }
                                .map { "\($0.key) \($0.value)" }.joined(separator: " · ")
                             + (d.contradictions > 0 ? " · \(d.contradictions) Widersprüche (nicht verwendet)" : ""))
                            .font(Theme.caption).foregroundStyle(Theme.ink2).fixedSize(horizontal: false, vertical: true)
                    }
                    if let h = r.history, h.count > 1 {
                        Text("Verlauf: " + h.prefix(6).map { "\($0.at.prefix(10)): \($0.corrections ?? 0) Korr. \($0.status == "MEASURED" ? "gemessen" : "nicht belegt")" }
                                .joined(separator: " · "))
                            .font(Theme.caption).foregroundStyle(Theme.ink3).fixedSize(horizontal: false, vertical: true)
                    }
                    if !r.recent.isEmpty {
                        Divider()
                        Text("Zuletzt gelernt").font(Theme.eyebrow).foregroundStyle(Theme.ink3)
                        ForEach(r.recent) { e in
                            HStack(spacing: 8) {
                                Text(e.pattern ?? "\(e.machine ?? "") → \(e.text ?? "")").font(Theme.mono).lineLimit(1)
                                    .help("\(e.machine ?? "") → \(e.text ?? "")")
                                    .foregroundStyle(e.active ? Theme.ink : Theme.ink3).strikethrough(!e.active)
                                Text(Self.categoryLabel(e.category ?? "")).font(Theme.caption).foregroundStyle(Theme.ink3)
                                if e.uses > 0 { Text("\(e.uses)× verwendet").font(Theme.caption).foregroundStyle(Theme.ink3) }
                                Spacer()
                                Button(e.active ? "Zurücknehmen" : "Wieder verwenden") { Task { await setActive(e.id, !e.active) } }
                                    .controlSize(.small)
                                    .help(e.active ? "Dieses Beispiel nicht mehr verwenden (es bleibt gespeichert)" : "Beispiel wieder verwenden")
                            }
                        }
                    }
                } else if let error {
                    Text(error).font(Theme.caption).foregroundStyle(Theme.bad)
                } else {
                    ProgressView().controlSize(.small)
                }
            }
        }
        .task { await load() }
    }

    static func ratesLine(_ r: HWLearningRates) -> String {
        func pct(_ x: Double?) -> String { x.map { String(format: "%.1f %%", $0 * 100) } ?? "–" }
        var parts: [String] = []
        if r.textCerA != nil { parts.append("Text-Fehlerrate \(pct(r.textCerA)) → \(pct(r.textCerB))") }
        if r.formulaExactA != nil { parts.append("Formeln exakt \(pct(r.formulaExactA)) → \(pct(r.formulaExactB))") }
        if r.symbolAccA != nil { parts.append("Symbole \(pct(r.symbolAccA)) → \(pct(r.symbolAccB))") }
        return "Gemessen auf anderen Dokumenten (ohne → mit Lernen): " + parts.joined(separator: " · ")
    }

    private func load() async {
        guard let api else { return }
        do { report = try await api.get("hw/learning") } catch { self.error = error.localizedDescription }
    }

    private func setMode(_ m: String) async {
        guard let api else { return }
        struct OK: Decodable {}
        _ = try? await api.post("hw/settings", ["learning": m], as: OK.self)
        await load()
    }

    private func setActive(_ id: Int, _ active: Bool) async {
        guard let api else { return }
        struct OK: Decodable { let ok: Bool }
        _ = try? await api.post("hw/learning/\(id)/active", ["active": active], as: OK.self)
        await load()
    }
}
