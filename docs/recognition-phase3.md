# Handwriting recognition, Phase 3 — progress report (development only)

Status 2026-12-04. Everything lives in `~/ATLAS-Dev` (code: branch `phase3`, worktree `~/ATLAS-Dev/atlas-phase3`).
Production ATLAS, the notebook, its database and the original documents were not modified; nothing was installed.
**Not a success claim:** all results below are on the 26 development pages, which shaped earlier versions and whose
references Claude wrote. The decisive test is the independent set the writer transcribes (steps 6–8, open).

## 1. Reference workflow (done)
`~/ATLAS-Dev/Reference-Studio.command` (double-click) → local page at http://127.0.0.1:8765:
original page (zoom, pan) beside an editor; formulas listed with live rendering and individually editable; select a
passage → **Mark uncertain** (`[?…?]`); **Save draft** / **Save as verified** (asks for confirmation, warns about
formulas that do not compile). Every earlier version is kept in `work/.history/`. Nothing is pre-filled — no ATLAS,
Chandra or Claude reading is shown. `hw_reference_kit.py build` turns verified pages into the test set, records
uncertain passages separately and marks the set `independent_test_set` / `never_train`. 55 pages prepared
(Physik 27, Latein 14, Mathe Ü 14); the 10 VK pages were refused because they are development pages.

## 2. Chandra from an own conversion (done)
Original `datalab-to/chandra-ocr-2` (revision af93b47), SHA-256 checked against Hugging Face → 8-bit MLX conversion
(`mlx-vlm 0.8.1`, affine, group 64) in `~/ATLAS-Dev/models/chandra-ocr-2-8bit-mlx-own`, with the unchanged `LICENSE`,
the original model card, a `NOTICE` and a README stating the changes and the scope (personal, local use; no
redistribution or bundling without a licensing review). On a test page its output is byte-identical to the community
conversion's, which is retired (`_retired-community-…`, can be deleted). Every hybrid result carries the attribution.
Licence note for a future review: §8 (share-alike) also covers the Output.

## 3. Model switching and memory (done)
`models.py`: Chandra runs in its own process (isolated MLX venv); unloading = the process ends, checked. Before
Chandra starts, all Ollama models are unloaded; Ollama is used only after Chandra's process is gone. RAM is sampled
every second (kernel pressure level, available memory, swap, physical footprint incl. GPU memory) into `ram.jsonl`.
Live test (`test_models_live.py`, all pass): Chandra **yields** within seconds when another program loads a large
Ollama model (production first); stops at **critical pressure**; is **refused** without enough memory; Chandra →
qwen3-vl → released. 26-page run: Chandra footprint peak 8.2 GB, lowest available 2.1 GB, pressure reached
"warning", never "critical". Production ATLAS kept running throughout.

## 4. Hybrid pipeline (done)
Chandra reads the **whole page** (no cut-out reading). Each block keeps its box on the original image (overlay per
page: `runs/phase3/dev26/<page>/overlay.png`). ATLAS ink analysis: no ink under a block → rejected; more letters
than the ink can hold (> 25 per ink unit; genuine handwriting ≤ 8.7, Phase-2 runaways 79–7000) → rejected; loops →
rejected; handwriting no block covers → review item. qwen3-vl (production prompt) reads each block as a **second
opinion only**: differing words become `\unsicher[its reading]{Chandra's word}`; formulas count as confirmed only
when another reader (qwen3-vl or TexTeller) matches exactly after normalisation. Nothing is ever marked verified.
If Chandra cannot run, the production reading is used unchanged.

Guard on the 26 pages: 0 genuine handwriting passages rejected (only the printed "BRUNNEN" logo, 5×); 5 of 5
Phase-2 runaway readings rejected. Uncovered-ink review items after filtering margins, punch holes and faint
shadows: 21 (4 inspected are real untranscribed marks: brackets, arrows; most others are holes/shadows).

## 5. Results on the 26 development pages (same scorer for all)

| arm | CER | WER | word recall | formulas exact | silent errors | marks on correct words / formulas | median s/page |
|---|---|---|---|---|---|---|---|
| production (v8.1, isolated, no personal profile) | 0.167 | 0.287 | 0.871 | 0.352 | 234 | 31 / 34 | 426 |
| Chandra whole page, unguarded | 0.093 | 0.177 | 0.912 | 0.489 | 282 | 0 / 0 | 50 |
| Chandra + ink guard | 0.091 | 0.173 | 0.912 | 0.489 | 277 | 0 / 0 | 50 |
| **Phase 3 hybrid** | 0.091 | 0.173 | 0.912 | 0.489 | **74** | 222 / 54 | 250 |

Silent error = a misread word or wrong formula without a review mark. Per subject the hybrid's CER: Mathematik 0.102
(production 0.179), Religion 0.072 (0.141), Chemie 0.049 (0.139).

What this means and does not mean:
- Reading quality comes from Chandra; the guard changes it little (it removes nothing genuine), the witness adds marks.
- The hybrid leaves 74 errors unmarked vs. production's 234 — but it asks for ~10.6 checks of correct items per page
  (production ~2.5). This is the main trade-off. Not marking words the witness merely omitted would save 44 marks on
  11 pages but let 24 more errors through silently; kept for reliability (`flag_variants.py`).
- The formula-confirmation rule and the uncovered-ink filters were set on these pages: results here are optimistic.
- The production arm runs without the personal profile, because that profile was learned from Test.pdf (2 of the 26
  pages). On the independent set the production arm can also run with a copy of the profile.

## 6. Open
- Writer-verified independent pages (10–15) → `hw_reference_kit.py build` → `production_arm.py independent` →
  `run3.py independent` → `compare3.py independent`. No tuning on those pages.
- Integration into ATLAS (store hybrid readings next to production readings, review screens) — needs approval; nothing
  in production has been changed.
- Speed: qwen3-vl witness ~200 s/page on top of Chandra's 50 s.
