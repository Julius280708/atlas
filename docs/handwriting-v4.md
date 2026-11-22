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
