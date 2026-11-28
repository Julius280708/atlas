# ATLAS V8 — Unified Notizbuch: architecture report (before implementation)

Branch `v8`, checkpoint tag `v8-start` (= V7 head `3867fd3`). Written after inspecting the code, before changing it.

## 1. What exists today

### Two sections, two document models

| | Notizbuch (`NotebookView`, `/notes`) | Handschriftliche Notizen (`HandwritingView`, `/hw`) |
|---|---|---|
| Record | `notes` row | `hw_documents` row |
| Files | `<data>/notebook/<id>/originals`, `pages/` | `<data>/handwritten/<id>-<name>/` (`source/`, `pages/`, `.tex`, `.pdf`, `history/`, `recognition.json`) |
| Pages | `note_pages` (kind pdf_text / pdf_scan / image; transcription, corrected, review) | page images + LaTeX source with `% ===== Originalseite n =====` markers |
| Recognition | `notebook/recognize.py` (Vision OCR + VLM, one pass per page) | V5–V7 pipeline (segmentation, two readers, TexTeller, verification, personal learning) |
| Content | `body` (ATLAS Markdown) + `document` (JSON blocks with page provenance) | LaTeX source (the document) |
| Search | `notes_fts`, `chunks` + `chunks_fts` + embeddings (`qwen3-embedding:0.6b`) | none of its own |
| Organisation | `subjects` (tree), `note_subjects` (primary/secondary; auto/suggested/user), `classification` JSON, `content_hash`, `duplicate_of`, `doc_type`, tags, concepts | free-text `subject` |

### Existing link between the two
`hw_documents.note_id`: after processing, `pipeline._sync_note` creates/updates a typed note with the de-TeXed text and
`doc_type='handwritten'`, so search and subjects already see recognised handwriting — but:

* the note only appears **after** recognition finished (no entry while processing, none for failed documents);
* its blocks have **no page numbers** (`detex` drops the page markers), and **it is never indexed** (`index_note` is not
  called) → no chunks, no embeddings, no passage search for handwriting;
* `/hw/documents/from-note` makes an hw document from a notebook note but leaves `note_id` empty → `_sync_note` creates a
  **second note** for the same document (duplicate);
* deleting an hw document leaves its note behind; deleting the note leaves the hw document;
* opening that note in the Notizbuch shows the plain text, not the handwriting studio.

### Organisation (notebook/organize.py) — reusable, but limited
* One LLM call (`qwen3.5:9b`, JSON schema) on the **first 4 500 characters** of the note → not the whole document.
* Strictly **two levels** (`_clean_path`: Fach › Teilgebiet); `list_notes(subject_id)` includes only direct children.
* One primary + ≤ 3 secondary *subjects*, but **no multiple topics within a subject**, no page references.
* No document *genre* (explanation / exercises / solution / formula sheet / summary / reminder).
* Category reuse only by exact `concept_key`; synonyms ("Ableitungen" / "Differentialrechnung") create new categories;
  no rename / merge / move / delete; no memory of user merges.
* Confidence: model level, lowered by an embedding plausibility check. Policy hoch→auto, mittel→suggested,
  gering→unassigned. User assignments are never overwritten. **Keep.**
* Every body edit re-runs classification (no change detection); no bulk analysis, no preview, no rollback.
* `related()`: same subtopic, shared concepts, embedding ≥ 0.6 — "same subtopic" alone is too weak as evidence.
* User corrections are kept for that note but do not inform future classifications.

### Other facts
* Jobs (`engine.Jobs`): background tasks with progress; interrupted jobs are marked failed at start; no cancel.
* DB migrations: list in `db.py` (10 so far), automatic daily backup + manual backups/restore.
* Notebook import supports PDF and images; **no Markdown/text import**.
* Synthetic organisation corpus with expected labels: `tests/data/make_organize_docs.py`, `make_organize_hard.py`
  (16 documents, earlier live results in `tests/live/atlas2_organise*_results.json`).
* Real labelled material: the 16 handwritten PDFs in `~/Downloads/handwritting` (read-only) — subject from the user's
  own file names (Mathe / VK = Vorkurs Mathematik / Religion, plus `Test.pdf` = Chemie), and 26 reference page
  transcriptions in `tests/data/handwriting/reference*.json`.

### Duplicated functionality
Two importers for scans (notebook recognition vs. handwriting pipeline), two document lists, two detail views, two
deletion paths, two subject fields (`notes.subject` / `hw_documents.subject`).

## 2. Design

**One record per document: the `notes` row.** It is the notebook entry for every document regardless of origin. An hw
document is the *handwriting representation* of its note (`hw_documents.note_id`, 1:1), not a separate section. The
handwriting pipeline, its files and its V7 learning stay untouched; only the hand-over to the note changes.

### Data model (migration 11, additive only — no column or table is dropped)
* `notes`: `favorite`, `genre`, `source_format` (pdf / image / markdown / text / typed / latex), `source_path`
  (original location), `hw_doc_id`, `recognition_status` (none / processing / partial / complete / failed),
  `analysed_hash`, `analysed_at`, `class_confidence` (0–1).
* `note_subjects`: new role `topic` (several per document) + `pages` (JSON page list) + `evidence`.
* `subjects`: arbitrary depth (parent_id already allows it); `subject_aliases(key, subject_id, origin)` for synonyms and
  user renames/merges (a merged name maps to the surviving category and is never recreated).
* `note_links(a, b, kind, evidence, score, origin)` — relationships only with stored evidence.
* `org_feedback` — classification learning (user assignments, accepts, renames, merges, moves); **separate** from all
  `hw_*` learning tables.
* `org_log` — every classification decision (auto / skipped-unchanged / user …).
* `org_snapshots` — snapshot of all organisation tables before a bulk apply or a category operation → rollback.

### Pipeline per document (incremental)
1. **Content**: body + per-page transcriptions (corrected first) / hw LaTeX split by `Originalseite` markers →
   page-tagged blocks. Existing recognition results are always used; recognition is never re-run for organisation.
2. **Change detection**: hash of the content; unchanged → skip (logged). Small edits (< 15 % changed and already
   classified) keep the classification.
3. **Index**: chunks + embeddings with page numbers (also for handwriting).
4. **Digest of the whole document**: every heading, and from every page/section its opening text and formulas, so a
   40-page PDF is represented from first to last page within the model's context.
5. **Classification** (one local LLM call): subject, path (up to 3 levels), topics with the pages/sections they cover,
   genre, confidence, reason. Prompt includes the existing category tree and the user's verified decisions for the most
   similar documents (classification learning).
6. **Category resolution**: exact key → alias → embedding synonym match among siblings (≥ 0.90 name similarity) →
   only then a new category.
7. **Confidence**: model level + embedding check + agreement with the nearest user-verified documents; recognition
   incomplete is reported separately ("Erkennung unvollständig") and caps automatic filing at *suggested*.
8. **Apply** (policy unchanged; user decisions never overwritten), then **relationships** with evidence.
   *Superseded by V8.2 (see §3 and docs/notebook-v8.2.md): nothing is applied without the user's approval.*

### Bulk reorganisation
Analyse-all (dry run, resumable: already-analysed unchanged documents are skipped; cancellable) → **preview** (counts,
new categories, merges, documents to review) → **apply** (snapshot first) → **rollback** to the snapshot.

### Search
Global search over titles, bodies, PDF text, handwriting text, formulas (LaTeX tokens), subjects, concepts: FTS + embeddings
(RRF), query understanding for genre words ("Übungen", "Formel", "Zusammenfassung", "exercises", "explain"), grouped
per document with subject path, topic, excerpt, page, type.

### UI
One "Notizbuch" entry; the "Handschriftliche Notizen" navigation row is removed. Sidebar: Alle Notizen, Zuletzt
hinzugefügt, Zuletzt geändert, Zu überprüfen, Favoriten, then the subject tree (any depth, rename/merge/move/delete).
Main area: list or grid, grouping (Fach / Datum / Typ), filters (type, format, topic). Detail: for handwritten documents
the existing handwriting studio (original pages, LaTeX, review) embedded in the note; for others the existing editor —
both with one organisation panel (subject, topics with pages, genre, confidence, related documents, correction).
Import routes automatically: scans/photos → handwriting pipeline; text PDFs, Markdown, text → notebook import.

### Rollback
Code: tag `v8-start`. Data: automatic DB backup before migration 11 (`db.backup('pre-v8')`) and `org_snapshots` for
every bulk/category operation. Original files are never moved, renamed or deleted by organisation.


## 3. Since V8.2 — organisation only with approval (current rule)

The "apply" step of §2 is no longer automatic. One function, `organize.auto_policy`, decides what an analysis may do on
its own: with "Neue Dokumente automatisch einordnen" off (default) nothing; on, only a confident result into folders that
already exist. Suggestions never create folders; an existing filing is never replaced — a differing analysis becomes a
change proposal. The approval boundary is "Notizbuch ordnen": "Ordnung übernehmen" (new documents, restore point) and
per-document Übernehmen / Ablehnen. `taxonomy.create` refuses an automatic folder outside `approved_creation()`.
Details, audit of every path and tests: [notebook-v8.2.md](notebook-v8.2.md).
