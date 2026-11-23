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
