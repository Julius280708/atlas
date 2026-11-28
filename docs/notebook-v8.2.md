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

* `tests/test_notebook_v82.py` — 30 tests, the twelve required cases, each with the setting **off and on**: new
  Markdown document with clear subject; new handwritten document with good recognition; uncertain recognition; existing
  folder; missing folder; subject change after an edit (filing, further subject, links, programme, tags, genre kept;
  preview; bulk skips; reject; approve + restore point); folder change after reprocessing; recognition getting worse;
  "Vorschlag"; batch of documents (+ approving a selection); reprocessing unchanged content; restart with pending
  proposals (new connection + start-up recovery). Plus: setting default/persistence, the folder guard, API endpoints,
  a further reading can never be approved, re-checking one reading keeps the group evidence.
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
* "Ablehnen" is remembered until the document's content changes substantially; an identical re-analysis is not proposed
  again.
* A document filed automatically **before** V8.2 is protected by D like any other; its earlier state ("automatisch") is
  shown as *Bisher*.
* With the setting off, new documents get relationships to other documents once (computed for a document that has none),
  but no filing, programme link or tags until approval.
* The pending analyses that already exist in the real notebook (made by V8.1.2's preview) keep their version; the preview
  treats them as before.
