"""V8.2 — organisation only with the user's approval (docs/notebook-v8.2.md).

A  "Neue Dokumente automatisch einordnen" (default OFF): analyses become proposals, nothing is filed or created.
B  even when ON: automatic filing only into folders that exist; a missing folder waits for confirmation.
C  a suggestion ("Vorschlag") never creates a folder — on any path.
D  an existing filing is never replaced by a new analysis without approval (edit, reprocessing, worse recognition).
Approval: "Ordnung übernehmen" (new documents, behind a restore point) or per document (Übernehmen / Ablehnen)."""
from __future__ import annotations

import json

import pytest

from atlas_engine.db import jloads
from atlas_engine.notebook import links as LK
from atlas_engine.notebook import notes as N
from atlas_engine.notebook import organize as ORG
from atlas_engine.notebook import reorganise as RO
from atlas_engine.notebook import taxonomy as T
from atlas_engine.notebook import unify as U
from tests.test_notebook_v8 import ABL, Model
from tests.test_notebook_v81 import _img, _studio

MARKT = "Angebot und Nachfrage bestimmen den Marktpreis; das Gleichgewicht liegt im Schnittpunkt der Kurven. " * 4


def cls(db, nid) -> dict:
    return jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (nid,)), {}) or {}


def filing(db, nid) -> list[tuple]:
    return sorted((T.label(db, r["subject_id"]), r["role"], r["state"]) for r in
                  db.q("SELECT subject_id, role, state FROM note_subjects WHERE note_id=?", (nid,)))


def folders(db) -> set[str]:
    return {T.label(db, r["id"]) for r in db.q("SELECT id FROM subjects")}


def existing(db, *paths):
    """Folders the user already has (created by the user, as with "Neuer Ordner")."""
    for p in paths:
        parent = None
        for name in p:
            parent = T.find(db, name, parent) or T.create(db, name, parent, "user")


def auto(db, on: bool):
    ORG.set_auto_file(db, on)


@pytest.fixture(autouse=True)
def no_silent_folders(monkeypatch):
    """Every automatic folder creation outside an approval is a test failure (the guard raises — and this records it
    even where a caller might swallow the error)."""
    seen = []
    real = T.create

    def guarded(db, name, parent_id, origin):
        sid = real(db, name, parent_id, origin)          # raises for an unapproved automatic folder (the guard)
        if origin != "user" and not T.creation_approved():
            seen.append(name)                            # reached only if a folder was really created without approval
        return sid
    monkeypatch.setattr(T, "create", guarded)
    yield
    assert not seen, f"folder creation without approval: {seen}"


async def filed_note(db, body=ABL, title="Ableitungen", llm=None):
    """A document that is already filed (approved once), as #1–#4 in the real notebook."""
    llm = llm or Model()
    nid = N.create_typed(db, title=title, body=body)
    await ORG.organise(db, llm, nid)
    await RO.apply_all(db, llm, ids=[nid])
    assert filing(db, nid), "fixture: document should be filed"
    return nid


# ---------------------------------------------------------------------------------------------------------- setting
def test_setting_defaults_to_off_and_persists(fake_engine):
    db = fake_engine.db
    assert ORG.auto_file_enabled(db) is False
    ORG.set_auto_file(db, True)
    from atlas_engine.db import Database
    assert ORG.auto_file_enabled(Database(fake_engine.paths)) is True           # a fresh connection = after a restart
    ORG.set_auto_file(db, False)
    assert ORG.auto_file_enabled(Database(fake_engine.paths)) is False


def test_the_folder_guard(fake_engine):
    db = fake_engine.db
    with pytest.raises(T.FolderNotApproved):
        T.create(db, "Mathematik", None, "auto")
    assert not folders(db)
    T.create(db, "Mathematik", None, "user")                                     # the user may always create
    with T.approved_creation():
        T.create(db, "Analysis", T.find(db, "Mathematik", None), "auto")
    assert folders(db) == {"Mathematik", "Mathematik › Analysis"}


# ------------------------------------------------------------------------------------ 1 new Markdown, clear subject
@pytest.mark.parametrize("on", [False, True])
async def test_1_new_markdown_with_clear_subject(fake_engine, tmp_path, on):
    db, paths = fake_engine.db, fake_engine.paths
    auto(db, on)
    f = tmp_path / "Ableitungen.md"
    f.write_text(ABL)
    nid = N.import_text(db, paths, f)
    out = await ORG.organise(db, Model(), nid)
    assert filing(db, nid) == [] and folders(db) == set()                        # nothing filed, no folder (A / B)
    c = cls(db, nid)
    assert c["pending"] and c["path"][:2] == ["Mathematik", "Analysis"] and c["confidence"] == "hoch"
    assert c["proposal"]["kind"] == ("new_folder" if on else "new")
    assert out["applied"]["applied"] is False
    pv = await RO.preview(db, Model())
    d = next(x for x in pv["documents"] if x["note_id"] == nid)
    assert d["approval"] == "bulk" and d["current"] == [] and d["proposed"][0]["new"] is True
    assert "Mathematik › Analysis" in [x["path"] for x in pv["new_categories"]]   # the folder is shown before creation
    await RO.apply_all(db, Model())                                               # "Ordnung übernehmen"
    assert filing(db, nid)[0][0].startswith("Mathematik › Analysis") and filing(db, nid)[0][2] == "auto"


# ------------------------------------------------------------------------- 2 new handwritten, reliable recognition
@pytest.mark.parametrize("on", [False, True])
async def test_2_new_handwriting_with_good_recognition(fake_engine, tmp_path, on):
    db, paths = fake_engine.db, fake_engine.paths
    auto(db, on)
    existing(db, ["Mathematik", "Analysis", "Ableitungen"])
    nid = _studio(db, paths, _img(tmp_path / "abl.png", "abl"), ABL, open_words=0, regions=(20, 20), title="Ableitungen")
    await ORG.organise(db, Model(), nid)
    c = cls(db, nid)
    assert c["recognition_level"] == "gut"
    if on:     # confident, reliable recognition, folder exists → filed automatically (B allows this)
        assert filing(db, nid) == [("Mathematik › Analysis › Ableitungen", "primary", "auto")] and not c.get("pending")
    else:
        assert filing(db, nid) == [] and c["pending"]
    assert folders(db) == {"Mathematik", "Mathematik › Analysis", "Mathematik › Analysis › Ableitungen"}


# ---------------------------------------------------------------------------------- 3 new, uncertain recognition
@pytest.mark.parametrize("on", [False, True])
async def test_3_new_document_with_uncertain_recognition(fake_engine, tmp_path, on):
    db, paths = fake_engine.db, fake_engine.paths
    auto(db, on)
    nid = _studio(db, paths, _img(tmp_path / "x.png", "x"), ABL, open_words=40, regions=(20, 14), title="Notiz")
    await ORG.organise(db, Model(), nid)
    assert cls(db, nid)["recognition_level"] == "schlecht"
    assert filing(db, nid) == [] and folders(db) == set()
    await RO.apply_all(db, Model())                     # even approving the preview creates no folder from uncertain text
    assert folders(db) == set()


# ------------------------------------------------------------------------------- 4 / 5 existing vs missing folder
@pytest.mark.parametrize("on", [False, True])
async def test_4_new_document_for_an_existing_folder(fake_engine, on):
    db = fake_engine.db
    auto(db, on)
    existing(db, ["Mathematik", "Analysis", "Ableitungen"])
    before = folders(db)
    nid = N.create_typed(db, title="Ableitungen 2", body=ABL)
    await ORG.organise(db, Model(), nid)
    assert folders(db) == before
    assert filing(db, nid) == ([("Mathematik › Analysis › Ableitungen", "primary", "auto")] if on else [])


@pytest.mark.parametrize("on", [False, True])
async def test_5_new_document_for_a_missing_folder(fake_engine, on):
    db = fake_engine.db
    auto(db, on)
    existing(db, ["Mathematik", "Analysis"])
    nid = N.create_typed(db, title="Ableitungen", body=ABL)
    await ORG.organise(db, Model(), nid)
    assert filing(db, nid) == [] and folders(db) == {"Mathematik", "Mathematik › Analysis"}
    c = cls(db, nid)
    assert c["pending"] and (c["proposal"]["kind"] == "new_folder") == on
    if on:
        assert "Ableitungen" in c["proposal"]["reason"]
    # per-document confirmation creates the folder — as the user's decision
    out = await ORG.approve(db, Model(), nid)
    assert "Mathematik › Analysis › Ableitungen" in out["new_categories"]
    assert filing(db, nid) == [("Mathematik › Analysis › Ableitungen", "primary", "user")]
    assert db.scalar("SELECT origin FROM subjects WHERE name='Ableitungen'") == "user"


# ------------------------------------------------------------------ 6 existing document, subject changes (edit)
@pytest.mark.parametrize("on", [False, True])
async def test_6_substantial_edit_never_replaces_the_filing(fake_engine, on):
    db = fake_engine.db
    auto(db, True)
    nid = await filed_note(db)
    other = await filed_note(db, ABL + " Kettenregel und Produktregel im Vergleich.", "Ableitungen Übung")
    auto(db, on)
    with T.approved_creation():                       # a secondary subject and a programme link as further organisation
        sec = T.create(db, "Physik", None, "user")
    db.exec("INSERT INTO note_subjects(note_id, subject_id, role, state, created_at) VALUES(?,?,?,?,?)", (nid, sec, "secondary", "auto", "x"))
    pid = db.exec("INSERT INTO programmes(title, subject, goal, language, status, created_at, updated_at) "
                  "VALUES('P','Mathematik','g','de','active','x','x')")
    db.exec("UPDATE notes SET programme_id=? WHERE id=?", (pid, nid))
    LK.compute(db, nid)
    links_before = db.q("SELECT * FROM note_links ORDER BY a, b, kind")
    tags_before = db.q("SELECT * FROM note_tags WHERE note_id=?", (nid,))
    before, genre = filing(db, nid), db.scalar("SELECT genre FROM notes WHERE id=?", (nid,))
    N.update(db, nid, {"body": MARKT})
    out = await ORG.organise(db, Model(), nid)
    assert out["path"][0] == "Wirtschaft" and out["applied"]["pending"]
    # D: filing, secondary subject, links, programme, tags, genre — all exactly as before
    assert filing(db, nid) == before and db.q("SELECT * FROM note_links ORDER BY a, b, kind") == links_before
    assert db.scalar("SELECT programme_id FROM notes WHERE id=?", (nid,)) == pid
    assert db.q("SELECT * FROM note_tags WHERE note_id=?", (nid,)) == tags_before
    assert db.scalar("SELECT genre FROM notes WHERE id=?", (nid,)) == genre
    assert not T.find(db, "Wirtschaft", None)
    pv = await RO.preview(db, Model())
    d = next(x for x in pv["documents"] if x["note_id"] == nid)
    assert d["approval"] == "individual" and d["current"][0]["label"].startswith("Mathematik")
    assert d["proposed"][0]["label"].startswith("Wirtschaft") and d["proposed"][0]["new"]
    assert any(e.startswith("Hauptordner: Mathematik") for e in d["explanation"])
    assert any("entfiele" in e for e in d["explanation"])                       # the secondary subject would go
    # bulk approval never replaces an existing filing
    res = await RO.apply_all(db, Model())
    assert nid in res["skipped_changes"] and filing(db, nid) == before
    # rejecting keeps everything
    ORG.reject(db, nid)
    assert filing(db, nid) == before and not cls(db, nid)["pending"] and cls(db, nid)["rejected"]
    assert not any(x["note_id"] == nid and x["pending"] for x in (await RO.preview(db, Model()))["documents"])
    assert filing(db, other)                                                    # the other document untouched


async def test_6b_approving_a_change_replaces_the_filing_with_a_restore_point(fake_engine):
    db = fake_engine.db
    auto(db, True)
    nid = await filed_note(db)
    before = filing(db, nid)
    N.update(db, nid, {"body": MARKT})
    await ORG.organise(db, Model(), nid)
    tags0 = db.q("SELECT * FROM note_tags ORDER BY 1, 2")
    feedback0 = db.q("SELECT * FROM org_feedback ORDER BY id")
    out = await ORG.approve(db, Model(), nid)
    assert filing(db, nid)[0][0].startswith("Wirtschaft") and filing(db, nid)[0][2] == "user"
    assert len(db.q("SELECT * FROM org_feedback")) == len(feedback0) + 1           # a verified learning example
    T.rollback(db, out["snapshot"])                                              # and it can be undone exactly
    assert filing(db, nid) == before and not T.find(db, "Wirtschaft", None)
    assert cls(db, nid)["pending"]                                               # the proposal waits again
    # V8.2 (found in the interaction test): the undone approval keeps neither its tags nor its learning example
    assert db.q("SELECT * FROM note_tags ORDER BY 1, 2") == tags0
    assert db.q("SELECT * FROM org_feedback ORDER BY id") == feedback0


# ------------------------------------------------------------------- 7 existing handwritten, folder changes (reprocess)
@pytest.mark.parametrize("on", [False, True])
async def test_7_reprocessing_that_changes_the_folder_keeps_the_filing(fake_engine, tmp_path, on):
    from atlas_engine.handwriting import store as S
    db, paths = fake_engine.db, fake_engine.paths
    auto(db, True)
    existing(db, ["Mathematik", "Analysis", "Ableitungen"])
    nid = _studio(db, paths, _img(tmp_path / "h.png", "h"), ABL, open_words=0, regions=(20, 20), title="Mitschrift")
    await ORG.organise(db, Model(), nid)
    before = filing(db, nid)
    assert before
    auto(db, on)
    did = db.scalar("SELECT hw_doc_id FROM notes WHERE id=?", (nid,))
    S.write_source(paths, S.get(db, did), "\\begin{document}\n% ===== Originalseite 1 =====\n\\originalseite{1}\n" + MARKT
                   + "\n\\end{document}", reason="neu gelesen")
    U.sync_hw(db, paths, did)                                                    # what "Neu verarbeiten" ends with
    await ORG.organise(db, Model(), nid)
    assert filing(db, nid) == before and cls(db, nid)["pending"] and cls(db, nid)["proposal"]["kind"] == "change"
    assert not T.find(db, "Wirtschaft", None)


# -------------------------------------------------------------------------- 8 existing, recognition gets worse
@pytest.mark.parametrize("on", [False, True])
async def test_8_worse_recognition_does_not_silently_unfile(fake_engine, tmp_path, on):
    from atlas_engine.handwriting import store as S
    db, paths = fake_engine.db, fake_engine.paths
    auto(db, True)
    existing(db, ["Mathematik", "Analysis", "Ableitungen"])
    nid = _studio(db, paths, _img(tmp_path / "r.png", "r"), ABL, open_words=0, regions=(20, 20), title="Ableitungen")
    await ORG.organise(db, Model(), nid)
    before = filing(db, nid)
    auto(db, on)
    did = db.scalar("SELECT hw_doc_id FROM notes WHERE id=?", (nid,))
    for k in range(40):                                  # a new reading with many uncertain words
        db.exec("INSERT INTO hw_items(doc_id, page, kind, reading, status, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                (did, 1, "word", f"w{k}", "open", "x", "x"))
    S.write_source(paths, S.get(db, did), "\\begin{document}\n% ===== Originalseite 1 =====\n\\originalseite{1}\n"
                   + "Ableitung ?? Steigung ?? Grenzwert ?? Funktion. " * 6 + "\n\\end{document}", reason="neu gelesen")
    U.sync_hw(db, paths, did)
    await ORG.organise(db, Model(), nid)
    c = cls(db, nid)
    assert c["recognition_level"] == "schlecht"
    assert filing(db, nid) == before                                             # not removed silently
    assert c["pending"] and c["proposal"]["kind"] == "change" and ORG.outcome_of(c) == "review"
    d = next(x for x in (await RO.preview(db, Model()))["documents"] if x["note_id"] == nid)
    assert any(e.startswith("Erkennung vorher gut, jetzt schlecht") for e in d["explanation"])
    assert d["removes_filing"] and any("würde entfernt" in e for e in d["explanation"])


# ------------------------------------------------------------------------------------------- 9 "Vorschlag"
@pytest.mark.parametrize("on", [False, True])
async def test_9_a_suggestion_never_creates_a_folder(fake_engine, on):
    db = fake_engine.db
    auto(db, on)
    nid = N.create_typed(db, title="Ableitungen", body=ABL)
    await ORG.organise(db, Model("mittel"), nid)
    c = cls(db, nid)
    assert c["confidence"] == "mittel" and c["pending"] and filing(db, nid) == [] and folders(db) == set()
    res = await RO.apply_all(db, Model("mittel"))                 # even "Ordnung übernehmen" creates no folder for it
    assert folders(db) == set() and filing(db, nid) == [] and res["applied"]["waiting_for_folder"] == 1
    assert cls(db, nid)["pending"]
    existing(db, ["Mathematik", "Analysis", "Ableitungen"])
    await RO.apply_all(db, Model("mittel"))                       # with the folder present: filed as a suggestion
    assert filing(db, nid) == [("Mathematik › Analysis › Ableitungen", "primary", "suggested")]


# ------------------------------------------------------------------------------------------ 10 batch import
@pytest.mark.parametrize("on", [False, True])
async def test_10_batch_of_documents(fake_engine, tmp_path, on):
    db, paths = fake_engine.db, fake_engine.paths
    auto(db, on)
    existing(db, ["Mathematik", "Analysis", "Ableitungen"])
    ids = []
    for i, body in enumerate([ABL, ABL + " Beispiel zwei.", MARKT, "Kraft und Impuls in der Mechanik, Newton. " * 5]):
        f = tmp_path / f"doc{i}.md"
        f.write_text(body)
        ids.append(N.import_text(db, paths, f))
    for nid in ids:                                       # one background job per imported file
        await ORG.organise(db, Model(), nid)
    expect = {"Mathematik", "Mathematik › Analysis", "Mathematik › Analysis › Ableitungen"}
    assert folders(db) == expect
    filed = [n for n in ids if filing(db, n)]
    assert filed == (ids[:2] if on else [])               # only into the existing folder, only when ON
    pv = await RO.preview(db, Model())
    assert {x["path"].split(" › ")[0] for x in pv["new_categories"]} >= {"Wirtschaft", "Physik"}
    await RO.apply_all(db, Model(), ids=[ids[2]])         # approve one selected document only
    assert filing(db, ids[2]) and not filing(db, ids[3]) and T.find(db, "Wirtschaft", None)
    assert not T.find(db, "Physik", None)


# ------------------------------------------------------------------------------------------ 11 reprocessing
@pytest.mark.parametrize("on", [False, True])
async def test_11_reprocessing_an_unchanged_document_changes_nothing(fake_engine, on):
    db = fake_engine.db
    auto(db, True)
    nid = await filed_note(db)
    LK.compute(db, nid)
    before, links = filing(db, nid), db.q("SELECT * FROM note_links ORDER BY a, b")
    auto(db, on)
    out = await ORG.organise(db, Model(), nid, force=True)          # "Neu analysieren"
    assert filing(db, nid) == before and db.q("SELECT * FROM note_links ORDER BY a, b") == links
    assert out["applied"].get("kept") and not cls(db, nid).get("pending")
    # a different model answer on the same content is a proposal, not a change
    class Other(Model):
        async def chat_json(self, role, messages, schema, **k):
            r = await super().chat_json(role, messages, schema, **k)
            if "gleich" not in r:
                r.update(teilgebiet="Differentialrechnung", thema="")
            return r
    await ORG.organise(db, Other(), nid, force=True)
    assert filing(db, nid) == before and cls(db, nid)["pending"]


# ------------------------------------------------------------------------------- 12 restart with pending proposals
@pytest.mark.parametrize("on", [False, True])
async def test_12_restart_with_pending_proposals(fake_engine, on):
    from atlas_engine.db import Database
    from atlas_engine.recovery import resume_all
    db = fake_engine.db
    auto(db, True)
    filed = await filed_note(db)
    auto(db, on)
    N.update(db, filed, {"body": MARKT})
    await ORG.organise(db, Model(), filed)                              # pending change
    new = N.create_typed(db, title="Neu", body="Kraft und Impuls in der Mechanik, Newton. " * 5)
    await ORG.organise(db, Model(), new)                                # pending new (Physik missing)
    state = (filing(db, filed), filing(db, new), folders(db))
    # restart: a new connection, the start-up work of server.lifespan (unification check, resuming interrupted work)
    fake_engine.db = Database(fake_engine.paths)
    db2 = fake_engine.db
    U.inventory(db2, fake_engine.paths)
    resume_all(fake_engine)
    for j in fake_engine.jobs.active():
        await j.get("task") if j.get("task") else None
    assert (filing(db2, filed), filing(db2, new), folders(db2)) == state
    assert cls(db2, filed)["pending"] and cls(db2, new)["pending"]
    pv = await RO.preview(db2, Model())
    assert {x["note_id"] for x in pv["documents"] if x["pending"]} >= {filed, new}


# -------------------------------------------------------------------------- invariant: no path bypasses the rules
async def test_api_endpoints_and_the_document_header_use_the_same_rules(fake_engine, tmp_path):
    """Every automatic trigger ends in organise(); approve/reject only change what they say."""
    from fastapi.testclient import TestClient

    from atlas_engine.server import create_app
    app = create_app(fake_engine)
    with TestClient(app) as c:
        assert c.get("/notebook/settings").json() == {"auto_file": False}
        assert c.put("/notebook/settings", json={"auto_file": True}).json() == {"auto_file": True}
        assert c.put("/notebook/settings", json={"auto_file": False}).json() == {"auto_file": False}
        nid = N.create_typed(fake_engine.db, title="Ableitungen", body=ABL)
        await ORG.organise(fake_engine.db, Model(), nid)
        assert c.post(f"/notebook/proposals/{nid}/reject").status_code == 200
        assert c.post(f"/notebook/proposals/{nid}/reject").status_code == 400          # nothing pending any more
        assert filing(fake_engine.db, nid) == [] and folders(fake_engine.db) == set()
        log = [json.loads(r["data"]) for r in fake_engine.db.q("SELECT data FROM org_log WHERE kind='rejected'")]
        assert log and log[0]["kept"] == []


async def test_a_further_reading_can_never_be_approved_on_its_own(fake_engine, tmp_path):
    """Found on the copy of the real notebook: a proposal made before a version group existed could be approved and
    filed a further reading separately. Approval now refuses it; the canonical reading carries the filing."""
    from atlas_engine.notebook import duplicates as DUP
    db, paths = fake_engine.db, fake_engine.paths
    existing(db, ["Mathematik", "Analysis", "Ableitungen"])
    src = _img(tmp_path / "Test.png")
    a = _studio(db, paths, src, ABL + " Lesung eins", open_words=2)
    await ORG.organise(db, Model(), a)                                   # pending proposal, no group yet
    b = _studio(db, paths, src, ABL + " Lesung zwei", open_words=0)
    DUP.scan(db)
    assert DUP.version_of(db, a) == b and cls(db, a)["pending"]
    with pytest.raises(ValueError, match="Weitere Lesung"):
        await ORG.approve(db, Model(), a)
    assert filing(db, a) == []
    assert ORG.view(db, a)["version_of"] == b


def test_rechecking_one_reading_keeps_the_whole_group_evidence(fake_engine, tmp_path):
    """Found on the copy of the real notebook: re-checking #3 alone replaced the group's evidence with #3's own pairs
    (the #5–#6 pair vanished) and touched the group although nothing had changed."""
    from atlas_engine.notebook import duplicates as DUP
    db, paths = fake_engine.db, fake_engine.paths
    src = _img(tmp_path / "Test.png")
    a = _studio(db, paths, src, ABL + " eins", open_words=3)
    b = _studio(db, paths, src, ABL + " zwei", open_words=2)
    c = _studio(db, paths, src, ABL + " drei", open_words=1)
    DUP.scan(db)
    row = db.one("SELECT * FROM doc_groups")
    pairs = {(p["a"], p["b"]) for p in json.loads(row["evidence"])["pairs"]}
    assert pairs == {(a, b), (a, c), (b, c)}
    DUP.scan(db, [a])                                                     # what an edit of one reading triggers
    assert db.one("SELECT * FROM doc_groups") == row                      # unchanged, not even the time stamp


async def test_preview_separates_folders_of_bulk_approval_from_individual_ones(fake_engine):
    """Found in the V8.2 UI inspection: "Neue Kategorien" listed the folders of a change to an existing filing next to
    those "Ordnung übernehmen" creates, under a confirmation saying "die oben gezeigten neuen Ordner werden angelegt".
    The preview now marks which folders bulk approval really creates; per document, the header asks the same."""
    from fastapi.testclient import TestClient

    from atlas_engine.server import create_app
    db = fake_engine.db
    auto(db, True)
    changed = await filed_note(db)
    auto(db, False)
    N.update(db, changed, {"body": MARKT})
    await ORG.organise(db, Model(), changed)                       # change proposal → Wirtschaft (new folder)
    fresh = N.create_typed(db, title="Kettenregel", body=ABL + " Kettenregel für verkettete Funktionen.")
    await ORG.organise(db, Model(), fresh)                         # new document, OFF → proposal
    pv = await RO.preview(db, Model())
    cats = {c["path"]: c for c in pv["new_categories"]}
    wirtschaft = [c for p, c in cats.items() if p.startswith("Wirtschaft")]
    assert wirtschaft and all(not c["on_bulk"] and c["note_ids"] == [changed] for c in wirtschaft)
    on_bulk = {p for p, c in cats.items() if c["on_bulk"]}
    before = folders(db)
    res = await RO.apply_all(db, Model())
    assert set(res["new_categories"]) == on_bulk                    # exactly what the confirmation listed
    assert folders(db) - before == on_bulk and not T.find(db, "Wirtschaft", None)
    with TestClient(create_app(fake_engine)) as c:
        got = c.get(f"/notebook/proposals/{changed}/folders").json()["new_folders"]
        assert got and all(p.startswith("Wirtschaft") for p in got)  # the header's button says "Ordner anlegen"
        assert c.get(f"/notebook/proposals/{fresh}/folders").json()["new_folders"] == []   # filed: nothing pending
        assert c.post(f"/notebook/proposals/{changed}/reject").status_code == 200
        assert c.get(f"/notebook/proposals/{changed}/folders").json()["new_folders"] == []
    assert not T.find(db, "Wirtschaft", None)


async def test_a_rejection_stands_against_an_identical_forced_reanalysis(fake_engine):
    """Found in the V8.2 interaction test on the copy: after "Ablehnen", a forced "Neu analysieren" that came to the
    same result raised the same proposal again. Now it stays rejected while the content is unchanged; a substantial
    content change is analysed afresh and may be proposed again."""
    db = fake_engine.db
    auto(db, True)
    nid = await filed_note(db)
    auto(db, False)
    N.update(db, nid, {"body": MARKT})
    await ORG.organise(db, Model(), nid)
    before = filing(db, nid)
    assert cls(db, nid)["pending"]
    ORG.reject(db, nid)
    out = await ORG.organise(db, Model(), nid, force=True)          # identical content, identical analysis
    assert out["applied"].get("rejected") and not cls(db, nid)["pending"] and cls(db, nid)["rejected"]
    assert filing(db, nid) == before
    assert not any(d["note_id"] == nid and d["pending"] for d in (await RO.preview(db, Model()))["documents"])
    N.update(db, nid, {"body": MARKT + " Preiselastizität der Nachfrage und Marktformen im Vergleich. " * 3})
    await ORG.organise(db, Model(), nid)                            # content changed: a new proposal is legitimate
    assert cls(db, nid)["pending"] and not cls(db, nid).get("rejected") and filing(db, nid) == before


async def test_the_pending_badge_counts_only_waiting_proposals(fake_engine):
    """Found in the V8.2 UI inspection: after approving a change the sidebar badge still counted the document — the
    count matched a nested, outdated "pending" inside the stored classification."""
    from fastapi.testclient import TestClient

    from atlas_engine.server import create_app
    db = fake_engine.db
    auto(db, True)
    nid = await filed_note(db)
    auto(db, False)
    N.update(db, nid, {"body": MARKT})
    await ORG.organise(db, Model(), nid)
    with TestClient(create_app(fake_engine)) as c:
        assert c.get("/notebook/overview").json()["pending"] == 1
        assert c.post(f"/notebook/proposals/{nid}/approve").status_code == 200
        assert '"pending": true' in db.scalar("SELECT classification FROM notes WHERE id=?", (nid,))   # the nested record
        assert c.get("/notebook/overview").json()["pending"] == 0


async def test_a_pending_analysis_that_agrees_with_the_filing_is_no_change(fake_engine):
    """Found on a fresh copy of the real notebook: #2's pending V8.1.2 analysis agrees exactly with its filing, yet the
    preview listed it as an "Änderung" with nothing to explain (approving would only have turned "automatisch" into
    "von dir"). It is now a confirmation: no approval asked, and "Ordnung übernehmen" clears it without any change."""
    from fastapi.testclient import TestClient

    from atlas_engine.server import create_app
    db = fake_engine.db
    auto(db, True)
    nid = await filed_note(db)
    auto(db, False)
    c = cls(db, nid)
    c["pending"] = True                                          # as left by the V8.1.2 preview analysis
    db.exec("UPDATE notes SET classification=? WHERE id=?", (json.dumps(c), nid))
    before = filing(db, nid)
    pv = await RO.preview(db, Model())
    d = next(x for x in pv["documents"] if x["note_id"] == nid)
    assert d["confirms"] and d["approval"] is None and not d["explanation"]
    assert pv["stats"].get("changes", 0) == 0 and pv["stats"].get("confirmations") == 1
    with TestClient(create_app(fake_engine)) as cl:
        assert cl.get(f"/notebook/proposals/{nid}/folders").json() == {"new_folders": [], "confirms": True}
    res = await RO.apply_all(db, Model())
    assert res["applied"]["confirmed"] == 1 and nid not in res["skipped_changes"]
    assert filing(db, nid) == before and not cls(db, nid)["pending"]
