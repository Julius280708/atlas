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

(Sections 4–12 with measured results follow below.)
