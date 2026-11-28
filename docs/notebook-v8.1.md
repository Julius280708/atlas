# ATLAS V8.1 — Classification reliability before organising real notes

Branch `v8.1` from `v8` (`v8-deployed` = the build installed on 2026-11-27, commit 7634499). Tags `v8-start` and
`v8-notebook` unchanged. Nothing in the user's notebook was applied: every measurement below ran on copies of
`~/Library/Application Support/ATLAS`; the installed data is still in the state left by the V8 migration (6 notes,
6 pending V8 analyses, nothing filed).

What the V8 preview of the real notebook showed, and what V8.1 does about it:

| V8 finding (real notebook) | Cause | V8.1 |
|---|---|---|
| 4 of 6 documents with incomplete recognition, all 6 "hoch" → would be filed automatically | only `processing`/`failed` lowered confidence; `partial` was ignored | recognition and classification measured separately; a fixed decision table (§2) |
| #3, #5, #6 are three readings of one `Test.pdf`, filed three times | duplicates only by text vector ≥ 0.97 | fingerprints (file hash, names, pages, PDF metadata, page hashes, text) → version groups (§3) |
| "Religion" created next to the existing "Theologie" | subjects compared by name only | deterministic subject families (§4) |
| "Funktionsscharren" became a folder | recognition/title typo copied into the name | vocabulary-based spelling correction (§4) |
| "Metallische Bindung und Elektronengas" + "… und Eigenschaften" + "Elastische Verformung von Metallen" + "Elastizitaet von Metallen" … — 14 new folders for 6 documents | names only compared with *existing* folders; preview never compared planned ones; every topic became a folder | sibling matching against existing **and planned** folders; topic folders only with evidence in the text (§4, §5) |
| merge proposal "Elastische ↔ Plastische Verformung" | embedding similarity 0.94 | contrast guard: different by construction, never proposed (§4) |
| search: "Angebot und Nachfrage" → a religion passage scored 0.522, the right passage 0.519 | one passage is close to everything ("hub") | hub-corrected similarity, lexical evidence ranked above meaning-only matches, result kinds (§6) |

Found and fixed on the way (each with a regression test): an upgraded analysis version was skipped as a "small change"
and kept the old classification; pending analyses of an older version would have been applied without the new checks;
deleting the shown reading of a group would have left the other readings hidden; restore points did not cover
version groups.

## 1. Architecture

```
document ──► recognition results (stored; never re-run)
   │
   ├─ A  reliability.recognition()      hw_items open words/formulas/regions, completeness (regions read),
   │                                     import pages to check, formulas to correct, pages corrected by you
   │                                     → nicht nötig · verifiziert · gut · eingeschränkt · schlecht · läuft
   ├─ duplicates.fingerprint()/scan()   sha256 of originals, file names, page count, PDF metadata,
   │                                     16×16 page hashes, text vector → exact_import · recognition_runs · rescan · similar
   ├─ model proposal (local qwen3.5:9b, unchanged prompt)
   ├─ organize._normalise()             subject family · spelling · topic folder only with evidence · else keyword
   ├─ B  reliability.classification()    model · terminology (weighted) · page agreement · title/file name ·
   │                                     semantic check · your verified documents → hoch · mittel · gering
   ├─ C  reliability.decide()           fixed table (§2) → auto · suggest · review · version · wait, with reasons
   └─ taxonomy.resolve_path()           subject family · existing/alias · deterministic sibling match against
                                         existing AND planned folders · contrast guard · strict model yes/no last
```

New modules: `notebook/normalize.py` (deterministic, no model), `notebook/reliability.py`, `notebook/duplicates.py`.
Migration 13 (additive): `doc_fingerprints`, `doc_groups`, `doc_group_members`; note status `version` (hidden from
lists and search, kept, restorable). New endpoints: `GET /notebook/duplicates`, `POST /notebook/duplicates/scan`,
`POST /notebook/duplicates/{id}/confirm|split|canonical`, `GET /notes/{id}/versions`, `GET /notes/{id}/reliability`.
Analysis version `v8.1-reliability`: every V8 analysis is redone on the next *Notizbuch ordnen*; until then the preview
shows such documents as "neu analysieren" and *Ordnung übernehmen* never applies them.

## 2. Classification reliability

**A. Recognition** (`reliability.recognition`) — from what the recognisers stored:

| level | rule (stated in advance, not fitted) |
|---|---|
| nicht nötig | typed note, Markdown, PDF with text layer |
| verifiziert | every page corrected by you / every uncertain item decided by you |
| gut | ≤ 3 % of words uncertain, no uncertain formula, no unchecked region, ≥ 95 % of regions read, no page to check |
| schlecht | > 15 % of words uncertain or < 80 % of regions read |
| eingeschränkt | everything between |

Notebook imports store no per-word uncertainty: a page flagged for review counts as uncertain. The recognisers'
"disagree on 69 % of the words" is **not** used — it compares with Apple Vision, which reads this handwriting poorly.

**B. Classification evidence** (`reliability.classification`), independent of A: subject-specific terminology (a
school vocabulary per subject; occurrences count, at most 3 per term), agreement of the pages, subject named in the
title or file name (typed by you — reliable even when the handwriting is not), the semantic check against the
alternative folders, agreement with documents you filed yourself. *hoch* = model confident + at least one independent
supporting signal + nothing against it. A near tie of two subjects' terminology ("Grenzfall") rules out *hoch* but alone
does not make it *gering*.

**C. Decision** — a table, not a product of scores:

| recognition \ classification | hoch | mittel | gering |
|---|---|---|---|
| nicht nötig / verifiziert / gut | automatisch | Vorschlag | Zu überprüfen |
| eingeschränkt | Vorschlag | Vorschlag | Zu überprüfen |
| schlecht | Vorschlag only if title/file name confirms, else Zu überprüfen | Zu überprüfen | Zu überprüfen |
| läuft noch | no decision | | |

Every reason is marked as caused by recognition ("Erkennung") or classification ("Einordnung").

**Calibration — honestly:** the thresholds are design rules. With 6 real documents and no confirmed labels they cannot
be calibrated statistically; the real decisions below were checked by reading the documents.

### Real notebook, V8.1 (copy; `tests/live/notebook_v81_real_results.json`, 2 fresh runs, local model)

| # | document | recognition | classification | decision | folder |
|---|---|---|---|---|---|
| 1 | 1.5 Komplexe Zahlenebene | eingeschränkt (2/2 pages to check, 2 of 4 formulas need correction) | hoch (100 % maths terms, both pages agree) | **Vorschlag** | Mathematik › Komplexe Zahlen (exists) |
| 2 | 13-10-2026 Religion H | gut | hoch (82 % religion terms, file name "Religion") | **automatisch** | Theologie › Erfahrungstheologie (exists; model said "Religion") |
| 3 | Metallische Bindung und Elektronengas | eingeschränkt (2/2 pages, 1/1 formula) | mittel — *Grenzfall: Chemie (12) vs Physik (11)*, 1 of 2 pages clearly Physik | **Vorschlag** | Physik › Festkörperphysik › Metallische Bindung und Elektronengas |
| 4 | 1.2 Diskussion von Funktionsscharren | verifiziert (corrected by you) | hoch (80 % maths terms, file name "Mathe") | **automatisch** | Mathematik › Analysis › Funktions**scharen** und Extremwertaufgaben |
| 5 | Test (studio, 20 Nov) | schlecht (23 uncertain words = 18.7 %, 3/5 formulas, 94 % read) | mittel | **Version von #3** | — |
| 6 | Test (studio, 23 Nov) | eingeschränkt (14 words = 11.4 %, 3/3 formulas) | mittel | **Version von #3** | — |

V8 on the same documents: 6 × automatic (all "hoch"). Identical decisions and main folders in both V8.1 runs.

## 3. Duplicate detection (`duplicates.py`)

Signals per document: sha256 of every stored original, original file names, page count, PDF metadata, a 256-bit
difference hash per page image, the document vector, existing relationships. Classes: **exact_import** (same file, same
text), **recognition_runs** (same file, different text), **rescan** (different files, every page hash within 40/256
bits and text ≥ 0.80 similar), **similar** (text ≥ 0.85 only — shown as related, *never* grouped). Candidates are
pre-selected per document (shared hash/name/page hashes/vector) so a check is one pass over stored fingerprints.

Groups are **proposals** until you confirm ("Als Versionen zusammenfassen"); confirming keeps one canonical entry (the
reading with the fewest open items; changeable), hides the others (status `version`, with all corrections, review
decisions and history), lists them in the document ("3 Lesungen desselben Originals"), and creates a restore point.
"Sind verschiedene Dokumente" dismisses a group for good; deleting the shown reading makes the others visible again.
Readings that belong to a group are never filed separately.

Real notebook (retrospective scan of the 6 existing documents): one group, `recognition_runs`, #3/#5/#6 — same sha256
(`8c335c…`), same name, 2 pages each, page-hash distance 0–2, same PDF metadata, text similarity 0.875/0.880/0.964;
canonical #3. No other pair. End-to-end (§7): re-importing the same `Test.pdf` joined the group (4 readings).

## 4. Category consistency (`normalize.py`, `taxonomy.resolve_path`)

* **Subjects** are never merged by similarity or by the model. A fixed table maps names of the same school subject
  ("Religion", "Theologie", "Religionslehre" …; "Wirtschaft", "VWL", "Ökonomie" …) to the subject already in your tree.
  Mathematik/Physik/Chemie/Informatik/Religion/Wirtschaft are different families and stay apart (tested).
* **Spelling**: long words (≥ 8 letters) one edit (two from 12 letters) away from the school vocabulary or your existing
  folder names; inflections are never "corrected" (*Integrale*, *komplexer* — the latter found on the real run, where
  "Betrag komplexer Zahlen" had been changed to "komplexen"); ASCII transliteration (*Elastizitaet* → *Elastizität*).
* **Sibling matching** (deterministic, before any model question) against existing folders and folders the same preview
  already plans: same words; a qualified form reuses the general folder ("Elastische Verformung von Metallen" →
  "Elastische Verformung"); the same core phrase ("Metallische Bindung und X/Y").
* **Contrast guard**: names that differ only in a contrasting modifier or prefix (elastisch/plastisch, Mikro/Makro,
  Angebot/Nachfrage, Oxidation/Reduktion …) are never resolved to each other, never asked about, never proposed.
* **Evidence**: a topic folder only when ≥ 50 % of its content words occur in the text (compound-aware) and the
  recognition is not *schlecht*; otherwise the name is kept as a keyword.

Real notebook: new folders **4 (run 1) / 7 (run 2)** instead of V8's 14; no typo folder; Religion → Theologie; no
near-duplicate pairs left in the preview; the false merge proposal Elastische/Plastische Verformung is gone.

## 5. Stability between runs (real notebook, two complete re-analyses)

| | V8 (rehearsal vs. real run, 27 Nov) | V8.1 |
|---|---|---|
| same subject | 6/6 | 6/6 |
| same main folder | 6/6 | 6/6 |
| same decision | (all "hoch") | 6/6 |
| further topics identical | differing names in 5 of 6 documents | mean topic overlap 0.67 (identical for 4 of 6) |
| new folders | 12 / 14 | 4 / 7 |

**Not solved:** on a tree that has no topic folders yet, the model still names further topics differently between runs
(run 2 added "Polardarstellung", "Betrag komplexer Zahlen", "Extrempunktberechnung"). Once folders exist they are
reused (unit-tested: a rephrased name resolves to the existing folder); that effect is not yet measured on real data.

## 6. Search (`search.py`)

Passage score = exact phrase (3) + keyword coverage (2) + full-text rank (1) + formula (2) + hub-corrected semantic
similarity (1); document adds title (1.5), filed under a matching category (1.5 primary / 1.0 topic), concept (0.5),
requested kind (1). Weights fixed in advance, not fitted. Semantic similarity is corrected for "hub" passages (minus the
passage's mean similarity to other documents, as in CSLS; estimated on ≤ 512 sampled passages). Every result says how it
relates — *erklärt das Thema / Übungen dazu / Lösung dazu / Formeln / Zusammenfassung / erwähnt es / nur inhaltlich
ähnlich* — with page and excerpt. Results are ranked in bands: documents that treat the topic, then those that mention
it, then (only when nothing treats it, at most 3) meaning-only matches. No similarity cut-off: measured on the real
notebook, no value separates relevant from irrelevant ("Kettenregel", nothing relevant: 0.32; "Schleiermacher",
relevant: 0.28 after correction), so the bands and labels do the work instead.

Evaluation (`tests/live/notebook_v81_search_results.json`), V8 vs V8.1 on the same data, real embeddings:

| set | queries | P@1 | MRR | nDCG@5 | irrelevant above a relevant result | negative queries: results shown |
|---|---|---|---|---|---|---|
| synthetic (corpus C, 12 docs, index only) — V8 | 16 + 2 | 15/16 | 0.969 | 0.987 | 0 | 0, 0 |
| synthetic — V8.1 | | 15/16 | 0.969 | 0.987 | 0 | 3, 3 (all "nur inhaltlich ähnlich") |
| real (6 docs, labels by the assistant, **not confirmed by you**) — V8 | 13 + 3 | 12/13 | 0.962 | 0.964 | 2 | 2, 2, 2 (unlabelled) |
| real — V8.1 | | 12/13 | 0.962 | 0.972 | 1 | 3, 3, 3 (all "nur inhaltlich ähnlich") |

Honest reading: on these small sets ranking quality is the same as V8 (both near the ceiling); the gains are one fewer
irrelevant result above a relevant one, labelled result kinds, and that a meaning-only match can no longer outrank a
document that contains the words. A first version with a statistical noise bar (z ≥ √(2 ln N)) dropped the
cross-language query "explain conditional probability" and was replaced. The remaining miss: "Nullstellen in
Abhängigkeit von a" ranks the religion note ("Abhängigkeit") above #4, which writes "NS" for Nullstellen.

## 7. Real-data validation (copies only)

`tests/live/notebook_v81_e2e.py` over HTTP with the local model: import of the same `Test.pdf` again (handwriting
route, 835 s recognition) and of a typed PDF; all 9 checks passed — the re-import joined the existing group; the typed
PDF was not grouped and needed no recognition; search found it first; confirming the group hid the other readings and
listed them on the canonical one; undo through the restore point restored the list exactly; **no existing file
changed; no existing recognition item changed**. The typed PDF ("qm_mathematik.pdf", maths methods of quantum
mechanics) went to *Zu überprüfen*: the file name says Mathematik, content says Physik — a genuine conflict, stated as
such.

## 8. Interface

Organiser preview: counts per decision ("automatisch einordnen", "als Vorschlag", "zu überprüfen", "weitere
Lesungen", "neu zu analysieren"); recognition summary; a "Gleiches Original mehrfach im Notizbuch" section per group
with each reading's recognition and the buttons *Als Versionen zusammenfassen* / *Diese anzeigen* / *Sind verschiedene
Dokumente*; per document: decision, folder with "vorhanden"/"neu", "Erkennung: … (offen: 23 Wörter, 3 Formeln)",
"Einordnung: eindeutig / nicht eindeutig / unklar", up to three reasons (+/−), normalisation notes (e.g. "Schreibweise
„Funktionsscharren“ → „Funktionsscharen“"). Document view: "3 Lesungen desselben Originals" / "Weitere Lesung von …".
Search results: the result kind next to the page.

**Not visually inspected in V8.1:** during this session macOS stopped returning window images to the terminal process
("could not create image from window"; window titles empty), so no light/dark screenshots of the new views could be
taken. The views compile, the Swift contract tests decode the new fields, and every action behind them was exercised
over HTTP (§7). The visual check needs Screen Recording permission for the terminal again.

## 9. Tests

* Engine: **263 passed** (244 before V8.1 + 19 new in `tests/test_notebook_v81.py`; 2 V8 tests updated to the new
  contract: no decision while recognition runs; an unrelated document appears in search only as "nur inhaltlich
  ähnlich" below every real match).
* Swift: **20 passed** (contract test extended: decision, recognition level, reasons, duplicate groups, result kinds,
  reliability endpoint; fixtures regenerated).
* Live: `notebook_v81_real_eval.py` (2 runs), `notebook_v81_search_eval.py`, `notebook_v81_e2e.py` — results JSON next
  to them.

## 10. Remaining limitations

* Thresholds of A and B are design rules, not calibrated (too few verified documents). Calibrating needs your own
  decisions on a few dozen documents; the decisions are logged for that.
* Further-topic names still vary between runs on a fresh tree (§5).
* Terminology lists cover common school vocabulary; a subject with little listed vocabulary gets less evidence (it then
  relies on the model, title and semantic check, and lands more often in "Vorschlag").
* Notebook imports have no per-word uncertainty; a flagged page counts as uncertain throughout.
* Search: meaning-only matches can still be irrelevant (they are labelled); abbreviations ("NS") are not expanded.
* Not visually inspected (§8).

## 11. Installation on the real notebook (2026-11-27) and V8.1.1 / V8.1.2

Installed builds, each after quitting ATLAS (app *and* engine stopped) and a verified full backup:

| step | build | backup taken before it | data check after first start |
|---|---|---|---|
| V8.1 | `f17da0a` (`v8.1-reliability`) | `~/ATLAS-Backups/pre-v8.1-20261127-1810` (V8 app + data, 4 014 files) | migration 12 → 13 with `pre-migration-13.db`; notes, assignments, categories, page recognition, all `hw_*` tables, 209 originals identical |
| V8.1.1 | `bcf652c` (`v8.1.1-decisions`) | `~/ATLAS-Backups/pre-v8.1.1-20261127-1847` | identical |
| V8.1.2 | `3e7314a` (`v8.1.2`) — **installed now** | `~/ATLAS-Backups/pre-v8.1.2-20261127-1916` | identical |

Each backup has `data.sha256` (verified against the live folder) and `RESTORE.md`. The pre-V8 backup is unchanged.

Why two more builds: the fresh preview of the installed V8.1 contradicted decisions the user stated after seeing it —
it would have created 4 folders from uncertain recognition (#1, #3), suggested Physik for the metallic-bonding page whose
terminology is a tie, and (V8.1.1) created a subject "Philosophie" from "nicht ethisch (Kant)". These became general rules:

* **uncertain recognition creates no folder** — proposals are cut back to existing folders, new names stay keywords,
  with no fitting folder the document goes to review (proposal kept as text);
* **a subject tie stays open** — "Fach offen: Physik oder Chemie", Zu überprüfen, no suggestion for either;
* **a further subject needs evidence** — it must already exist, or the text must carry terminology for it (weight ≥ 3)
  with reliable recognition.

Fixed from inspecting the installed app: the "Lesungen desselben Originals" line never loaded (empty SwiftUI view never
ran its task); the document header showed the new analysis' confidence next to an old filing; readings in a group were
indistinguishable ("Test", "Test") — now source, date, open items and why one is shown; singular/plural of open items;
old-version rows showed "neu" next to existing folders.

### Preview of the installed V8.1.2 (real notebook, nothing applied; `v8.1.2-preview-installed-3e7314a.json` in the backup)

| # | document | recognition | evidence | decision | folder |
|---|---|---|---|---|---|
| 1 | 1.5 Komplexe Zahlenebene | eingeschränkt (2 pages, 2 formulas open) | eindeutig | Vorschlag | Mathematik › Komplexe Zahlen (exists) — topics as keywords |
| 2 | 13-10-2026 Religion H | gut | eindeutig | automatisch | Theologie › Erfahrungstheologie (exists) |
| 3 | Metallische Bindung und Elektronengas | eingeschränkt (2 pages, 1 formula) | Grenzfall Chemie 12 / Physik 11 | **Zu überprüfen — Fach offen** | none |
| 4 | 1.2 Diskussion von Funktionsscharen | verifiziert | eindeutig | automatisch | Mathematik › Analysis › Funktionsscharen und Extremwertaufgaben (new) + Extrempunktberechnung (new) |
| 5, 6 | Test (studio 20 Nov / 23 Nov) | schlecht / eingeschränkt | — | readings of #3, not filed | — |

New folders: 2 (both from #4, recognition verified by the user). Version group #3/#5/#6 proposed, not confirmed.
#3 still carries its filing from before V8 (Physik › Festkörperphysik, Mathematik › Mechanik as second subject); it
changes only when the organisation is applied or the user assigns it.

Visual inspection of the installed V8.1.2 (light): overview, preview, duplicate group, review/open subject, suggestion,
document view with versions line — inspected. The screen locked during the session; studio view, search results and
dark mode of the V8.1 views have **not** been visually inspected (dark mode and search were last inspected on V8). Import dialog and the
assignment sheet need clicks, which need Accessibility permission for the terminal — not inspected.

Tests: engine 266, Swift 20.

## 12. V8.1.3 — visual verification of the installed V8.1.2 and fixes (2026-11-28)

Reliability and verification only: no organisation applied, no folder created or moved, no assignment changed in the
user's notebook, version group #3/#5/#6 still a proposal, #3 still undecided (Physik or Chemie). Backup before any change:
`~/ATLAS-Backups/pre-v8.1.3-work-20261128-1104` (consistent SQLite online backup through a read-only connection while
V8.1.2 was running, 4 038 files, `data.sha256`, `RESTORE.md`; 209 originals and key tables identical to the live data and
to `pre-v8.1.3-20261128-1030`). All five earlier backups verify against their hash lists.

**How it was inspected.** The installed V8.1.2 (`/Applications/ATLAS.app`, 3e7314a) was started as a second, normal
(focusable) instance on a *copy* of the real data (`ATLAS_DATA_DIR`), driven with real mouse clicks and keystrokes
(Accessibility and Screen Recording were granted), in dark mode; V8.1.3 was then checked the same way in dark and light
mode on a fresh copy. The user's own running ATLAS and its data were never touched. Every displayed value that matters was
compared with the database (read-only). Window captures do not render popover vibrancy: a popover that looked grey and
unreadable in a window capture was checked on a full-screen capture and is fine — not a defect.

### Interactions actually performed

| interaction | result |
|---|---|
| navigate Start → Notizbuch, Alle Notizen, Mathematik (select, expand), Mathematik › Mechanik, Favoriten | ok |
| search by typing + Return ("komplexe Zahlen", "Nullstellen", "Nullstellen in Abhängigkeit von a"), two searches in quick succession | ok; race found in code (below), not reproduced by hand |
| open a search result, back to "Suchergebnisse" | ok |
| open the assignment sheet ("Ändern…") on #1 and #3, cancel (Abbrechen / Esc) | shows primary and further subject as in the DB; DB unchanged afterwards |
| details popover (ⓘ) | ok |
| handwriting studio for #5 and #6: Dokument, Prüfen (scroll), Originalseiten, switch reading via the versions line | defects below |
| select recognition regions on the original page | no reaction in V8.1.2 (hover tooltip only); V8.1.3: popover with the reading |
| import dialog, Go-to-folder, import two Markdown test documents (copy only) | ok; filed automatically (see remaining points) |
| organiser preview (Notizbuch ordnen), scroll — nothing applied | ok |

### Problems found and fixed

| # | problem (seen on the real data) | cause | fix |
|---|---|---|---|
| 1 | Studio "Originalseiten" of both Test readings: "14 Bereiche, 0 bestätigt, 14 nicht gelesen", every region red | V2/V4 records store the text as `primary`/`second`, the overlay only read `final` (V5+) | fallback to the main / second reading; regions now Text / Text + Formel |
| 2 | clicking a region did nothing — the reading was not visible anywhere on the page | not implemented | click → popover: region, kind, confirmed?, open items, reading, second reader when it differs, reasons |
| 3 | an older, slower search could replace the results of a newer one | no request ordering | only the newest search's answer is shown (also after clearing the field / changing section) |
| 4 | "komplexe Zahlen": the metallic-bonding readings were listed as "erwähnt es" (they contain "Zahl der Elektronen") | one shared word counted as a mention | new result kind "einzelne Wörter passen", ranked after mentions; "gefunden über: einzelne Wörter" |
| 5 | search excerpt "\|z\| = a^2+b^2" (root lost), `*Legende:*`, `Zahl\ der\`, `,,Elektronengas` | excerpt cleaner kept only the contents of `\sqrt{}` and ran `^2→²` before removing braces | √(…), `\frac`, `^{2}`, TeX spaces, Markdown emphasis, German quotes; list previews „…“ |
| 6 | "Test" / "Test" indistinguishable in the list and in search; versions line "1★ 2 3" | readings had no visible identity; numbers were positions, not the document numbers used everywhere else | "#5 · Handschrift-Studio · 20. Nov. 2026 · weitere Lesung von #3 (Vorschlag)"; versions line "#3 Import 27. Nov. 2026 ★ (diese) · #5 Studio … · #6 Studio …"; readings grouped as "Weitere Lesungen – werden nicht getrennt eingeordnet" |
| 7 | #3 header: "automatisch · hohe Sicherheit" while the pending analysis says "Fach offen: Physik oder Chemie" | the old V8 filing's confidence was shown next to a contradicting new analysis | "automatisch (frühere Analyse) · neue Analyse: Fach offen – Physik oder Chemie (nicht übernommen)" |
| 8 | studio "Lesesicherheit 89 %" next to "Erkennung: schlecht" in the notebook, unexplained | two different measures | "Modell-Lesesicherheit", explained in the tooltip; details popover uses the same recognition level as the organiser |
| 9 | studio header of a reading: "Zu überprüfen – Zuordnung unsicher" + "Mögliche Dublette von …" + "3 Lesungen …" | three labels for one fact; readings are never filed on their own | "Weitere Lesung eines anderen Dokuments – wird nicht getrennt eingeordnet" + the versions line only |
| 10 | versions line centred in the studio header | parent stack centres | left-aligned |
| 11 | "1 Zeichnung(en)", "1 offene Stelle(n)", "Formel(n)", "Dokument(en)", "Seite(n)", "Beispiel(en)" | bracket plurals (also stored in existing recognition records) | correct singular/plural at the source and when stored reasons are shown |
| 12 | after an import: "Bearbeitet in 0 Sekunden" | time stamp a moment ahead of the clock | "gerade eben" |
| 13 | sidebar import progress squeezed to "1 von / 4", "Wird / für…" | horizontal layout in a narrow column | compact layout (bar + count, step below) |
| 14 | in "Mathematik › Mechanik" the metallic-bonding note appeared under "Physik › Festkörperphysik" with no reason | listed through its further subject, not said | group "Mathematik › Mechanik (weiteres Fach)" and "hier über …" on the row |
| 15 | that "hier über …" line was missing on the first visit of a category | lazy list kept the rendering of a document that moved into another section (rows keyed by id) | rows keyed by their full content |

### Measurements

Search evaluation (`tests/live/notebook_v81_search_eval.py`, same data and labels as V8.1; results
`tests/live/notebook_v813_search_results.json`):

| set | V8.1.2: P@1 / MRR / nDCG@5 / irrelevant above relevant | V8.1.3 |
|---|---|---|
| synthetic (16 + 2 negative) | 15/16 / 0.969 / 0.987 / 0 | 15/16 / 0.969 / 0.987 / 0 |
| real notebook (13 + 3 negative; labels not confirmed by the user) | 12/13 / 0.962 / 0.972 / 1 | **13/13 / 1.000 / 1.000 / 0** |

The first version of fix 4 dropped partial matches entirely and lost relevant documents (synthetic MRR 0.938, nDCG 0.944:
"Übungen zur bedingten Wahrscheinlichkeit" lost the exercise sheet); replaced by the visible "einzelne Wörter passen"
kind. The V8.1 known miss ("Nullstellen in Abhängigkeit von a" ranked the religion note first) is fixed.

Tests: engine **273 passed** (266 before; 7 new in `tests/test_notebook_v813.py`), Swift **21 passed** (20 before; 1 new
contract test; fixtures regenerated). No migration; schema stays 13. After all inspection: 209 originals byte-identical,
notes / assignments / categories / aliases / links / version groups / page recognition / `hw_items` / `hw_documents`
identical to the baseline taken before the work.

### Not verified / remaining

* V8.1.3 is built (`scripts/build_app.sh`) and checked on copies of the real data, **not installed** — installing needs
  ATLAS to be quit, which was left to the user.
* A *handwritten* import (recognition pipeline, ~15 min per document with the local model) was not run; only Markdown
  imports. The import dialog's handwriting route was not exercised in this session.
* The search race (3) was fixed from the code; it did not reproduce by hand in two attempts.
* Importing into the real notebook files a typed document automatically when recognition is not needed and the evidence is
  clear — in the test copy both test imports created a new folder (Kettenregel; Produktregel und Kettenregel). This is the
  V8 continuous-organisation behaviour, unchanged; it matters before the user imports anything into the real notebook.
* The review crop of a word in reading #5 ("des") is a narrow vertical strip — a stored word box from the 20 Nov run, not a
  display error; left as is.
* "Zu überprüfen" in the sidebar still counts the two readings (#5, #6) — they have no filing; unchanged.
