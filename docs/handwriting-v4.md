# Handwriting Studio V4 — adaptive recognition

Status words: **implemented** (code exists), **tested** (automated tests pass), **verified** (measured on real handwritten
pages or inspected in the running app), **partial**, **not completed**. V3 is preserved as tag `v3-final` and bundle
`build/backups/atlas-v3-final-20261122.bundle`; V4 work is on branch `v4`.

## 0. Data

| Set | Pages | Use in V4 |
|---|---|---|
| `reference.json` (dev) | 5 | development |
| `reference_holdout.json` | 5 | development (used for V2/V3 decisions) |
| `reference_v3.json` | 6 | development (V3 test set, seen three times in V3) |
| **`reference_v4.json`** | **10** | **final evaluation only** — the ten pages of the sample folder that no earlier set used, transcribed before any V4 code existed (commit f6b0fed) and not looked at in any output until the final run |

All references are transcriptions by the assistant, not confirmed by the writer. `reference_v4.json` adds the first real
handwritten square roots (3 pages); integrals, sums, limits and matrices still do not occur in the available notes.
One overlap: `11-11-2026 Religion` page 2 repeats ~5 lines of the dev page `21-10-2026 Religion` (photographed again).

## 1. Why prose got worse and maths better in V3 (Phase 1, measured)

Method: every reference line of the 16 development pages, aligned to the output of V2 (tag `pre-v3`), V3 single lines
and V3 blocks of ≤ 3 lines (`engine/tests/live/hw_line_analysis.py`; prose CER without maths; per line capped at 1).

| Lines | n | V2 regions | V3 lines | V3 blocks |
|---|---|---|---|---|
| prose | 124 | **0.112** | 0.168 | 0.190 |
| mixed words + maths (text part) | 31 | 0.159 | 0.156 | **0.145** |
| maths lines (text part) | 22 | 0.348 | 0.352 | **0.259** |

* **Prose depends on paragraph context.** The V2 regions were whole paragraphs; the main reader uses the sentence
  context (e.g. "1. Gebot: Vertraue nur dem einen Gott, schaffe keine Ersatzgötter" — right in the V2 paragraph, "Vertrauen
  aus … solle keine Erbarmungslosigkeit" alone and in a 3-line block). V2 wins on prose lines of *every* subject, also on
  maths pages; its aggregate maths-page CER was bad only because of a few pages where V2 segmentation collapsed
  (whole page as one region).
* **Blocks of three cut paragraphs and reorder lines.** Reading-order accuracy (consecutive reference lines in the same
  order in the output): V2 1.00 / 0.92 / 1.00, V3 lines 1.00 / 0.93 / 1.00, V3 blocks 0.97 / 0.87 / 0.95 (dev / holdout /
  V3 test).
* **Maths improved through small units, not context.** Formulas exact: V2 36 %, V3 lines 34 %, V3 blocks 51 % (holdout).
  Single lines lose formula parts when a tall line (fraction, exponent, underlined heading) is cut by the valley split —
  14 of 171 cuts on the 16 pages pass through characters — and the 3-line blocks put those pieces back together.
* **Short headings** ("Satz 4:", "Beweis:", "Definition 3:") were read in V2 and lost or misread in V3 (alone they are
  tiny crops; in blocks the reader skipped them).
* **Arbitration by the second reader**: choosing per line the reading closer to the second reader gives prose 0.144
  (worse than always V2, 0.112), mixed lines 0.071 (oracle 0.069), maths 0.332. The second reader reads the same
  small units as V3 and shares their errors on prose; on mixed lines it is a good judge.
* Not the cause: crop resolution (all crops are scaled to ≤ 1400 px on the long side, line and block alike), the leak
  check (no replacement in these runs), the main-reader prompt (identical in V2 and V3).

## 1a. Verification: what "too strict" really was (Phase 5, first finding)

V3 rejected all six pages that passed the V3 ground-truth check — but that check only tested *presence* (≥ 90 % of the
words and ≥ 80 % of the formulas somewhere in the PDF). Those six pages had text CER 0.04–0.30 and 0/6–9/20 formulas
exactly right; none was free of errors, so accepting any of them as VERIFIED (= usable without review) would have been
a false acceptance. Two V3 signals were nevertheless wrong: the per-region PDF check failed on maths-heavy regions
(overlines, exponents: the PDF text order differs from the source) — 07-10 VK p1 "text coverage 75 %" while 97.7 % of
the reference words are in the PDF — and a lone `\mathbb{R}` of the second reader counted as a missing formula.

## 2. Adaptive recognition — first run and the corrections it led to (development pages only)

First adaptive run (`hw.recognition=adaptive`, commit 2a62c3c + c60cf12) on the 5 `reference.json` pages, compared per
reference line with V2 and V3 (`hw_line_analysis.py`; weighted CER, maths excluded):

| | V2 | V3 final | V4 first run |
|---|---|---|---|
| prose lines | 0.104 | 0.135 | 0.131 |
| mixed lines | 0.220 | 0.117 | 0.236 |
| Religion page | 0.051 | 0.160 | 0.135 |
| page CER (report) | – | 0.156 | 0.198 |
| formulas exact | – | 45.2 % | 32.3 % |

The run was worse overall. What the per-line comparison showed:

* Where the paragraph reading was used on prose it worked as intended (Religion line "1. Gebot: …" 0.34 → 0.02,
  "Gott geht uns unbedingt an …" 0.51 → 0.01).
* **Duplicates**: a paragraph line was assigned to one unit while the neighbour unit kept its block reading containing
  the same line (Religion: one line output twice, line CER 1.32).
* **Arrows made prose "mixed"**: `$\Rightarrow$`, `$\rightarrow \hat{=}$` counted as maths, the units went to the
  block path and lost the paragraph's complete version of a line cut at a block border.
* **Formula-annotated layouts**: on 16-09 Mathe (labels "Parameter / Variable" under formulas, short lines between
  formulas) the paragraph reader restructured the labels and dropped words; page CER 0.07 → 0.27.

Corrections (commit 7140df4, branch v4-draw): maths segments without letters or digits are punctuation for the
classification; a paragraph group that contains a maths unit keeps all block readings (and is not read as a paragraph);
within a group a paragraph line already contained (≥ 70 %) in a unit that keeps its block reading is dropped.
These are derived from dev pages only; their effect is measured below on all 16 dev pages before the final evaluation.

## 5. Verification calibration — method

`engine/tests/live/hw_verify_calibration.py`: a region is *correct* when the letters/digits of its final text (review
notes removed) match the best-fitting substring of the page reference with ≤ 5 % edits (approximate substring
matching; TeX commands removed on both sides). Reported: precision of VERIFIED regions, coverage, false acceptance
(incorrect regions VERIFIED / incorrect regions), false rejection, agreement-bin calibration, and page verdicts against
pages whose regions are all correct. A first version aligned reference lines monotonically to regions; it mislabelled
correct regions (a region with line CER 0.01 scored 0.53) and was replaced.

First measurement (V4 first run, 5 dev pages, 46 regions with ≥ 8 letters): VERIFIED 11, all correct (precision 1.0,
FAR 0.0), FRR 0.50, coverage 0.24. Agreement is monotone with correctness: < 0.5 → 9 % correct, 0.8–0.9 → 56 %,
≥ 0.95 → 81 %. No page was VERIFIED and no page was fully correct.

## 2a. Second round of dev findings (all 16 dev pages; adaptive vs blocks-only on the same cache)

| set | V2 (pre-v3) | V3 final | blocks, new layout | adaptive, first run |
|---|---|---|---|---|
| dev CER / formulas exact | 0.172 / 35.5 % | 0.156 / 45.2 % | 0.152 / 32.3 % | 0.198 / 32.3 % |
| holdout | 0.136 / 35.8 % | 0.178 / 50.9 % | 0.178 / 50.9 % | **0.135 / 50.9 %** |
| V3 test | 0.140 / 40 % | 0.160 / 54 % | 0.190 / 54 % | 0.168 / 56 % |

* On holdout the first adaptive run already reached the target: V2's prose (0.135 vs 0.136) with V3's formulas (50.9 %)
  and the best reading order (0.929; V2 0.923, V3 0.867).
* **Larger blocks were worse**: the corrected line count (c60cf12) made the V3 blocks 3-line units mixing headings and
  formulas — dev formulas 45 → 32 %, V3-test CER 0.160 → 0.190 (blocks-only, same cache). The blocks are built again
  with the V3 line estimate; the page line pitch is used only to group paragraphs (d3f9f9b).
* **Lines silently lost** (11-11 Religion, V3 and V4): a 3-line block read as its first line by both readers. Detected
  page-relative (letters per line width < half the page median, prose units); the block's lines are then read one by
  one by the main reader and the result is marked "Zeilen einzeln nachgelesen – prüfen". The same path handles a
  looping main reader in multi-line blocks (a crossed-out line loops again and stays an original image).
* **Prose margin**: a prose unit keeps the paragraph reading unless the second reader agrees with the block reading by
  ≥ 0.15 more. Weak evidence (one unit, 11-11 r09: block 8 vs paragraph 20 errors); no paragraph unit above that margin
  read better.
* **Paragraph groups blocked by false "maths"**: the second reader wraps whole prose lines in `$…$`
  (`$\Rightarrow Gott ist das, was …$`) and reads noise regions as fractions; one such unit made the group "maths" and
  the paragraph reading was skipped (21-10 Religion: only 1 of 6 groups read). Maths segments with ≥ 2 words of ≥ 4
  letters count as text; units the main reader found illegible are left out of the classification.
* **Two defects found on the way (also in V3)**:
  * the document preamble had no `amssymb`: every `\mathbb` (ℝ, ℕ, ℤ — frequent in maths notes) failed, the line
    was commented out and replaced by the original image; a drawing caption with `$\mathbb{Z}$` made one dev
    document fail completely. Preamble fixed; captions get a short form without maths.
  * uncertainty placeholders (private-use characters) of the main reading reached the LaTeX where a reading is
    used without its marks — formulas re-inserted by the formula ledger (3 V3 pages lost a line each through the
    compile repair), and in V4 paragraph texts and joined line readings. Removed on all these paths; the paragraph
    text now keeps the paragraph reader's own uncertainty marks.

## 9. Visual inspection (running app, debug build, copy of the V4 holdout data)

Done with `scripts/ui_inspect.sh` (background app, captured by window id; navigation by notification, no input
events). Inspected and seen on screen: document view (PDF, marks, inserted original crop, LaTeX source, header verdict),
review tab (crops, reading, alternatives, Korrigieren / Stimmt / Markierung entfernen), the verification report with the
new region rows ("2 von 14 bestätigt (14 %) · 5 mit stark abweichenden Lesungen", rule, unconfirmed regions with class,
reading source and crop), the profile screen with the new validation badge ("Wirkung messen · nicht belegt", 6 corrections
from 2 documents needed, 0 present). Light and dark appearance.

Defects found and fixed: in dark mode the report popover was translucent over the white PDF page and its grey text
unreadable (now opaque); the score formula line was cut off (the header's single-line limit was inherited by the
popover). A new inspection hook `hwreport` opens the report without a click.

Not inspected in this session: the correction flow with real clicks (it would take the focus of the Mac while it is in
use); a weak point seen in passing: the crop of a single-word review item can be a narrow strip that does not show the
word.

## 4. Maths coverage (no handwritten examples manufactured)

| construct | in the real notes | where |
|---|---|---|
| fractions, exponents, indices, Greek letters | yes | dev and final pages |
| derivatives (f', f_t'(x)) | yes | 16-09, 22-09, 24-09 Mathe |
| square roots | yes — first in the final set | reference_v4 (3 pages), 30-09 VK (dev) |
| overlines (conjugates), complex numbers | yes | VK pages |
| multi-line derivations | yes | 22-09 Mathe, 07-10 VK |
| integrals, sums, limits, matrices | **no** — none in the 26 available pages | coverage gap, not measured |

V4 does not change maths recognition: maths units and every group containing a maths unit keep the V3 block reading;
in prose units the formulas of the paragraph reading are replaced by the block's formulas (`take_formulas`). The
formula ledger (every formula detected is accounted for: set, uncertain, original only, missing) is unchanged, apart
from the placeholder fix above.

## 7. Personalisation

Unchanged in behaviour since V3 (storage per confirmed correction, contradictions not applied, a correction is applied
only once it occurred in ≥ 2 documents, never inside its own document, inspect/disable in the profile screen). New:
`training.validation_status` and the profile badge — **UNVALIDATED** while fewer than 6 confirmed corrections from 2
documents exist (now: 0). Tested: dedup / contradiction / document spread / switch-off (`test_profile_dedup_…`),
per-document evaluation that refuses too little data (`test_personalisation_evaluation_…`), example leakage
(`test_leak_check_…`, `test_reading_that_copies_a_personal_example_is_discarded`), UNVALIDATED status
(`test_personalisation_is_unvalidated_…`). Effectiveness: **not measured** — no real corrections exist and none were
generated.

## 8. Drawings / TikZ

Measured with the label-free drawing benchmark (`geo_eval.py`; stroke-coverage F1 of the TikZ draft against the
drawing's ink):

| set | before | after |
|---|---|---|
| synthetic drawings (generated, not handwriting) | 0.943 | 0.982 |
| the user's drawing crops (real) | 0.325 | 0.362 — all still flagged for manual reconstruction |

* Pencil axes drawn along a printed grid line were removed with the grid; strong grid lines (darker / wider than the
  page's grid) are now kept (`strong_grid_lines`, at most 4 per direction, only the darker pixels).
* Empty grid areas detected as "drawings" are rejected (ink share ≥ 0.02 or a stroke ≥ 1.5 character heights needed;
  the false positive had 0.009 / 0.76, real drawings ≥ 0.032 / ≥ 1.86).
* Status per drawing stays explicit: TikZ (verified by stroke coverage) / TikZ draft to check / original image with a
  commented TikZ draft. An embedded image is never reported as TikZ. On real pencil graphs the TikZ drafts are not
  good enough to be used without review; that is what the app says.
* Remaining false positive: a highlighted text passage (16-09) detected as a sketch; its text is still transcribed.

## 6. Segmentation and reading order

* Units: V3 lines → blocks of ≤ 3 lines (unchanged) → V4 paragraph groups (consecutive blocks, ≤ 8 lines by the page
  line pitch, gap ≤ 1.2 character heights, horizontal overlap ≥ 30 %). Headings, lists, columns, figures: V2/V3
  detection, unchanged. Tables: only a reader instruction; no real table in the notes — **not tested**.
* Reading order inside a unit: when the second reader has the same lines in another order, the main reading is
  reordered and marked (`order_by_second`); lines a paragraph reading moved are put back to their unit (`assign`).
* The "segmentation accuracy" of the report (share of reference lines alone in their region) measures granularity, not
  correctness — blocks lower it by design; it is reported but not used to choose.

## 5a. Verification calibration on all 16 development pages (V4, run ada3)

151 regions with ≥ 8 letters/digits; 73 correct (≤ 5 % edits against the reference).

| rule | VERIFIED | precision | false acceptance | false rejection | coverage |
|---|---|---|---|---|---|
| stored (in PDF, no open item, formulas set, agreement ≥ 0.8) | 29 | **1.00** | **0.00** | 0.60 | 0.19 |
| same with agreement ≥ 0.7 | 30 | 1.00 | 0.00 | 0.59 | 0.20 |
| same with agreement ≥ 0.9 / 0.95 | 27 | 1.00 | 0.00 | 0.63 | 0.18 |

Calibration of reader agreement (share of correct regions): < 0.5: 17 % (n 29) · 0.5–0.7: 32 % (22) · 0.7–0.8: 33 % (21) ·
0.8–0.9: 47 % (17) · 0.9–0.95: 54 % (13) · ≥ 0.95: 80 % (49). Agreement alone is not enough for VERIFIED (≥ 0.95 is still
wrong in 1 of 5 regions); the other conditions (no open uncertainty, formulas set, text in the PDF) remove those.
Thresholds left as they were (0.8): lowering it gains one region. Page level: 0 of 16 pages VERIFIED; exactly 1 page is
fully correct and it was not verified (open review marks) — no false acceptance, at the price of a high false
rejection. The region verdicts are what makes partial trust possible: about one region in five is marked confirmed and,
on these pages, every one of them was right.

## 10. Final evaluation — 10 unseen pages (`reference_v4.json`)

Same images for all versions (byte-identical page renders checked for the 3 pages whose PDFs were briefly removed from
the sample folder during the run and restored by the user), same reference, same scorer (`hw_v3_report.py`), one model
process at a time. V2 = tag `pre-v3` (worktree atlas-baseline-v2), V3 = tag `v3-final`, V4 = tag `v4-eval-frozen`
(code frozen before the run; nothing was changed in response to these pages before scoring). Results:
`engine/tests/live/final/`.

| | V2 | V3 | V4 |
|---|---|---|---|
| text CER (mean of pages, maths excluded) | **0.195** | 0.239 | 0.241 |
| WER | **0.319** | 0.397 | 0.400 |
| formulas exactly right (93) | **37.6 %** | 33.3 % | 33.3 % |
| formula symbol accuracy | **0.714** | 0.657 | 0.658 |
| formulas omitted by the reader | **2.2 %** | 7.5 % | 7.5 % |
| formulas lost after recognition (ledger "missing") | 10 | **1** | **1** |
| reading order (consecutive reference lines in order) | 0.949 | **0.973** | **0.973** |
| words of the reference found in the PDF | 0.721 | 0.749 | **0.750** |
| documents compiled | 9/10 | 9/10 | 9/10 |
| drawings detected / TikZ / labels read (12 drawings, 63 labels) | 7 / 1 / 18 | 9 / 1 / 27 | 9 / 1 / 26 |
| page verdicts | – | 8 UNRELIABLE, 1 REVIEW, 1 FAILED | 5 UNRELIABLE, 4 REVIEW, 1 FAILED |
| seconds per page (uncached) | 467 | 447 | 485 |

By subject (text CER; formulas exact):

| subject (pages) | V2 | V3 | V4 |
|---|---|---|---|
| Mathe (3) | **0.311**; 9/28 | 0.401; 5/28 | 0.417; 5/28 |
| Mathe-Vorkurs (4) | **0.107**; 26/64 | 0.155; 26/64 | 0.147; 26/64 |
| Religion (2) | 0.241 | 0.204 | **0.195** |
| Chemie (1) | **0.107** | 0.161 | 0.180 |

By page (text CER V2 / V3 / V4): 02-10 Mathe 0.185 / 0.472 / 0.472 · 11-11 Religion p2 0.307 / 0.249 / **0.225** ·
11-11 Religion p3 0.175 / 0.159 / 0.165 · 14-10 VK p2 0.140 / **0.029** / **0.029** · 21-10 VK p2 **0.071** / 0.377 / 0.377 ·
25-09 Mathe 0.532 / 0.526 / 0.526 · 30-09 Mathe 0.215 / **0.205** / 0.254 · 30-09 VK p2 **0.091** / 0.142 / 0.105 ·
30-09 VK p3 0.127 / **0.073** / 0.076 · Test p2 **0.107** / 0.161 / 0.180.

**What this shows.**

* **V4 ≈ V3 on unseen pages.** The adaptive layer changed little here: better on 11-11 Religion p2 and 30-09 VK p2,
  worse on 30-09 Mathe and Test p2, means equal (0.241 vs 0.239). The development gains (holdout 0.178 → 0.133) did
  not generalise; they were partly fitted to the development pages.
* **V2 is better than V3 and V4 on text and on formulas exactly right** on these pages. The V3 formula gain measured on
  the development pages (36 → 51 %) did **not** hold (37.6 → 33.3 %). What V3/V4 keep is formula *preservation*
  (1 formula lost vs 10) and reading order.
* Two pages decide most of the difference, both segmentation: **21-10 VK p2** — a hand-drawn frame around a theorem;
  the V3 line segmentation cuts the framed lines at the frame, one line becomes a region neither reader sees text in, and
  "Dabei ist r = √(a²+b²) … Polarform oder Exponentialform" is lost (V2's large region read it). **02-10 Mathe** — a
  sketched graph is cut into text lines; axis labels and second-reader garbage become text (WER 1.10).
* **Verification on unseen pages**: no page VERIFIED (correct — no page was error-free); 4 pages "needs review"
  instead of "unreliable" compared with V3. Region level: 12 regions VERIFIED, **3 wrong** (precision 0.75, false
  acceptance 0.06, false rejection 0.68): both readers misread "Man kürzt ab" as "Man kann ab" with full agreement; a
  printed paper logo ("MatheGrafix.de") was confirmed as text; one short formula line. Region VERIFIED is a useful
  signal, not a guarantee; the development value (1.00) was optimistic.
* **Defect found by the final run** (fixed afterwards, not reflected in the numbers above): 11-11 Religion p3 failed to
  compile in V3 and V4 — a drawing caption the vision model wrote as a list, and a heading that wrapped a whole block
  with a list. Headings now end after their first line, captions never contain lists; the document compiles with both
  corrections.

## 11. Status of every deliverable

| # | item | status |
|---|---|---|
| 1 | V2 / V3 / V4 architecture comparison | documented (sections 1, 2, 10) |
| 2 | adaptive system (classification, paragraph reading, arbitration, line re-reading) | implemented, tested (23 unit/e2e tests); measured: helps on some dev sets, **no net gain on unseen pages** |
| 3 | text improvements | dev: holdout 0.178 → 0.133; **final: none vs V3, worse than V2** |
| 4 | maths | V3 maths path kept (formulas same as V3 on all sets); no improvement; V3's own gain did not hold on unseen pages |
| 5 | reading order | V4 0.973 = V3, above V2 (0.949) on unseen pages |
| 6 | verification calibration | measured (dev precision 1.00, final 0.75); thresholds kept; report readable in the app |
| 7 | segmentation | paragraph groups added; framed boxes and sketched graphs **not handled** — main cause of the V3/V4 loss vs V2 |
| 8 | TikZ | grid/pencil-axis fixes (synthetic F1 0.943 → 0.982, real crops 0.325 → 0.362); real drawings still need manual work |
| 9 | personalisation | UNVALIDATED (0 real corrections); status shown in the app |
| 10 | visual inspection | done on the running app (section 9); correction flow with real clicks not done |
| 11 | tests | engine 181 passed, Swift 16 passed |

## 12. Recommendation and V5 priorities

The measured default question is open: on unseen pages **V2 reads text and formulas better, V3/V4 lose fewer formulas
and keep reading order**. V4 stays the default only because the safety properties (formula ledger, verification, review
items, compile repair) exist only in V3/V4 — this is a judgement, not a measured win. Priorities, in order of measured
impact:

1. **Segmentation fallback per area**: where the line segmentation finds frames, drawings or regions neither reader
   reads, read the area as one V2 region (both failure pages above). Measure on new pages.
2. **Drawings vs text**: keep sketched graphs together; never read axis labels as body text.
3. **Region verification**: require more than reader agreement for short lines (≤ 3 words) and exclude printed text
   (paper brands) before VERIFIED.
4. **More unseen pages**: all conclusions rest on 26 pages from one writer; another set of ~10 transcribed pages is
   needed before any further tuning — every development set here has been seen many times.
5. Personalisation can only be measured once real corrections exist (≥ 6 from ≥ 2 documents).
