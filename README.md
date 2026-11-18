# ATLAS — a personal university on your Mac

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

# 2. Build the app (Swift front end + Python engine with its own environment)
./scripts/build_app.sh            # → build/ATLAS.app

# 3. Optional: install
./scripts/install.sh              # copies ATLAS.app to /Applications
```

Run from a development checkout without building a bundle:

```sh
cd engine && python3.13 -m venv .venv && .venv/bin/pip install -e '.[test]'
cd ../app && env -u TOOLCHAINS xcrun swift build && ./.build/debug/ATLAS
```

> On this Mac the `swift` on `PATH` is a swiftly 6.1 toolchain that cannot build against
> the macOS 26 SDK; the scripts call Xcode's toolchain through `xcrun`.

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
  to a deeper level. Modules are checked against reference sources after writing (see
  Limitations).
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
  Markdown with `$…$` maths. Pages are read by Apple Vision and the local vision model;
  every handwritten equation gets a second, enlarged reading; disagreements and
  uncertain words are flagged for correction in the page review (original image beside
  the editable transcription). The structured document keeps **original notes**,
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
- **Library** — everything found plus what you add (links, DOIs, PDFs): collections,
  tags, favourites, reading status, annotations. **Research** tab: ask a question;
  ATLAS retrieves and reads sources, extracts quotes, and writes a report that cites
  only what it read (invalid citations are removed and counted).

Keyboard: ⌘1–⌘9 sections, ⌘N new note, ⇧⌘I import notes, ⇧⌘K ask the professor,
⇧⌘R start revision, ⌘, settings.

## Testing

```sh
cd engine && .venv/bin/python -m pytest          # unit/integration tests (offline, fake model)
.venv/bin/python -u tests/live/e2e_workflow.py   # full 17-step workflow with the real model + internet
.venv/bin/python -u tests/live/run_handwriting.py expr   # handwritten-maths benchmark
.venv/bin/python tests/data/make_testdocs.py     # regenerate realistic test documents
```

Test documents: notebook pages in German and English built from real human handwriting
(Google's MathWriting dataset, test split, CC BY-NC-SA 4.0, used for evaluation only),
a scanned PDF without a text layer, and a 12-page typed PDF.

See **Testing results** below and `DEVELOPMENT_LOG.md` for details.

## Testing results (2026-11-18, M1 Pro, qwen3.5:9b)

- End-to-end workflow (17 steps, real model + internet): **17/17 passed** — details in `DEVELOPMENT_LOG.md`.
- Offline operation: passed. Model switching: passed. Unit/integration tests: 39 passed.
- Handwritten maths: 27 % exact, mean CER 0.24 on 30 real handwritten expressions.
- Typical timings: roadmap usable in ~2 min (full curriculum 8–14 min in background),
  resource search 4–10 min, 2-page handwritten import ~2 min, tutor answer 10–70 s.

## Limitations (measured, not assumed)

- **Handwritten mathematics.** On 30 real handwritten expressions (MathWriting test set)
  the local vision model reproduces 27 % exactly; mean character error 0.24, median 0.17.
  Errors are typically ambiguous symbols (`\epsilon`/`\in`, `B`/`\beta`, subscripts).
  ATLAS therefore re-reads every equation from an enlarged crop and flags
  disagreements; review flagged pages before relying on them. Ordinary handwritten
  text (German and English) is read essentially perfectly.
- **Generated content quality.** A 9B local model writes fluent but occasionally wrong
  specialised content (observed: German central-banking terminology). Every module is
  checked against Wikipedia extracts after generation and corrections are applied and
  shown; residual errors remain possible. Treat module text as a study plan, and
  verified resources as the authority.
- **Speed.** ~13 tokens/s: a full curriculum takes 8–14 minutes (the first module is
  ready after ~2 minutes; the rest is written in the background); a resource search
  takes 4–5 minutes; a two-page handwritten import ~2 minutes.
- **LMU course catalogue.** LMU's LSF is reachable only from the Munich Scientific
  Network (MWN, eduroam, VPN); from elsewhere it returns 403. LMU material is found
  through LMU websites, LMU's official MOOCs and web search instead.
- **Web search.** Key-free search engines throttle automated use. ATLAS rotates engines,
  caches for a week and backs off; when throttled, site-specific university results
  are thinner (structured sources — TUMonline, OPEN vhb, MOOC catalogues — are
  unaffected).
- **Publications for beginners.** Keyword search returns research-level papers; for
  foundation modules the assessor often (correctly) drops them, so few papers appear.
- **Overleaf.** "Open in Overleaf" sends the LaTeX source only; notes with page images
  should be uploaded as the ZIP project.
