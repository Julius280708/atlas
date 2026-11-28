# ATLAS V8.2 — organisation only with your approval

Branch `v8.1` (after V8.1.3 `fa1e1be`). Built, **not installed**. Nothing in the real notebook was changed: every
measurement below ran on copies of `~/Library/Application Support/ATLAS` (backup
`~/ATLAS-Backups/pre-v8.2-safety-20261128-1445`, verified before any change).

Why: inspecting V8.1.3 showed that (1) every import filed itself and created folders, (2) a suggestion ("Vorschlag")
also created its folder, and (3) any substantial edit or "Neu verarbeiten" of a filed document re-analysed it and applied
the result at once — on a copy of the real notebook, #3 lost its Physik filing and #1 was turned into a suggestion.

## 1. The rules

| | rule | where it is enforced |
|---|---|---|
| A | **"Neue Dokumente automatisch einordnen"** — default **off**. Off: documents are analysed (subject, folders, confidence, evidence, recognition), the result is a *proposal* in "Notizbuch ordnen"; nothing is filed, no folder created, nothing moved. | `organize.auto_policy` |
| B | On: only a confident result ("automatisch": reliable recognition **and** clear subject) is filed automatically, and **only into folders that already exist**. A missing folder makes the document a proposal ("Neuer Ordner nötig … – wird nur nach deiner Bestätigung angelegt"). | `auto_policy` → dry resolution first; `apply_result` refuses without approval |
| C | **A suggestion never creates a folder** — not automatically, not in bulk approval. With its folder present, bulk approval files it as a suggestion; without, it stays a proposal until you confirm that document individually. | `apply_result` (checked before any write), `apply_all` |
| D | **An existing filing is never replaced by a new analysis.** When a filed document is substantially edited, reprocessed, re-read or re-analysed, the new analysis is stored as a *change proposal*; the primary folder, further subjects/topics, relationships, programme link, tags and genre stay exactly as they are until you approve. An analysis that agrees with the filing simply confirms it. | `auto_policy`; links/programme/tags only change with an applied filing |
| — | Your own assignments are never touched; another reading of the same original is never filed on its own (also not by approval). | `auto_policy`, `approve`, `apply_all` |

**Hard guard.** Folders are created in exactly one function (`taxonomy.create`). Since V8.2 it needs an explicit
`origin`: `"user"` (assignment sheet, "Neuer Ordner", your confirmation) or an automatic origin — and an automatic one
only inside `taxonomy.approved_creation()`, which only the approval paths open. Any other attempt raises
`FolderNotApproved` instead of silently creating a folder. A test fixture records every folder created without approval
and fails the test (all V8.2 tests run under it).

### Every path that can change the organisation (audit)

| path | before V8.2 | now |
|---|---|---|
| import (scan → studio, PDF, Markdown, text), typed note, note edit, studio change, finished/repeated recognition, "Neu analysieren", resumed work after a restart | `organise(apply_now)` → `apply_result` (filed, folders created) | `organise` → `auto_policy` (A–D) |
| "Notizbuch ordnen" → analyse | proposals only | unchanged |
| preview | dry resolution | + existing vs proposed filing, new folders, explanation, approval kind |
| "Ordnung übernehmen" (`apply_all`) | applied every pending analysis, incl. replacing filings | new documents only; listed new folders created; suggestions only into existing folders; changes skipped; optional selection (`ids`); restore point |
| per document "Übernehmen" (`approve`, new) | — | your decision (state *von dir*): folders may be created, an existing filing replaced — or removed when the proposal is "Zu überprüfen"; restore point; refused for a further reading |
| per document "Ablehnen" (`reject`, new) | — | changes nothing; proposed again only after a substantial content change |
| assignment sheet, accept/reject a suggestion, folder create/rename/merge/move/delete, restore point, confirming a version group | explicit user actions | unchanged |
| relationship links (`links.compute`), programme link, tags, genre | recomputed/overwritten on every edit | only with an applied filing; links computed once for a document that has none; genre only fills an empty field |
| duplicate scan of one document | overwrote the group's evidence with that document's pairs (lost #5–#6) and touched the time stamp | evidence merged; an unchanged group is left untouched |

## 2. The approval boundary ("Notizbuch ordnen")

* Setting line with the switch (also in Einstellungen → Notizbuch).
* **"Änderungen an bestehenden Einordnungen – einzeln bestätigen"**: per document *Bisher* (current filing) and
  *Vorschlag* (proposed filing, "neuer Ordner" marked), recognition, and why it differs (e.g. "Die Einordnung unter
  Physik › Festkörperphysik würde entfernt (Fach offen: Physik oder Chemie)", "Hauptordner: … → … (neuer Ordner)",
  "weiteres Fach … entfiele", "Erkennung vorher gut, jetzt schlecht", "Bisher automatisch eingeordnet – jetzt nur noch ein
  Vorschlag"). Buttons **Übernehmen** / **Einordnung entfernen** and **Ablehnen**.
* New documents: the existing lists (automatisch / Vorschläge / zu überprüfen) with per-document **Übernehmen (Ordner
  anlegen)** / **Ablehnen**, and the new folders listed before anything is created.
* **"Ordnung übernehmen"** applies only proposals for new documents (confirmation text says so), behind a restore point.
* Document header: a pending proposal shows "Vorschlag: … wartet auf deine Bestätigung" (or the new verdict next to the
  kept filing) with the same two buttons.

## 3. Tests

* `tests/test_notebook_v82.py` — 34 tests, the twelve required cases, each with the setting **off and on**: new
  Markdown document with clear subject; new handwritten document with good recognition; uncertain recognition; existing
  folder; missing folder; subject change after an edit (filing, further subject, links, programme, tags, genre kept;
  preview; bulk skips; reject; approve + restore point); folder change after reprocessing; recognition getting worse;
  "Vorschlag"; batch of documents (+ approving a selection); reprocessing unchanged content; restart with pending
  proposals (new connection + start-up recovery). Plus: setting default/persistence, the folder guard, API endpoints,
  a further reading can never be approved, re-checking one reading keeps the group evidence; and (§5) the bulk/individual
  folder split, a rejection standing against an identical forced re-analysis, the pending badge, a confirmation that is
  no change.
* Existing tests updated where they encoded the old behaviour (they now approve explicitly, as the user would); tests
  that assert "a suggestion creates its folder" or "a large edit re-files" were changed to assert the new rules.
* Live, on a copy of the real notebook, local model (`tests/live/notebook_v82_e2e.py`, results
  `notebook_v82_e2e_results.json`): **26/26 checks** — re-analysis of #1–#4 keeps all filings (outcomes: #1 Vorschlag,
  #2 confirms its filing, #3 "Fach offen" → would remove, #4 new topic folder); no folder created; links unchanged;
  imports off/on create no folder; preview shows the three changes with explanations; per-document approval + exact undo;
  bulk approval does not touch #1–#4; rejection keeps everything; restart keeps proposals; 209 originals byte-identical;
  recognition data and the version group unchanged.

## 4. Limitations

* Approving a single document records it as *your* decision (state "von dir zugeordnet", like the assignment sheet):
  it is then never changed automatically and counts as a verified example for classification learning.
* "Ablehnen" is remembered until the document's content changes substantially; an identical re-analysis — also a forced
  "Neu analysieren" — is not proposed again (a *different* result of a forced re-analysis is a new proposal).
* A document filed automatically **before** V8.2 is protected by D like any other; its earlier state ("automatisch") is
  shown as *Bisher*.
* With the setting off, new documents get relationships to other documents once (computed for a document that has none),
  but no filing, programme link or tags until approval.
* The pending analyses that already exist in the real notebook (made by V8.1.2's preview) keep their version; the preview
  treats them as before.

## 5. Visual and interaction verification (before installation)

Done with the V8.2 build on disposable copies of the real notebook only (second instance, `ATLAS_DATA_DIR` = copy,
`ATLAS_NO_BACKGROUND=1`); the live notebook was compared byte for byte before and after. Screenshots:
`docs/screenshots/v8.2/` (light and dark; `90-`/`91-` show the state before the fixes below).

| | interaction (on the copy) | result |
|---|---|---|
| A | setting default; ON; restart; OFF; restart | OFF by default; ON and OFF each survive a restart (stored `org.auto_file_new`) |
| B | "Ablehnen" for #1 in the organiser | only #1's `pending/proposal/rejected` and one log line changed; filing, genre, links identical; restart keeps it; ordinary re-trigger skipped ("Inhalt unverändert"); forced "Neu analysieren" with the same verdict → stays rejected (**fixed**, see below) |
| C | "Übernehmen (Ordner anlegen)" for #4 | restore point written first; then exactly: 2 folders (origin `user`), #4's filing (state `user`), #4's tags, `subject`, `class_confidence`, one learning example, one log line; nothing for any other document; "Zurückkehren…" restored the state exactly (**fixed**: tags and learning example too) |
| D | "Ordnung übernehmen" with #7 pending | confirmation names the folders; exactly "Mathematik › Analysis › Kettenregel" created, only #7 filed, #3/#4 untouched, restore point first. A suggestion whose folder is missing (built from #7's real analysis): automatic path OFF/ON, `apply_result`, bulk approval — no folder; the guard raises; only the explicit per-document confirmation created it |
| E | #5/#6 (further readings of #3) | approve refused ("Weitere Lesung desselben Originals wie Dokument #3"), automatic path and bulk never file them, header shows no approve buttons; re-checking #3, #5, #6 one by one keeps all three evidence pairs; group rows unchanged, still a proposal |

Defects found and fixed in this round (each with a test that fails without the fix):

1. **"Neue Kategorien" mixed bulk and individual folders.** #4's change folders were listed next to the folder "Ordnung
   übernehmen" creates, under a confirmation saying "die oben gezeigten neuen Ordner werden angelegt". Now two lists:
   "Neue Ordner bei „Ordnung übernehmen“" and "Neue Ordner nur bei einzelner Bestätigung", each with the document
   numbers; the confirmation text refers to the first list only (`preview.new_categories[].on_bulk / note_ids`).
2. **Header "Übernehmen" did not say it creates folders** (the organiser said "Übernehmen (Ordner anlegen)"). The header
   now asks `GET /notebook/proposals/{id}/folders` and labels the button the same way; buttons no longer truncate.
3. **A rejection did not stand against a forced re-analysis.** After "Ablehnen", "Neu analysieren" with the same verdict
   raised the same proposal again. Now it stays rejected while the content is unchanged.
4. **Restore point after a single approval kept tags and the learning example.** Restore points now also record
   `note_tags` and the learning feedback; undoing removes tags and learning examples added after the restore point.
5. **Pending badge overcounted** (matched a nested, outdated `"pending": true`): now counts the top-level flag only.
6. **Organiser did not refresh** restore points / learning counts after a per-document decision.
7. **Preview crashed on analyses from an older version** (no `approval` field) — introduced by fix 1, caught by the full
   suite before anything was committed.
8. **A pending analysis identical to the filing was shown as an "Änderung"** (found on a fresh copy of the real
   notebook: #2's V8.1.2 analysis). It is now a confirmation — no approve/reject asked, "bereits so eingeordnet";
   "Ordnung übernehmen" clears it without any change.
9. Cosmetic: already-filed documents in "Automatisch einordnen" say "bereits so eingeordnet"; button sizes consistent.

Not changed (noted): approving sets `notes.subject` to the top-level folder, as the assignment sheet always did; a
further reading can still be filed by *you* through the assignment sheet ("Zuordnen…"); unused tag names stay in the tag
list after an undo (no document refers to them).
