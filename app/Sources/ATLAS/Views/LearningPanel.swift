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

struct HWLearningEvaluation: Decodable, Hashable {
    let status: String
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
                        GridRow { Text("Verwendet").foregroundStyle(Theme.ink3)
                            Text("\(r.uses?.filter { $0.key.hasPrefix("apply") }.map(\.value).reduce(0, +) ?? 0) übernommen · \(r.uses?.filter { $0.key.hasPrefix("suggest") }.map(\.value).reduce(0, +) ?? 0) vorgeschlagen · \(r.helped) bestätigt · \(r.hurt) verworfen") }
                        GridRow { Text("Wirksamkeit").foregroundStyle(Theme.ink3)
                            Text(r.evaluation.status == "MEASURED"
                                 ? "gemessen: \(r.evaluation.fixedApplied + r.evaluation.fixedSuggested) von \(r.evaluation.corrections) Korrekturen auf anderen Dokumenten getroffen, \(r.evaluation.wrong) falsch, \(r.evaluation.regressions) Verschlechterungen"
                                 : "nicht belegt").foregroundStyle(r.evaluation.status == "MEASURED" ? Theme.ink : Theme.caution) }
                    }
                    .font(Theme.caption)
                    if r.evaluation.status != "MEASURED", let n = r.evaluation.note {
                        Text(n).font(Theme.caption).foregroundStyle(Theme.caution).fixedSize(horizontal: false, vertical: true)
                    }
                    if let cats = r.byCategory, !cats.isEmpty {
                        Text(cats.sorted { $0.value > $1.value }.map { "\(Self.categoryLabel($0.key)) \($0.value)" }.joined(separator: " · "))
                            .font(Theme.caption).foregroundStyle(Theme.ink2)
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
