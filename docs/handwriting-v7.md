# Handwriting Studio V7 — personal handwriting knowledge

Status words: **implemented**, **tested**, **measured** (real data, stated which), **inspected**. Branch `v7`; V6 kept
as tag `v6-learning` and bundle `build/backups/atlas-v6-20261126.bundle`. Segmentation (V5) unchanged, so effects of
personalisation stay measurable on their own.

**Bottom line.** V7 adds a personal dictionary of single characters and symbols (only where their boundaries are
certain), insertions and deletions, a confidence model built from independent signals, more capture paths, and an A/B
evaluation that tracks progress over time. **Measured recognition improvement on your handwriting: none yet — there are
still no real corrections.** Character-level matching was measured on reference-labelled crops and is weaker than
word-level matching; it is therefore used only as supporting evidence.

## 1. Phase 1 — V6 limitations and what V7 does about them

| V6 limitation | V7 |
|---|---|
| weak word-level visual similarity (27 % top-1) | kept as one signal among several (§5); not replaced |
| no character learning | dictionary of single glyphs where segmentation is certain (§2, §3) |
| no insertions / missing symbols | insertions and deletions with left and right context (§4) |
| no reading-order learning | reading-order review items are captured as category "order" (§6) |
| no diagram-label capture | **not implemented** (§6) |
| no measured improvement | A/B evaluation per category with snapshots; still no real data (§7) |

## 2. Personal handwriting dictionary (implemented, tested)

`hw_char_examples` (migration 10): character / maths atom, family (text, math), glyph image (profile folder), box in
the sample crop, left and right neighbour, descriptor (HOG 32×32), document, active flag. Filled automatically from every
verified word or formula sample — but **only** when the ink of the crop separates into exactly as many glyphs as the
verified text has characters (formulas: atoms that are one glyph: Latin and Greek letters, digits, operators, single
raised / lowered glyphs `^{2}` `_{2}`, function names letter by letter), and no glyph is more than 2.2× as wide as the
median (two letters joined). Otherwise the example stays word- or expression-level. Structure is kept: `x2`, `x^{2}`,
`x_{2}` are different atoms; fractions, roots, `\mathbb`, multi-glyph scripts are never split. Overview per character
with examples and documents; **contradictions**: two glyphs from different documents that look almost identical
(similarity ≥ 0.85) but were verified as different characters — listed, never used to decide. Rolling back a sample also
deactivates its characters.

## 3. Character-level learning — measured (reference-labelled crops of the 26 development pages)

| | text (73 labelled word crops) | maths (11 formula lines equal to a reference formula) |
|---|---|---|
| crops with certain character boundaries | **5 of 73 (7 %)** — the handwriting is joined | **1 of 11** — subscripts touch their base, fractions and roots are multi-glyph |
| character examples | 33 | 5 |
| same character ranked first across documents | 22 % (chance 8 %) — 23 queries | not measurable (0 queries) |
| word level for comparison | 27 % (chance 3 %) | — |

Character matching is weaker relative to chance (2.8×) than word matching (9×), and character boundaries are rarely
certain in this handwriting. Following the rule "no more complex system unless measurements justify it", characters are
**evidence only**: a dictionary vote (the 3 nearest verified glyphs agree on another character with similarity ≥ 0.85)
never changes a reading alone; together with the reader's own alternative it may (§5).

## 4. Mathematical personalisation (implemented, tested)

Patterns now record the right neighbour and the edit type. **Insertions** (`2x` → `2 \cdot x`) and **deletions** are
applied only where both recorded neighbours match the new reading; replacements keep the left-context rule. Priority
categories (Greek letters, scripts, number sets, operators, structures) are typed per pattern; changes inside roots,
fractions and scripts are found inside the command. All replacements work on atoms and produce valid LaTeX.

## 5. Confidence model (implemented, tested)

Signals per candidate: documents with the same correction (≤ 2 examples per document), visual similarity (words), the
reader's own alternatives containing the learned reading, agreeing dictionary votes, context strength (left / left +
right), contradictions. Outcomes:

* **apply** (stays reviewable, original reading as first alternative) when no contradiction and one of: ≥ 2 documents ·
  visually almost identical to one example (≥ 0.80) · 1 document **and** the reader's alternative · 1 document **and** an
  agreeing character vote **and** full context · character votes **and** the reader's alternative. Insertions/deletions
  only with full context.
* **suggest** (alternative only) for every other fitting candidate;
* nothing otherwise.

The threshold was not lowered: a single-document correction is applied only when an independent source (the reader
itself, or the dictionary with full context) agrees. Every decision stores its signals and its rule, shown in the review
("Lesung verbessert mit 3 bestätigten Beispielen …", tooltip with the rule). A correction of an item that learning had
changed learns from the **original** recognition, not from the learned text.

## 6. Capture beyond replacements

| correction | status |
|---|---|
| replaced words / symbols | V6, kept |
| inserted / deleted maths symbols | **implemented** (patterns with both neighbours) |
| region type formula ↔ text | V6, kept (category "classification") |
| reading order | **captured**: corrections / confirmations of reading-order review items are category "order" (stored with crop and text); **not used** in recognition yet |
| diagram labels | **not implemented** — no review action edits labels with their positions; a text-only path would lose the image ↔ label link |
| wrong formula boundaries | **not implemented** — no review action edits region boundaries |

## 7. Evaluation (implemented, tested; real data: NOT ESTABLISHED)

Leave-one-document-out on all verified examples: A = without personalisation (machine reading), B = with it (what would
be applied; suggestions do not change text), against the user's verified text: text CER, formulas exactly right, symbol
accuracy, fixed (applied / suggested), wrong (false personalisation), none, regressions (confirmed readings B would
change), all per category. A snapshot is stored whenever the number of corrections changes (history in Settings).
Below 6 corrections from 2 documents: NOT ESTABLISHED, no rates shown.

**Real data:** 0 user corrections (development data has none; your own ATLAS data was not read). Measured improvement
and regression rate on your handwriting: **unknown**. The synthetic test documents used in tests and in the UI
inspection give 6/6 fixed and 0 regressions — they show the mechanism works, not that it helps you.

## 8. Application (inspected 2026-11-26, light and dark, synthetic UI test data)

Settings → "Lernen aus Korrekturen": verified examples, text / formulas, patterns, words and single characters, harmful
reuses, uses, effectiveness (measured line "ohne → mit Lernen" only when measured), categories, dictionary with
contradictions, history, recently learned with per-example rollback. Review: applied / suggested learned readings with
evidence and rule. Found: "1 Wörter" wording (fixed); the same pattern is listed once per document under "Zuletzt
gelernt" (correct for per-example rollback, but without the document name — left as is).

## 9. Tests

Engine 211 passed (V7 file: 8 — separated vs joined letters, maths units, dictionary capture and contradictions,
votes as evidence only, insertions/deletions with both neighbours, confidence rules, original recognition preserved,
A/B evaluation with snapshots and no same-document use). Swift 18 passed.

## 10. Limitations

* No measured improvement on real handwriting; nothing can be claimed until real corrections exist.
* Character boundaries are certain only in a small share of this handwriting (7 % of words, 1 of 11 formula lines);
  the dictionary will grow slowly and mostly from formulas written symbol by symbol.
* Character matching is weak evidence (22 % top-1); it only ever supports other evidence.
* Reading-order corrections are stored but not used; diagram labels and formula boundaries have no capture path.
* No model weights are changed (fine-tuning not supported by the current stack, see V6 §7).
