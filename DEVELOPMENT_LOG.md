# ATLAS — Development Log

## 2026-11-18 — Stage 1: Foundation

**Environment.** Apple M1 Pro (8 cores), 16 GB unified memory, macOS 26.6, Xcode 26 / Swift 6.2
(must use `xcrun swift`; the swiftly 6.1 toolchain on PATH fails against the SDK), TeX Live 2025
(pdflatex, latexmk, amsmath/amsthm/biblatex present), Python 3.13, Ollama 0.32.5, ~16 GB free disk.

**Model evaluation.** Checked the Ollama library in Nov 2026. For a 16 GB Apple Silicon Mac the
practical candidates are qwen3.5:9b (6.6 GB, text+image), gemma4:12b (7.7 GB), gemma4:e4b,
qwen3-vl:8b and Llama 3.x 8B (2024 vintage, weaker). Chose **qwen3.5:9b** for all chat roles and for
vision: one model covers tutoring, structured JSON and handwriting/maths transcription, which
avoids swapping two ~6 GB models through 16 GB of RAM. Measured on this Mac: ~13 tok/s generation,
7 s cold load, 5.3–5.7 GB GPU memory at 8k context, valid JSON under schema-constrained decoding,
good German. Embeddings: **qwen3-embedding:0.6b** (multilingual, 0.6 GB).

**Architecture.** SwiftUI app (native shell) + Python engine (FastAPI on 127.0.0.1 with random port
and bearer token, launched and supervised by the app; exits if the app dies) + `atlas-vision`
Swift CLI for Apple Vision OCR. SQLite (WAL, FTS5) with versioned migrations, daily backups
(14 kept), integrity check on open and automatic restore from the newest valid backup when the
database is corrupt (tested by corrupting the file).

**Design system.** Warm paper neutrals, ink text, one sienna accent; SF Pro for interface,
New York for reading; hairline separators, no gradients/glows. Academic content (markdown + LaTeX)
is rendered by a bundled offline KaTeX + marked in an auto-sizing WKWebView.

Tests: 10 passed.

## 2026-11-18 — Stage 2: Learning experience

- Curriculum engine: natural-language intent → programme; outline first (~55 s), then
  module detail progressively (~60–65 s per module at 13 tok/s). First two modules at
  normal priority, the rest yield to interactive work (priority scheduler in `llm.py`).
- Live run "I want to understand quantum mechanics": 7 well-sequenced modules with
  precise, assessable objectives and real exercises. Live German run (EZB-Geldpolitik):
  fluent but with factual/terminology slips (e.g. "Hauptleitungszinssatz", deposit rate
  above refinancing rate) → added a grounded review pass (Wikipedia extracts in the
  programme language; evaluator applies exact-span corrections, recorded per module).
- Model output mangled LaTeX inside JSON (`\frac` → form feed, `\beta` → backspace,
  `\theta` → tab, lone UTF-16 surrogates, double-escaped `\\rangle`). Wrote a
  LaTeX-aware JSON escape repair + cleanup with tests.
- Discovery: over-generate, verify every topic against Wikipedia, dedupe against
  history, weighted category rotation; daily discoveries also use science headlines
  (Quanta, Nature, Max Planck Society).
- Tutor with context (curriculum, mastery, misconceptions, note retrieval) and quick
  actions; Feynman evaluation that explicitly ignores unexplained jargon.
- UI bug: custom `\.api` environment value was not visible inside NavigationStack
  destinations → spinner forever. Fixed with a live fallback to the running engine.

## 2026-11-18 — Stage 3: Research

- Probed key-free sources. Findings: DuckDuckGo HTML honours `site:` but serves a bot
  challenge after ~3 rapid queries; Brave HTML works as fallback (429 under load);
  Bing ignores `site:`; Mojeek → captcha; Qwant API → 403.
- **TUMonline's CAMPUSonline REST API is publicly readable** but ignores search filters
  → ATLAS syncs the full catalogue (12,944 courses, 2 semesters, ~7 min, newest
  semester first) every 14 days and searches it offline (FTS5, phrase-aware). Course
  detail gives description, objectives, prerequisites, recommended literature, chair,
  Moodle links. Real result: "Theoretische Physik 3 (Quantenmechanik)", N. Kaiser.
- **LMU LSF** returns 403 outside the Munich Scientific Network (documented on the
  403 page itself). LMU coverage via lmu.de site search + LMU's Coursera catalogue.
- OPEN vhb detail pages parsed structurally (lecturer, university, language, workload,
  free). Coursera (LMU, TUM) and edX (TUMx) partner pages parsed.
- Books: model candidates verified against Open Library / Google Books (Griffiths,
  Shankar, Sakurai, Schwabl, Weinberg, Cohen-Tannoudji all verified); free versions only
  from OpenStax, Internet Archive public-domain/lending, Gutenberg.
- YouTube: ytInitialData parsing (new lockupViewModel format) + oEmbed verification.
- Ranking: transparent signals; first run over-ranked unknown channels → credibility
  weight raised, academic-channel markers, unknown channels need high relevance.
- Research reports: plan → retrieve → read → quote-verified extraction → synthesis →
  citation validation (non-existent citations removed and counted).

## 2026-11-18 — Stage 4: Notebook

- Pipeline: PDF text layer if present; otherwise render page → Apple Vision OCR
  (`atlas-vision`) + qwen3.5 vision transcription (Markdown + LaTeX).
- Apple Vision reads handwritten German/English text perfectly but garbles maths and
  reports confidence 1.00 even then → Vision confidence cannot gate maths. Added a
  **second reading of every equation** from an enlarged crop (Vision line boxes);
  disagreements flagged for review with both readings shown.
- Benchmark on 30 real handwritten expressions (MathWriting test split): 27 % exact,
  mean CER 0.236, median 0.167.
- Deterministic Markdown → typed blocks (no content can be invented or lost; coverage
  check); the model only classifies blocks. Provenance: original / ai / verified.
- LaTeX: deterministic generation (German/English theorem names, align/gather,
  booktabs, tcolorbox provenance boxes), Unicode → LaTeX by Unicode name, local
  latexmk compile, error→block mapping, structural pre-check, bisection for errors
  without line numbers, model repair, verbatim fallback → output always compiles.
- Exports: .tex, ZIP (with page images for diagrams), PDF, Open in Overleaf (POST to
  overleaf.com/docs from a local page, after confirmation).

## 2026-11-18 — Stage 5: Knowledge intelligence

- Chunking that respects pages and sections, definitions/theorems as their own chunks;
  local embeddings (qwen3-embedding) + FTS5, fused with reciprocal rank fusion.
- Examinations grounded in note excerpts / module content; questions without a valid
  source are discarded; answer keys hidden until graded; per-dimension grading only on
  dimensions the question type measures; misconceptions recorded; confidence →
  calibration; placement tests skip modules; practice exams for weak concepts.

## 2026-11-18 — Stage 6: Long-term learning

- FSRS-5 (published default weights, day granularity), enrolment on module completion,
  reviews from recall cards, Feynman and examinations.
- Knowledge graph from real structure + model-suggested cross-subject bridges
  (labelled), force-directed SwiftUI Canvas view with inspector.

## 2026-11-18 — Stage 7: Verification

**End-to-end "definition of success" (tests/live/e2e_workflow.py), fresh data dir, real
qwen3.5:9b, real internet: 17/17 steps passed.**

| # | Step | Result |
|---|---|---|
| 1–2 | Open, "I want to understand quantum mechanics." | intent → programme |
| 3 | Roadmap | 7 modules ("Foundations of Quantum Reality"); first modules usable after 124 s |
| 4 | Books | Griffiths, Shankar, Sakurai, Zee — catalogue-verified |
| 5 | YouTube | MIT OpenCourseWare, NPTEL, … — oEmbed-verified |
| 6 | TUM/LMU | TUMonline: "Theoretische Physik 3 (Quantenmechanik)" (N. Kaiser), "Quantenmechanik, Übung (CH4108)" (F. Ortmann), access = enrolment required; 579 s (shared model with background curriculum writing) |
| 7 | AI Professor | 5.3k-char contextual answer in 66 s |
| 8–9 | Handwritten upload (2 pages) | structured (definition/theorem/example/observation/equation); 1 page flagged for review; 103 s |
| 10–11 | LaTeX, Overleaf, ZIP | compiles locally, no repairs needed |
| 12–13 | Questions from notes | 5 grounded questions (52 s); answered |
| 14 | Evaluation | overall 0.34 for deliberately generic answers; per-dimension scores; 3 weak concepts named |
| 15 | Revision | weak concepts due next day, stronger one in 3 days (FSRS) |
| 16 | Graph | 71 nodes, 208 edges, 5 assessed concepts |
| 17 | Restart & continue | programme, current module, note LaTeX and assessments restored |

Fixed from the run: imported note title fell back to the file name (now first heading);
question text leaked internal excerpt numbers ("Based on Source [4]") — prompt + strip.

**Offline check (tests/live/offline_check.py): passed** — with all internet blocked,
local AI, notes, LaTeX and tutoring work; discovery withholds unverifiable topics (now
fails fast with a clear message); adding a link reports the network error.

**Model switching:** tutor role switched live to qwen2.5 and back; other roles unaffected.

**Unit/integration tests:** 39 passed (offline, fake model; includes DB corruption
recovery, LaTeX compile + repair, PDF import of 12 pages, scanned PDF, FTS diacritics,
exam grounding/grading/placement, FSRS, mastery, graph).

**UI:** Home, Settings, My Learning, programme and module views verified by screenshot
on this Mac. Notebook, Examinations, Graph, Library/Research views compile without
warnings; their flows were verified through the engine API, but not yet by screenshot
(the display was locked at the end of the session).

## 2026-11-18 — Production pass

### Phase 1 — Visual inspection (real app, rendered windows inspected)

All ten screens were inspected in the running app, in light and dark mode, populated and empty,
at the default and at the minimum window size (980×640). Defects found and fixed:

| Screen | Defect | Fix |
|---|---|---|
| Notebook | `::: definition` blocks rendered the body as a bold title; observation/lemma/proof not rendered | renderer regex consumed the newline; all environments rendered with German/English names |
| Notebook | raw Markdown markers in list previews; dates instead of times for today | engine-side plain previews; `Fmt.short` |
| Notebook | page scan opened scrolled to the middle at a fixed width; no way to see which page needs review | fit-to-width, top-left anchor, page navigator with review dots |
| Notebook | second readings shown as raw TeX | rendered natively as a labelled box with typeset maths |
| Notebook | `TextEditor` applies smart quotes/dashes — corrupts LaTeX | `SourceEditor` (NSTextView, all substitutions off) |
| All lists | selection used the system accent (pink) — unreadable orange text on it | `.selectableRow` drawn in the ATLAS palette |
| All | links in system blue | `AtlasLink` / `.atlasLink` in the accent colour |
| Examinations | multiple-choice options invisible (web view inside a Button label is not drawn) | native option rows; same fix for worked examples |
| Examinations, Library, Notebook, Graph | navigation into an already-open section ignored | routes handled on change |
| Knowledge Graph | not centred, labels overlapping, raw TeX labels, crowded toolbar, orphan nodes drifting off | fit-to-view, collision-aware labels, TeX→Unicode labels, compact toolbar, exam concepts linked to their notes |
| Library | inspector repeated the title/star | separate `ResourceDetailsView`; OL titles without " by Author" |
| Research | arXiv labelled "institutional/authoritative"; "1 sources"; no warning for thin evidence | arXiv = preprint; plural; caution + read/rejected statistics |
| Global | offline Ollama only shown as a small sidebar hint | banner explaining what works offline; *first attempt pushed the whole window content up (unbounded `fixedSize` text in a bar) — found by inspection, fixed* |
| Notebook list | appeared empty | the earlier session had a stale second instance; decoding now logs and surfaces errors |

Inspection moved to a **non-intrusive mode** when it became clear someone was using the Mac:
`ATLAS_INSPECT=1` keeps the app in the background, accepts navigation commands by
distributed notification and is captured by window ID (`scripts/ui_inspect.sh`,
`scripts/tools/inspect`). No clicks or focus changes are made.

### Phase 2 — Handwriting and mathematical recognition

Candidates investigated (sizes from Hugging Face/Ollama metadata; nothing multi-gigabyte downloaded):
TexTeller (Apache-2.0, ≈1.25 GB ONNX actually needed), UniMERNet tiny/small/base (0.43–1.3 GB, needs PyTorch),
Pix2Text MFR 1.5 (MIT, 120 MB ONNX, trained incl. handwritten formulas), Ollama vision models
(qwen3.5:9b installed, gemma3:4b installed). Pix2Text MFR was downloaded (120 MB) and integrated with
onnxruntime (no PyTorch); a plain 384×384 resize beat aspect-preserving padding (mean distance 0.32 vs 0.54).

Benchmark: 200 human-written expressions (MathWriting test + valid splits, CC BY-NC-SA 4.0, evaluation
only), rendered from pen strokes. Tokenised LaTeX comparison treating notational equivalents as equal.

| Reader | exact | symbol accuracy | structure | s/expr |
|---|---|---|---|---|
| qwen3.5:9b (vision, crop prompt) | **26.0 %** | **0.776** | **67.5 %** | 3.37 |
| Pix2Text MFR 1.5 (ONNX, CPU) | 12.0 % | 0.696 | 61.0 % | 0.32 |
| gemma3:4b (vision) | 6.5 % | 0.562 | 37.5 % | ≈3 |

qwen3.5:9b by category (n, exact, symbol): fractions 58 / 27.6 % / 0.81 · superscripts 75 / 32 % / 0.85 ·
subscripts 102 / 22.5 % / 0.80 · Greek 64 / 18.8 % / 0.79 · integrals 12 / 50 % / 0.92 · sums/products
7 / 42.9 % / 0.91 · **matrices 17 / 0 % / 0.48** (all readers 0 %) · derivatives 35 / 20 % / 0.81 ·
confusable symbols 195 / 25.1 % / 0.77.

Agreement (two independent readers produce the same expression): qwen3.5 + Pix2Text agree on 12.5 % of
expressions; when they agree, 64 % are exactly right (symbol accuracy 0.95). → Agreement is shown as
"readings agree" with that figure, never as "verified"; disagreement is flagged for review with all
readings. The enlarged-crop second reading is kept; Pix2Text is the third reader.

Handwritten text (word accuracy, generated pages with handwriting fonts + real handwritten maths — an
optimistic proxy): German 0.93/0.94 (Apple Vision) and 0.91/0.97 (qwen3.5); English 0.97/0.89 and 0.87/0.94.

### Phase 3 — German academic terminology

New `learning/terminology.py`. Evidence per term from IATE (EU termbase, bilingual), Wikidata labels and
aliases, the TUM course catalogue, the DWDS corpus (BBAW), German Wikipedia phrase search and OpenAlex
German-language titles. Verdicts: valid · unusual (rare but attested, or uncommon compound of attested
words) · incorrect (unattested, with a verified alternative) · uncertain translation · unverified.
Corrections are applied only when the replacement is authoritative, shares a word stem with the original,
is not a truncation of it, and either an official reverse lookup/same-concept pairing or zero use of the
original supports it; everything else is shown, not applied.

Live run on the German EZB programme (7 modules, 126 terms): first rules over-corrected
(“Einlagengeldbestand” → “Einlagen”) and once accepted a noisy Wikidata alias (“geldpolitische Rahmen” →
“Wirtschafts- und Währungsunion”); it also missed “Hauptleitungszinssatz” because the model's English was a
slash-separated alternative list. All three are now regression tests; see the re-check below.
The reference-article content pass also over-reached (style-only rewrites, rewriting correct sentences):
style-only edits are rejected and content edits are applied only when the cited article contains the new
wording; others are listed as “suggested, not applied”.

### Phase 4 — Performance (MacBook Pro M1 Pro, 16 GB) — tests/live/bench_perf.py

| | |
|---|---|
| App launch → window / engine listening | 1.2–2.6 s / 1.3–3.5 s (bundle) |
| Engine startup (cold / warm), RSS | 0.59 s / 0.45 s, 75 MB |
| Model cold load / warm request | 3.1 s / 0.5 s |
| Generation / prompt processing | 15.6–16.4 tok/s / 160–173 tok/s |
| qwen3.5:9b GPU memory (8k ctx) | 5.98 GB; free memory 77 % → 32 % (→ 10 % with other apps under load) |
| **num_ctx switch 8k↔16k** | **≈5 s reload every time** (0.5 s at the same size) → contexts now shared per model |
| Curriculum: outline / first module usable | 27 s / 81 s (was 55 s / 124 s) |
| Retrieval, network only | Open Library 0.7 s · OpenAlex 6.7 s · arXiv 0.5 s · YouTube 0.7 s · Wikipedia 0.2 s |
| 12-page typed PDF | import 0.4 s, processing 42 s (classification, embeddings, LaTeX) |
| Handwritten page (2 readers + Pix2Text) | 53 s |
| LaTeX compile (latexmk) | 2.5 s |
| Tutor first token idle / during curriculum generation | 0.7 s / 11.4 s |

Concurrency: Ollama on this Mac runs one sequence at a time (`-np 1`), so research and curriculum work
interleave rather than run in parallel; memory stays at one model. Interactive requests are scheduled
first; a tutor question waits at most for the background request in flight (≈11 s measured) and the
Professor now says what the model is finishing. Progress shows real counts or an activity indicator with
the current step and its elapsed time — invented percentages removed (migration v4).

### Phase 5 — Reliability

Found live: Ollama's model runner hung (requests never answered, 0 % CPU); ATLAS would have waited up to
10 minutes. Requests now stream internally with stall detection (no first token in 240 s / no token for
90 s → one retry → clear error), and every request has an output-token cap. Restarting only the hung runner
recovered Ollama without touching the user's `ollama serve`.

Added: startup recovery of interrupted work (curricula resume, note imports reprocess, exams regenerate or
regrade, research marked "interrupted"), per-note LaTeX build lock + atomic PDF writes, light previews for
text PDF pages (150-page import < 60 s, < 400 kB/page), window close keeps ATLAS running while work is in
progress, quitting asks first. Tests: tests/test_reliability.py (9), stall test, terminology tests,
Swift contract tests (10), OCR-asserted visual smoke test (light/dark + offline state).

### Phase 6 — Final verification (2026-11-18)

**17-step workflow (live, qwen3.5:9b, internet): 17/17 passed in 956 s.** Roadmap usable after 104 s
(5 modules, rest in background); books catalogue-verified (Griffiths, Shankar, Sakurai); TUM courses from
TUMonline (Quantenmechanik CH4108, Theoretische Physik 3, …); handwritten notes → structured document with
1 page flagged for review; LaTeX compiled; ZIP export; exam from the notes graded; 5 weak concepts scheduled
(FSRS); 53 graph nodes; "continue" restored.

**Live reliability: passed.** Engine killed with SIGKILL mid-curriculum → on restart the programme was found,
the job resumed and the remaining modules were written. Window closed during exam generation → ATLAS stayed
running and finished the exam.

**Found and fixed in this round**

| Problem (found live) | Fix |
|---|---|
| Research report failed: "no accessible sources" | Three causes. (1) OpenAlex's keyless daily budget for the network was used up and errors were swallowed → detected (429), optional free key in Settings, Crossref fallback, the error says why. (2) The extraction prompt made the model reject documents that answered only one sub-question → relevant if it addresses any. (3) arXiv got a whole sentence as one phrase and returned an unrelated date listing (hexaquarks, traffic flow) → significant words AND-ed, plus a lexical pre-filter. Re-run: 9 documents read, 5 used, report in 286 s. |
| Model errors during source reading were silently skipped | Logged; per-source outcome recorded. |
| Wikipedia background lookups unguarded → crash with a raw network error when offline | Guarded (caught by the offline unit test). |
| Terminology: multi-word phrases rewritten ("Satzung der EZB" → full statute title; "nicht verzinste Reserven" → "Mindestreserven") | Phrases are never replaced automatically; an alternative is shown. |
| Terminology: correction matched on a generic head noun only ("Bilanzverlängerungseffekt" → "Multiplikatoreffekt") | Generic heads (-effekt, -rahmen, -politik, …) excluded from the shared-stem check. |
| Terminology: Wikidata briefly refused requests and the outage looked like "term not found" | One retry with back-off; unreachable sources are named in the verdict. |
| Corrections missed inflected forms (objective still said "Hauptleitungszinssatzes") and module titles | Inflected forms replaced with the ending carried over ("Leitzinses"); titles included. |
| "Open programme" from Home/route showed the list instead | The section view switched view identity when the route was cleared; one LearningView now consumes the route. Verified in the running app. |

Terminology after the fixes (German EZB programme, modules 1, 4, 6, 7; 86 terms): 3 corrections applied, all
correct — "Hauptleitungszinssatz → Hauptrefinanzierungssatz" (modules 4 and 7), "Geldmehrfacher →
Geldschöpfungsmultiplikator"; 65 valid; 11 unusual-but-legitimate compounds; 5 unverified constructions shown
for checking ("Nominallandessatz", "Zinsgrenze für Einlagen", …); 2 uncertain translations; no wrong correction,
no phrase rewritten. Note: term extraction by the model varies between runs ("Mindestreservierung" was found
in one run, not in the next), so a single check is not exhaustive.

Visual: German module with the terminology review section inspected in the running app (light); the visual
smoke test passes 8/8 in light and 8/8 in dark. Tests: 60 Python, 10 Swift contract tests.

## TexTeller integration and Library Research overhaul (2026-11-18)

### TexTeller 3.0 — handwritten mathematics

**Installed:** TexTeller 3.0, `OleehyO/TexTeller` on Hugging Face, revision `7b96df06b9d81cdb129c3bef68b7250bc3e2b0ea`,
ONNX export (`encoder_model.onnx` 344 MB + `decoder_model_merged.onnx` 909 MB + tokenizer), Apache-2.0
(model card and GitHub repository OleehyO/TexTeller). Stored in `~/Library/Application Support/ATLAS/models/texteller-3.0`
with `SOURCE.json`. Run with onnxruntime on the CPU (no PyTorch). Preprocessing mirrors `texteller/utils/image.py`;
greedy decoding like the reference `img2latex(num_beams=1)`.

**Integration bug found and fixed:** the first integration started decoding with token 2 (the decoder sub-config's
start token). Hugging Face `generate()` uses the BOS token 0 for this model; with 2 the first tokens were garbled
(`overline{t}}` for `t\in\mathbb{K}`). Found by testing on TexTeller's own training images; regression test added.
The first benchmark numbers (5.9 % exact) were discarded.

**Benchmark contamination (important):** the authors state that the public 3.0 weights were trained on existing
handwriting datasets *including their test sets*. Scanning 325,636 of the 834,964 `handwritten_online` training
labels (label column only, via HTTP range reads) found **160 of our 200 MathWriting benchmark expressions**.
TexTeller's MathWriting score (57 % exact) is therefore not a fair measure. A new set was built instead:

**New test data** (`tests/data/make_composed_math.py`, clearly separate from the existing MathWriting data): 68
expressions composed from real human MathWriting strokes into new layouts — 12 matrices (pmatrix/bmatrix/vmatrix,
2×1 … 3×3), 8 fractions + 4 complex fractions, 12 with Greek letters, 12 super/subscripts, 8 multi-line, 6 mixed
German/English text + maths, 6 long expressions. Brackets, bars and operators are drawn procedurally with jitter;
words in the mixed set use a handwriting font. 0 of 68 labels occur in the scanned training labels. Caveat: the
components are MathWriting inks TexTeller may have seen. Preprocessing variants were tuned on a separate 25-item
set (seed 7), not on the test set — TexTeller's reference preprocessing was best.

`tests/live/bench_texteller.py`, MacBook Pro M1 Pro 16 GB:

| New set (68) | exact | symbol | structure | compiles | s/expr | memory |
|---|---|---|---|---|---|---|
| **TexTeller 3.0** | **10.3 %** | **0.758** | **45.6 %** | 97 % | **1.0** | 1.78 GB RSS (load 2.1 s) |
| qwen3.5:9b (crop) — old pipeline | 8.8 % | 0.607 | 35.3 % | 100 % | 4.0 | 5.6 GB (Ollama) |
| Pix2Text MFR 1.5 — old pipeline | 1.5 % | 0.610 | 33.8 % | 90 % | 0.5 | 0.3 GB |

By category (TexTeller / qwen exact, symbol): matrices 0 % / 0 %, symbol **0.63 / 0.08**; fractions 12 % / 0 %,
0.88 / 0.75; complex fractions 0 / 0, 0.57 / 0.55; Greek 33 % / 25 %, 0.93 / 0.80; scripts 17 % / 25 %, 0.82 / 0.84;
multi-line 0 / 0, 0.56 / 0.52; mixed text 0 / 0 (all readers drop the words), 0.69 / 0.61; long 0 / 0, 0.85 / 0.77.

MathWriting (200, existing data, contaminated for TexTeller): TexTeller 57 % / 0.894 / 86 %; qwen 26 % / 0.775 / 68 %;
Pix2Text 12 % / 0.688 / 62 % (qwen/Pix2Text predictions reused from the earlier run, same code).

Status rules evaluated on the new set: *readers agree* 9 expressions, 3 exact (symbol 0.76); *uncertain* 22, 4 exact
(0.85); *correction required* 37, 0 exact (0.70). TexTeller confidence < 0.9 was never exactly right (n = 11).

**Pipeline now:** TexTeller is the primary reader of every equation crop; the vision model's enlarged-crop reading
is the independent second reader; Pix2Text is used only if TexTeller is not installed (TexTeller+Pix2Text agreement
was right 1 of 5 times — no measurable added value). Crops are kept with each equation. Statuses: confirmed by
you · readers agree · uncertain · correction required (low confidence, malformed LaTeX, matrix or multi-line).
Nothing is ever marked verified by the machine. Equation review sheet: original crop beside editable LaTeX with live
rendering, every reading with "Use", "Confirm Equation" (updates the document and LaTeX). TexTeller loads on first
use and is unloaded after 5 idle minutes; it runs after the vision model's turn for a page.

### Library → Research restricted to LMU and BSB

**The "taxes" failure (report 1 in the user's database, 2026-11-18 16:45).** Engine log: `TypeError: list indices
must be integers or slices, not str` at `report.py:106 subs = plan["sub_questions"]` — **planning stage, before any
search**. The local model's planning answer was a JSON *list*, `chat_json` accepted any parseable JSON, and the plan
was indexed as an object. (The planning call took ~3 minutes because the TUMonline catalogue sync was using the model
at the same time.) Fix: `llm.conform()` checks every structured answer against its schema (object vs list, required
fields, list fields) and asks the model again with the concrete problem; a one-element list wrapping the object is
unwrapped. Regression test reproduces the shape. The failed report itself was left untouched in the user's database.

**Interfaces** (`research/institutions.py`):

| | Interface | Notes |
|---|---|---|
| LMU | B3Kat SRU `bvbr.bib-bvb.de:5661/bvb01sru` (MARCXML), filtered to holdings DE-19 / DE-19-… (field 049) | opac.ub.lmu.de (VuFind) answers its API with "Permission denied" and disallows `/Search/Results` in robots.txt → only linked for the user. The SRU server refused this client for ~12 minutes after ~15 quick probes → ≥3 s spacing, 7-day cache. |
| BSB | OPACplus Primo `primaws/rest/pub/pnxs`, tab LibraryCatalog, scope MyInstitution; open-access filter `facet_tlevel=open_access`; `edelivery/{id}` + BSB link resolver; MARC via `/title/{BV or MMS id}?format=marc` | robots.txt crawl-delay 5 s → 5 s spacing |
| BSB | MDZ `digitale-sammlungen.de/api/search` (metadata + OCR full text), IIIF manifests (BV, licence), IIIF content search inside a document, page hOCR `api.digitale-sammlungen.de/ocr/{id}/{page}` | only items with provenance "Bayerische Staatsbibliothek" |

Removed from this feature: OpenAlex, Crossref, arXiv, web search, Wikipedia (they remain in resource discovery).
Catalogue records link to BSB OPACplus (`/title/BV…`), Gateway Bayern (holdings) and an LMU OPAC lookup.

**Live tests** (`tests/live/library_research_live.py`; prohibited sources tripwired). First run: 0/7 completed —
every integrity check passed, but the planner narrowed topics ("Monetary policy" → Weimar only), invented subject
headings ("Geschichte der Geldpolitik") returned nothing at LMU, and open-access titles were never located. Fixed:
scope-preserving planner, single GND headings, broad-first LMU queries, access check over all relevant entries, the
BSB open-access path, PDF discovery via `citation_pdf_url`, reading budget counted on successful retrievals, concept-
based relevance, re-de-duplication after MDZ details (two scans of one 1930 volume were listed twice), IIIF content
search when an MDZ hit had no page, section normalisation. Final run:

| Topic | Status | Time | LMU results | BSB results | Unique | Open full texts | Read | Used | Restricted | Print only |
|---|---|---|---|---|---|---|---|---|---|---|
| Quantum mechanics | completed | 303 s | 59 | 29 | 74 | 6 | 3 | 2 | 25 | 29 |
| Monetary policy | completed | 301 s | 36 | 42 | 63 | 14 | 4 | 2 | 25 | 21 |
| European economic history | completed | 542 s | 26 | 50 | 70 | 14 | 7 | 4 | 13 | 32 |
| Artificial intelligence | completed | 506 s | 66 | 49 | 102 | 10 | 7 | 7 | 40 | 10 |
| German constitutional history | completed | 394 s | 31 | 47 | 76 | 9 | 7 | 1 | 15 | 36 |
| Taxes and taxation | completed | 512 s | 40 | 30 | 69 | 16 | 7 | 4 | 18 | 26 |
| taxes (original query) | completed | 213 s | 31 | 51 | 80 | 16 | 7 | 2 | 15 | 29 |

Checks per topic: both institutions queried · no prohibited source · no duplicate records · metadata present ·
catalogue links institutional · every cited source actually read — all passed for all 7; required sections passed
for 6 (Taxes and taxation: the model wrote "Comparison of Academic Positions" and "### ###"; normalised since).

Quality observations: open full texts are mostly BSB digitisations before ~1950 (MDZ) and a few open-access e-books
or theses; modern literature is mostly licensed (restricted) or print-only, so reports lean historical. One false
friend was accepted (German constitutional history used a 1775 Masonic "Grundgesetz"); the extraction prompt now
rejects same-word/different-meaning documents — rerun: completed in 452 s, 7 read, 3 used, all relevant (Entwurf einer
allgemeinen Reichsverfassung 1850; Reich und Reichsverfassung 1895; Die Verfassung des Deutschen Reichs vom 11. August
1919). Scenario "both unreachable" rerun after the connectivity check: failed with "Neither the LMU catalogue nor the
BSB catalogue could be reached" (code both_unavailable) instead of "No internet connection". DOAB/OAPEN answer automated requests with HTTP 403 from this network —
reported as "open access, host refused automated access", never bypassed.

**Reliability** (`tests/live/research_reliability_live.py`, outages simulated with `ATLAS_BLOCK_HOSTS`; the user's
Ollama was never touched — ATLAS's client was pointed at a dead port):
LMU unreachable → completed from BSB, LMU "not reachable" ✔ · BSB unreachable → LMU searched and read, BSB "not
reachable" (report failed on content: nothing verifiable) ✔ · both unreachable → failed at "searching" ✔ ·
internet down → failed, "No internet connection" ✔ · Ollama stops while reading → failed "model not running", 59
entries kept; Retry → completed ✔ · engine killed while reading → after restart "interrupted (reading)"; Retry →
completed ✔ · window closed during a report → ATLAS kept running and completed it ✔.

**End-to-end handwritten page** (notes_de_p1.jpg, real handwritten maths from MathWriting on a generated page):
new pipeline 60.4 s (old 52.8 s): 3 equations → 1 readers agree, 1 uncertain, 1 correction required (old: 3 uncertain);
engine peak memory 1.4 GB with TexTeller loaded; 18–22 % system memory free with qwen3.5:9b loaded alongside.
English page: 41.6 s (no display equations). Equation review sheet inspected in the running app (light + dark):
crop, editable LaTeX, rendered readings; preview clipping found and fixed (display maths margin inside the web view).

Tests: 75 Python (incl. 12 Library Research, equation confirmation, TexTeller start token, schema validation),
10 Swift contract tests (new research and equation shapes), visual smoke test 8/8 light and dark.

## ATLAS 2.0 — German by default, relevance-ranked discovery, Research 2.0, automatic note organisation (2026-11-19)

### Language
* Interface: ≈770 Swift string literals translated (exact-literal replacement from a reviewed table; identifiers, JSON
  keys, API paths untouched), plurals rewritten by hand, engine enum values shown through German mappings
  (`Fmt.de`, `Fmt.category`, `Fmt.depth`) while the stored values stay English (existing data unchanged).
  Dates/relative times use `de_DE`; the bundle declares `de` (CFBundleDevelopmentRegion, CFBundleLocalizations,
  de.lproj) and sets ATLAS's own language preference to German unless the user chose one, so system menus and
  standard dialogs are German too.
* Engine: progress and error messages in German; generated content (programmes, professor, examinations,
  discoveries, research reports) defaults to German through one setting `content_language` (default `de`) — no
  longer detected from the language the request happened to be typed in. Original titles of books, courses,
  videos and papers are never translated.

### Discover v2 (`learning/discover.py`)
Query expansion (German + English terms) → candidate subjects with an explicit relation (Kernthema, Teilgebiet,
Grundlage, Vertiefung, Anwendung, Nachbargebiet) → measured semantic similarity (qwen3-embedding) → criteria
judgement (direct relevance, conceptual relationship, academic relevance, learning value, difficulty — categorical,
with a German reason) → verification against real sources: TUM course catalogue, MIT OpenCourseWare/MITx (MIT
Learn API, new connector `research/mitlearn.py`, incl. course descriptions for subtopics) and established textbooks
(Open Library, ≥3 editions). Wikipedia is no longer used. Relevance category by fixed rules (`classify`): sehr hoch
/ hoch shown, ergänzend in a collapsed section, unverified or loosely related candidates not shown (kept in
diagnostics). Thresholds calibrated on the user's own good/bad examples for "Elektromagnetische Felder": good
0.53–0.70, bad 0.28–0.41 → 0.60 / 0.50 / 0.40.
Speed: JSON output needed 2.2× the tokens of a compact line format at the same 15 tok/s (1182 vs 527 tokens,
80 s vs 36 s) → `chat_rows` (pipe-separated rows, validated enums, synonyms, re-ask only malformed rows, JSON as
last resort). One query: 308 s → 63–84 s. Bugs found on the way: English enum values ("foundational") silently
forced the slow JSON fallback; the judge dropped its trailing reason field; 2/3 word matches fell under a 0.67
threshold; search-term-only matches "verified" unrelated courses (a mechanics FEM course for "Numerische
Elektrodynamik") → search terms must share a stem with the subject or query.

### Research 2.0 (`research/report.py`, `research/learning_resources.py`)
Four categories in addition to literature: university courses and lectures (TUM catalogue, TUM/LMU/HM pages and
OPEN vhb via the existing connector, MIT OpenCourseWare, ETH/Cambridge/Oxford/Stanford/Harvard lecture notes via
site-restricted search with page fetch), complete online courses (MITx, LMU/TUM MOOCs, OPEN vhb), videos (YouTube,
German and English queries, oEmbed-verified), additional material (PhET, OpenStax). Literature remains restricted to
LMU + BSB; the "best books" section is built from their catalogue records. Each resource is judged on categorical
criteria (relevance, quality, depth, teaching quality, difficulty, completeness, practical value) from its own
metadata; access and language come from the metadata. Ranking = ordinal order Relevanz › Qualität › Lehrqualität
› Vollständigkeit › Zugänglichkeit — no invented numbers. The 3–5 starting resources (primary text, lecture/course,
video series, exercises) are chosen by rule from what was found; the model only writes the justification and may
cite only resource IDs that exist ([R3]; invented IDs are removed). A literature dead end (no open full text,
nothing verifiable) no longer fails the report — it is stated in the literature section.

### Programme from research (`curriculum.generate_from_research`, `POST /research/{id}/programme`)
The outline is designed from the found resources (prerequisites first); every resource is assigned to the module it
serves (stored in programme_resources with module_id, `from_research` and its research ID), and each module is
written with exactly those resources as readings and exercise sources.

### Automatic note organisation (`notebook/organize.py`, migrations v6/v7)
Subjects tree (Fach › Teilgebiet), note_subjects (primary/secondary, confidence, state auto/suggested/user), content
hash, duplicate_of, doc_type. Classification from the document's own text by the local model (preferring existing
subjects), checked against an embedding comparison of the note with the chosen and alternative subtopics (confidence
lowered one level if an alternative is clearly closer). Policy: hoch → organised; mittel → suggestion only (stays in
"Noch nicht zugeordnet" until accepted); gering → "Noch nicht zugeordnet". User assignments are never overwritten;
nothing is moved or deleted. Duplicates: identical content hash (title excluded) or embedding cosine ≥ 0.97.
Programme link only on a subject-name match or ≥3 shared concepts. Knowledge graph: concepts are linked to the note
only with a verbatim passage from the note (verified), shown as the explanation in the graph inspector. Runs as a
background job after every import, new note, edit and saved research report.

### Results — Research 2.0, live (MacBook Pro M1 Pro, qwen3.5:9b, real catalogues and internet)

| Topic | Status | Time | Books (LMU/BSB) | Lectures | Online courses | Videos | Materials | Primary text | Lecture | Video | Exercises |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Elektromagnetische Felder | completed | 665 s | 8 | 5 | 5 | 7 | 0 | Electrodynamics | Theoretische Physik 2 (Elektrodynamik) | Uni Wien Physik - Elektromagnetismus - Prof.  | Electromagnetic Fields, Forces, and Moti |
| Quantenmechanik | completed | 546 s | 2 | 8 | 5 | 8 | 4 | Quantenmechanik (nicht nur) für Lehramtsstudierende : Theore | Quantum Mechanics I | 8.04 Quantum Physics I - Prof. Allan Adams | Übung zu Quantenmechanik 2 |
| Geldpolitik | completed | 391 s | 8 | 0 | 0 | 8 | 0 | What Have We Learned? : Macroeconomic Policy after the Crisi | — | VWL Geldpolitik (4. Semester) | — |
| Künstliche Intelligenz | completed | 568 s | 8 | 5 | 7 | 8 | 0 | Computer Vision - ECCV 2026 : 19th European Conference, Malm | Introduction to Artificial Intelligence and M | UC Berkeley CS 188 Introduction to Artificial | (SOT82531) Rechtliche Grundlagen Künstli |
| Europäische Wirtschaftsgeschichte | completed | 614 s | 6 | 2 | 0 | 8 | 2 | The silver empire : how Germany created its first common cur | (SOT87016, POL70002, POL70024) Seminar in ZG: | Deutsche Wirtschaftsgeschichte | — |

All five: both libraries queried, all four resource categories searched, German report, recommendation present,
no prohibited literature source (OpenAlex, Crossref, arXiv, Wikipedia tripwired). Literature status "ok" (full texts
read and quoted) for all five.

Found and fixed during these runs (each covered by a unit test):
* resource judgements were silently dropped: umlaut spellings ("vollständig" for the value "vollstaendig"), a shared
  synonym table remapped the valid level "advanced" to the relation "vertiefung", echoed field labels, and a re-ask
  list built from multi-line descriptions crashed one report (shown as a failed report with diagnosis);
* a 19th-century digitised treatise was recommended as the primary text because it was readable → the ranking
  decides, open access only breaks ties, pre-1950 books are not the primary text for non-historical subjects;
* seven volumes of the same ECCV proceedings were listed as seven books, and a proceedings volume became the primary
  text for "Künstliche Intelligenz" → volumes merged by base title, proceedings/journals never the primary text
  (fixed after this run; the AI row above still shows the old choice);
* a research job hung for 30 minutes on a trickling connection → hard total deadlines on every request.
Limitation seen: "Geldpolitik" found no university lectures, online courses or exercises (the course connectors are
strong for natural sciences — MIT, TUM catalogue — and weak for economics); the recommendation says so instead of
filling the slots.

**Programme from research** (report "Elektromagnetische Felder"): 7 modules in 1367 s, every module
with objectives and exercises, 6 of 7 modules with
resources from the report attached (e.g. "Ladung, Kraftfeld und das Konzept des Potentials": Classical electrodynamics : a concise and detailed guide, Electricity and Magnetism: Electrostatics, Elektrodynamik [Physik-Abitur]).

### Results — Discover v2, live (6 queries)

Run 1 (before domain anchoring): 3–10 recommendations per query (Elektromagnetische Felder 5, Quantenmechanik 7,
Lineare Algebra 3, Geldpolitik 7, Künstliche Intelligenz 3, Europäische Geschichte 10), 84–183 s each. All German, all
verified, no Wikipedia — but reading the evidence showed bogus verifications ("Measurement Problems in Criminal Justice"
for "Messprozess und Dekohärenz", "Gut symmetries", "A history of modern psychology", the MIT course "Early Music").
Fix: a source must itself (title/topics) contain a term of the searched domain.
Run 2 (final): 47–96 s per query; Elektromagnetische Felder 3 (Maxwell-Rotationsgesetz, Relativistische Elektrodynamik,
Elektromagnetische Wellen), Quantenmechanik 3, Lineare Algebra 5 (Lineare Algebra I, Matrixalgebra, Vektorräume,
Singulärwertzerlegung, Lineare Optimierung), Geldpolitik 3, Künstliche Intelligenz 8 (Maschinelles Lernen, Neuronale
Netze, NLP und Computer Vision — TUM IN2361, Transformer, …), Europäische Geschichte 2. All checks passed (German text,
German and English sources found, all verified, no Wikipedia, loosely related candidates filtered) except "German
sources" for Geldpolitik (only English textbooks/courses matched). Precision is higher, recall lower: broad subjects
("Europäische Geschichte") now get few recommendations; some evidence is still only loosely fitting (a maths monograph
on positive operators for "Einführung in den Operatorformalismus").

### Results — automatic note organisation, live (6 documents, real engine over HTTP)

First run: all classifications failed (the model wrote "Fach › Teilgebiet" into one field of the compact format) →
switched to JSON with a schema; the English paper was then filed under "Wirtschaft › Geldpolitik" with low confidence
(model copied a prompt example) → neutral prompt, temperature 0.1. Final run:

| Document | Expected | Result | Confidence / state |
|---|---|---|---|
| Analysis lecture notes (PDF, German) | Mathematik › Analysis | Mathematik › Analysis I (Folgen, Reihen) | hoch / automatisch |
| Handwritten mechanics notes | Physik › Mechanik | Physik › Mechanik | hoch / automatisch |
| Reichsgründung 1871 (German history) | Geschichte | Geschichte › Neuere Geschichte | hoch / automatisch |
| "Attention Is All You Need" (English paper) | Informatik | Mathematik › Maschinelles Lernen → after fix: Informatik › Maschinelles Lernen | hoch |
| Mathematical methods of QM | Physik + Mathematik | Physik › Quantenmechanik, secondary Mathematik › Lineare Algebra | hoch / automatisch |
| Copy of the Analysis PDF | duplicate | duplicate of "Analysis I – Vorlesung 5: Folgen und Grenzwerte" detected, original kept | — |

Manual reassignment (Reichsgründung → Geschichte › Deutsches Kaiserreich) survived re-classification and an engine
restart. The imported German PDF now keeps its German title (it was previously rewritten in English). Not observed in
these runs: medium/low confidence on real documents (all six were clear-cut); the policy is covered by unit tests.

### Regression — 17-step workflow with ATLAS 2.0 (live)
Run A (TUM catalogue not attached — test setup): 16/17, step 06 (TUM/LMU courses) failed because the catalogue was
empty and web search was throttled; also found: "Quantenmechanik" classified as Biology (intent prompt never explained
the field) → fixed. Run B (catalogue attached, after the fix): 16/17 — subject field Physics, TUM courses found
(Theoretische Physik 3 (Quantenmechanik), Quantenmechanik CH4108), professor teaches in German, examination questions
in German from English notes, FSRS, knowledge graph (66 nodes), LaTeX compiled, ZIP export, continue — but step 04
found only one verified textbook: with the German subject name the model proposed fewer verifiable titles (measured 2
German vs 4 English verified). Fixed by searching books with the German subject and the English term and merging;
the full 17-step run was not repeated after this last fix. Every step passed in at least one of the two runs.

## ATLAS 2.0 — final quality assurance (2026-11-19)

All tests on scratch copies of data; nothing installed; the user's database untouched.

### Visual inspection (actually looked at, light and dark)
Captured by window ID in the non-intrusive inspection mode and inspected by eye: Start, Entdecken (incl. a live
search with grouped results), Mein Studium (programme), KI-Professor (empty and with a conversation), Prüfungen
(open and graded), Bibliothek, Recherche (report, recommendation, evidence panel, long report body), Notizbuch
(organisation bar, tags, unassigned banner), Wissensgraph (with inspector), Einstellungen. The separate module
window could not be captured (capture failed twice) — not inspected in this pass.
Found and fixed: "0.0 Lernstunden" (→ German decimals everywhere), English "Quick test"/"Correct." in exams,
English hardware line in Settings, truncated library filter "Vorlesungen & Vi…", "Lese ich" used as section and
item, interrupted research shown as "Suche läuft" forever in inspection mode (now marked interrupted, German
message), old English Discover suggestions mixed with checked ones (now collapsed "Ältere Vorschläge"), a physics
programme labelled WIRTSCHAFT (subject now from the research topic), Chinese fragment "变化的" inside a module text
(JSON answers with CJK script are asked again), note tags broken mid-word ("#Determinan te"), "1 Seite(n)",
English subject node "Physics" in the graph, graph legend running into the zoom buttons, labels cut at the canvas
edge, raw LaTeX in graph inspector / programme concept lines / note previews, imported PDFs titled by file name
with hyphenated words ("Hil- bertraum") — headings now read from font sizes, hyphenation undone.
ui_smoke.sh: light 8/8, dark 8/8 (OCR) after the fixes.

### End-to-end workflow — three consecutive runs (17 steps, real model and internet)
| Run | Result | Time |
|---|---|---|
| 1 | 17/17 | 1203 s |
| 2 | 17/17 | 1356 s |
| 3 | 17/17 | 1385 s |
The two earlier 16/17 runs: step 06 failed because the test started without the TUM catalogue (a test-setup
assumption — the app syncs it on first start; the harness now attaches it) and because "Quantenmechanik" was
classified as Biology (prompt never explained the field — fixed); step 04 found only one textbook (model
variability with the German subject name — fixed by searching German + English). All three final runs include
the bilingual book search.

### Discover — relevance and coverage (8 queries, three live runs)
Run 1 (grouping, broad mode) gave many results but exposed keyword-only evidence ("Engineering Cotton Yarns with
Artificial Neural Networks" for Neuronale Netze) and English titles for Mathematik. Run 2 (model check of every
source) was too strict (EM 2, Geldpolitik 0). Run 3 (final: chapter-level topics, German titles enforced, a source
counts if it teaches the topic as a chapter):

| Query | Shown | Direkt / Verwandt / Voraussetzung / Ergänzend | Time |
|---|---|---|---|
| Elektromagnetische Felder | 9 | 4 / 1 / 0 / 4 | 210 s |
| Quantenmechanik | 2 | 1 / 0 / 0 / 1 | 108 s |
| Mathematik | 9 | 3 / 1 / 0 / 5 | 111 s |
| Europäische Geschichte | 6 | 2 / 3 / 1 / 0 | 158 s |
| Volkswirtschaftslehre | 7 | 3 / 1 / 2 / 1 | 329 s |
| Geldpolitik | 5 | 2 / 3 / 0 / 0 | 175 s |
| Philosophie | 8 | 3 / 0 / 0 / 5 | 154 s |
| Künstliche Intelligenz | 6 | 4 / 0 / 1 / 1 | 218 s |
(Before this QA: Europäische Geschichte 2, Philosophie 4.) Every shown item has a verified source and a
fact-based reason ("Warum in dieser Kategorie"); no Wikipedia. Remaining weak spots: Quantenmechanik (chapter
topics like "Wellenfunktion" are rarely named in course titles and the MIT catalogue descriptions are 250–550
characters), a few loosely fitting sources survive the model check ("Beethoven und Schiller: Musik und politische
…" for Politische Philosophie, a forward-exchange-market book for Zentralbank, a law course for KI-Grundlagen),
one English title ("Mathematical Analysis").

### Research — economics and humanities (7 topics, two live runs)
Why science did better: the plan never searched the course names under which a subject is taught (Geldpolitik is
taught in "Makroökonomik"/"Macroeconomics"), the resource evaluator dropped rows whose relevance column was lost
(MIT "Economic History" vanished that way), history topics were not marked historical (all older books excluded,
an OpenStax "U.S. History" became the main text), and catalogue searches did not ask for textbooks.
Fixes: required broader course names, re-ask of rows without relevance, history topics historical, textbook query
via the catalogue form heading "Lehrbuch" (LMU/BSB only), coverage criterion (eigens / Teil eines Kurses / nur am
Rande), topic evidence quoted from the resource's own description, complete lecture series ranked above single
clips, open textbooks only beat library books when highly relevant, documents that only mention the subject read
but not used as evidence. Open Yale Courses was evaluated and dropped: it rejects automated clients (403 by
connection fingerprint) and ATLAS does not work around access controls. LMU's course catalogue (LSF) returns 403
outside the Munich network.

| Topic | Run 1: lectures / courses — main text | Run 2 (fixes): lectures / courses — main text — exercises |
|---|---|---|
| Geldpolitik | 1 / 3 — Geldpolitik, Zins und Staatsverschuldung | 3 / 0 — Principles of macroeconomics — none found |
| Volkswirtschaftslehre | 8 / 5 — Grundzüge der VWL | 8 / 4 — a methodology monograph (regression) — TUM Economics II exercise |
| Wirtschaftsgeschichte | 0 / 0 — "U.S. History" (OpenStax) | 8 / 1 — Probleme der Wirtschaftsgeschichte: eine Einführung — none found |
| Europäische Geschichte | 8 / 0 — Bulgarien und die Mächte 1913–1915 | 6 / 0 — Limits of Europeanness — none found |
| Philosophie | 8 / 8 — a Schelling study | 7 / 8 — Lehrbuch der Philosophie 3 — MITx Compass |
| Politische Theorie | 0 / 0 — Allgemeine Staatslehre: ein Studienbuch | 3 / 3 — Politische Theorie: Einführung — none found |
| Rechtswissenschaft | 4 / 1 — a property-law monograph | 3 / 1 — Metaverse und Recht — MIT Law and Technology |
All 14 reports: both libraries queried, all categories searched, German report, no prohibited literature source.
Run-2 times 549–893 s per report. Where no exercise collection exists the report says so. After run 2 the
textbook query also uses the topic's own term (the VWL plan's first subject heading was "Wissenschaftstheorie der
Ökonomie") — unit-tested, not re-run live. Rechtswissenschaft remains weak (German law is jurisdiction-specific;
reachable course sources are American or TUM's few law courses).

### Difficult documents — note organisation (10 files, three live runs)
Test set (tests/data/make_organize_hard.py): handwritten integrals, handwritten oscillator derivation,
econometrics (economics + statistics), English Kant notes, unstructured lecture fragments, an image-only scanned
PDF (no text layer), ambiguous "Ringe und Körper" (algebra), ambiguous "Spannung" (drama, not electricity), a
one-line appointment note, a duplicate under another file name.
Run 1: physics derivation filed as Mathematik, econometrics as Mathematik › Analysis, drama as "Philosophie ›
Philosophie › Ethik", no secondary subjects, no graph links for the English notes. Causes: existing subjects
listed before the document anchored the choice; no rules for derivations/econometrics/literature; subtopic field
repeated the subject. Run 2 after the fixes:

| Document | Result | State | Secondary |
|---|---|---|---|
| hw_mathe_integrale.jpg | Mathematik › Analysis | automatisch | – |
| hw_physik_oszillator.jpg | Physik › Mechanik | automatisch | Mathematik › Differentialgleichungen |
| oekonometrie_regression.pdf | Wirtschaft › Ökonometrie | automatisch | Mathematik › Stochastik |
| kant_ethics_en.pdf | Philosophie › Ethik | automatisch | – |
| vl3_stichpunkte.txt | Wirtschaft › Makroökonomische Theorie und Geldpolitik | automatisch | (Mathematik › Algebra — questionable) |
| scan_zellbiologie.pdf | Biologie › Zellbiologie | automatisch | – |
| ringe_koerper.pdf | Mathematik › Algebra | automatisch | – |
| spannung_drama.pdf | Literaturwissenschaft › Dramenanalyse | automatisch | – |
| notiz_kurz.txt | not filed (confidence gering) | Noch nicht zugeordnet | – |
| Kopie von hw_mathe_integrale (2).jpg | duplicate of "Analysis 2 - Integrale" detected | – | – |
Manual reassignment (Organisatorisches › Termine) kept after restart; original files byte-identical (SHA-256)
before and after; graph: 88 note–concept links. Graph links were still missing for the English Kant notes and
the econometrics PDF: the model imitated the note's ":::" block markup or dropped the row separator — fixed
(markup removed, JSON fallback); verified on those two notes, run 3 below.
Run 3 (final): all ten checks as in run 2, and graph links with a verified quote for all eight classifiable
documents (Kant notes 2, econometrics 2, …); manual reassignment kept after restart; originals unchanged; graph
92 nodes, 89 note–concept links. The appointment note is never filed and gets no concepts.

### Performance and memory (MacBook Pro M1 Pro, 16 GB; tests/live/bench_atlas2.py, tests/live/mem_sampler.py)
* App start → engine ready: 3.8 s (engine process spawned after 3.0 s); app 86 MB resident.
* TexTeller: cold load + first formula 5.6 s, then 1.7 s per formula; engine +970 MB while loaded; after unload
  356 MB stay resident (libraries remain loaded, the allocator does not return everything); unloads after 300 s idle.
* Ollama: qwen3.5:9b with 16 k context 6.6 GB; embedding model 2.37 GB with Ollama's defaults → 1.18 GB after the
  fix (context 2048, batch 512, measured no slower) and unloads after 1 min instead of 10.
* Typical durations under load: Discover 108–329 s, research report 549–893 s (up to 7699 s while the Mac was
  swapping — see below), programme from research ≈ 23 min (earlier run), note organisation 1–3 min per document,
  17-step workflow 20–23 min.
* Responsiveness: light API calls 12–15 ms idle, 14–20 ms (max) while a Discover job runs — background work does not
  block the app.
* Memory over 9.9 h of QA (3917 samples): main runner peaked at 7.6 GB, both models together 9.0 GB; minimum free
  memory 0.04 GB, compressor up to 5.3 GB, swapping. Two models were loaded at the same time in 20 % of samples
  before the embedding unload change and 10–13 % after. Other applications were running (a 1 GB whisper-server,
  another app's 0.5 GB). With that background load a single research evaluation step once took 90 min: on a 16 GB
  Mac ATLAS needs the 9B model to fit without other large processes.

## Handwritten notes → LaTeX studio (2026-11-20)

### Investigation
- **Dataset** `~/Downloads/handwritting` (read-only; checksums unchanged): 18 PDFs, 27 pages, all phone scans
  (Google ML Kit document scanner, one JPEG per page, 1900–2700 px wide), no text layer, **no transcriptions**.
  Subjects from file names: Mathematik 7, Mathe-Vertiefungskurs 5, Religion 5, one chemistry/physics test.
  One writer (stroke width consistent across pages, variation 16 %; confirmed visually): German school/university
  notes on squared paper, blue pen with colour highlighting, many function graphs, one set diagram, one particle
  lattice. Typical difficulties: the writer's "1" (long up-stroke) reads as 4/a/5, "t" looks like "+",
  annotations with arrows to parts of formulas, crossed-out passages, grid lines, uneven phone lighting.
- **Existing pipeline** (notebook): Apple Vision OCR + qwen3.5 transcription to *Markdown*, TexTeller/qwen
  cross-check of equations, blocks → LaTeX. The new studio does not generate Markdown anywhere; it reuses
  TexTeller, the unicode→LaTeX tables, the latexmk installation and the job/progress system.
- **Models evaluated (installed, no download)**: Apple Vision on these pages reads poorly ("Goll" for "Gott",
  whole lines missing) and reports confidence 1.0 for every line — unusable as a signal. qwen3.5:9b (vision)
  reads a cropped third of a page almost perfectly. Ollama 0.32 returns token log-probabilities: the
  low-probability tokens are exactly the doubtful words (e.g. "kontroll" p=0.27 with "konkret" 0.67), which
  gives a real per-word confidence. TexTeller stays as the independent second reader for formulas.
- **LaTeX**: MacTeX/TeX Live 2025 already installed (latexmk, pdflatex, KOMA, Libertinus, pgfplots, siunitx,
  mhchem, tcolorbox) — nothing installed.

### Design
Separate components (engine `atlas_engine/handwriting/`): `pages` (import, ink mask with grid suppression,
bands at blank rows), `reader` (drawing detection, band → LaTeX with token confidence, locating readings,
TexTeller check), `latexfix` (mode-aware sanitiser, review markers), `tikz` (scene → TikZ, compile, compare,
correct), `template` (one professional template; review markers are LaTeX macros so the list of passages to
check stays correct after editing), `compiler` (latexmk, errors with line numbers and hints, atomic PDF
replacement only on success), `personal` (profile), `store`, `pipeline`, `training`, `api`. App: section
"Handschriftliche Notizen" with PDF|LaTeX split workspace, review, figures, original pages, profile.

### Version 1 → 2: what the live runs on the user's pages showed
Version 1 (3 pages scored): text CER 0.46 / WER 0.64, maths 38 % exact with 9 of 10 wrong formulas
unflagged, every drawing flagged, 0 of 19 drawing labels. Causes found and fixed:
- drawing boxes grew into neighbouring handwriting, and the grey card that covered a drawing hid formulas
  inside the box → boxes are only tightened, drawings are outlined instead of covered, the reader is told to
  transcribe text inside a frame;
- the model answered the locate prompt with `"label"` instead of `"n"` → all boxes were discarded, so no review
  crops and no TexTeller check ran; parser accepts labels/order;
- in coordinate systems the model mixed 0–1000 image coordinates into data coordinates → pgfplots overflow →
  every graph failed to compile; such elements are dropped (logged), one retry without them;
- the comparison prompt gave an empty coordinate system 9/10 → element-by-element comparison, score computed
  from the list, empty plots never "ok", stroke similarity < 0.35 blocks "ok";
- a nearly empty last strip made the model repeat the previous strip it got as context → no context, repeated
  lines removed;
- the sanitised previous strip (with internal macros) as context made the model invent `\nexample` →
  undefined commands are unwrapped deterministically before any model repair;
- `\pruefen` used `\marginpar` (illegal in floats and boxes) → `marginnote`; TikZ quotes syntax broke under
  German babel → `pic text=` and the TikZ babel library;
- strips were sent at 1700 px: on the Religion page plain transcription failed (CER 0.87–0.91) where 2300 px
  read it almost perfectly (0.04) → 2300 px;
- the text metric counted displayed maths as text → fixed (maths is scored separately).

### Version 3 → final
- Outlining drawings (v2) let the reader transcribe the drawing's contents as maths garbage on the set-diagram
  page → drawings are covered again; text that lies inside a drawing box is recovered by the drawing analysis
  (`text_outside`) and inserted after the figure with a "prüfen" marker.
- Labels written as headings ("Folgerung", "Definition 2: …") → environments / run-in labels.
- `\\[0.5em]` inside an aligned block was taken for the start of a display formula by four regexes; a TexTeller
  marker was then inserted at the wrong place and the strip was commented out (VK page CER 0.49) → fixed.
- One broken line no longer costs the whole strip: compiler errors are mapped to the line inside the strip, only
  that line is commented out (environments re-balanced); the whole strip only as the last resort.
- Tried and rejected: snapping drawing boxes to connected ink components. On the five pages it grew boxes into
  neighbouring handwriting and lost coloured-pencil curves (classified as highlighter by the ink mask). The
  conservative "tighten only" refinement stays; drawing-box precision is limited by the model's grounding.
- Version table (same metric, reference pages): v1 3 pages CER 0.46 · v2 3 pages CER 0.15 · v3 5 pages CER 0.28
  (VK and 24-09 pages hit the two bugs above).

### Final measurements (2026-11-20, results JSON in engine/tests/live/)
- **Reference pages** (`hw_eval_results_final.json`, `hw_eval_results_strict.json`; 5 pages, 75 lines, 31 formulas):
  text CER 0.24 (pages: Mathe 16-09 0.12, VK 0.32, Religion 0.08, Test 0.30, Mathe 24-09 0.40), WER 0.37; formulas
  32 % exact, 36 % equivalent, symbol accuracy 0.66; all 5 pages compiled; 23 min for 5 pages.
- **Strict maths policy** (formula unflagged only when TexTeller independently agrees, inline maths flagged below
  p = 0.75): wrong formulas unflagged 12 → 7 of 20; of those 7, six were not found in the output (omitted or merged
  into a neighbouring expression) and one is a genuine silent misreading (`f_0(t)=0·x^2` for `f_x(t)=t·x^2`, both
  readers agree). Cost: 7 correct formulas flagged.
- **Words**: 13 of 139 misread words carry an uncertainty marker — token probability catches only a minority of word
  errors on this handwriting (the model is often confidently wrong); the review list is a help, not a guarantee.
- **Drawings, user's pages**: 7 detected (6 real + 1 symbol row), 0 ok, 1 "prüfen" (line family), 6 shown as marked
  original excerpts. The parabola family was reconstructed well but failed the check (axis label dropped).
- **Drawings, synthetic engineering set** (`hw_tikz_results.json`, 7 sketches with known content): every TikZ
  compiled; labels 26/26; arrow directions 9/12 (force diagram: 3 of 4 forces reversed); status 1 ok (triangle,
  right-angle mark misplaced), 2 "prüfen" (spring–mass rough; beam wrong — the check was too lenient), 4 flagged
  (force diagram, stress–strain and parabola correctly rejected; flowchart correct but the comparison returned
  nothing → retry added afterwards). 93 s per drawing.
- **Profile** (`hw_profile_results.json`): 80 lines cut and read like "Zeilen vorbereiten", 59 "confirmed" with the
  reference transcription (simulated learner), 2-fold held out: text lines (48) mean CER 0.198 → 0.163, median
  0.036 → 0.007, WER 0.385 → 0.267; 11 better, 8 worse, 29 equal; formula lines (15) symbol accuracy 0.824 → 0.873.
  Part of the gain is format consistency (examples teach not to wrap text in $…$).
- **Acceptance over HTTP** (`hw_acceptance_results.json`): 9/9 — import Test.pdf (2 pages, 217 s), .tex + .pdf saved,
  edit → recompile → change in the PDF, broken edit → error with hint, last PDF kept, corrections stored as confirmed
  samples ("Atomstrukturreste" → "Atomstruktur"), second document processed with 3 profile samples and 2 examples,
  checksums of all 18 originals unchanged (also verified across the whole session).
- **Regression**: 125 engine tests (103 existing + 22 new), 14 Swift contract tests (12 + 2 new), bundle builds;
  17-step live workflow 17/17 (1366 s) after all changes.
- **Not done**: visual inspection of the new screens — every capture failed ("could not create image from window",
  display asleep); TexTeller fine-tuning (no confirmed equations exist yet).

## Handwriting studio V2 — accuracy, completeness, traced TikZ, visual verification (2026-11-20)

### Investigation (what limited V1)
- **Readers.** Local candidates were measured on the five baseline pages, one region (line/block) at a time, same crops,
  same metric (`hw_eval.score_page`):
  | reader (per region) | text CER | WER | formulas exact | symbol acc. | time / 5 pages |
  |---|---|---|---|---|---|
  | glm-ocr 0.9B (downloaded, 1.8 GB) | 0.39 | 0.72 | 32 % | 0.72 | 90 s |
  | qwen3.5:9b | 0.34 | 0.60 | 32 % | 0.75 | 440 s |
  | **qwen3-vl:8b-instruct** (downloaded, 6.2 GB) | **0.16** | **0.29** | **42 %** | 0.69 | 1180 s |
  | V1 (qwen3.5 strips of several lines) | 0.24 | 0.37 | 32 % | 0.66 | 1400 s |
  The plain `qwen3-vl:8b` tag is the *thinking* variant and ignores `think=false` (its output was empty); only the
  `-instruct` tag works. Dedicated HTR models for modern German handwriting with open weights were not found (web
  search: Transkribus models are not open; Kraken/PyLaia models target historical scripts); Chandra/olmOCR (7–9B,
  licence restrictions) were not tried — qwen3-vl already fills that slot.
- **Preprocessing.** A grid-removing enhancement erased pale pen strokes on light pages and was rejected; a
  non-destructive lighting flattening + contrast curve (`layout.enhance`) keeps every stroke but was not adopted as the
  reader input (no measured gain was established within the session).
- **Why formulas disappeared (V1):** strips merged neighbouring lines, a drawing box swallowed the text beside a
  sketch, a failed strip was commented out, and the metric matched each reference formula to one output formula.
- **Build environment:** Xcode had been removed from the Mac during the session (disk clean-up); the Command Line Tools
  alone cannot link any `Package.swift` (stale `PackageDescription` private interface) and lack the SwiftUI macro
  plugin and XCTest. `scripts/swift.sh` works around both (cleaned copy of the manifest API under `build/swiftpm-pd`,
  macOS 26.5 SDK); the Swift contract tests moved from XCTest to Swift Testing.

### Design (V2)
- `layout.py` — every written line/block of a page is a **region** with an ID (`p1-r07`) and page coordinates
  (connected components on the ink mask, binding/edge/printed-line residue removed, runs split at valleys, dots and
  superscripts merged). Sparse grid remnants and page-edge shadows are marked as noise (ink + density).
- `lines.py` — each region is read by the **primary reader** (qwen3-vl:8b-instruct, token log-probabilities) and an
  **independent second reader** (qwen3.5:9b). Consensus marks words and formulas where they disagree (the other reading
  is the alternative, the reason says e.g. „t“ oder „+“?). Agreement is not proof: formulas whose arithmetic does not
  hold or whose brackets do not close are marked, and once the writer has corrected the same symbol confusion twice
  (profile), formulas containing that symbol are marked even when both readers agree. A formula-only region is also
  read by TexTeller (third reader).
- **Completeness:** every region ends in the document or is explicitly flagged — the second reading fills a region the
  primary returned empty („Nur vom zweiten Leser gelesen“), a formula only the second reader found is inserted and
  marked, a region nobody could read appears as a labelled crop of the original (`\originalzeile`, „nicht gelesen –
  bitte abtippen“). `recognition.json` records every region with its status, both readings and its consensus.
- **Models run one after the other:** pass A (qwen3.5: drawing detection + second readings), unload, pass B
  (qwen3-vl: primary readings), unload — never two 6–7 GB models in memory. Readings are cached per document (crop +
  reader + prompt + profile state), so reprocessing reads only what changed.
- **Drawings** (`vectorize.py`, `drawing.py`): drawing areas from the ink (two-dimensional stroke structures near the
  vision model's box, labels within one text height, highlighter bands excluded); geometry traced from the strokes
  (Zhang–Suen skeleton, crossing-number junctions, Douglas–Peucker, collinear merging, arrow heads detected at line
  ends, axes + ticks, circles, rectangles, colours); labels read one by one; editable TikZ grouped and commented
  (axes, ticks, lines/arrows, curves, boxes/circles, labels). For function graphs the V1 formula scene is a second
  candidate. Validation is geometric (rendered strokes vs an independent liberal content mask, precision/recall/F1),
  plus labels read. ok ≥ 0.80 F1 without problems, doubtful ≥ 0.62, else flagged: the original stays as a clearly
  labelled reference („manuell rekonstruieren“) and the TikZ draft is kept in the source as a comment.
- **Corrections:** every confirmation/correction stores the crop, the machine reading, the confirmed text, the context
  line, why it was flagged and by which signal; `/hw/profile` returns the history and the active confusions.

### What the live runs showed (and what was fixed on the way)
Each item was found in a measured run on the user's pages and fixed before the final runs:
- the consensus marked an environment name (`\begin{\unsicher[…]{itemize}}`) → whole lines were commented out;
- empty grid areas / page edges were read (second reader invents formulas there) → noise regions (ink + density);
- a row of symbols was taken for a drawing, and drawing boxes swallowed the sentence beside a sketch → drawing areas
  from the ink (`drawing.figure_boxes`), sentences written across a drawing are read as text;
- a formula the main reader misread (`\sqrt{Fröhlich}` for `F_{Anziehung} …`) was neither paired nor inserted →
  unmatched formulas of both readers are paired as disagreement;
- a crossed-out line made the main reader loop (`$\mathrm{A}$ $\mathrm{B}$ …`) → shown as original crop;
- maths without `$…$` and a lone trailing `$` (sanitised to `$$`, i.e. display maths) failed compilation → math-mode
  repair, look-back to the unbalanced line, no `$$` from the sanitiser;
- pdflatex printed a non-UTF-8 byte and the decoding error aborted a whole document → tolerant decoding, a drawing
  can no longer abort processing;
- the main reader skipped a line inside a multi-line region → words only the second reader saw are inserted, marked;
- with the personal profile, the reader copied an example's transcription into empty regions → such readings are
  discarded;
- metric: review notes with nested braces and the "could not be translated" placeholder counted as recognised text;
  a formula written together with others on one line counted as missing → `hw_rescore.py` re-scores every run (V1 and
  V2) with the same, corrected metric and separates *omitted* from *merged into a longer formula*.

### Final measurements (2026-11-20, MacBook Pro M1 Pro 16 GB; same metric for V1 and V2)
Reference: the five baseline pages (`reference.json`, unchanged) and five held-out pages (`reference_holdout.json`,
transcribed before any V2 tuning, never used for tuning). Both written by the development assistant, not confirmed by
the writer. Results JSON: `engine/tests/live/hw_eval_results_*_rescored.json`.

| | baseline V1 | baseline V2 | held-out V1 | held-out V2 |
|---|---|---|---|---|
| text CER (mean of pages) | 0.216 | **0.173** | 0.465 | **0.136** |
| WER (word-weighted) | 0.344 | **0.283** | 0.718 | **0.314** |
| formulas exact | 32 % | **36 %** | 19 % | **36 %** |
| formula symbol accuracy | 0.66 | **0.76** | 0.41 | **0.70** |
| wrong formulas flagged / wrong | 13 / 20 | 15 / 20 | 15 / 43 | 22 / 34 |
| wrong formulas **unflagged** | 7 | **5** | 28 | **12** |
| formulas omitted (not even inside a longer formula) | 0 of 31 | 1 of 31 ¹ | 2 of 53 | 1 of 53 |
| correct formulas flagged (review cost) | 7 | 6 | 5 | 8 |
| misread words carrying a marker | 13 of 100 | **29 of 91** | 17 of 146 | 9 of 49 |
| pages compiled | 5 / 5 | 5 / 5 | **3 / 5** | **5 / 5** |
| time per page | 3–7 min | 6–9 min | 1.5–7.5 min | 1–7 min |

¹ Test page: the main reader read nonsense for `F_{Anziehung} \sim q^+ \cdot n_e \cdot r^3`; it is marked with the
second reader's reading as alternative, which the metric does not count.

**Drawings, synthetic engineering set** (7 sketches with known content, `hw_drawing_results_v2_synthetic.json`):
all compile; 5 ok, 1 "prüfen", 1 flagged (V1: 1 / 2 / 4); geometric agreement F1 0.94; labels 22/26; arrow directions
10/12 (V1 9/12); semantically fully correct (labels + arrows + axes + curve orientation) 4/7; 30 s per drawing (V1 93 s).
Remaining errors: stress–strain axes without arrow heads and unread σ/ε, "l/2" read as "V/2", α in the triangle not
detected as a label (the triangle still counted "ok" — a known gap of the ok-rule).
**Drawings on the user's pages**: in the pipeline (final baseline run) 6 detected (V1: 7, one of them a row of symbols)
→ 2 as traced TikZ marked "prüfen" (number sets, agreement 88 %; one 16-09 graph), 4 kept as labelled originals ("manuell rekonstruieren", TikZ draft in the source).
On the five user crops evaluated separately: 0 ok, all flagged (geometric F1 0.06–0.51): photographed coloured-pencil
graphs on grid paper — pencil axes are as light as the grid.

**Personal profile — train/test split** (`hw_profile_build.py`): profile built only from the five baseline pages (110
regions read, 61 "confirmed" by a SIMULATED learner with the assistant's reference — not by the writer), evaluated on
the five held-out pages without vs with that profile. Maths improved (exact 36 % → 47 %, symbol accuracy 0.70 → 0.76),
text got worse (WER 0.31 → 0.40; mean CER 0.14 → 0.42): the reader copied an example's transcription ("y - Koordinate:")
into empty regions and skipped a line on the Religion page. Both causes were fixed afterwards (example echoes are
discarded; words only the second reader saw are inserted). Re-measured with the fixed code (2026-11-21; the "without"
arm is the final held-out run of 2026-11-20, whose code differs only by these two profile fixes — its repeat was stopped
at 20 % battery): formulas exact 36 % → **47 %**, symbol accuracy 0.70 → **0.76**, wrong formulas unflagged 12 → 12,
but correct formulas flagged 8 → 19 (more review), text CER 0.136 → 0.195, WER 0.31 → 0.35 — almost entirely the
Religion page (0.08 → 0.31): the examples are maths lines from maths pages and disturb reading a German text page.
Consequence (open item): choose examples by subject / page type. No real-world personalisation result exists: there are no
confirmations by the writer yet.

**Acceptance over HTTP** (`hw_acceptance.py`, V2 pipeline): 9/9 — import, processing (2 pages, 37 min on battery), .tex
+ .pdf, edit → recompile, broken edit keeps the last PDF with a German hint, corrections stored as confirmed samples,
next document read with the profile (2 samples, 2 examples), checksums of all 18 originals unchanged.

**Visual test (real clicks and typing, screen unlocked, user present).** Screens: overview, import (file dialog, live
progress), workspace (PDF + editor), editing + ⌘B, compile error, version restore, review with reasons, confirmation
("Stimmt" → sample in the profile), drawings, original pages, profile with correction history, dark mode, 1000 pt
window. Defects found and fixed: header metadata wrapped letter by letter; file name wrapped; layout overflowed at
1000 pt (sidebar pushed off-screen, tabs cut); page label wrapped; line numbers drawn over the editor header; no
feedback while a review item is applied (7–12 s); new document row half scrolled out of the list; editor opened at the
preamble; "1 Zeilen". Not fixed: drawing label list shows LaTeX source. Why screenshots failed in V1 (diagnosed):
the display slept and the session locked (`CGSSessionScreenIsLocked = true`) — window captures fail while locked; a
temporary `caffeinate -d -u` keeps the display awake during a test (no setting changed).

**Regression.** Engine tests 134 (125 + 9 new; all pass), Swift contract tests 15 (Swift Testing; 14 + 1 V2), bundle builds
(`build/ATLAS.app`, not installed). 17-step live workflow after V2: **17/17** (2019 s,
on battery, 2026-11-21; a first run on 2026-11-20 had fallen into a clamshell sleep and was discarded).

## 2026-11-21 — Profile example leakage: images off by default, leak detection, four-arm benchmark

**Finding.** Matching the profile's image examples to the line type (prose / formula) did not repair text: held-out
CER 0.136 → 0.552. The reader copied sentences of the example crops into unrelated pages ("Alle Kurven der Schar haben
in (0|0) ihren", "gibt es keine Extrempunkte" — from the training pages) and, on the Religion page, skipped a line
inside a large region. The image examples themselves are the problem, not their kind.

**Changes.** `hw.profile_mode` (personal.py): `text` (vocabulary, abbreviations, word corrections), `text_math`
(+ confirmed symbol corrections in the prompt, known confusions in the consensus check) — **default**, `text_math_img`
(+ confirmed formula crops as image examples, only when the second reading classes the line as a formula),
`legacy` (image examples on every line; previous code at tag `pre-profile-noimg`). `lines.leak_check` on every reading:
4-word phrases of a personal example not in the crop's second reading; phrases the second reader found in a
neighbouring region (±2) but not in this one; readings whose words the second reader cannot find (overlap < 25 %).
Example copy, or neighbour text + no overlap → the second reading is used, marked "zweite Lesung verwendet", the main
reading kept as alternative; any other signal → "prüfen". The second reader never sees the examples, so it is the
independent witness. Number runs ("0 0 0 3") are not phrases. `tests/live/hw_leak.py`: leakage metric = 4-word phrases
of the training pages in a held-out output that are not on that held-out page.

**Benchmark** (same five held-out pages, references unchanged; profile built from the five baseline pages only, by the
simulated learner; all arms with the final code incl. leak detection; `hw_eval_results_arm_*.json`):

| Arm | Text CER | WER | Formulas exact | Symbol acc. | Wrong formulas unflagged | Formula omitted / merged | Leaked phrases |
|---|---|---|---|---|---|---|---|
| A no profile | 0.136 | 0.314 | 36 % | 0.70 | 12 / 34 | 1 / 8 | 0 |
| B text facts | 0.129 | 0.302 | 36 % | 0.71 | 16 / 34 | 1 / 8 | 0 |
| **C text + maths corrections (default)** | **0.126** | 0.306 | 36 % | 0.70 | 15 / 34 | 1 / 9 | 0 |
| D C + formula images (formula lines only) | 0.137 | 0.302 | 49 % | 0.80 | 9 / 27 | 1 / 6 | 0 |
| D2 as D, examples shown as `\[ … \]` | 0.140 | 0.310 | 34 % | 0.66 | 16 / 35 | 1 / 10 | 0 |
| earlier: images on every line, matched by type | 0.552 | 0.433 | 49 % | 0.80 | 8 / 27 | – | 8 |

The detector fired 0 times in arms A–D2 (nothing to catch; no false alarms). Applied offline to the stored readings of
the leaking run it finds the one region that carries all 8 leaked phrases and would replace it with the second reading.
D2 was a format fix found by looking at D's held-out output (bare formulas escaped by the sanitizer); it made D worse
and was reverted — no further iteration against the held-out pages.

**Decision (measured).** Default `text_math` (C): best text CER (0.126, below the 0.136 baseline), no leakage, no images
in ordinary transcription; maths unchanged in exact/symbol accuracy, but 3 more wrong formulas unflagged than without a
profile (15 vs 12 of 34 — small numbers). `text_math_img` (D) has the clearly best formula results but text CER 0.1 pp
above the baseline (a maths page), and one presentation change swung it by 15 pp — not safe as a default on five pages;
kept selectable. **Acceptance criteria:** no image contamination in text recognition — met (default shows no images;
0 leaked phrases); text CER not above 13.6 % — met by C (12.6 %); maths improves without damaging text — **not met**
(only D improves maths, and it does not keep text CER); copied phrases detected — met offline on the leaking run, no live
occurrence in the final arms; no missing formulas — **not met** (1 omitted, 6–10 merged into neighbouring formulas, in
every arm); uncertain results reviewable — yes (all detector actions are review items with the alternative reading).
Still simulated confirmations only.


## Handwriting studio V3 (2026-11-22)

Reliability, formula preservation and verification; full report with all numbers in `docs/handwriting-v3.md`.
Baseline = tag `pre-v3`. Final V3 vs baseline on held-out pages (holdout / test): formulas exact 35.8 → 50.9 % and
40.0 → 54.0 %, symbol accuracy 0.70 → 0.77 / 0.69 → 0.85, formulas lost after recognition 7 → 2 / 4 → 0; text CER
0.136 → 0.178 / 0.140 → 0.160 (worse; Religion prose pages 0.10 → 0.25). First V3 run read every line alone: best
segmentation, worse text and formulas — changed to blocks of ≤ 3 lines (decided on dev). Two scoring defects fixed for all
runs (nested review notes counted as text/formulas). Hybrid formula pass: no gain, off. Personalisation: not measurable
(0 real corrections). Verifier: no false VERIFIED on 16 pages, but also never confirms a good page. Visual inspection of
the running app not done (screen locked during the session). Tests: engine 157, Swift 16.


## Handwriting studio V4 (2026-11-22)

Adaptive recognition, verification calibration, final evaluation on 10 unseen pages; report `docs/handwriting-v4.md`,
branch `v4`, frozen evaluation code tag `v4-eval-frozen`. Phase 1 (16 dev pages): prose needs paragraph context (V2
regions 0.112 prose-line CER vs V3 blocks 0.190), formulas are read best in small blocks. V4 reads prose paragraph groups
once more and keeps block readings for formulas; dev holdout CER 0.178 → 0.133 with V3's formulas. Iterations on dev
found and fixed: duplicates between paragraph and block units, arrows counted as maths, larger blocks (from a corrected
line count) costing formulas, silently skipped lines (re-read line by line), missing `amssymb` (every `\mathbb` line was
lost — also in V3), uncertainty placeholders leaking into LaTeX (also V3). Verification: region verdicts, calibrated
with substring-matched truth (dev precision 1.00, coverage 0.19). **Final, 10 unseen pages: V2 0.195 CER / 37.6 %
formulas exact, V3 0.239 / 33.3 %, V4 0.241 / 33.3 %; formulas lost 10 / 1 / 1; reading order 0.949 / 0.973 / 0.973;
region VERIFIED precision 0.75.** The dev gains did not generalise; the remaining gap to V2 is segmentation (frames,
sketched graphs). Two compile failures found by the final run (list in caption, heading wrapping a block) fixed after the
measurement. Visual inspection done in the running app (two report defects fixed). Sample folder was briefly emptied
outside the session during the run; restored by the user, renders verified identical. Tests: engine 181, Swift 16.


## Handwriting studio V5 (2026-11-23)

Segmentation first; report `docs/handwriting-v5.md`, branch `v5`, tag `v5-dev-frozen`. Root causes of the V3/V4
failures: (A) the reader crop painted whole rows of neighbouring regions white — a narrow frame-side region erased the
framed lines from their own crops (9 regions on 4 of 26 pages); (B) graphs were found only by the vision model, and
the text mask loses coloured curves and grid-aligned axes, so plots were cut into text lines. V5: crops never erase
their own region; page analysis (`structure.py`) finds frames (6/6 on dev labels) and graphs (≈ 0.5 recall by count,
precision 0.9) on the colour-preserving drawing mask; V2-style regions on the rest; frames set as boxes; stricter
region confirmation (no short lines, no printed text); page overlay in the app; reference kit for independent pages.
On 26 development pages (four dev runs, not independent): CER V2 0.166 / V3 0.193 / V4 0.188 / V5 0.167; formulas
exact 37 / 44 / 43 / 35 %; lost formulas 28 / 3 / 4 / 6; compiled 25 / 25 / 25 / 26; region confirmations 94 % correct.
Frame failure fixed (21-10 VK p2 0.377 → 0.067); sketched-graph pages worse than V2. Visual inspection with a real-click
correction done; import/processing not inspected. Sample PDFs vanished twice during runs (restored by the user;
evaluations now read through a verified mirror folder). Tests: engine 191, Swift 17.


## Handwriting studio V6 (2026-11-26)

Learning from verified corrections; report `docs/handwriting-v6.md`, branch `v6`. Reused the existing capture
(`hw_samples` from review actions) and profile; added: learning fields and version/usage logs (migration 9),
structure-preserving maths atoms and patterns (x2 / x^2 / x_2 distinct; greek, number sets, scripts, structures, changes
inside arguments), word patterns, a grid-free HOG descriptor, context-first retrieval with evidence rules (≥ 2 other
documents or visual ≥ 0.80; contradictions and ≤ 2 per document guarded; never the same document), applied readings stay
marked with the original as alternative, helped/hurt outcomes, per-example rollback, reclassification (formula ↔ text),
leave-one-document-out evaluation with regression count, Settings panel and review explanations. Measured: visual
retrieval on 73 real word crops 27 % top-1 (chance 3 %), TexTeller encoder no better → visual evidence secondary.
Effectiveness on real handwriting NOT ESTABLISHED (0 real corrections; user data not read). Fine-tuning investigated,
not possible with the current stack and data. Inspection found and fixed three panel/formula display defects.
Tests: engine 203, Swift 18.


## Handwriting studio V7 (2026-11-26)

Personal handwriting knowledge on top of V6; report `docs/handwriting-v7.md`, branch `v7`. Character dictionary
(`hw_char_examples`, migration 10) filled only when glyphs and verified characters match one to one; measured on
reference-labelled crops: certain boundaries in 5 of 73 words and 1 of 11 formula lines, cross-document character
retrieval 22 % top-1 (chance 8 %) vs words 27 % (chance 3 %) → characters are evidence only. Insertions/deletions with
both neighbours; confidence model (documents, visual, reader alternatives, dictionary votes, context, contradictions;
single-document evidence applied only with an independent agreeing source); learned items keep the original
recognition for later learning; A/B leave-one-document-out evaluation per category with snapshots; reading-order items
captured as "order". Diagram labels / formula boundaries: no capture path (documented). Real effect: NOT ESTABLISHED
(0 real corrections). Tests: engine 211, Swift 18; app inspected light/dark on synthetic UI data.


## V8 — Unified Notizbuch (2026-11-27)

One notebook for every document: the separate handwriting section is gone (handwritten documents are notes and open in
the studio inside the Notizbuch); import routes scans → V7 pipeline, text PDFs → notebook import, Markdown/text → notes.
Whole-document classification (Fach › Gebiet › Thema, further topics with pages, genre, measured confidence),
duplicate-free categories (aliases, variants, strict per-pair synonym check — never at subject level), rename / merge /
move / delete with memory, evidence-only relationships, global search, incremental continuous organisation, bulk
analyse → preview → apply → rollback, classification learning separate from handwriting learning. Migration 11/12
(additive, backup first). Live evaluation found a severe bug in run 1 (the model merged "Physik" into "Mathematik" via an
alias) — fixed and re-measured: subjects A 13/14, B real handwriting 15/17 (writer-labelled 9/11), C 12/12; search hit@3
8/8. Details: docs/notebook-v8.md. Tests: engine 241, Swift 20. Screenshots taken on run-1 data; screen locked for the
final ones.

## V8.1 — Classification reliability before organising real notes (2026-11-27)

Branch `v8.1` (from `v8-deployed`). Full report: [docs/notebook-v8.1.md](docs/notebook-v8.1.md). Driven by the V8 preview of
the user's real notebook (6 documents): 4 with incomplete recognition were all "hoch"; one Test.pdf read three times was
three documents; "Religion" beside "Theologie"; "Funktionsscharren" as a folder; 14 new folders for 6 documents.

- Recognition (A) and classification evidence (B) measured separately; fixed decision table with reasons per cause
  (`notebook/reliability.py`). Real notebook: 2 automatic (gut / corrected by the user), 2 suggestions (recognition
  eingeschränkt; one Physik/Chemie borderline named as such), 2 readings folded under #3; V8: 6 automatic.
- Duplicates from file hash, names, pages, PDF metadata, page hashes, text (`notebook/duplicates.py`, migration 13);
  version groups are proposals until confirmed; versions hidden, kept, restorable; never filed separately.
- Deterministic normalisation (`notebook/normalize.py`): subject families, vocabulary spelling correction (never
  inflections), contrast guard, sibling matching against existing and planned folders, topic folders only with evidence.
  Real notebook: 4/7 new folders (V8: 12/14), main folders and decisions identical in two runs, further topics not yet.
- Search: hub-corrected semantic similarity, bands (treats › mentions › meaning only), result kinds, title genre.
  Same P@1/MRR as V8 on both labelled sets; fewer irrelevant results above relevant ones on the real notebook.
- Fixed on the way: version upgrade skipped as "small change"; stale analyses would have been applied; deleting the shown
  reading orphaned versions; restore points did not cover version groups.
- Not visually inspected (window capture permission lost during the session).

## V8.1.3 — visual verification of the installed V8.1.2, UI fixes (2026-11-28)

Report: docs/notebook-v8.1.md §12, screenshots docs/screenshots/v8.1.3 (before/after, dark and light). Inspected with real
clicks on a copy of the real notebook (installed V8.1.2, then V8.1.3): dark mode, search, handwriting studio (regions),
import dialog + two test imports, assignment sheet. 15 defects fixed — wrong "nicht gelesen" regions for V2/V4 readings,
no region detail, search race, "erwähnt es" for one shared word, lost root sign in excerpts, indistinguishable readings
("#5 · Handschrift-Studio · 20. Nov. 2026 · weitere Lesung von #3"), "hohe Sicherheit" next to an open subject, bracket
plurals, "in 0 Sekunden", squeezed progress row, unexplained further-subject rows, stale list rows. Search on the real
notebook 13/13 P@1 (was 12/13), synthetic unchanged. Nothing applied to the notebook; not installed. Tests: engine 273,
Swift 21.

## V8.2 — organisation only with the user's approval (2026-11-28)

Report: docs/notebook-v8.2.md. Setting "Neue Dokumente automatisch einordnen" (default off, Einstellungen → Notizbuch and
"Notizbuch ordnen"); when on, only confident documents into existing folders. A suggestion never creates a folder; an
existing filing is never replaced by a new analysis (edit, reprocessing, worse recognition) — it becomes a change proposal
with before/after and reasons, approved or rejected per document. "Ordnung übernehmen" applies new documents only.
`taxonomy.create` refuses automatic folders outside an approval. Found on the way: approving could file a further reading;
a duplicate scan of one reading dropped the group's other evidence. Live on a copy of the real notebook 26/26 checks;
nothing changed in the real notebook; built, not installed.

## V8.2.1 — visual and interaction verification of V8.2 before installation (2026-11-28)

docs/notebook-v8.2.md §5, screenshots docs/screenshots/v8.2. Settings, organiser, change section, headers and approve /
reject controls inspected in light and dark mode on a copy; setting persistence, rejection, approval with restore point
and exact undo, bulk folder creation, suggestion folder refusal and further readings exercised on copies. Fixed: bulk vs
individual new folders shown separately (confirmation no longer over-promises), header button says "Ordner anlegen", a
rejection stands against an identical forced re-analysis, undo also removes the approval's tags and learning example,
pending badge count, organiser refresh after a decision, an analysis identical to the filing is a confirmation (real
notebook #2), preview robust to old analyses. Not installed; real notebook unchanged.
