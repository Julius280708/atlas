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
