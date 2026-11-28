"""V8.1.3 — regression tests for the defects found by inspecting the installed V8.1.2 on the real notebook (dark mode,
search, handwriting studio, import, assignment sheet): see docs/notebook-v8.1.md §12."""
from __future__ import annotations

from PIL import Image

from atlas_engine.handwriting.api import layout_view
from atlas_engine.notebook import duplicates as DUP
from atlas_engine.notebook import notes as N
from atlas_engine.notebook import organize as ORG
from atlas_engine.notebook import taxonomy as T
from tests.test_notebook_v8 import Model
from tests.test_notebook_v81 import METALL, _img, _studio
from tests.test_notebook_v8 import _org


def _page(tmp_path):
    p = tmp_path / "p1.png"
    Image.new("RGB", (100, 100), "white").save(p)
    return [p]


def test_regions_of_older_readings_are_not_shown_as_unread(tmp_path):
    """The two studio readings of Test.pdf (V2/V4 pipeline) store their text as primary/second, without "final":
    "Originalseiten" said "14 Bereiche, 0 bestätigt, 14 nicht gelesen" and drew every region red."""
    rec = {"pages": [{"page": 1, "regions": [
        {"rid": "p1-r01", "box": [0, 0, 10, 10], "status": "read", "primary": "Metallische Bindung", "second": "Metallische Bindung"},
        {"rid": "p1-r02", "box": [0, 10, 10, 20], "status": "second_only", "primary": "", "second": "Elektronengas"},
        {"rid": "p1-r03", "box": [0, 20, 10, 30], "status": "unread", "primary": "", "second": ""},
        {"rid": "p1-r04", "box": [0, 30, 10, 40], "status": "noise", "primary": "x"},
        {"rid": "p1-r05", "box": [0, 40, 10, 50], "status": "read", "primary": "Katalysator", "second": "Kristallgitter", "items": 1},
    ]}]}
    regs = {r["rid"]: r for r in layout_view(rec, _page(tmp_path))["pages"][0]["regions"]}
    assert regs["p1-r01"]["kind"] == "text" and regs["p1-r01"]["reading"] == "Metallische Bindung"
    assert regs["p1-r01"]["second"] is None                                    # same as the reading: not repeated
    assert regs["p1-r02"]["kind"] == "text" and regs["p1-r02"]["reading"] == "Elektronengas"
    assert regs["p1-r03"]["kind"] == "unread" and regs["p1-r03"]["reading"] is None
    assert "p1-r04" not in regs
    assert regs["p1-r05"]["second"] == "Kristallgitter" and regs["p1-r05"]["open_items"] == 1   # the disagreement is shown


def test_current_readings_keep_their_final_text(tmp_path):
    """V5+ records: the typeset text ("final") stays what the overlay uses, even when it differs from the raw reading."""
    rec = {"pages": [{"page": 1, "regions": [
        {"rid": "a", "box": [0, 0, 1, 1], "status": "read", "primary": "z = a + b i", "final": "$z = a + bi$"},
        {"rid": "b", "box": [0, 1, 1, 2], "status": "read", "primary": "Text", "final": ""}]}]}
    regs = {r["rid"]: r for r in layout_view(rec, _page(tmp_path))["pages"][0]["regions"]}
    assert regs["a"]["kind"] == "formula" and regs["a"]["reading"] == "$z = a + bi$"
    assert regs["b"]["kind"] == "unread"                     # an empty final means nothing was set in the document


async def test_one_shared_word_is_not_mentioning_the_topic(fake_engine):
    """"komplexe Zahlen" listed the metallic-bonding notes as "erwähnt es" because they contain "Zahl der Elektronen"."""
    from atlas_engine.notebook import search as SR
    db = fake_engine.db
    kz = N.create_typed(db, title="Komplexe Zahlenebene", body="Eine komplexe Zahl z = a + bi ist ein Punkt der Ebene. " * 4)
    metall = N.create_typed(db, title="Metallbindung", body=METALL + " n_e = Zahl der Elektronen, die jedes Atom abgibt. " * 2)
    llm = Model()
    for n in (kz, metall):
        await _org(db, llm, n)
    r = await SR.search(db, llm, "komplexe Zahlen")
    role = {x["note_id"]: x for x in r["results"]}
    assert role[kz]["role"] in ("explains", "mentions")
    assert metall in role                       # still findable — but labelled for what it is, and ranked after
    assert role[metall]["role"] in ("partial", "similar")
    assert role[metall]["role_label"] != "erwähnt es" and "Text" not in role[metall]["matched"]
    ids = [x["note_id"] for x in r["results"]]
    assert ids.index(metall) > ids.index(kz)
    # a single-word query is still a mention where the word occurs
    r = await SR.search(db, llm, "Elektronen")
    assert next(x for x in r["results"] if x["note_id"] == metall)["role"] in ("explains", "mentions")


def test_previews_turn_latex_quotes_into_german_quotes():
    assert N.plain_preview("können ,,Elektronengas'' oder ,,Elektronensee`` *Legende:*") == \
        "können „Elektronengas“ oder „Elektronensee“ Legende:"


def test_readings_are_identified_in_lists_and_search(fake_engine, tmp_path):
    """Two readings both called "Test" were indistinguishable in the list and in search."""
    db, paths = fake_engine.db, fake_engine.paths
    src = _img(tmp_path / "Test.png")
    imp = N.create_import(db, paths, [src], title="Metallische Bindung")
    db.exec("UPDATE notes SET body=?, status='needs_review' WHERE id=?", (METALL, imp))
    db.exec("UPDATE note_pages SET needs_review=1 WHERE note_id=?", (imp,))
    a = _studio(db, paths, src, METALL + " Lesung eins", open_words=25)
    b = _studio(db, paths, src, METALL + " Lesung zwei, etwas anders", open_words=3)
    DUP.scan(db)
    listed = {n["id"]: n for n in N.list_notes(db)}
    ra, rb, ri = listed[a]["reading"], listed[b]["reading"], listed[imp]["reading"]
    assert ra["source"] == rb["source"] == "Handschrift-Studio" and ri["source"] == "Notizbuch-Import"
    assert ra["canonical_note_id"] == b and rb["canonical"] and not ra["canonical"] and ra["state"] == "proposed"
    assert ra["size"] == 3 and ra["date"]
    plain = N.create_typed(db, title="Allein", body="Nichts Doppeltes.")
    assert next(n for n in N.list_notes(db) if n["id"] == plain)["reading"] is None
    # nothing about the group changed by listing it
    assert DUP.group_of(db, a)["state"] == "proposed"


async def test_a_category_says_why_a_document_from_elsewhere_is_listed(fake_engine):
    """In "Mathematik › Mechanik" the metallic-bonding note appeared under "Physik › Festkörperphysik" without a reason
    (it is there through its further subject)."""
    db = fake_engine.db
    n = N.create_typed(db, title="Metallische Bindung", body=METALL)
    phys = T.create(db, "Festkörperphysik", T.create(db, "Physik", None, "user"), "user")
    math = T.create(db, "Mathematik", None, "user")
    mech = T.create(db, "Mechanik", math, "user")
    db.exec("INSERT INTO note_subjects(note_id, subject_id, role, state, created_at) VALUES(?,?,?,?,?)", (n, phys, "primary", "auto", "x"))
    db.exec("INSERT INTO note_subjects(note_id, subject_id, role, state, created_at) VALUES(?,?,?,?,?)", (n, mech, "secondary", "auto", "x"))
    row = next(r for r in N.list_notes(db, subject_id=math) if r["id"] == n)
    assert row["in_scope_as"] == {"path": ["Mathematik", "Mechanik"], "role": "secondary"}
    row = next(r for r in N.list_notes(db, subject_id=phys) if r["id"] == n)
    assert "in_scope_as" not in row                                      # its own primary category: nothing to explain
    assert "in_scope_as" not in next(r for r in N.list_notes(db) if r["id"] == n)


def test_german_counts_without_bracket_plurals():
    """"1 Zeichnung(en)", "1 offene Stelle(n)" — also in reasons already stored in recognition records."""
    from atlas_engine.textutil import de_count
    assert de_count("1 offene Stelle(n)") == "1 offene Stelle"
    assert de_count("3 Formel(n) unsicher/fehlend") == "3 Formeln unsicher/fehlend"
    assert de_count("2 Zeichnung(en) nur als Original") == "2 Zeichnungen nur als Original"
    assert de_count("verbessert mit 12 bestätigten Beispiel(en)") == "verbessert mit 12 bestätigten Beispielen"
    assert de_count("Funktion(en) ohne Zahl") == "Funktion(en) ohne Zahl"          # no count: left alone
