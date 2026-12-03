# ATLAS next-generation recognition — Phase 1 (investigation) and Phase 2 (models, benchmark)

Status 2026-12-01. **Nothing in the production app, the notebook or its database was changed.** All work ran on an
isolated benchmark under `~/ATLAS-Dev/` (copies of the 26 transcribed pages, separate Python environment, models outside
`~/Library/Application Support/ATLAS`). The ATLAS data directory was neither read nor written in this stage; the installed
app was not touched. Study code: `engine/tests/live/nextgen/` (benchmark only, not used by the app).

## 0. Bottom line

1. **Chandra OCR 2 (open model, local, MLX) reading whole pages is clearly better than ATLAS today on these 26 pages.**

   | | ATLAS today | Chandra, whole page |
   |---|---|---|
   | text CER | 0.167 | **0.093** |
   | WER | 0.287 | **0.177** |
   | reference words present | 0.858 | **0.912** |
   | formulas exactly right | 35.2 % | **48.9 %** |
   | formula symbol accuracy | 0.700 | **0.722** |
   | formulas omitted | 3.1 % | **2.6 %** |
   | time per page | 3–8 min | **44 s** |

   - Better on 21 pages, worse on 3, unchanged on 2.
   - Better in every subject group: Religion 0.141 → 0.072, Mathematik 0.293 → 0.162, Vorkurs 0.088 → 0.058,
     Chemie 0.139 → 0.049.
   - Peak memory 6.9 GB; it does not run next to the Ollama models.

2. **It has a dangerous failure mode.** Read region by region, it invented long plausible runs on 2 of 26 pages
   ("1860. 1861. 1862. …"). No such run appeared in whole-page mode on these pages, but the model can do it. It must
   therefore never be trusted alone: an independent check (qwen3-vl as witness, ink coverage of every block) is part of
   the proposal. Guarded region by region (per region Chandra, qwen3-vl when Chandra's output is implausible), the result
   was CER 0.141 and 44.9 % formulas — better than ATLAS, but clearly below whole-page reading.

3. **Every other candidate is clearly worse on your handwriting:**
   - the dedicated German HTR model DE·HTR v2;
   - PaddleOCR-VL 1.6, GLM-OCR and olmOCR-2;
   - all isolated formula recognisers (TexTeller, Uni-MuMER, PaddleOCR-VL formula mode).

   PERO OCR and Kraken have no public model for modern German handwriting (§4).

4. **The evidence is development-grade, not independent.** All 26 pages influenced earlier versions. The reference
   transcriptions were written by Claude, not by you, and the guard rule was designed after seeing Chandra's failure on
   these pages. Before anything replaces the production reader, it needs to be measured on **new pages with
   transcriptions you have checked** (§7).

## 1. Current architecture (Phase 1)

```
page image (PDF scan → PNG, pages.import_pages)
 ├─ ink mask (grid suppression)                                       pages.py
 ├─ drawings: qwen3.5:9b vision boxes + V5 page analysis (frames, graphs from the ink)   reader.py, structure.py
 ├─ regions: V2-style row-profile runs on the text mask (V5 default), ids p<page>-r<nn>  layout.py
 ├─ pass A  second reader qwen3.5:9b per region     ─┐ one model in memory at a time
 ├─ pass B  main reader qwen3-vl:8b-instruct          │ (Ollama; token log-probabilities → uncertainty marks)
 ├─ consensus per region (words, formulas, arithmetic, brackets, known confusions, leak check)   lines.py, arbitrate.py
 ├─ TexTeller 3.0 (ONNX) re-reads formula-only regions → disagreement marks           pipeline.py, notebook/texteller.py
 ├─ formula ledger (every formula any reader saw is accounted for)                    verify.py
 ├─ learning from verified corrections (V6/V7: patterns, character dictionary; no weight training)   learning.py, training.py
 ├─ TikZ attempt for drawings / original image otherwise                              vectorize.py, drawing.py, tikz.py
 ├─ LaTeX assembly, compile with repair (failing line → original crop)               pipeline.py, compiler.py, latexfix.py
 └─ verification report: region verdicts, VERIFIED / NEEDS REVIEW / UNRELIABLE        verify.py
→ review UI (crops, alternatives, Korrigieren / Stimmt / Typ) → notebook (V8 organisation, approval only since V8.2)
```

### Recognition engines in use

| Engine | Role | Notes |
|---|---|---|
| qwen3-vl:8b-instruct (Ollama) | main reader | 6.4 GB loaded |
| qwen3.5:9b (Ollama) | drawing boxes and second reader | 6.6 GB |
| TexTeller 3.0 | third opinion on formula-only regions | ONNX, 1.3–1.8 GB, unloaded after 5 idle minutes |
| Pix2Text MFR | fallback when TexTeller is missing | ONNX, 120 MB |

Apple Vision was measured in V1 and rejected: words missing, and a confidence of 1.0 everywhere.

### Corrections and learning

- **Storage.** Corrections are stored in `hw_samples`: crop, machine reading, corrected text and kind, category,
  patterns, descriptor, document and page. `hw_learning_log` and `hw_learning_uses` hold the history.
- **Single characters.** `hw_char_examples` holds a dictionary of single glyphs, filled only where the character
  boundaries are certain.
- **What learning does.** It changes readings only by applying patterns: a mistake corrected in at least 2 other
  documents, or supported by independent evidence. No model weights are ever trained.
- **Effect not yet measurable.** Your live notebook had 8 real corrections from 1 document at the V8.2.1 installation,
  so the learning status is still NOT ESTABLISHED.

### LaTeX and the notebook

- **LaTeX.** The main reader writes LaTeX body text directly; `latexfix` sanitises it; the template and `compiler`
  produce the PDF.
- **Notebook.** `notebook/organize.py` and `reorganise.py` (V8.2) classify documents into proposals only.

### Previous benchmarks re-examined (V2–V7, `docs/handwriting-v3…v7.md`)

| set (pages) | V2 | V3 | V4 | V5 |
|---|---|---|---|---|
| all 26, text CER | **0.166** | 0.193 | 0.188 | 0.167 |
| all 26, formulas exactly right | 37.4 % | **43.6 %** | 42.7 % | 35.2 % |
| V4 "unseen" 10, text CER | **0.195** | 0.239 | 0.241 | 0.227 |

**What these numbers can and cannot show (I don't treat the earlier results as correct by default):**

- **Who wrote the references.** Every reference transcription was written by Claude from 150–200 dpi crops and never
  checked by you (stated in each reference file). Accuracy is therefore "agreement with Claude's reading". This also
  means Claude cannot be benchmarked fairly on these pages.
- **No independent test set is left.** All 26 pages are development data. The only clean test (V4, 10 pages) showed that
  V3's formula gain measured on development pages did *not* generalise (37.6 % → 33.3 %). Changes tuned on these pages
  regularly fail on new ones.
- **Per page, the stages added since V2 have not beaten the plain reader.** On this benchmark's crops, qwen3-vl alone
  scores CER 0.185, against 0.167 for the full V5 pipeline. That is better on some pages (25-09 Mathe 0.457 vs 0.694)
  and worse on others (Religion). Segmentation decides more than the reader stages.

### Main bottlenecks (measured)

1. **Reader accuracy on your glyphs.**
   - All readers confuse t/+, 1/| and k/x/z and are confidently wrong. Real-formula examples: `f_t(x)` read as `f(x)=+`
     or `f(4)=6`.
   - Token probability flags only a minority of these errors (V1: 13 of 139 misread words).
2. **Pages with sketched graphs.**
   - 25-09, 02-10 and 30-09 Mathe produce the largest errors in every version: labels and writing around plots are lost
     or misread.
3. **Formulas.**
   - 35 % exactly right in production.
   - None of the isolated formula models does better on your real formulas (§5.3).
4. **No verified data.**
   - 8 real corrections from 1 document; no writer-checked references.
   - Personalisation and any fine-tuning are therefore unmeasurable.
5. **Speed and memory.**
   - 3–8 minutes per page.
   - Two 6–7 GB models run one after the other; on 16 GB only one such model can be loaded at a time (confirmed again:
     loading Chandra while another model ran failed with "Insufficient Memory").

### Hardware limits (M1 Pro, 16 GB, macOS 26.6)

- **Memory.** One vision model of at most about 7 GB peak at a time.
- **MLX runtime.** MLX models run 2–3× faster than the same size in Ollama: Chandra 8-bit 86 s/page against qwen3-vl
  208 s/page on the same crops.
- **Training.** Feasible on this Mac only for small models (LoRA up to about 2–3B parameters, or TexTeller's 300M);
  full fine-tuning of 7–9B models is not.

### Reusable as they are

- ink mask and V5 structure analysis (frames, graphs);
- region ids and crops;
- formula ledger;
- verification report and region verdicts;
- review UI and correction capture (`hw_samples`);
- TexTeller ONNX;
- LaTeX template, compiler and repair;
- reference kit (`hw_reference_kit.py`) and the scorer (`hw_eval.score_page`, `hw_v3_report.py`).

## 2. Data safety in this stage

- **Copies only.** Source PDFs were copied read-only into `~/ATLAS-Dev/hwbench/src`, with SHA-256 recorded in
  `manifest.json`. Eight Mathe PDFs were no longer in `~/Downloads/handwritting` and were taken from
  `~/Documents/Schule/Mathe/Q12 1:2/Heft`.
- **Separate environment.** Separate venv `~/ATLAS-Dev/venv-mlx` (1.0 GB) and models in `~/ATLAS-Dev/models` (16 GB
  in all). ATLAS's own `.venv` was not changed.
- **ATLAS untouched.** The ATLAS app, its engine code and its database were not changed. Only new study files were added
  under `engine/tests/live/nextgen/` (not committed).

## 3. Benchmark method (Phase 2)

- **Pages.** The same 26 pages for every engine, rendered exactly like production (`build_bench.py`). Crop sets are
  deterministic and model-free:
  - *regions*: V5 page analysis plus V2-style regions, which is what production reads;
  - *lines*: V3 single lines, for line recognisers.
- **Scoring.** The unchanged ATLAS scorer `hw_eval.score_page` against the 26 references:
  - text CER and WER with maths removed;
  - word recall, i.e. missing content (reference words of at least 3 letters present in the output);
  - formulas: exactly right, symbol accuracy, omitted.

  Text and formulas are always reported separately.
- **Format handling, the same for all engines.**
  - `\( \)` and `$$ $$` are converted to `$ $` and `\[ \]`.
  - HTML output (Chandra) is converted to LaTeX body text. Blocks the model itself labels as Image/Figure/Diagram are
    dropped, because they contain its generated description, not a transcription.
  - Looping outputs are dropped: production's own `degenerate()` check plus a repeated-run check.

  No reading was corrected.
- **Baseline.** "ATLAS today" is the stored, rescored V5 run (`rescored/v5d_*.json`) on the same pages with the same
  scorer. That is the full production design; the V6/V7 learning layer has no effect without corrections.
- **Resources.** RAM is the peak process RSS, plus MLX peak memory where reported. Ollama models are given at their
  loaded size. Time is model time per page.

## 4. Candidates (research and measurement)

### Handwriting / page OCR

| Engine | Measured on your pages (26) | Size | Peak RAM | Runs on | Offline | Install | Licence | Suitability |
|---|---|---|---|---|---|---|---|---|
| **ATLAS today** (qwen3-vl 8B + qwen3.5 9B + TexTeller, V5) | CER 0.167 (median 0.127), WER 0.287, recall 0.858 | 6.2 + 6.6 + 1.3 GB | ~7 GB at a time | Metal (Ollama) | yes | installed | Apache-2.0 | baseline |
| qwen3-vl 8B alone, production prompt | CER 0.185 (median 0.190) | 6.2 GB | 6.4 GB | Metal (Ollama) | yes | installed | Apache-2.0 | good witness, slow (208 s/page) |
| **Chandra OCR 2**, 8-bit MLX | CER 0.553 mean / **0.113 median**, recall **0.880**; 2 pages with invented text | 4.8 GB | 6.8 GB (MLX) | Metal (mlx-vlm) | yes | pip mlx-vlm + model | **modified OpenRAIL-M** (personal use allowed; use restrictions; 8-bit is a community conversion) | **best reader; needs a guard** |
| olmOCR-2 7B, 4-bit MLX | CER 2.65 mean / 1.15 median (hallucinated text, e.g. "Let x = the number of apples") | 5.3 GB | 6.6 GB | Metal | yes | pip + model | Apache-2.0 | not suitable |
| PaddleOCR-VL 1.6 (0.9B) | CER 0.498 / median 0.48, recall 0.46 | 1.9 GB | 2.9 GB | Metal | yes | pip + model | Apache-2.0 | not suitable for text (fast: 14 s/page) |
| GLM-OCR 0.9B (Ollama) | CER 1.02 / median 0.54 | 1.8 GB | ~2 GB | Metal | yes | installed | MIT | not suitable (as in V2: 0.39) |
| DE·HTR v2 (modern German line CTC model, 10 MB ONNX) | CER 1.31 / median 0.91; prose 0.66 | 10–40 MB | 0.24 GB | CPU | yes | one file | Apache-2.0 | not suitable without fine-tuning on your lines (self-reported 8 % CER on other writers' lines) |
| PERO OCR | not measured | — | — | PyTorch, CUDA-oriented | yes | medium | BSD-3 | **no public handwriting model** (public download: layout plus Czech print; handwriting only on request or via their web service) |
| Kraken | not measured | small | small | CPU/ARM | yes | pip (PyTorch) | Apache-2.0 | **no model for modern German handwriting** in the model repository (historical and Kurrent only); would need training on thousands of your lines |
| eScriptorium | — | — | — | Docker web stack around Kraken | yes | heavy | GPL-3.0 | a transcription and training platform, not an engine; duplicates ATLAS's review UI |
| Apple Vision | V1: unusable (missing words, confidence 1.0) | built in | — | ANE | yes | none | system | not re-measured |

### Mathematics

On the **synthetic sets** the names are: TexTeller 3.0, Uni-MuMER (Qwen3-VL-2B), PaddleOCR-VL formula mode, GLM-OCR,
qwen3-vl 8B, Pix2Text MFR.

On the **real formula crops** of your pages (227 reference formulas, found by layout detection), TexTeller, Uni-MuMER and
qwen3-vl are the strongest. The numbers are in §5.3; no engine beats the production context reading there (35 %).

| Engine | Size / RAM | Licence | Synthetic composed set (68, clean): exact / symbol / structure | MathWriting 200 (contaminated) exact | Real formula crops: exact of matched / symbol |
|---|---|---|---|---|---|
| TexTeller 3.0 (production) | 1.25 GB / 1.8 GB | Apache-2.0 | 10.3 % / 0.739 / 47 % | 57 % (trained on it) | 16.2 % / 0.672 |
| Uni-MuMER Qwen3-VL-2B | 4.3 GB / 3.5 GB | Apache-2.0 | **22.1 %** / **0.785** / 54 % | 45 % | 11.0 % / **0.699** |
| PaddleOCR-VL 1.6 formula mode | 1.9 GB / 2.9 GB | Apache-2.0 | 19.1 % / 0.782 / **69 %** | 28.5 % | 9.4 % / 0.642 |
| GLM-OCR | 1.8 GB | MIT | 5.9 % / 0.742 / 49 % | 26 % | 10.3 % / 0.684 |
| qwen3-vl 8B (formula prompt) | 6.2 GB | Apache-2.0 | 8.8 % / 0.727 / 32 % | 21 % | 13.7 % / 0.657 |
| Pix2Text MFR (stored) | 0.12 GB | MIT | 1.5 % / 0.603 / 37 % | 12 % | — |

UniMERNet was not run. It needs PyTorch and is the predecessor generation of the same group's work. TexTeller and
Uni-MuMER are both newer and were trained on its data as well.

Formula types:
- **In your real notes:** fractions, exponents, indices, Greek letters, roots, derivatives, overlines.
- **Not in them:** integrals, sums, matrices and limits. These appear only in the MathWriting set (12 integrals, 7
  sums/products, 17 matrices), which is contaminated, and in the composed set (12 synthetic matrices). Every engine
  scores 0–17 % exact on matrices.

Contamination: TexTeller was trained on the MathWriting test split. Uni-MuMER's training data include MathWriting.

### Layout

| Engine | Measured | Size / RAM | Licence | Finding |
|---|---|---|---|---|
| ATLAS V5 structure (ink-based) | production | — | own | finds every ink area; frames and graphs from the ink; weak on faint pencil graphs |
| **PP-DocLayoutV3** (MLX) | 6 pages inspected, plus formula detection on all 26 | 0.13 GB / 0.35 GB, 0.4–0.9 s/page | Apache-2.0 | separates text, formula and drawing well on clean pages (21-10 VK p2: both diagrams, all display formulas). At confidence 0.4 it misses lines; at 0.2 it finds every line but mislabels words as formulas and misses pencil graphs. Found 64–73 of 227 reference formulas as separate boxes (inline formulas are not boxed). Useful as a **labeller on top of** ATLAS's ink segmentation, not as a replacement. |
| Chandra's own layout (blocks with bbox and label) | implicit in the runs | — | — | labels Text / Equation-Block / Image / Section-Header; worth using as a second opinion |
| Surya, DocLayout-YOLO | not run | — | GPL-3 / AGPL-3 | licences unattractive; trained on printed documents |

## 5. Results in detail

### 5.1 Text, same crops (V5 regions), 26 pages

| Engine | CER mean | CER median | WER | word recall | s/page |
|---|---|---|---|---|---|
| ATLAS today (full pipeline) | 0.167 | 0.127 | 0.287 | 0.858 | 179–485 ¹ |
| **Chandra OCR 2, whole page** (own layout, no ATLAS segmentation) | **0.093** | **0.074** | **0.177** | **0.912** | **44** |
| qwen3-vl 8B alone | 0.185 | 0.190 | 0.319 | 0.821 | 208 |
| Chandra OCR 2 alone | 0.553 | **0.113** | 0.839 | **0.880** | **86** |
| Chandra, guarded by qwen3-vl (regions) | 0.141 | 0.109 | 0.263 | 0.879 | 294 |
| PaddleOCR-VL 1.6 | 0.498 | 0.480 | 1.029 | 0.460 | 14 |
| GLM-OCR | 1.015 | 0.545 | 1.864 | 0.630 | 12 |
| olmOCR-2 7B | 2.645 | 1.152 | 3.632 | 0.758 | 64 |
| DE·HTR v2 (lines) | 1.309 | 0.907 | 2.045 | 0.303 | 1 |

¹ The stored runs partly reused cached readings. The V4 final, uncached run was 485 s/page.

By subject (CER):

| Engine | Religion (6) | Mathematik (8) | Vorkurs (10) | Chemie (2) |
|---|---|---|---|---|
| ATLAS today | 0.141 | 0.293 | 0.088 | 0.139 |
| Chandra guarded (regions) | 0.079 | 0.193 | 0.142 | 0.118 |
| **Chandra whole page** | **0.072** | **0.162** | **0.058** | **0.049** |

Chandra alone is better than ATLAS on 13 of 26 pages, equal on 1 and worse on 12. The guard removed its two
catastrophic pages (01-10 Mathe 5.26 and 21-10 VK p1 5.45: the "1860. 1861. …" run) but replaced 122 regions in all,
which is a blunt rule. Chandra's typical errors are small ("Vertrauen" for "Vertraue"). Its failures are not small: whole
runs of invented content that look plausible. **That is why it may only ever be used behind an independent check.**

### 5.2 Formulas on your pages, inside the page reading (227 reference formulas)

| Engine | exactly right | symbol accuracy | omitted |
|---|---|---|---|
| ATLAS today | 35.2 % | 0.700 | 3.1 % |
| **Chandra whole page** | **48.9 %** | **0.722** | **2.6 %** |
| qwen3-vl alone | 35.2 % | 0.651 | 6.2 % |
| Chandra alone | 43.6 % | 0.695 | 5.7 % |
| Chandra guarded (regions) | 44.9 % | 0.713 | 4.4 % |
| olmOCR-2 | 30.0 % | 0.615 | 6.6 % |

### 5.3 Isolated formula recognisers on your real formulas

Method:
- PP-DocLayoutV3 boxes the formulas (104 crops on the 26 pages);
- every engine reads the same crops;
- each reference formula is matched to the closest reading on its page.

Only 64–73 of 227 reference formulas were matched at all, because inline formulas are not boxed and some boxes clip.
Of those matched, the share exactly right is:
- TexTeller 16 %;
- qwen3-vl 14 %;
- Uni-MuMER 11 %;
- GLM-OCR 10 %;
- PaddleOCR-VL 9 %.

Symbol accuracy ranges from 0.64 to 0.70.

The failures are the same for every engine: your "t" read as "+", "1" read as "|", subscript letters (k, x, t)
confused. The reading context helps more than a specialised model: production reads 35 % and Chandra 44 % of formulas
exactly right in context, while no isolated engine exceeds 16 %. **No formula engine is worth adding now.** Uni-MuMER
(2.1B, Apache-2.0, best symbol accuracy) is the right candidate for **fine-tuning on your verified formulas** once
enough exist. LoRA with mlx-vlm on this Mac is feasible; my estimate of what "enough" means is a few hundred pairs.

## 6. Claude through your subscription (fact check for Phase 4; nothing built)

Verified in the Claude Code documentation:

- **Subscription works in scripts.** `claude -p` (headless) runs under Pro/Max login without an API key.
  - Caveat: if `ANTHROPIC_API_KEY` is set, `-p` uses that key instead.
- **Images.** The Read tool returns PNG and JPEG files "as visual content that Claude can see", so
  `claude -p "… /path/crop.png" --allowedTools Read` is a documented way to have Claude read an image.
  - Image blocks over `--input-format stream-json` are documented for the Agent SDK, not for the CLI.
- **Structured output.** `--output-format json` plus `--json-schema` give validated structured output. `--max-turns`
  and `--model` exist as well.
- **Terms.** Quotes from code.claude.com/docs/en/legal-and-compliance:
  - OAuth "is designed to support ordinary use of Claude Code";
  - "Anthropic does not permit third-party developers to offer Claude.ai login into their own applications, or to route
    requests through … plan credentials on behalf of their users";
  - this does not "prevent an end user from signing in to the unmodified Claude Code binary with their own Claude
    subscription".

  A personal app that starts your own, unmodified `claude` CLI is not named either way. **I would therefore only
  build:**
  - a user-triggered, per-passage action ("Mit Claude prüfen"), visible and opt-in, running your installed CLI;
  - plus a manual hand-off: export crop and instructions, import the answer.

  No background batch processing through the subscription.
- **No route into claude.ai.** claude.ai cannot reach a local app. A local MCP server works only inside Claude Desktop's
  local sessions.

**Measurement problem.** The reference transcriptions were written by Claude, so Claude's accuracy cannot be measured
on them. A Claude reader needs the writer-verified pages of §7 as well.

## 7. Proposed architecture (input for Phase 3, not built)

The measurements change the proposal in your brief in one important way. A layout detector → specialised engines →
combination chain is what the brief sketched. On this handwriting, the specialised engines lose to one strong page
reader: the reading context matters more than specialisation.

```
page image (original kept untouched)
 ├─ PRIMARY   Chandra OCR 2 reads the whole page (MLX, ~45 s) → blocks with box, label (Text / Equation / Header /
 │            Image …), LaTeX/HTML content
 ├─ GROUND TRUTH OF INK   ATLAS V5 ink mask + structure (frames, graphs): every ink area must be covered by a block,
 │            every block must lie on ink → uncovered ink = review item with crop; block without ink = invented → rejected
 ├─ WITNESS   qwen3-vl 8B reads each block's crop (Ollama, after Chandra is unloaded) → per block agreement
 │            (text: word diff; formulas: normalised LaTeX); TexTeller as third opinion on equation blocks
 ├─ COMPARISON per block: agree / small disagreement (both readings as alternatives, highlighted) / large
 │            disagreement or loop or implausible length (block marked, original crop shown) — agreement alone never
 │            gives "verified"; confidences only from measured calibration (to be done on writer-verified pages)
 ├─ optional  Claude: user-triggered per-passage hand-off (§6), never automatic, never required
 └─ existing  formula ledger · LaTeX assembly · compile with repair · verification report · review UI · learning store
```

- **Engine interface.** The prototype is `tests/live/nextgen/engines.py`: `load` / `read(image, task) → Reading` /
  `unload`. Engines know nothing about ATLAS documents.
- **Results stored separately.** New readings would be stored next to the existing recognition results, which are never
  overwritten.
- **Replaceable.** If Chandra's licence is unacceptable, qwen3-vl stays primary, and Chandra can be dropped without
  touching anything else.

The engine interface prototype is `tests/live/nextgen/engines.py`: `load` / `read(image, task) → Reading` / `unload`.
Engines know nothing about ATLAS documents. All new readings would be stored next to the existing recognition results,
which are never overwritten.

## 8. What is needed from you before Phase 3

1. **Writer-verified test pages, the decisive item.** About 10 new pages (not among the 26) covering maths, Vorkurs,
   religion and chemistry, with graphs and framed theorems. You check each transcription line by line. The kit exists:
   `hw_reference_kit.py prepare` writes empty templates, and no ATLAS draft is pre-filled, so the reference is not biased
   towards ATLAS. Without these pages no claim of improvement is independent, and the "replace production" criterion of
   your brief cannot be met honestly.
2. **Chandra's licence.** It is modified OpenRAIL-M: personal and research use allowed, with use-based restrictions and
   no competing commercial use. The 8-bit file is a community conversion. The alternative is converting the original
   weights (10.6 GB) myself. Is this acceptable for ATLAS?
3. **New runtime dependency.** MLX (`mlx-vlm`, about 1 GB of Python packages) next to Ollama, plus a 4.8 GB model.

## 9. Limitations of this stage

- **Development data only.** 26 pages from one writer, references by Claude, all pages previously used for
  development.
- **Differences between engines that are measured reliably:**
  - Chandra ≫ PaddleOCR-VL, GLM-OCR, olmOCR-2 and DE·HTR on your handwriting;
  - Chandra whole page > ATLAS today (21 of 26 pages, every subject group). Chandra was not chosen or tuned on these
    pages; only the output format conversion was written after seeing its output.

  Smaller differences are within noise.
- **The guard rule was designed after seeing Chandra's failures on these pages.** Its value on new pages is unknown.
- **Possible style bias.** Chandra's output style may happen to resemble Claude's reference style (e.g. how
  abbreviations and arrows are written). That would favour it; it cannot be excluded without writer-verified
  references.
- **Hallucination.** One whole-page run per page, no repetition measured: invented content is possible (seen in region
  mode) and has not been ruled out for whole pages.
- **Not run:** PERO, Kraken (no usable model), UniMERNet (PyTorch; superseded), TrOCR (English IAM models; German
  fine-tunes are trained on other writers like DE·HTR), Apple Vision's new document request (V1 measurement only).
- **Formula types missing from your notes** (integrals, sums, matrices, limits) are tested only on synthetic or
  contaminated sets.
- **Time per page.** Measured with the Mac otherwise idle; Ollama times include no model load.

## 10. Whole-page reading (Chandra, no ATLAS segmentation)

Run `chandra_page_pages_text.json`:
- **Settings.** Whole page downscaled to 2000 px on the long side, card prompt "Convert this image to markdown.", up to
  4096 tokens, temperature 0.
- **Cost.** 24–62 s per page; peak MLX memory 6.9 GB; at most 1,532 output tokens.
- **Stability.** No looping output on any of the 26 pages.

| page | CER ATLAS → Chandra | formulas exact |
|---|---|---|
| 25-09 Mathe (graphs) | 0.694 → **0.231** | 0/18 → 6/18 |
| 24-09 Mathe | 0.314 → **0.096** | 2/14 → 7/14 |
| 11-11 Religion p2 | 0.307 → **0.123** | — |
| 30-09 Mathe p2 | 0.188 → **0.000** | 3/5 → 5/5 |
| 30-09 VK p2 | 0.091 → 0.051 | 4/29 → **14/29** |
| 01-10 Mathe | **0.037** → 0.167 | 0/6 → 0/6 |
| 21-10 VK p1 | **0.115** → 0.174 | 7/17 → 6/17 |
| 02-10 Mathe (graphs) | 0.405 → 0.348 | **6/8** → 2/8 ² |

² A scoring effect, not a reading error: Chandra writes a formula and its side conditions in one display block
(`f(x)=a·x^n \quad a∈ℝ, n∈ℕ\{0}`), while the reference lists them separately. The readings themselves are correct
(output inspected).

Inspected by eye on 30-09 Mathe p2 and 02-10 Mathe: the transcription matches the page. The text written inside the
graphs ("Ableitung ≙ Kosinuskurve") is missing, as it is in ATLAS today.

**Why whole pages beat regions.** The model sees the page context and its own layout. ATLAS's regions cut it off from
both and sometimes split lines; regions also caused the 2 catastrophic runs.
