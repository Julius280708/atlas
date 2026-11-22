# Handwriting Studio V3 — reliability report

Status words used throughout: **implemented** (code exists), **tested** (automated tests pass), **verified** (measured on
real handwritten pages or inspected in the running app), **partial**, **not completed**.

## 1. Original architectural problems (found in Phase 1, with the measured cause)

| Problem | Cause (measured / read in the code) |
|---|---|
| Whole pages read as one region (Religion 13-10: 1 region for 7 lines; 07-10 VK: 3-line regions) | `layout.text_regions` (V2): (a) the line height was the median *run* height, so a page that forms one run had a "line height" of the whole block (294 px instead of ~30); (b) a thin shadow along the page edge or a margin doodle put ink into every row, joining all lines; (c) **bug**: a run cut at a valley was merged back immediately (the two pieces touch, gap ≤ 1), and only the last piece of a run was ever cut again — valley splitting never took effect |
| Formulas lost after recognition | compile repair commented out a failing line (formula gone from the PDF, only a note left); the sanitiser escapes bare maths into text; duplicate removal and TexTeller exchange can drop a formula — nothing compared what the readers found with what the PDF contains |
| "Compiles" treated as "converted" | the only document status was the LaTeX compile result; no check of PDF content |
| Personal profile damaged text | image examples made the reader copy example text into other pages (V2 finding); corrected text regions were stored as `equation` samples (wrong category); one correction from one page could be applied automatically (first-letter rule); contradictory corrections overwrote each other silently; the in-app measurement split folds by row, so a document could help read itself |
| Drawings | photographed coloured-pencil graphs: pencil axes and pale yellow/orange strokes are removed together with the printed grid (same lightness); the drawing detector's box can include a text line |

## 2. Recognition architecture (V3)

```
page image
 ├─ ink mask → layout V3 (layout.py)
 │    character height from components · tall non-character components out of the line profile
 │    (dense → sketch candidate, thin → structure) · column gutters · recursive valley cuts · box trimming
 │    → regions with ids p<page>-r<nn>, role (heading / numbered / bullet / formula / margin / paragraph), indent
 ├─ drawings: vision model boxes + layout sketches → stroke check (highlighter excluded) → drawing or text region
 ├─ uncovered ink (no region, no drawing) → review item with crop (never dropped)
 ├─ pass A  second reader (qwen3.5) per region            ─┐ models strictly one after the other
 ├─ pass B  main reader (qwen3-vl instruct) per region      │ (unload between passes)
 │          configuration C: profile facts only, no images  │
 │          [hybrid] formula pass on isolated formula regions (formula prompt, enlarged crop; formula examples
 │          only from real corrections) → 2-of-3 vote with main and second reading
 ├─ consensus per region (words, formulas, arithmetic, brackets, profile confusions, leak check, TexTeller)
 ├─ formula ledger: every formula a reader found → id <rid>-f<k>; lost ones restored (marked) or noted
 ├─ TikZ reconstruction (traced strokes, geometric validation; unreliable → original image + "manuell rekonstruieren")
 ├─ compile with repair; a line that does not compile → its original crop in the PDF + source as comment
 └─ verification (verify.py): ledger status, text per region in the PDF (PyMuPDF), empty pages, diagrams,
    segmentation / reading order, LaTeX warnings → VERIFIED / NEEDS REVIEW / UNRELIABLE / FAILED + score
```

Settings: `hw.profile_mode` (`text_math` default = configuration C; `off`, `text`, `text_math_img`, `legacy`),
`hw.formula_pass` (hybrid, default off), `hw.segmentation` (`v3` default, `v2` previous). Restore points: git tags
`pre-v3`, `pre-profile-noimg`, `pre-handwriting-v2`; bundle `build/backups/atlas-pre-v3-20261122.bundle`.

## 3. Configurations C and D

| | C (default) | D (`text_math_img`) | Hybrid (V3, `hw.formula_pass`) |
|---|---|---|---|
| text lines | main reader, profile facts in the prompt, no images | same | same as C |
| formula lines | same as text lines | + up to 3 confirmed formula crops as image examples in the main reading | main reading as C, plus a separate formula-only reading; vote |
| known confusions | consensus check | same | same |
| needs real corrections | no (facts are empty without them) | yes (examples) | no (examples only if real ones exist) |

Why presentation changes accuracy (measured on the five held-out pages, raw main-reader output before any
consensus): C 35.8 % exactly right, D 41.5 %, D2 30.2 % (D2 = D with the same examples shown as `\[ … \]` instead of
bare). The examples change the reader's own output format: with bare examples it wrote bare maths in 7 regions (C: 2).
One presentation change moves the result by 11 points on 53 formulas — too unstable to promote. The upper bound for a
selector between the two existing readers is 26/53 (49 %) "either reader exactly right"; a third, independent
formula reading is needed to go beyond the main reader (21/53).

## 4. Measurement set-up

Same pages, same models, temperature 0, no profile (configuration C with an empty profile — 0 real corrections exist),
scored by one script for every run (`engine/tests/live/hw_v3_report.py`, results in `engine/tests/live/rescored/`).

| Set | Pages | Formulas | Status |
|---|---|---|---|
| dev (`reference.json`) | 5 | 31 | used for every decision |
| holdout (`reference_holdout.json`) | 5 | 53 | already used for decisions in V2 and for two diagnoses in V3 → semi-dev |
| test (`reference_v3.json`) | 6 | 50 | new in V3; never inspected page by page for a fix; its aggregate numbers were seen after each run |

Runs: **Baseline** = tag `pre-v3` code; **V3-lines** = first V3 run (every line read alone); **V3** = final (lines grouped
into reading blocks of ≤ 3, review-note, umlaut and line-order fixes). Scoring corrections applied to *all* runs alike:
review-note text (`\pruefen{…}`) is no longer counted as document text or as a formula (the old regex missed nested
braces); TeX umlaut escapes count as the letter.

## 5. Baseline vs V3 (Phase 9 table)

| | dev Base | dev V3 | holdout Base | holdout V3 | test Base | test V3 |
|---|---|---|---|---|---|---|
| text CER | 0.172 | **0.156** | **0.136** | 0.178 | **0.140** | 0.160 |
| text WER | 0.331 | **0.320** | 0.289 | 0.289 | **0.204** | 0.262 |
| formulas exactly right | 35.5 % | **45.2 %** | 35.8 % | **50.9 %** | 40.0 % | **54.0 %** |
| formula symbol accuracy | 0.759 | **0.774** | 0.701 | **0.773** | 0.694 | **0.851** |
| formula omission rate (reference formulas absent) | **0.032** | 0.065 | 0.019 | **0.000** | 0.000 | 0.000 |
| formulas lost after recognition (ledger "missing") | 7 | **0** | 7 | **2** | 4 | **0** |
| formula preservation (ledger) | 0.905 | **1.000** | 0.903 | **0.976** | 0.930 | **1.000** |
| formula coverage (typeset, incl. marked) | 0.676 | **0.897** | 0.903 | **0.929** | **0.912** | 0.847 |
| wrong formulas without a mark | 2 | **1** | **3** | 4 | 4 | 4 |
| segmentation (reference line alone in its reading unit) | **0.647** | 0.565 | **0.391** | 0.355 | 0.247 | **0.297** |
| compiles | 5/5 | 5/5 | 5/5 | 5/5 | 6/6 | 6/6 |
| PDF word recall | **0.875** | 0.860 | 0.910 | **0.935** | **0.854** | 0.834 |
| verified conversion (ground truth: ≥ 90 % words and ≥ 80 % formulas in the PDF) | 2 | 1 | 3 | 3 | 3 | 2 |
| TikZ reconstructions | 2 | 2 | 0 | 0 | 0 | 0 |

V3-lines (first V3 run) for comparison — segmentation 0.848 / 0.780 / 0.662, but CER 0.168 / 0.159 / 0.145 and formulas
38.7 % / 34.0 % / 34.0 %: single-line crops gave the cleanest structure and the worst reading.

Per subject, held-out pages (holdout + test, 11 pages):

| Subject | Pages | CER Base | CER V3 | Formulas Base | Formulas V3 |
|---|---|---|---|---|---|
| Mathematik | 3 | 0.254 | **0.123** | 11/34 | **18/34** |
| VK (Vorkurs) | 5 | **0.090** | 0.144 | 28/69 | **36/69** |
| Religion (prose) | 3 | **0.101** | 0.254 | – | – |

**Result:** V3 is clearly better for formulas (+14 to +15 points exact on both held-out sets, higher symbol accuracy,
formulas no longer lost silently) and for maths pages overall. It is **worse for prose text** (Religion pages 2.5× the
character error) and slightly worse for text on VK pages. On the held-out sets text CER is worse (0.136 → 0.178,
0.140 → 0.160). Main measured causes on prose: block crops let the reader reorder lines (now flagged "Zeilenreihenfolge
prüfen", but still counted as errors), and the reader paraphrases words it cannot read (e.g. "Geschick" for "Geschmack").

**Default:** V3 segmentation (`hw.segmentation = v3`) — the notes are mostly maths/VK (8 of 11 held-out pages) and a wrong
formula costs far more correction time than a wrong word. The prose regression is real and not solved; `v2` restores the
previous segmentation in one setting (`POST /hw/settings {"segmentation": "v2"}`), `v3-lines` the line-by-line variant.

## 6. Formula preservation (Phase 2)

Implemented and tested: every formula any reader finds gets an id `<region>-f<k>` and a final status (reconstructed /
uncertain / unresolved / missing) with the failing stage (recognition / reconstruction). A main-reader formula missing
from the output is put back, marked; a second-reader-only formula is named in a review note — except written words the
second reader put in maths markup (`m o g l i c h e`), which are recorded as status `text` and not counted. Uncovered ink
(no region, no drawing) becomes a review item with its crop. Lines that do not compile are replaced by their original
image, source kept as comment. Measured: lost formulas 18 → 2 over 16 pages (the 2 remaining are on holdout 07-10 VK p1,
listed in that document's ledger, i.e. visible, not silent).

## 7. Configuration C vs hybrid (Phase 3)

Hybrid = C plus an isolated formula reading on formula-only regions and a 2-of-3 vote. Measured on holdout and test with
V3-lines segmentation: the formula pass ran on 51 regions (agree 19, majority 2, main kept 30); text identical, formulas
exact identical (34.0 % / 34.0 %), symbol accuracy 0.733 → 0.722 (holdout), 0.714 → 0.714 (test). **No measurable gain →
stays off (C remains the default).** Integrals, sums, limits, matrices and roots do not occur in the available handwritten
pages, so those formula types are **not tested** on real data.

## 8. Personalisation (Phase 4)

Implemented and tested: corrections store crop, original, corrected text, category, context, time, configuration and
confidence; duplicates count once; contradictory corrections are excluded; a rule needs corrections from ≥ 2 documents;
the profile can be switched off; actions on each region are recorded with sample ids; the evaluation is leave-one-document-
out with arms base / all / relevant. **Not evaluated:** the real database contains 10 confirmed samples, all made by the
assistant during a UI test on 2026-11-20 — 0 genuine user corrections from 0 documents (minimum: 6 from 2). No examples
were generated to fill the gap. The effect of personalisation is unknown.

## 9. Segmentation (Phase 5)

Implemented and tested: character-height line model, tall non-character components (sketches, doodles) kept out of lines,
column gutters, recursive valley cuts (V2 bug fixed), box trimming, uncovered-ink check, roles (heading / numbered / bullet /
formula / margin / paragraph) and indent. Reading blocks of ≤ 3 lines (paragraph gap, column change or tall line ends a
block). Measured above: structure found per line is good (V3-lines 0.66–0.85), but reading units are blocks, so the
"one reference line per unit" score is 0.30–0.57. **Not implemented:** table detection (no tables in the available notes).

## 10. TikZ (Phase 6)

Drawing code is unchanged from V2. In the 16 pages: 13 drawings expected; V3 detects 14 (baseline 12), including 2 detections where the reference has
none (01-10 Mathe, an extra one on 16-09 Mathe) and one expected drawing missed (test 07-10 VK p2); 2 rendered as
TikZ (both on dev pages, status "doubtful", geometry F1 0.84 and 0.88, labels 6/6 and 3/13); all others are the original
image marked "manuell rekonstruieren"; 0 drawings lost. Separate drawing benchmark (V2): synthetic 7 drawings — 5 ok,
F1 0.94, semantically correct 4/7; the user's 5 photographed pencil graphs — all flagged, F1 0.34. No image is reported as
TikZ when it is embedded.

## 11. Verification (Phase 7)

Implemented and tested: per-document report (ledger, text per region found in the PDF, empty pages, diagrams, segmentation,
LaTeX warnings) → VERIFIED / NEEDS REVIEW / UNRELIABLE / FAILED; compiling alone never gives VERIFIED. Measured against the
ground-truth check on 16 pages: 0 pages VERIFIED; 10 pages that fail the ground-truth check are NEEDS REVIEW (8) or
UNRELIABLE (2) — **no false acceptance**; 6 pages that pass it are still NEEDS REVIEW (2) or UNRELIABLE (4) — the verifier
is too strict to confirm good pages.

## 12. Visual inspection (Phase 8)

**Not completed.** The app (debug and bundle) builds; the inspection run was started on a copy of a V3 data directory, but
the Mac's screen was locked (idle > 3 h) and every window capture was black. The V3 screens (verification badge and
report, line-order reason, profile toggle) are covered by screen contract tests only, not by looking at the running app.

## 13. Tests

Engine 157 passed (19 V3 tests: layout regressions, reading blocks, ledger, note filter, nested review notes, umlauts,
line-order flag, compile fallback, formula vote, profile hygiene, per-document evaluation, uncovered ink, roles).
Swift 16 passed, app builds.

## 14. Limitations

- Prose text is worse than before (see 5); line reordering in block reading is flagged but not corrected.
- Holdout is semi-dev; the test set was run three times (V3-lines, V3 blocks, final) — the final fixes were found on dev
  and holdout pages, but the test aggregate was known when they were made.
- 16 pages, 134 formulas; differences of one page or a few formulas are within noise.
- Hybrid formula pass: no gain. Integrals, sums, limits, matrices, roots: no real handwritten examples.
- Personalisation: unmeasured (0 real corrections).
- Photographed pencil graphs are not reconstructed; tables not detected.
- Verifier never confirms a page.
- Visual inspection not done.

## 15. Next priorities

1. Prose: read prose blocks line by line *and* as a block, keep the version the second reader confirms (measure on dev first).
2. Line order: use the second reader's order when the readers disagree (needs its own measurement).
3. Verifier: calibrate thresholds on dev so good pages can be VERIFIED without accepting bad ones.
4. Collect real corrections in normal use, then run the personalisation evaluation.
5. Visual inspection of the V3 screens with the screen unlocked.
