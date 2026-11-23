# Handwriting Studio V5 — segmentation first

Status words: **implemented** (code exists), **tested** (automated tests), **measured** (on real pages; which pages is
always stated), **inspected** (seen in the running app). V4 is frozen as tag `v4-eval-frozen` (results in
`engine/tests/live/final/`); V5 work is on branch `v5`; backup bundle `build/backups/atlas-v4-final-20261123.bundle`.

**Data status.** All 26 transcribed pages (`reference.json`, `reference_holdout.json`, `reference_v3.json`,
`reference_v4.json`) have influenced decisions — they are development data. Nothing measured on them in V5 is
independent evidence. Independent validation needs new pages (section 8).

## 1. Root causes of the V3/V4 segmentation failures (Phase 1, measured on stored runs)

### Failure A — hand-drawn frame (21-10 VK p2): the text was found and then erased from its own crop

* V3 removes every ink component taller than 4 character heights from the line profile (`layout.split_large`).
  A frame is such a component; dense pieces of it (a frame side with the first letters that touch it: "Dabei",
  "Diese") are kept as a narrow *sketch* region that spans two lines (p1-r23, x 183–404, y 2641–2918).
* The reader crop (`lines.crop_for`) paints the **whole width** of every row that a neighbouring region occupies white,
  so that half-visible neighbour lines do not confuse the reader. The narrow frame region occupies all rows of the two
  framed lines → their crops became blank (the stored review crop of p1-r25 is an empty white image). Both readers
  returned nothing: "Diese Darstellung heißt Polarform oder Exponentialform" disappeared; "Dabei ist r = …" was cut.
* Measured on all stored runs: regions with ≥ 50 % of their own rows painted white —
  V2 final 0 / 139, V3 final 5 / 136, V4 final 5 / 137, V4 dev 4 / 199. Affected pages: 21-10 VK p1 and p2,
  02-10 Mathe (a framed formula `F(x) = …`), 11-11 Religion p1. On 11-11 Religion this is what V4 had attributed to
  "both readers read only the first line" — the lines were erased, not skipped.
* V2 never had this: its larger regions were not split around frame pieces, so no narrow region overlapped them.

### Failure B — sketched graphs (02-10 Mathe): no graph detector, and the vision model's drawing box was wrong

* Drawings are found by asking the vision model for drawing boxes (`drawing.figure_boxes`). On 02-10 Mathe it returned
  one tiny box around "f(x)" in a framed formula and none for the three coloured sine/cosine graphs.
* The curves and axes are wide but not tall (each graph ~2–4 line heights), so `split_large` keeps them in the text
  mask; the row profile cuts them into "lines" (p1-r09 … p1-r15), the readers transcribe axis labels and tick values
  ("Sinuskurve? ↑y HOP", arrays of −π … 3π) and the second reader adds garbage — WER 1.10 on that page.
* V2 put each pair of graphs into one large region; the main reader saw a drawing and returned nothing, so V2 added
  little text — but V2 kept no drawing either (figures: none). Neither version preserved the graphs.

### Failure C — mixed content (observed on the 26 pages)

| structure | V2 regions | V3/V4 lines + blocks |
|---|---|---|
| framed theorem / formula | frame and content one region, read | frame removed, frame pieces as narrow regions → crops erased |
| graph between paragraphs | one large region, main reader returns nothing | cut into "lines", labels read as text |
| arrows between lines (curved "Ableitung" arrows) | joined into the region | removed as structures (fine) |
| underlined heading | one region | one line (fine) |
| formula with fraction / exponent | one region | tall line, sometimes cut through characters (14 of 171 cuts) |
| labels under formulas ("Parameter", "Variable") | read with the formula | separate short lines, paragraph reader restructures them |
| printed paper logo (BRUNNEN, MatheGrafix.de) | read as text | read as text; once confirmed as verified (V4 final) |

Consequences for V5: (1) a crop must never erase its own region's ink; (2) frames are containers, never regions;
(3) graphs must be found from the ink itself, not only from the vision model; (4) larger regions are the safer default.

## 2. V5 architecture (implemented)

Separate stages; the recognition strategy no longer decides the segmentation:

1. **Page analysis** (`structure.analyse`, new): frames and graphs found from the ink, on the colour-preserving drawing
   mask at the text mask's scale (§3, §4).
2. **Region segmentation**: V2-style regions (row profile runs, `layout.text_regions(legacy=True)`) on the text mask
   *without* frame strokes and without drawing areas. Setting `hw.segmentation`: `v5` (default) · `v2` · `v3` ·
   `v3-lines` · `v3-para`.
3. **Content classification**: drawings (vision model boxes ∪ page-analysis graphs), framed regions (`meta.frame`),
   text / formula / mixed per region (layout view, ledger).
4. **Recognition**: unchanged readers (main + second reader, consensus, TexTeller check). The V4 adaptive layer
   (paragraph re-reading, line re-reading) only runs with V3 blocks — V5 regions are already paragraph-sized.
5. **Formula preservation**: V3/V4 formula ledger, unchanged.
6. **Reconstruction**: regions of one frame are set in a box (`atlasrahmen`); drawings keep the original image (TikZ
   only where the drawing check accepts it); unreadable regions keep their original crop.
7. **Verification**: V4 report and region verdicts with the stricter V5 rules (§6).

Persistent region ids (`p<page>-r<k>`), page coordinates, uncovered-ink review items and the review crops are kept.
Every page record now has `structure: {segmentation, frames, graphs}`.

Also fixed in V5 (all segmentation modes): **a crop never erases its own region** (§1 failure A).

## 3. Frame detection (implemented, tested, measured on development pages)

A frame = a top and a bottom straight stroke (≥ 6 character heights, overlapping ≥ 70 %) plus ≥ 1 side stroke near
their ends, 1.5 character heights to 45 % of the page tall, with handwriting inside (≥ 0.5 % ink). Page edges (strokes
along the border spanning half the page) are excluded; the tightest rectangle wins among overlapping candidates; a
frame inside a graph is part of the drawing. Its straight sides are removed from the text mask (a band of 0.7
character heights) — the writing inside, including letters touching the frame, stays. Rounded or missing sides are
simply not removed.

What it distinguishes: frame around text or formula (container) · empty rectangle (no content → not a frame) ·
underline (no second horizontal, no sides) · axis cross (crossing strokes → graph) · table cell: **not distinguished**
(no table in the notes; a ruled table would be found as frames). Measured on the 26 development pages (my labels from
thumbnails, `structure_labels_dev.json`, count-based): 6 detected / 6 labelled; one of the six is wrong in place
(30-09 Mathe: a panel of a glued printed sheet instead of the small box around "F"). Before V5 a frame was a tall
component removed from the profile (V3/V4) or joined with its content into one region (V2).

## 4. Graph and diagram detection (implemented, tested, measured on development pages)

Seeds, on the drawing mask: (a) long smooth single strokes — ≥ 10 × 2.5 character heights, one stroke in ≥ 80 % of the
columns, thin (function curves); (b) a horizontal and a vertical straight stroke crossing away from their ends (axes);
(c) ≥ 2 long strokes of any direction close together, at least one not flat (vectors, function lines; skeleton ≤ 1.8×
the extent — handwriting zig-zags several times its width); (d) one thin component ≥ 8 character heights in both
directions (circle with spokes, coordinate cross with graph). Seeds within 2 character heights form one graph; it grows
by small components (labels, ticks) and further long strokes touching it, plus one character height of margin. Removed:
boxes thinner than 4 character heights or longer than 6:1 (page-edge strips, frame sides), boxes centred in a frame,
boxes with < 1 % ink, seeds touching the page border.

Printed grid: removed by the drawing mask (V4 rules kept: pencil axes along grid lines survive); empty grid → no seed
(test). Printed graph paper glued in (30-09 Mathe): found as one graph area. Measured (26 dev pages, count-based):
graphs 10 detected, 9 on labelled graphs (the tenth is the Venn diagram — a real drawing, preserved), 19 labelled →
recall ≈ 0.47 by count; 02-10 Mathe's three graphs come out as one region (counted as 1). Missed: faint pencil graphs
(16-09 Mathe, 24-09 Mathe), small sketches (07-10 VK p2, the top graphs of 21-10 VK p1/p2 and 14-10 VK p2) — for these
the vision model's drawing boxes remain the only detector. Graph boxes are added to the drawings; an overlapping vision
model drawing is enlarged instead of duplicated.

## 6. Verification (implemented, tested, measured on stored runs)

V4 region rule + V5: **no confirmation for short lines** (< 4 words or < 20 letters outside maths; formulas are judged
by the ledger) and **none for printed text** (web addresses, paper brands). Simulated on the stored V4 runs
(`hw_verify_calibration.py`, `CAL_STRICT=1`):

| pages | rule | confirmed | precision | false acceptance | coverage |
|---|---|---|---|---|---|
| 16 dev (V4 run) | V4 | 26 | 1.00 | 0.00 | 0.17 |
| 16 dev | V5 | 17 | 1.00 | 0.00 | 0.11 |
| 10 V4-final (V4 run) | V4 | 12 | 0.75 | 0.06 | 0.15 |
| 10 V4-final | V5 | 6 | 0.83 | 0.02 | 0.08 |

The two rules removed 3 of the 4 wrong confirmations on these pages at the price of half the coverage — chosen
deliberately (reliability over the number of confirmations). Tried and **not** used: "amount of text does not fit the
image" (letters per written area outside 0.5–2× the page median): it rejected 5 correct and 1 wrong confirmation.
The remaining wrong confirmation is a short line with a formula (ledger territory). Caveat: the 10 V4-final pages
informed these rules (they showed the failure) — this is development evidence.

## 8. Independent evaluation — status: **not available yet**

All 26 transcribed pages have influenced decisions, and all references were transcribed by the assistant, not checked
by the writer. An independent evaluation needs ~10 new pages (mathematics, Vorkurs, chemistry, religion, prose,
diagrams, graphs, framed theorems, mixed text and formulas) with transcriptions **verified by the writer**. No such
pages exist; none were generated. The infrastructure is ready:

* `engine/tests/live/hw_reference_kit.py prepare <folder> <work_dir>` — renders the new pages, refuses development
  pages (same file and page) and duplicates (same rendered image), writes one empty template per page (no automatic
  draft: a draft from ATLAS would bias the reference towards ATLAS);
* the writer fills each template (one handwritten line per line, formulas as `$…$`, counts of frames / graphs /
  diagrams, `verified_by_user: yes`);
* `hw_reference_kit.py build <work_dir> tests/data/handwriting/reference_v5.json` — only verified pages (unless
  `--allow-unverified`, then marked);
* evaluation (once, after freezing a version): `hw_eval.py` with `HW_REF=reference_v5.json` for V2 / V3 / V4 / V5
  (worktrees `atlas-baseline-v2`, `atlas-v3final`, tag `v4-eval-frozen`, the frozen V5 tag), scored with
  `hw_v3_report.py`, `hw_line_analysis.py`, `hw_verify_calibration.py`, `hw_structure_eval.py`.

Operational note: during the V4 final run and again during the V5 run, files disappeared from the sample folder (removed
outside the session, restored by the user). Evaluations now read through a mirror folder (`ATLAS_HW_SOURCE`) and every
restored file was checked byte-identical / render-identical before use.

## 9. Application — integration and visual inspection (inspected in the running app, 2026-11-23)

New: **page overlay** in "Originalseiten" (`GET /hw/documents/{id}/layout`): every region with its kind (text
confirmed / text / formula / text + formula / not read), hand-drawn frames, drawings and graphs (dashed), ink without
a region; legend, switch, per-page summary ("16 Bereiche, 5 bestätigt, 1 Zeichnung"), tooltip per box with id, kind and
the reasons it is not confirmed. Word crops in the review list now take the right line of a multi-line region.

Inspected on a copy of V5 output (debug build, background capture; real clicks only for the correction):

| screen | result |
|---|---|
| page overlay, light and dark | works; drawings first shown in pink — too close to "not read" (red) → changed to magenta |
| overlay on 16-09 Mathe | shows a real weakness: the drawing box covers only the right half of a coordinate system; a large V2 region spans formula and axes |
| overlay on 30-09 VK | Venn diagram as drawing, formulas purple, crossed-out heading red (not read) |
| drawings tab | original beside the TikZ draft, honest status ("nicht rekonstruiert", 81 % stroke match, 2 of 15 labels) |
| review tab + correction with real clicks | "Mathe" typed into the item, "Korrigieren" clicked: item corrected, count 26 → 25, source changed, earlier version kept in the history, recompiled. **Limitation found:** a heading misread as a formula can only be corrected as a formula (`\[ Mathe \]`) — the item kind cannot be changed |
| document menu (export) | reprocess, restore earlier version, open PDF in Preview, show LaTeX in Finder (Preview not opened) |
| verification report | (V4 inspection) — region rows and rule text now include the V5 conditions |
| import, processing | **not inspected** in V5 (would have run the reading models during the benchmark) |

One capture attempt failed while the screen was locked; it was not retried until the user confirmed the Mac was free.

## 5. V2-style vs adaptive vs V5 segmentation — measured on all 26 pages (DEVELOPMENT data)

Same images, same references, same scorer. V2 = `pre-v3`, V3 = `v3-final`, V4 = `v4-eval-frozen` (V4-final set: the frozen
final runs; other sets: the last V4 dev runs), V5 = tag `v5-dev-frozen` (run `v5d`). **All 26 pages informed V5
decisions (four V5 dev runs; fixes for 25-09, 21-10 VK p2, 14-10 VK p1, 01-10 were derived from them) — this is not an
independent evaluation.** Results: `engine/tests/live/rescored/v5_comparison.json`.

| all 26 pages | V2 | V3 | V4 | V5 |
|---|---|---|---|---|
| text CER (page mean) | **0.166** | 0.193 | 0.188 | 0.167 |
| formulas exactly right (217) | 37.4 % | **43.6 %** | 42.7 % | 35.2 % |
| formula symbol accuracy | 0.713 | **0.743** | 0.734 | 0.701 |
| formula omission (reader) | **1.8 %** | 4.0 % | 4.8 % | 3.1 % |
| formulas lost after recognition | 28 | **3** | 4 | 6 ¹ |
| documents compiled | 25 | 25 | 25 | **26** |
| reading order | 0.966 | 0.946 | 0.971 | **0.975** |
| words of the reference in the PDF | 0.818 | 0.826 | 0.830 | **0.858** |
| CER Mathe (8) / Vorkurs (9) / Religion (6) / Chemie (2) | **0.276** / 0.099 / 0.141 / 0.139 | 0.245 / 0.147 / 0.223 / **0.129** | 0.251 / 0.149 / 0.178 / 0.160 | 0.293 / **0.088** / 0.141 / 0.139 |

¹ all six are second-reader-only guesses on tiny margin regions (punch holes, `\textcircled{1}`); each is named in a
review note.

By set (CER; formulas exact): dev V2 0.172 / V3 0.156 / V4 0.161 / V5 0.172 · holdout 0.136 / 0.178 / 0.133 / **0.110**
· V3-test 0.140 / 0.160 / 0.169 / **0.112** · V4-final 0.195 / 0.239 / 0.241 / 0.227.

The two documented failures: **21-10 VK p2 (frame) 0.377 → 0.067** (V2 0.071) — fixed; **02-10 Mathe (graphs) 0.472
→ 0.405** (V2 0.185) — the graphs are now one preserved drawing, but their labels ("Sinuskurve", "≙ Kosinuskurve",
"Ableitung") are inside the drawing and not transcribed as text. Clear regressions of V5 against V2, all graph pages:
**25-09 Mathe 0.532 → 0.694, 30-09 Mathe 0.215 → 0.283, 02-10 Mathe 0.185 → 0.405** — writing around and inside plots
ends up in the drawing area. On the pages without graphs and frames V5 reproduces V2 (identical CER) with the formula
ledger.

Reading: V5 = V2 text quality + V3/V4 formula preservation + layout structure; it does **not** keep V3's exact-formula
gain (35 % vs 44 %; V3 read formulas in small blocks) and it is weakest on pages with sketched graphs.

## 6a. Verification of V5 (final run, 26 pages)

221 regions, 111 correct. Confirmed: 33, of them 31 correct (precision 0.94, false acceptance 1.8 %, false rejection
0.72, coverage 0.15). The two wrong confirmations are lines with formulas (`arg(-1-i) = 5/4 π …`, a chemistry line),
which the short-line rule deliberately leaves to the formula ledger — reader agreement on a formula is not enough.
Pages: none VERIFIED; 2 pages are fully correct and were not verified (open review marks) — conservative as intended.
Calibration: agreement ≥ 0.95 → 79 % correct, < 0.9 → 25–35 %.

## 7. LaTeX reliability

All V4 fixes are in V5 (amssymb, placeholders, captions, headings — tests in `test_handwriting_v4.py`). New: frames
set in a box environment; brand + number lines ("BRUNNEN 10") filtered. 26 of 26 documents compiled (V2–V4: 25).
Compilation is not counted as conversion: no page is VERIFIED.

## 10. Tests

Engine: 191 passed (new `test_handwriting_v5.py`: crop masking, framed theorem, graph detection, grid and underlines
not structures, frame strokes vs writing, V5 pipeline end to end with real pdflatex, reference kit, stricter
confirmation, layout view, word crops). Swift: 17 passed (new contract test for the page overlay). Real-page checks for
the two documented failures are part of the benchmark (not unit tests: they need the user's files).

## 12. Limitations

* No independent evaluation (§8); every V5 number is development evidence from 26 pages of one writer.
* Graph pages: labels and nearby writing end up inside drawings (V5 worse than V2 on 3 of 8 maths pages); faint pencil
  graphs and small sketches are still found only by the vision model, if at all (graph recall ≈ 0.5 by count).
* Exact formulas below V3 (35 % vs 44 %): V2-sized regions read formulas worse than small blocks.
* Formula regions can be confirmed on reader agreement alone (2 wrong confirmations).
* Tables: not detected (would be found as frames). Rounded frame sides are not removed (harmless so far).
* A misread heading can only be corrected as a formula when it was flagged as one.
* Personalisation: still UNVALIDATED (0 real corrections).

## 13. V6 priorities (measured order)

1. **Independent pages** (§8): ~10 new pages with writer-verified transcriptions — before any further tuning.
2. **Graph pages**: read labels and writing inside a drawing area as text lines (in-figure reading for single label
   words), keep only strokes in the drawing; detect faint pencil graphs.
3. **Formulas in V5 regions**: re-read the formula lines of a large region as small blocks (V3's strength) and let the
   ledger arbitrate — recover V3's 44 % without V3's text losses.
4. **Formula confirmation**: compare formula readings with TexTeller on the crop before confirming.
5. Review UX: allow changing an item's kind (formula ↔ text).
