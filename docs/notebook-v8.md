# ATLAS V8 — Unified Intelligent Notebook

Branch `v8` (from V7 head, tag `v8-start`). Architecture report written before implementation:
[notebook-v8-architecture.md](notebook-v8-architecture.md). V7 handwriting recognition and its learning system are
unchanged (only the hand-over of a finished document to its notebook entry changed).

## 1. Architecture summary

* **One record per document: the note.** Every document — handwritten (scan, photo, PDF), typed/printed PDF, Markdown
  or text file, note written in ATLAS, saved research report — is a row in `notes`. A handwritten document is the
  *handwriting representation* of its note (`notes.hw_doc_id` ↔ `hw_documents.note_id`, 1:1), not a separate section.
* **Import routing** (`/notes/import`): photos and image-only PDFs → handwriting studio (V7 pipeline), PDFs with a
  text layer → page-aware notebook import, Markdown/text → note with the original Markdown. The note exists from the
  first second (status *wird erkannt*); recognition and organisation follow in the background.
* **Content** (`notebook/content.py`): every document as page-tagged segments — corrected page text, transcription,
  PDF text layer, or the studio's LaTeX split at its page markers. Existing recognition results are always used;
  recognition is never re-run for organisation.
* **Organisation** (`notebook/organize.py`): change detection → index (chunks + embeddings with page numbers, one stored
  vector per document) → one local-model call on a digest of the **whole** document (every page/section represented
  within a fixed budget) → subject path (Fach › Gebiet › Thema), further topics with their pages, genre, confidence,
  reason → measured plausibility (embedding check, agreement with the user's verified decisions, recognition state)
  → category resolution without duplicates (`notebook/taxonomy.py`) → policy (hoch → filed, mittel → suggestion,
  gering → *Zu überprüfen*; user decisions never overwritten) → concepts with quotes, duplicates, programme link,
  relationships with evidence (`notebook/links.py`).
* **Continuous** (`notebook/service.py`): every create/import/edit/handwriting correction/recognition end schedules
  one organisation job per document; unchanged content is skipped, small edits (≥ 85 % of word 4-grams unchanged)
  keep the classification, larger ones are re-classified. Every decision is logged (`org_log`).
* **Bulk** (`notebook/reorganise.py`): analyse everything (nothing applied, resumable, cancellable) → preview →
  apply after a snapshot → rollback.
* **Search** (`notebook/search.py`): FTS with German word-form prefixes + embeddings (relative cut-off) + titles +
  category and concept names + literal formula match; question phrasing and genre words understood locally; results
  per document with subject, topic, excerpt, page, matched-by.
* **Two learning systems, separate tables**: handwriting (`hw_*`, unchanged) and classification (`org_feedback`,
  `subject_aliases`, user-verified assignments used as nearest-neighbour evidence and prompt examples).

## 2. Data model

Migration 11 (additive; nothing dropped):

| Table / column | Purpose |
|---|---|
| `notes.favorite, genre, source_format, source_path, hw_doc_id, recognition_status, analysed_hash, analysed_at, class_confidence` | metadata of every document |
| `note_subjects.role = primary / topic / secondary`, `.pages`, `.evidence` | a document in several places without copies; pages per topic |
| `subjects` (any depth via `parent_id`) | stable category ids |
| `subject_aliases(key → subject)` | synonyms, old names after rename/merge; never recreated |
| `note_links(a, b, kind, evidence, score, origin)` | relationships, each with its evidence |
| `org_feedback` | classification learning (assign, accept, reject, genre, rename, merge, move, delete) |
| `org_log` | every analysis / application / skip / category operation |
| `org_snapshots` | restore points (organisation tables + note organisation fields, bodies where changed) |

Migration 12: `notes.vector, vector_model` (stored document vector). Before any schema migration of an existing
database, ATLAS writes `backups/atlas-…-pre-migration-N.db` (never pruned automatically).

Document metadata shown per document: title, main subject path, further topics (with pages), document type
(Handschrift / PDF / Notiz / Markdown / Recherchebericht), genre, created/modified, source format, original file
name(s), recognition status (none / processing / partial / complete / failed), classification confidence, reason,
related documents.

## 3. Migration of existing documents

At engine start (idempotent, snapshotted, `notebook.unified_at` recorded):
1. every handwritten document gets exactly one note (created if missing; text with page markers);
2. documents made with the old *Aus dem Notizbuch übernehmen* path had two notes — the original note becomes the
   document, the extra index entry is marked `merged` (kept, hidden, restorable), user assignments are carried over;
3. metadata of all other notes is filled from what is stored (files are not re-read).

The classification of existing documents is **not** changed automatically: *Notizbuch ordnen* analyses, previews and
applies only on request; every apply and every category operation creates a restore point.

## 4. Results — live evaluation (real engine, local models, scratch data directory)

`tests/live/notebook_v8_eval.py`, results `tests/live/notebook_v8_results.json` (run 2) and
`notebook_v8_results_run1.json` (run 1). M1 Pro, qwen3.5:9b + qwen3-embedding:0.6b; scans through the V7 pipeline
(qwen3-vl:8b-instruct). Three corpora, never mixed:

| Corpus | What | Labels |
|---|---|---|
| **A** synthetic | 16 test documents created for testing (typed PDFs, an arXiv paper, photos of handwriting-font notes, an image-only PDF scan, text files, a renamed copy), imported through `/notes/import` | expected subject/subtopic written when they were created |
| **B** real | the 17 handwritten PDFs in `~/Downloads/handwritting` (26 pages, read-only); text = the recognition output stored from the V5d run (recognition **not** re-run); titles blanked to the date; organised as *existing notes* with the bulk flow (analyse → preview → apply) | subject from the writer's file names (Mathe, Religion: 11 documents); VK = Vorkurs Mathematik and Test.pdf = Chemie labelled earlier by the assistant (6 documents, not confirmed by the writer). **No verified subtopic labels exist.** |
| **C** synthetic | 12 Markdown documents written for V8: several topics per document, similar-but-different topics (Mikro/Makro), synonyms, theory/exercise pair, formula sheet, a numbered continuation, a personal reminder | by construction |

### Run 1 → bug found → run 2

Run 1 scored the model's *proposed* path and looked good, but the category tree was wrong: the synonym check had asked
the model whether "Physik" was the same as "Mathematik", it said yes, the answer was stored as an alias, and from then
on physics, computer science and philosophy documents were filed under Mathematik / Religion. Fixed before run 2:
subjects (top level) are never merged by the model; below that, one strict yes/no question per sibling — measured on
27 pairs: 0/14 different topics judged the same, 10/13 synonyms recognised (missed: Ableitungen/Differentialrechnung,
Mechanik/Klassische Mechanik, Rechnungswesen/Buchhaltung — near-synonyms, kept apart). Also fixed: `$…$` formula pairs
shifted after one-letter formulas (prose was extracted as "formulas"). The evaluation now scores where a document was
actually **filed**.

### Run 2 (judged on the filed category)

| | A synthetic | B real handwriting | C synthetic Markdown |
|---|---|---|---|
| Main subject | **13/14** | **15/17** (writer-labelled 9/11) | **12/12** |
| Subtopic (Gebiet) | 13/13 | not measurable (no labels) | 8/11 |
| Expected further topics found | – | – | 8/13 |
| Genre | – | – | 12/12 |
| Not filed automatically (suggestion / review) | 1/16 | 0/17 | 2/12 |
| Duplicate detected | 1/1 (renamed copy of a photo) | – | – |
| Time per document | median 83 s incl. import; scans 189–244 s (recognition) | 22 s (classification only, bulk) | median 36 s incl. indexing |

* **B diagnostics.** With the assistant's reference transcriptions instead of the recognition output (B'): 16/17.
  The two B errors: *29-09-26 Religion* → Sozialwissenschaften (recognition errors; correct on the reference text),
  *13-10-2026 Religion* → "Religionswissenschaft › Theologiegeschichte" (a separate subject next to "Religion" — a near
  duplicate at subject level, see limitations). Test.pdf (metallic bonding) was filed under Chemie in run 2 and under
  Physik › Festkörperphysik in run 1 — a borderline document whose label is the assistant's.
* **Mistakes in C/A**: *Mikro VL 3* (supply and demand) → Makroökonomie in both runs (a model error); matrices and
  Gaussian elimination → "Mathematik › Algebra" instead of Lineare Algebra; a drama analysis → "Deutsch" (accepted
  label: Literatur/Literaturwissenschaft/Germanistik — counted as wrong).
* **Multi-topic**: 11 of 17 real documents got further topics (e.g. *16-09-2026 Mathe*: Analysis + Ableitungsregeln +
  Exponentialfunktion); the review sheet with Ableitungen / Kurvendiskussion / Exponentialfunktionen got
  Produktregel / Kettenregel / Exponentialfunktionen (Kurvendiskussion missed).
* **Search** (8 queries incl. the five from the specification, an English query and a LaTeX formula): hit@1 7/8,
  hit@3 8/8. The miss: "Where did I write about the chain rule?" ranks a VK document first, the German Analysis note
  second.
* **Relationships** (C): theory ↔ exercises (bedingte Wahrscheinlichkeit) and shared formula ($E_{kin}=\frac12 mv^2$)
  found with evidence; the numbered continuation *Mikro VL 3 → VL 4* was not found because VL 3 was misfiled (fixed
  afterwards: a numbered title sequence within the same subject is enough — unit-tested, not re-measured live). No
  forbidden link (Mikro ↔ Makro, Matrizen ↔ Wahrscheinlichkeit). 5 links in total, all with stored evidence.
* **Categories**: 88 created for 45 documents. The model never merged two categories wrongly. By reading the tree:
  one area created as a subject ("Stochastik" at top level — fixed afterwards: such a name now continues inside the
  existing area), and granularity near-duplicates the strict check rightly does not merge (*Folgen* / *Folgen und
  Grenzwerte*, *Funktionsscharen* / *Funktionsscharen und Extremwertprobleme*, *Religion* / *Religionswissenschaft*).
  These are now shown as merge proposals in the preview (rule: one name contained in the other; on the run-2 tree 6
  proposals, of which 3 are real near-duplicates and 3 are correctly separate, e.g. Algebra / Lineare Algebra).
  Rough duplicate-category rate: 4 of 88 (≈ 5 %).

### Real learning effect

Not measured: classification learning needs your own decisions (assignments, accepts, renames, merges). The mechanism is
unit-tested (a similar new document sees your decision, a contradicting proposal is downgraded to a suggestion, merged
names are never recreated).

## 5. Performance (no models; `tests/live/notebook_v8_scale.py`, 3000 documents, 24 000 chunks, 1024-d vectors)

| Operation | Time |
|---|---|
| list all documents | 88 ms |
| list one subject (any depth) | 16 ms |
| category tree | 7 ms |
| global search | 195 ms |
| duplicate check for one changed document | 30 ms |
| relationships for one changed document | 192 ms cold, 45 ms warm |

Classification is incremental: unchanged content costs no model call, a small edit only re-indexes; bulk analysis of
the 17 real documents took 22 s per document; cancelling and resuming are tested.

## 6. Tests

* Engine: **241 passed** (211 earlier + 30 new V8 tests in `tests/test_notebook_v8.py`).
* Swift: 20 (2 new contract tests decoding the new endpoints).
* Data integrity (tested): originals unchanged (hash), one record per document, merged index entries kept not deleted,
  corrupt PDFs refused without leftovers, migration idempotent, rollback restores the organisation exactly and the
  unification links, user decisions never overwritten.

## 7. Interface (inspected in the running app, light and dark)

`docs/screenshots/v8/`: overview grouped by subject, a handwritten document opened inside the Notizbuch (studio with
organisation bar), search with question understanding, *Notizbuch ordnen*, dark overview, a typed PDF in dark mode.
The screenshots were taken on the run-1 data (whose category tree still had the bug described above); the final run-2
screenshots could not be taken because the screen was locked. Not inspected: the popovers (topics, details,
relationships), the assignment editor sheet, the category context-menu sheets, grid view, and importing through the
open dialog (the import endpoint itself was exercised by the evaluation through HTTP).

## 8. Known limitations

* Subject/area granularity varies between runs ("Mechanik" vs "Klassische Mechanik", "Algebra" vs "Lineare Algebra");
  near-duplicates are proposed for merging, not merged automatically.
* Subject-level near-duplicates (Religion / Religionswissenschaft) are not detected (no containment at word level).
* Supply and demand was filed as macroeconomics in both runs; misfiled documents lose topic-based relationships.
* Topics are sometimes split finer than expected (Produktregel + Kettenregel instead of Ableitungen).
* Recognition errors in handwriting can move a document to the wrong subject (1 of 17 here); reading the original
  page image to resolve ambiguity is not implemented.
* Long titles are clipped in the typed-note editor header.
* Your own ATLAS data has not been migrated or analysed: the unification runs automatically when the new version
  starts (with a backup first); *Notizbuch ordnen* runs only when you start it.

## 9. Git

Branch `v8`, start tag `v8-start` (= V7), V8 tag `v8-notebook`. Earlier tags and backups unchanged.

