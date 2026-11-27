# ATLAS — a personal university on your Mac

**ATLAS ist durchgehend deutschsprachig** (Oberfläche, Lernprogramme, Professor, Prüfungen, Berichte); gesucht wird
auf Deutsch und Englisch, Originaltitel bleiben unverändert.

ATLAS is a native macOS application for serious, self-directed study. It designs
curricula, finds and verifies real learning resources (with a focus on TUM, LMU and
the Bavarian universities), teaches through a local AI professor, turns handwritten
notes into structured documents and compilable LaTeX, examines you on what you
actually wrote, schedules revision with FSRS, and maps everything you learn into a
knowledge graph.

All AI inference runs locally through Ollama. There are no paid APIs, no OpenAI or
Anthropic calls, and no subscriptions. Notes, learning history and examination
results stay on your Mac.

---

## Installation

Requirements: Apple Silicon Mac, macOS 14 or later, Xcode 16+ (command-line tools are
enough for building), [Ollama](https://ollama.com), Python 3.12 or 3.13. A TeX
distribution (MacTeX or BasicTeX) is needed for LaTeX validation and PDF export.

```sh
# 1. Local models (≈7.2 GB download)
ollama pull qwen3.5:9b            # tutor, research, examiner, documents, handwriting (text + vision)
ollama pull qwen3-embedding:0.6b  # semantic search over your notes

# Optional: handwritten formula recognition (TexTeller 3.0, ≈1.26 GB, Apache-2.0)
#   Settings → Handwritten formula recognition → Download

# 2. Build the app (Swift front end + Python engine with its own environment)
./scripts/build_app.sh            # → build/ATLAS.app

# 3. Optional: install
./scripts/install.sh              # copies ATLAS.app to /Applications
```

Run from a development checkout without building a bundle:

```sh
cd engine && python3.13 -m venv .venv && .venv/bin/pip install -e '.[test]'
cd ../app && ../scripts/swift.sh build && ./.build/debug/ATLAS
```

> On this Mac the `swift` on `PATH` is a swiftly 6.1 toolchain that cannot build against the installed SDKs, and
> Xcode is no longer installed. `scripts/swift.sh` uses the Command Line Tools and works around their two defects
> (a stale PackageDescription interface that breaks every `Package.swift`, and the missing SwiftUI macro plugin for
> the macOS 27 SDK — it builds against the bundled macOS 26.5 SDK). No system files are changed.

Models can also be downloaded, loaded, unloaded and deleted from **Settings → Models**.

## Architecture

```
┌──────────────────────── ATLAS.app ────────────────────────┐
│ SwiftUI (native window, sidebar, toolbar, menus, drag &    │
│ drop, file panels). Academic text rendered by bundled,     │
│ offline KaTeX + marked in auto-sizing WebKit views.        │
│        │ HTTP on 127.0.0.1, random port + bearer token      │
│        ▼                                                    │
│ Python engine (FastAPI) — started/stopped by the app;      │
│ exits if the app dies.                                      │
│   learning/   curriculum · discovery · tutor · Feynman ·   │
│               daily discoveries · grounded module review    │
│   research/   OpenAlex · arXiv · Open Library · Google      │
│               Books · OpenStax · YouTube · TUMonline ·      │
│               OPEN vhb · Coursera/edX · web search ·        │
│               Wikipedia · PhET · ranking · reports          │
│   notebook/   import · Apple Vision + vision-model OCR ·    │
│               structure · LaTeX build/compile/repair ·      │
│               exports                                       │
│   handwriting/ pages · layout · reader (vision model with   │
│               token confidence + TexTeller) · personal     │
│               profile · TikZ · template · compiler         │
│   knowledge/  concepts · chunks + embeddings (FTS5 + RRF) · │
│               examinations · mastery · graph                │
│   srs/        FSRS-5                                        │
│   db.py       SQLite (WAL), migrations, backups, recovery   │
│ atlas-vision  Swift CLI: Apple Vision text recognition      │
└────────────────────────────────────────────────────────────┘
          │ Ollama (Metal)                │ public sources (search terms only)
```

**Storage.** `~/Library/Application Support/ATLAS/` — `atlas.db` (SQLite with
versioned migrations), `notebook/` (page images, compiled PDFs), `library/`,
`backups/` (daily, newest 14 kept), `cache/` (HTTP cache), `logs/`. The database is
integrity-checked on every start; a corrupt file is quarantined and the newest valid
backup is restored automatically.

**Offline vs online.** Everything you already have works offline: your programmes,
modules, notes, LaTeX, examinations, revision, the graph and the AI professor. The
internet is needed only for finding new resources, research reports, discovery
verification, and the TUM catalogue sync. Requests to public sources contain search
terms only, never your notes. The only time your content leaves the Mac is when you
explicitly choose **Open in Overleaf**.

## AI models

Selection was made in November 2026 for a 16 GB M1 Pro with ~16 GB free disk:

| Role | Model | Why |
|---|---|---|
| Tutor, research, examiner, documents | `qwen3.5:9b` (Q4, 6.6 GB) | Best reasoning/German/English/structured-JSON quality that fits 16 GB; image input |
| Handwriting & vision | `qwen3.5:9b` | One model for text and vision avoids swapping two ~6 GB models through 16 GB RAM |
| Handwritten formulas (second reader) | TexTeller 3.0 (in-process, ~300 M parameters) | Independent check of every displayed equation in the handwriting studio |
| Embeddings | `qwen3-embedding:0.6b` | Multilingual (German + English), small |

Measured on this Mac: ~13 tokens/s, 7 s cold load, 5.3–5.7 GB GPU memory at 8k context.
Each role has its own model, temperature, context length and "extended reasoning"
switch (Settings → Model roles). Models unload after 10 minutes idle. Interactive
requests (tutor replies, grading you are waiting for) are scheduled ahead of
background generation.

Alternatives offered in Settings: `gemma4:12b` (excellent explanations, tight on 16 GB),
`qwen3.5:4b` (faster, weaker), `qwen3-vl:8b` (specialised vision), `deepseek-r1:8b`.

## Using ATLAS

- **Home** — "What would you like to understand?" accepts natural language: a subject
  creates a programme, "surprise me" goes to Discover, a question opens the professor.
  Below: continue learning, progress, today's discoveries, scheduled revision.
- **Discover** — 17 fields, search, or "surprise me". Suggestions avoid topics you have
  seen or studied, rotate across fields, and each is verified against a real Wikipedia
  article (the verified article is the starting resource).
- **My Learning** — programmes at foundation, intermediate or advanced depth. Every
  module has objectives, prerequisites, concepts (with your mastery), reading
  assignments, verified resources, exercises, applications, comprehension checks and a
  revision schedule. Take a **placement test** to skip what you know; press
  **I'm struggling** for extra explanations and graded exercises; extend a programme
  to a deeper level. Modules are checked against reference sources after writing; German
  programmes also get a terminology check (IATE, Wikidata, TUM catalogue, DWDS, German Wikipedia,
  OpenAlex), shown per module with sources (see Limitations).
- **Resources** — books (verified in Open Library / Google Books; free versions only
  from legitimate sources), YouTube lecture series and explanations (verified via
  oEmbed), TUM courses (official TUMonline catalogue: lecturer, chair, semester,
  description, recommended literature), LMU/TUM MOOCs, OPEN vhb courses, lecture notes
  and public lectures on TUM/LMU/HM/UniBw sites, OpenAlex/arXiv publications (peer
  review status from the publication record, preprints labelled), PhET and other
  simulations. Access is labelled precisely: open material, public lecture, MOOC, free
  with registration, or **enrolment required**. Ranking signals are shown and never
  presented as an academic evaluation.
- **AI Professor** — contextual tutoring (knows your curriculum, mastery, recorded
  misconceptions and relevant passages of your notes) with one-click *simpler, more
  advanced, derivation, example, connect, why it matters, test me*. **Feynman
  exercise**: explain a concept; ATLAS scores accuracy, completeness, understanding and
  logic, names errors, misconceptions, missing connections and unexplained jargon, and
  asks follow-up questions.
- **Notebook** — import photos, scans and PDFs (drag and drop, multi-page), or write in
  Markdown with `$…$` maths. Pages are read by Apple Vision and the local vision model.
  Every handwritten equation is cropped and read again by **TexTeller 3.0** (dedicated
  formula recogniser, local) and independently by the vision model; the crop is kept.
  Each equation gets a status — *readers agree*, *uncertain* or *correction required* —
  and only **you** can mark it *confirmed*: click an equation in the page review to see
  your handwriting beside editable LaTeX with live rendering and every reading, then
  confirm or correct it. Nothing is presented as verified by the machine. The structured document keeps **original notes**,
  **AI clarifications** (opt-in) and **verified corrections** (cited, opt-in) visibly
  separate. LaTeX: copy, `.tex`, ZIP project (with images), PDF, or Open in Overleaf.
  Every build is compiled locally; failing blocks are repaired or preserved verbatim
  so the exported source always compiles.
- **Examinations** — quick, chapter, subject, university-level, difficult, revision and
  placement. Questions come with the note page or module they are based on;
  ungroundable questions are discarded. Grading scores accuracy, completeness,
  reasoning, understanding and application separately, records misconceptions, and
  compares your stated confidence with your results. **Practise weak areas** generates
  targeted exercises.
- **Revision** — FSRS-5 spaced repetition for every concept; ratings and examination
  results both update the schedule. Recall cards with keyboard shortcuts (Space to
  reveal, 1–4 to rate).
- **Knowledge Graph** — subjects, programmes, concepts (coloured by mastery), notes and
  resources, with model-suggested cross-subject links (e.g. linear algebra ↔ quantum
  mechanics) drawn separately. Click any node to inspect it.
- **Entdecken (Discover)** — relevance-ranked subject recommendations. A query is expanded into German and English
  terms; candidate subjects are judged on named criteria (direct relevance, conceptual relationship, academic
  relevance, learning value, difficulty) together with a measured semantic similarity, and every recommendation is
  checked against a real university course (TUM catalogue, MIT OpenCourseWare/MITx) or an established textbook —
  not Wikipedia. Shown as *Sehr hohe Relevanz*, *Hohe Relevanz* and (collapsed) *Ergänzende Themen*, each with the
  reason, the verified sources and the AI explanation labelled as such.
- **Notizbuch (V8, one notebook for everything)** — handwritten notes (scans, photos, PDFs), typed and printed PDFs,
  Markdown and text files, notes written in ATLAS and saved research reports live in one place. Import routes each
  file automatically: handwriting → the handwriting studio below (its document *is* the notebook entry and opens inside
  the Notizbuch), PDFs with a text layer → page-aware text import, Markdown/text → a note with the original Markdown.
  ATLAS reads the **whole** document (every page; existing recognition results are reused, never re-run), and files it
  as Fach › Gebiet › Thema with further topics (with the pages they cover), the kind of document (explanation, theory,
  exercises, worked solution, formula sheet, summary, reference, personal note) and a measured confidence: high →
  filed, medium → suggestion, low → *Zu überprüfen*. Categories are created only when no existing one fits (aliases,
  spelling variants and the local model's synonym check prevent near-duplicates); rename / merge / move / delete keep
  every document and are remembered. Relationships (same concept with quotes, theory ↔ exercises, summary of,
  continuation, shared formula, prerequisite) are created only with stored evidence. One search covers titles, text,
  PDF text, handwriting, formulas, categories and concepts, understands questions ("Wo habe ich über … geschrieben?",
  "alle Übungen zu …") and shows subject, topic, excerpt and page. *Notizbuch ordnen* analyses existing documents,
  shows a preview, applies it after a restore point and can roll back. Your own assignments always win and teach the
  classification (kept apart from handwriting learning). Details and measurements: docs/notebook-v8.md; V8.1 (recognition-aware filing decisions, duplicate readings as versions, deterministic category normalisation, search result kinds): docs/notebook-v8.1.md.
- **Library** — everything found plus what you add (links, DOIs, PDFs): collections,
  tags, favourites, reading status, annotations.
- **Library → Recherche (Research 2.0)** — finds the *best* resources for learning a subject: scientific books and
  documents (only from the two libraries below), university lectures and course material (TUM, LMU, HM, OPEN vhb,
  MIT OpenCourseWare, lecture notes of ETH, Cambridge, Oxford, Stanford, Harvard), complete online courses (MITx,
  LMU/TUM MOOCs), lecture recordings and educational video series (YouTube, German and English), and supplementary
  material (PhET simulations, OpenStax). Every resource is judged on relevance, quality, depth, teaching quality,
  difficulty, completeness, accessibility, language and practical value (categories, not invented numbers); the
  report ends with *Wenn ich dieses Thema wirklich verstehen möchte …* — 3–5 resources chosen from what was actually
  found. **Lernprogramm aus Recherche erstellen** turns a report into a programme whose modules use those resources.
  Academic literature comes from exactly two institutions, the
  **LMU University Library** and the **Bayerische Staatsbibliothek**:

  | Institution | Interface used | What it provides |
  |---|---|---|
  | UB der LMU München | B3Kat SRU (Bavarian Library Network union catalogue), records held by LMU (holding codes DE-19, DE-19-…) | books, e-books, journals, LMU theses; free full-text links marked "kostenfrei" |
  | Bayerische Staatsbibliothek | OPACplus (Primo) local catalogue, incl. its Open Access filter, delivery service and BSB link resolver | books, e-books, journals; location of open-access titles |
  | Bayerische Staatsbibliothek | Münchener DigitalisierungsZentrum (digitale-sammlungen.de) search + IIIF/hOCR | digitised BSB holdings with OCR full text, page by page |

  No OpenAlex, Crossref, arXiv, web search or Wikipedia in this feature. ATLAS reads
  only full texts that are openly accessible (MDZ scans, open-access documents linked
  from the catalogue record), checks robots.txt, never logs in or bypasses access
  controls, and keeps a 3–5 s gap between catalogue requests. The LMU OPAC itself
  (opac.ub.lmu.de) refuses API access and disallows automated search in robots.txt, so
  ATLAS uses the union catalogue for LMU and only *links* to the OPAC. Reports contain:
  research question, executive summary, main findings, thematic analysis, comparison of
  positions, verified quotations with page or scan numbers, limitations, bibliography
  (documents read — with institution, catalogue record, document location, pages read
  — and, separately, catalogue entries that were restricted, print-only or not read)
  and a search log. Every stage is shown while it runs; failed reports keep everything
  found, show the cause and stage, and can be retried.

Keyboard: ⌘1–⌘9 sections, ⌘N new note, ⇧⌘I import notes, ⇧⌘K ask the professor,
⇧⌘R start revision, ⌘, settings.

## Handwritten notes → LaTeX studio

Part of the **Notizbuch** since V8 (there is no separate section any more): importing handwriting into the notebook
runs this studio, and a handwritten document opens here inside the notebook. Turns handwritten university notes into a
genuine LaTeX document with TikZ figures and a compiled PDF. Markdown is not used anywhere in this workflow.

**Workflow.** *Importieren* in the Notizbuch (PDF scans or photos, several images become pages of one document).
Processing runs in the
background with live progress (page *n* of *m*, line *n* of *m*, figure *n* of *m*):

1. **drawings** are found (vision model as a hint) and their area is taken from the ink itself — the
   strokes of the sketch plus its labels; writing beside a sketch stays text;
2. every written **line/block** becomes a region with an ID and page coordinates; empty grid areas and page
   edges are recognised and skipped;
3. every region is read by **two independent local readers**: qwen3-vl:8b-instruct (main reader, token
   confidence) and qwen3.5:9b (second reader); the models run one after the other, never together;
4. **consensus**: where the readers disagree, the passage is marked with the other reading as alternative
   (`\unsicher[…]{…}`, `\pruefen{Leser uneinig: „t“ oder „+“?}`); formulas whose arithmetic does not hold or whose
   brackets do not close are marked even if both agree, as are formulas with a symbol you have corrected
   repeatedly (both readers can make the same mistake on your handwriting); formula-only lines are read a third
   time by TexTeller;
5. **completeness**: no line disappears silently — a line only the second reader could read, or a formula only it
   found, is inserted and marked; a line nobody could read is shown as a labelled crop of the original
   (*nicht gelesen – bitte abtippen*); the header shows how many lines were read;
6. **drawings → TikZ**: the strokes are traced (lines, curves, arrows with their heads, axes and ticks, circles,
   boxes, colours), labels are read one by one, and an editable TikZ picture is generated (grouped and commented:
   axes, curves, labels …); it is compiled and compared geometrically with the original. Below the thresholds it is
   marked *rekonstruiert, prüfen* or — if unreliable — the original stays as a clearly labelled reference
   (*manuell rekonstruieren*) and the TikZ draft is kept in the source as a comment;
7. the document is assembled in one template (KOMA-Script, Libertinus, numbered figures, headers and footers,
   clickable references) and compiled with latexmk; compiler errors are mapped to the line that caused them and
   repaired (maths put into math mode, undefined commands unwrapped) or isolated.

The V1 strip reading (one reader + TexTeller) is still selectable: `POST /hw/settings {"reading": "strips"}`.

**V3 reliability layer** (details and measurements: `docs/handwriting-v3.md`). Lines are found one by one (character-height
line model, margin sketches and page-edge shadows kept out, columns) and read in blocks of up to three lines. Every formula
any reader finds is tracked in a ledger (`<region>-f<k>`: reconstructed / uncertain / unresolved / missing) — a formula
lost after recognition is restored and marked. Each document gets a verification report (header badge): text per region
found in the PDF, formula ledger, drawings, segmentation, LaTeX warnings → *VERIFIED*, *NEEDS REVIEW*, *UNRELIABLE* or
*FAILED*; compiling alone never counts as converted. Measured on 11 held-out pages: formulas exactly right 36–40 % → 51–54 %,
but text on prose pages is worse than before (Religion CER 0.10 → 0.25). `POST /hw/settings {"segmentation": "v2"}`
restores the previous segmentation (`v3-lines` = every line alone); `{"formula_pass": true}` enables the extra formula
reading (measured: no gain, off by default).

**V4 adaptive recognition** (details: `docs/handwriting-v4.md`). Prose paragraphs (consecutive blocks without formulas) are
read once more as a whole and supply the words; formulas keep the block reading; blocks read too short or by a looping
reader are re-read line by line; the second reader's line order corrects reordered lines. Each region gets a verdict in
the report ("Bereiche: x von y bestätigt"), with the unconfirmed regions listed. `POST /hw/settings {"recognition":
"blocks"}` restores V3. **Measured on 10 unseen pages: V4 ≈ V3 (text CER 0.241 vs 0.239, formulas 33 % exact both);
V2 reads text (0.195) and formulas (37.6 %) better there, V3/V4 lose fewer formulas (1 vs 10) and keep reading order.**
Region "bestätigt" was right in 9 of 12 cases on those pages — a signal, not a guarantee.

**V5 segmentation first** (default `hw.segmentation = v5`; details: `docs/handwriting-v5.md`). Each page is analysed
before any text is read: hand-drawn frames (containers — their content stays text and is set in a box) and sketched
graphs (kept together as one drawing) are found from the ink; the remaining writing is cut into V2-style regions; the
V3/V4 formula ledger, review items and verification stay. "Originalseiten" shows what was found (regions by kind and
verdict, frames, drawings). Measured on the 26 development pages (not independent): text CER 0.167 (V2 0.166, V3 0.193),
formulas exactly right 35 % (V3 44 %), 26/26 compiled; the framed-theorem failure is fixed, pages with sketched graphs are
still weak. New pages with transcriptions checked by the writer are needed for an independent comparison
(`engine/tests/live/hw_reference_kit.py`).

**V6 learning from corrections** (details: `docs/handwriting-v6.md`). Every correction saved in the review ("Stimmt",
"Korrigieren", "Typ → Formel/Text") is stored with the original crop as a verified example; ATLAS extracts what changed
(words; for maths structure-preserving patterns such as v → ν, x2 → x², R → ℝ) and a visual descriptor of the
handwriting. On later documents, uncertain readings are checked against examples from *other* documents: applied (still
marked for review) when two documents agree or the handwriting is visually almost identical, otherwise offered as an
alternative. Settings → "Lernen aus Korrekturen" shows what was learned, where it was used, and its measured
effectiveness — reported as "nicht belegt" until 6 real corrections from 2 documents exist. Retrieval, not fine-tuning:
no model weights change.

**V7 personal handwriting knowledge** (details: `docs/handwriting-v7.md`). A personal dictionary of single characters and
maths symbols is built from verified corrections — only where the characters' boundaries are certain (for joined
handwriting that is rare; such words stay word-level). Missing or extra maths symbols are learned with their neighbours.
A learned reading is applied on one document's evidence only when an independent source agrees (the reader's own
alternative or the dictionary); otherwise two documents are needed. Settings shows words, characters, harmful reuses and
— once 6 corrections from 2 documents exist — the measured effect "ohne → mit Lernen" over time.

**Files.** `~/Library/Application Support/ATLAS/handwritten/<nr>-<name>/<name>.tex` and `<name>.pdf`,
plus `source/` (copies of the imported files — originals are never modified), `pages/`, `figures/`
(original crop, scene JSON, every TikZ rendering), `review/` (crops of uncertain passages),
`history/` (every earlier version of the source) and `recognition.json` (what the readers saw).

**Workspace.** *Dokument*: PDF on the left (page navigation, zoom), LaTeX source on the right
(syntax highlighting, line numbers, error markers; ⌘B or *Übersetzen* saves and recompiles). Edits
are saved automatically and survive switching documents; a failed compilation shows the errors with
line numbers and hints and keeps the last good PDF. *Prüfen*: every uncertain word or formula with
the crop from your handwriting — *Stimmt*, *Korrigieren* or *Markierung entfernen*. *Zeichnungen*:
original and TikZ reconstruction side by side, *Neu rekonstruieren*. *Originalseiten*: the scans.
`\atlasreviewfalse` in the preamble prints a version without review markers.

**Personal handwriting profile** (*Handschrift-Profil*). Only examples you confirm count. Sources:
corrections and confirmations in *Prüfen*, and lines prepared from a folder of your notes
(*Beispielordner* → *Analysieren* → *Zeilen zur Bestätigung vorbereiten*, then confirm or correct
each line). The profile is used at recognition time as *facts*, not as images: your confirmed vocabulary and
abbreviations decide between the model's own alternatives for an uncertain word, known misreadings ("kontroll" →
"konkret") are applied to uncertain readings, confirmed symbol corrections go into the reader prompt, and a symbol you
corrected at least twice (e.g. your "t" read as "+") marks every formula containing it for checking. Confirmed crops
are **not** shown to the reader by default (setting `hw.profile_mode`: `text_math`, default · `text` · `text_math_img`
= formula crops as image examples, only for isolated formula lines · `legacy` = image examples on every line, the
behaviour up to tag `pre-profile-noimg`). Measured reason: with image examples the reader copied sentences of the
examples into unrelated pages. Every reading is checked for such copies (phrases from an example, text of a
neighbouring line, text the second reader cannot find in the crop); clear cases use the second reading, all are marked
for review. Every correction keeps the crop, the machine reading, your version, the context line and why the passage
was flagged (*Verlauf deiner Korrekturen*). This is personalisation, not training: no model weights are changed.
*Wirkung messen* reads confirmed lines with and without the profile (held out) and reports
character and word error rates.

## Handwriting studio — measured results (V2, 2026-11-20, M1 Pro 16 GB)

Readers: qwen3-vl:8b-instruct (main) + qwen3.5:9b (second) + TexTeller 3.0 (formula lines). Reference: 5 baseline pages
and 5 held-out pages of the user's notes (held-out pages transcribed before tuning and never used for it), written by
the development assistant — not confirmed by the writer. V1 and V2 outputs scored with the same metric
(`tests/live/hw_rescore.py`); details in DEVELOPMENT_LOG.

| | baseline V1 → V2 | held-out V1 → V2 |
|---|---|---|
| Text character error rate | 0.22 → 0.17 | 0.47 → 0.14 |
| Word error rate | 0.34 → 0.28 | 0.72 → 0.31 |
| Formulas exactly right | 32 % → 36 % | 19 % → 36 % |
| Formula symbol accuracy | 0.66 → 0.76 | 0.41 → 0.70 |
| Wrong formulas left unflagged | 7 → 5 | 28 → 12 |
| Formulas omitted | 0 → 1 (marked, alternative shown) | 2 → 1 |
| Pages compiled | 5/5 → 5/5 | 3/5 → 5/5 |
| Drawings (7 synthetic sketches) | 1 ok / 2 prüfen / 4 flagged → 5 / 1 / 1; arrows 9 → 10 of 12 | |
| Drawings (user's photographed pencil graphs) | 0 reconstructed → 2 traced TikZ "prüfen", rest labelled originals | |
| Time per page | 3–7 min → 1–9 min | |
| Acceptance workflow over HTTP | 9/9 | |
| 17-step live workflow (whole app) | 17/17 | |

Targets not reached: ordinary German text CER < 10 % (Religion pages 0.06–0.08 reach it, maths pages do not), WER < 15 %.

## Testing

```sh
cd engine && .venv/bin/python -m pytest                    # 74 unit/integration tests (offline, fake model)
scripts/swift.sh test                                       # Swift contract tests (Swift Testing): screens decode real engine JSON
scripts/ui_smoke.sh light && scripts/ui_smoke.sh dark       # renders Notebook, Examinations, Revision, Graph, Library,
                                                            # Research and the offline state; asserts on-screen text by OCR
cd engine
.venv/bin/python -u tests/live/e2e_workflow.py              # the 17-step workflow with the real model + internet
.venv/bin/python -u tests/live/bench_math.py                # handwritten maths benchmark (200 MathWriting expressions)
.venv/bin/python -u tests/live/bench_texteller.py           # old pipeline vs TexTeller: 68 new + 200 MathWriting expressions
.venv/bin/python -u tests/live/library_research_live.py     # Library Research against LMU + BSB, 7 topics, integrity checks
.venv/bin/python -u tests/live/research_reliability_live.py # library/internet/Ollama outages, restart, window close, retry
.venv/bin/python -u tests/live/bench_perf.py                # performance on this machine
.venv/bin/python -u tests/live/offline_check.py             # internet blocked, local AI available
.venv/bin/python -u tests/live/reliability_live.py <data>   # engine killed mid-curriculum; window closed mid-work
```

UI inspection never takes focus: `scripts/ui_inspect.sh` runs ATLAS in the background
(`ATLAS_INSPECT=1`), navigates it by notification and captures the window by ID.

## Testing results (2026-11-18, MacBook Pro M1 Pro 16 GB, qwen3.5:9b)

See `DEVELOPMENT_LOG.md` for full tables.

- 17-step workflow with the real model and internet: 17/17 in three consecutive runs with ATLAS 2.0 (1203 s,
  1356 s, 1385 s; 2026-11-19), including the bilingual book search.
- Visual inspection of all ten screens in light and dark (by eye) and ui_smoke.sh 8/8 light, 8/8 dark (2026-11-19).
- Discover: 8 queries, 2–9 verified suggestions each, grouped into Direkte Treffer / Fachlich verwandte Themen /
  Sinnvolle Voraussetzungen / Ergänzende Themen with a fact-based reason per item.
- Note organisation: 10 difficult documents (handwriting, scan without text layer, English, ambiguous terms,
  fragments, duplicate) — all filed correctly or, for the one-line note, left unassigned.
- Handwritten maths, 68 new expressions: TexTeller 10 % exact / symbol 0.76 / structure 46 % / 1.0 s per expression;
  previous pipeline (vision model) 9 % / 0.61 / 35 % / 4.0 s.
- Library Research, live: 7 of 7 topics completed from LMU + BSB only; all integrity checks passed; 7 of 7
  outage/restart/retry scenarios passed.
- Live reliability: engine killed mid-curriculum resumed on restart; window closed mid-exam finished the work.
- Visual smoke test: 8/8 screens in light and 8/8 in dark (re-run with the German interface on 2026-11-19).
- ATLAS 2.0 (2026-11-19, live): Discover — 6/6 queries German, every recommendation verified against a real course or
  textbook, no Wikipedia; Research 2.0 — 5/5 topics completed with books, lectures, online courses, videos and a
  recommendation, programme from research with resources attached to 6 of 7 modules; note organisation — 6/6
  documents filed in the expected subject after fixes, duplicate detected, manual reassignment kept across restart.
- Visual inspection: all ten screens inspected in the running app, light and dark, empty and populated,
  minimum window size, offline and engine-failure states; defects found are listed in the log and fixed.
- Handwritten maths (200 real expressions): qwen3.5:9b 26 % exact, symbol accuracy 0.78, structure 0.68;
  Pix2Text MFR 12 % / 0.70 / 0.61; gemma3:4b 6.5 % / 0.56 / 0.38. Matrices: 0 % exact for every reader.
  When qwen3.5 and Pix2Text agree (12.5 % of expressions) the reading is exactly right 64 % of the time.
- Performance: generation 16 tok/s, prompt 160–170 tok/s, model 6.0 GB GPU memory, cold load 3 s;
  curriculum outline 27 s, first module 81 s; handwritten page 53 s; 12-page PDF 42 s; LaTeX 2.5 s;
  tutor first token 0.7 s idle, 11 s while background generation runs.

## Limitations (measured, not assumed)

### Handwriting studio (measured)
- **Recognition is not reliable enough to skip the review.** Text is mostly right on clear pages (CER 0.08 on the
  German text page) but maths pages reach CER 0.12–0.40; about a third of formulas are exactly right. The
  studio therefore flags generously: every displayed formula must be confirmed by a second reader.
- **Shared confusions are invisible to the cross-check**: the writer's "t" is read as "+" and "1" as 4/a/5 by
  *both* readers. Only confirmed corrections in the profile address this (≥ 2 corrections of a symbol → every
  formula with it is flagged).
- **Drawings**: qwen3.5:9b describes hand-drawn graphs and engineering sketches only roughly (slopes, curve shapes,
  arrow directions are often wrong); most drawings end up as marked excerpts of the original rather than TikZ.
  Detection boxes are imprecise (the model's grounding) and can cover a neighbouring text line; that text is
  recovered only when the drawing analysis reports it.
- **Personalisation, not training**: no model weights are changed. Fine-tuning qwen3.5:9b is not feasible on
  16 GB; TexTeller fine-tuning needs a few hundred confirmed equations of this writer (`training.finetune_status`),
  and the dataset folder contains no transcriptions. The measured profile gain is from simulated confirmations.
- **Visual inspection of the new screens was not possible** (the display was asleep the whole session); the
  screens are covered by Swift contract tests against real engine JSON and by the HTTP acceptance workflow only.

- **Memory on 16 GB.** The 9B model needs 6.6 GB; with other large applications open the Mac swaps and long jobs
  slow down sharply (one research step took 90 min under such load). Close other large apps for research reports.
- **Discover** shows only verified suggestions; for narrow physics topics (Quantenmechanik: 2) chapter-level
  subjects are rarely named in course titles and the MIT catalogue descriptions are short, so recall stays low. A few
  loosely fitting sources still pass the model's check. One query took up to 5.5 minutes.
- **Research coverage** is good for economics (MIT, TUM economics courses) and philosophy, weaker for broad history
  (the main text tends to be a specialised study) and weakest for law (German law; reachable course sources are
  mostly American). Exercise collections are often missing outside the sciences — the report says so. Open Yale
  Courses refuses automated clients and LMU's LSF is only reachable inside the Munich network; neither is worked
  around.
- **Note classification** is tested on 16 generated documents (6 simple, 10 difficult); real notes may be messier.
  Secondary subjects are sometimes questionable ("Mathematik › Algebra" for lecture fragments with one formula).
- **TexTeller** keeps about 350 MB of the engine resident after unloading.
- **Not inspected:** the separate module window (capture failed).

- **Handwritten mathematics is still the weakest part.** On 68 newly composed handwritten expressions TexTeller
  3.0 reads 10 % exactly (symbol accuracy 0.76, structure 46 %); the vision model 9 % (0.61). No reader got a
  matrix, multi-line expression or mixed text/maths line exactly right (TexTeller's matrix symbol accuracy 0.63 vs
  0.08 for the vision model, so corrections are much smaller). Expect to correct most equations; the review sheet
  shows your handwriting next to the LaTeX. TexTeller's public weights were trained on MathWriting's test data,
  so its 57 % on that set is not a fair figure (see DEVELOPMENT_LOG).
- **TexTeller memory**: ≈1.8 GB while loaded (on top of the 6 GB vision model during note import); it is unloaded
  after 5 idle minutes or with Settings → Free Memory.
- **Handwritten text** is read well (≈87–97 % of words in German and English test pages), but the test pages
  use handwriting fonts, so real handwriting will do worse.
- **German content quality.** The 9B model writes fluent German with occasional wrong technical terms.
  Terminology is checked against IATE, Wikidata, the TUM catalogue, the DWDS corpus, German Wikipedia and
  German academic titles; only well-supported corrections are applied, the rest are shown. The check
  cannot catch factual errors expressed in correct words (e.g. a wrong treaty name built from valid words).
- **Single model, one request at a time.** Background generation and interactive questions share the model;
  a question asked during background work waits for the request in flight (≈11 s measured).
- **Memory.** qwen3.5:9b uses 6 GB; with other apps open, free memory dropped to 10 % during tests.
  Models unload after 10 minutes idle.
- **Ollama runner hangs** were observed once; ATLAS now detects stalls and retries, but cannot restart
  Ollama for you if it keeps hanging (quit and reopen Ollama).
- **LMU course catalogue (LSF)** answers only inside the Munich Scientific Network; LMU coverage comes from
  LMU websites and LMU's official MOOCs.
- **Web search** engines throttle automated use; university web results can be thin when throttled
  (structured sources — TUMonline, OPEN vhb, MOOC catalogues — are unaffected).
- **Library Research reads only what is openly accessible.** In the seven live tests, 6–16 of 63–102 relevant
  catalogue entries per topic had open full text; most modern literature is licensed (LMU/BSB login) or print-only
  and is listed, never read. Open full texts are mostly BSB digitisations before ~1950, so reports lean historical.
  Some open-access hosts (DOAB, OAPEN) refuse automated access from this network; such titles are linked for you.
  Same-word false friends can slip through (a 1775 Masonic "Grundgesetz" was once used for constitutional history).
- **LMU coverage** comes from the Bavarian union catalogue (B3Kat) records that list LMU holdings; the LMU OPAC
  itself disallows automated search. LMU's licensed e-resources and article-level discovery are not searched.
- **Catalogue request limits**: the B3Kat server temporarily refused this client after ~15 rapid requests; ATLAS
  now spaces requests 3–5 s and caches for 7 days, so a report spends 1–2 minutes on catalogue requests.
- **Terminology corrections** are applied only to single terms; phrases get a suggestion, never an automatic
  rewrite. When IATE or Wikidata cannot be reached the verdict says so.
- **Overleaf** export sends the LaTeX source only; use the ZIP project when a note contains page images.
