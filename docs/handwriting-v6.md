# Handwriting Studio V6 — learning from verified corrections

Status words: **implemented**, **tested** (automated), **measured** (real data, stated which), **inspected** (running app).
Branch `v6`; V5 tags kept; backup `build/backups/atlas-v5-20261124.bundle`.

**Bottom line.** ATLAS now turns every correction saved in the review into a structured, image-backed learning example
and uses those examples on later documents — retrieval-based, never on the document they came from, explainable and
reversible. Whether this improves recognition of YOUR handwriting is **not yet measured**: no real corrections exist
(0 in the development data; your own ATLAS data was not read). The evaluation runs automatically as soon as 6
corrections from 2 documents exist (Settings → Lernen aus Korrekturen).

## 1. Phase 1 — what existed and was reused

| component | before V6 | V6 |
|---|---|---|
| capture | `resolve_item` stored a confirmed sample (`hw_samples`: crop, machine reading, user text, alternatives, configuration, context, document, confidence) for every "Stimmt" / "Korrigieren" | kept; plus page, item box, category, structured patterns, visual descriptor, version log; new action *reclassify* |
| profile | vocabulary, word misreadings (applied from ≥ 2 documents), symbol notes in the reader prompt, confusions, duplicates, contradictions, provenance | kept unchanged |
| visual learning | none (image examples in the prompt were switched off in V2 because the reader copied their text) | descriptor + similarity retrieval (§4) |
| maths learning | symbol pairs from a flat token diff | structure-preserving atoms and patterns (§5) |
| evaluation | `training.evaluate_profile` (re-reads confirmed lines with/without profile) and the UNVALIDATED badge | leave-one-document-out evaluation of the learned patterns (§8) |

No parallel system: `hw_samples` is the learning store, extended by one migration.

## 2. Capture (implemented, tested)

Every review action that the user saves — Stimmt (confirmation), Korrigieren (correction), Typ → Formel/Text
(reclassification) — stores: original crop (kept in the profile folder), original reading and LaTeX, alternatives,
confidence, recognition configuration, region and item kind, document, page, item and region coordinates, the corrected
text / LaTeX, the corrected kind, timestamp, the action. Only these user actions create verified examples;
"Markierung entfernen" and machine readings never do (no learning from high-confidence output).

## 3. Learning store (implemented, tested)

`hw_samples` + `category` (text, word, math, symbol, greek, subsup, number_set, operator, structure, heading, label,
order, classification), `patterns` (JSON), `descriptor` (577 floats), `active`, `uses`, `helped`, `hurt`, `page`,
`item_box`, `corrected_kind`. `hw_learning_log`: every add / disable / enable / reclassify (versioned history;
rollback = disable one example, it stays stored). `hw_learning_uses`: every time an example influenced a recognition
(applied or suggested, before / after, similarity) and later the user's outcome (kept → helped, other text → hurt).
Duplicates: at most 2 examples of one pattern count per document. Contradictions: when the same source was corrected to
different targets with comparable evidence, nothing is applied (only offered).

## 4. Visual handwriting learning (implemented; retrieval accuracy measured)

Descriptor: gradient-orientation histogram (4×16 cells × 9 orientations + aspect) of the ink image *without the printed
grid* (colour-preserving drawing mask — a plain darkness threshold kept the grid lines, which then dominated every
descriptor). Tried alternatively: mean-pooled and CLS features of the local TexTeller image encoder (ONNX).

Measured on 73 word crops of the 26 transcribed pages (words cut from single-line regions at their widest gaps, label =
the word read where it also occurs in the page reference; 22 queries whose word occurs in another document; retrieval
only across documents):

| descriptor | same word ranked first | chance | same-word similarity (median) | different words (median / max) |
|---|---|---|---|---|
| HOG on grid-free ink | **27 %** | 3 % | 0.43 | 0.38 / 0.78 |
| TexTeller encoder, mean | 27 % | 3 % | 0.66 | 0.66 / 0.92 |
| TexTeller encoder, CLS | 32 % | 3 % | 0.990 | 0.988 / 0.996 |

Visual similarity carries signal (9–10× chance) but cannot decide alone: same-word and different-word similarities
overlap. Consequence for the design: **context first, appearance second** — a learned pattern is a candidate only where
its source occurs in the current reading; similarity ranks candidates and may justify applying a single example only
above 0.80 (above every different-word pair measured). Visual evidence is used for word crops only; a formula crop
shows a whole line and says little about one symbol. Character-level crops do not exist (no character segmentation);
this is the main limit of the visual part.

## 5. Mathematical learning (implemented, tested)

`tex_atoms` keeps structure: a command with its arguments is one atom (`\frac{a}{b}`, `\mathbb{R}`), a script is one
atom with its content (`^{2}`, `_{2}`): `x2` → [x, 2], `x^2` → [x, ^{2}], `x_2` → [x, _{2}] — three different
structures. `math_patterns` diffs the atoms of machine reading and correction (≤ 3 atoms per side, the rest must agree)
and records the change with its left neighbour: v → \nu (greek), 2 → ^{2} after x (subsup), R → \mathbb{R}
(number_set), operators, structures (fractions, roots, integrals, sums, limits, matrices); a change inside an argument
is found inside (`\sqrt{a^2+6^2}` → `\sqrt{a^2+b^2}`: 6 → b inside \sqrt). A different formula is not a pattern.
Replacements are done on atoms and turned back into readable LaTeX (`\nu(t) = 3t`), never by text substitution.
Separate from prose: maths examples are only used for maths items (and only in mode "Text + Formeln").

## 6. Use in recognition (implemented, tested)

After the readers, consensus and TexTeller check, every uncertain item (word, inline or display formula) is compared with
the active verified corrections of **other** documents (never its own). Decision (`learning.suggest`):

* **apply** — the same pattern was corrected in ≥ 2 other documents and no comparable contradicting correction exists,
  or one example with visual similarity ≥ 0.80 (words); the reading is changed **but stays marked for review**, the
  original reading is the first alternative, the item says "Lesung verbessert mit n bestätigten Beispielen aus m
  Dokumenten (a → b)";
* **suggest** — otherwise: the learned reading is offered as first alternative, the text is not changed;
* nothing — no example fits the context.

Modes (`hw.learning`, Settings): Aus · Text · Text + Formeln (default); personalisation "off" in the profile also
switches it off. Previously processed documents are never changed by new learning (only newly processed ones use it).

## 7. Safeguards (implemented, tested)

Verified examples only · ≤ 2 per pattern and document · no application on contradiction · no same-document use ·
original reading kept as alternative and in the usage log · no silent change of earlier documents · per-example
rollback (Zurücknehmen) with log · every influence explainable (item `meta.learned`: samples, documents, similarity,
pattern; `GET /hw/learning/log`). No experimental strategy is promoted automatically.

**Fine-tuning (investigated, not implemented).** The main reader (qwen3-vl 8B) runs in Ollama, which has no training
interface; a LoRA on the 8B vision model would need its full weights (~16 GB download), an MLX or PyTorch training stack
and far more than the 0 real examples that exist. TexTeller is installed as ONNX only; fine-tuning would need its
PyTorch weights, torch, and hundreds of verified formula pairs (with tens, a 300 M-parameter model mainly overfits).
Neither the architecture nor the data supports fine-tuning now; nothing here changes model weights.

## 8. Self-evaluation (implemented, tested; on real data: NOT ESTABLISHED)

`learning.evaluate` (Settings and `GET /hw/learning`): leave-one-document-out — each verified correction of document D is
replayed as an uncertain reading and judged only with the examples of the other documents: fixed (applied / suggested),
wrong suggestion (false personalisation match), no suggestion; each confirmation ("the reading was right") of D that a
learned pattern would change counts as a **regression**. Usage outcomes (helped / hurt) are tracked from the review.
Below 6 corrections from 2 documents the status is **NOT ESTABLISHED** and no rate is shown.

Real-data status: **0 real corrections** — your corrections live in your own ATLAS data, which this work did not read.
Development data (26 pages) contain no user corrections either; none were generated. The mechanism was exercised with
synthetic test documents (tests only).

## 9. Application (implemented, inspected 2026-11-26)

Review: learned explanation with pattern and evidence (sparkles = applied, lightbulb = suggested), original reading as
alternative; new "Typ" menu (Ist eine Formel / Ist Text) — the content is re-set in the source and stored as a
classification example. Settings → "Lernen aus Korrekturen": mode, counts (verified, corrections, text / formulas,
patterns, disabled), use (applied, suggested, kept, reverted), effectiveness (NOT ESTABLISHED + reason), categories,
recently learned patterns with "Zurücknehmen". Inspected in light and dark on synthetic test documents; found and fixed:
use counts read wrong keys ("0 übernommen" while examples showed "1× verwendet"), whole formulas instead of the pattern,
formulas re-assembled without spaces (`F=mb`).

## 10. Tests

Engine: 203 passed before the last fixes, V6 file 12 passed after (structure x2/x^2/x_2, evidence and per-document
cap, context, contradictions, visual evidence, descriptor, capture with crop and log, cross-document use and no
self-use, rollback and disabling, reclassification, evaluation status, regression detection). Swift: 18 passed (contract
test for the learning report).

## 11. Limitations

* Effectiveness on real handwriting unknown until real corrections exist.
* Visual similarity is weak at word level (27 % top-1) and absent below word level (no character crops); patterns rely
  mainly on reading context.
* A single correction is only offered as a suggestion unless its crop is visually almost identical — "correct once" works
  for exact repeats, otherwise it needs a second document.
* Insertions/deletions (a missing `\cdot`) are recorded but cannot be applied (no source to match).
* Reading-order and diagram-label corrections have categories but no capture path yet (no review action produces them).
* Region-level classification examples are stored, not yet used in recognition.
