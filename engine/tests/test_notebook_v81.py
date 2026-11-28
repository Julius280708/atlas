"""V8.1 — regression tests for every issue found when V8 was evaluated on the real notebook (docs/notebook-v8.1.md):
recognition-aware filing, duplicate readings of one original, category normalisation, topic evidence, stability."""
from __future__ import annotations

import json

from PIL import Image, ImageDraw

from atlas_engine.notebook import duplicates as DUP
from atlas_engine.notebook import normalize as NZ
from atlas_engine.notebook import notes as N
from atlas_engine.notebook import organize as ORG
from atlas_engine.notebook import reliability as R
from atlas_engine.notebook import reorganise as RO
from atlas_engine.notebook import taxonomy as T
from atlas_engine.notebook import unify as U
from tests.test_notebook_v8 import ABL, Model
from tests.test_notebook_v8 import _org

# unambiguous physics (the metallic-bonding page itself is a physics/chemistry borderline case, see test below)
PHYS = ("# Elektronengas im Festkörper\nKraft, Energie und Impuls im Kristallgitter: Elastischer Bereich mit Federkonstante "
        "nach Hooke, Rückstellkraft F = -k x; Plastischer Bereich: Verformung. Elektrische Leitfähigkeit, Spannung und "
        "Widerstand, Beschleunigung der Elektronen im Feld. ")

METALL = ("# Metallische Bindung und Elektronengas\nPositive Atomrümpfe im Kristallgitter, Valenzelektronen bewegen sich "
          "frei als Elektronengas. Elektrostatische Anziehung zwischen Kationen und Elektronen. Metalle sind duktil und "
          "elektrisch leitfähig. Elastischer Bereich: Rückstellkraft, Federkonstante. Plastischer Bereich: Verformung. ")


def _img(path, text="Seite"):
    import random
    rnd = random.Random(text)                     # a different "page" for every text
    im = Image.new("RGB", (400, 300), "white")
    d = ImageDraw.Draw(im)
    for _ in range(14):
        x, y = rnd.randint(0, 340), rnd.randint(0, 240)
        d.rectangle((x, y, x + rnd.randint(10, 60), y + rnd.randint(10, 50)), fill="black")
    d.text((20, 250), text, fill="black")
    im.save(path)
    return path


def _studio(db, paths, src, body, *, open_words=0, open_math=0, regions=(20, 20), title="Test"):
    """A handwriting-studio document with stored recognition results (as the V7 pipeline leaves them)."""
    from atlas_engine.handwriting import store as S
    did = S.create(db, paths, [src], title=title)
    doc = S.get(db, did)
    S.write_source(paths, doc, "\\begin{document}\n% ===== Originalseite 1 =====\n\\originalseite{1}\n" + body + "\n\\end{document}",
                   reason="test")
    S.set_status(db, did, status="ready", review_open=open_words + open_math)
    for k in range(open_words):
        db.exec("INSERT INTO hw_items(doc_id, page, kind, reading, status, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                (did, 1, "word", f"w{k}", "open", "x", "x"))
    for k in range(open_math):
        db.exec("INSERT INTO hw_items(doc_id, page, kind, reading, status, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                (did, 1, "display_math", f"m{k}", "open", "x", "x"))
    (S.doc_dir(paths, S.get(db, did)) / "recognition.json").write_text(json.dumps(
        {"completeness": {"regions": regions[0], "read": regions[1], "noise": 0, "empty": 0}}))
    return U.sync_hw(db, paths, did)


# ------------------------------------------------------------------------------------------------- A/B/C reliability
async def test_incomplete_handwriting_is_never_filed_automatically(fake_engine, tmp_path):
    """V8: 4 of 6 real documents had incomplete recognition and all 6 were 'hoch' → filed automatically."""
    db, paths = fake_engine.db, fake_engine.paths
    clean = _studio(db, paths, _img(tmp_path / "a.png"), PHYS * 2, regions=(20, 20), title="Bindung")
    poor = _studio(db, paths, _img(tmp_path / "b.png", "b"), PHYS * 2, open_words=30, open_math=2, regions=(20, 15), title="Bindung 2")
    mid = _studio(db, paths, _img(tmp_path / "c.png", "c"), PHYS * 2, open_words=6, regions=(20, 19), title="Bindung 3")
    llm = Model()
    res = {n: await _org(db, llm, n) for n in (clean, poor, mid)}
    assert res[clean]["recognition_level"] == "gut" and res[clean]["decision"]["outcome"] == "auto"
    assert res[poor]["recognition_level"] == "schlecht" and res[poor]["decision"]["outcome"] == "review"
    assert res[mid]["recognition_level"] == "eingeschraenkt" and res[mid]["decision"]["outcome"] == "suggest"
    # the classification measurement itself is unaffected by the recognition: same evidence level for the same text
    assert res[poor]["classification_evidence"]["level"] == res[clean]["classification_evidence"]["level"]
    causes = {x["cause"] for x in res[poor]["decision"]["reasons"]}
    assert "Erkennung" in causes and "Einordnung" in causes                        # both kinds of reasons, kept apart
    assert db.scalar("SELECT count(*) FROM note_subjects WHERE note_id=? AND state='auto'", (poor,)) == 0


async def test_poor_text_with_a_clear_file_name_gets_a_suggestion_not_a_filing(fake_engine, tmp_path):
    db, paths = fake_engine.db, fake_engine.paths
    nid = _studio(db, paths, _img(tmp_path / "13-10-2026 Physik H.png"), PHYS * 2, open_words=40, regions=(20, 14),
                  title="13-10-2026 Physik H")
    # no folder exists yet: from uncertain text none is created → review, the proposal stays visible as text
    first = await _org(db, Model(), nid)
    assert first["decision"]["outcome"] == "review" and db.scalar("SELECT count(*) FROM subjects") == 0
    T.create(db, "Mechanik", T.create(db, "Physik", None, "user"), "user")
    out = await _org(db, Model(), nid, force=True)
    assert out["recognition_level"] == "schlecht"
    assert out["classification_evidence"]["level"] == "hoch"
    assert out["decision"]["outcome"] == "suggest"                                 # useful, but not verified
    assert any("Titel/Dateiname" in x["text"] for x in out["decision"]["reasons"])


def test_recognition_levels_from_import_pages(fake_engine, tmp_path):
    db, paths = fake_engine.db, fake_engine.paths
    nid = N.create_import(db, paths, [_img(tmp_path / "p1.png"), _img(tmp_path / "p2.png", "2")], title="Scan")
    db.exec("UPDATE notes SET body=?, status='needs_review', recognition_status='partial' WHERE id=?", (METALL * 2, nid))
    db.exec("UPDATE note_pages SET needs_review=1, math_checks=? WHERE note_id=?",
            (json.dumps([{"status": "needs_correction"}]), nid))
    r = R.recognition(db, nid)
    assert r["level"] == "eingeschraenkt" and r["pages_to_check"] == 2 and r["uncertain_math"] == 2
    db.exec("UPDATE note_pages SET transcription_source='user' WHERE note_id=?", (nid,))
    assert R.recognition(db, nid)["level"] == "verifiziert"                        # corrected by the user
    typed = N.create_typed(db, title="Getippt", body=ABL)
    assert R.recognition(db, typed)["level"] == "nicht_noetig"


def test_decision_table():
    hoch = {"level": "hoch", "support": ["x"], "conflict": []}
    mittel = {"level": "mittel", "support": [], "conflict": []}
    gering = {"level": "gering", "support": [], "conflict": ["y"]}
    for rl, want in [("nicht_noetig", "auto"), ("verifiziert", "auto"), ("gut", "auto"), ("eingeschraenkt", "suggest"),
                     ("schlecht", "review")]:
        assert R.decide({"level": rl}, hoch, title_supports=False)["outcome"] == want, rl
    assert R.decide({"level": "schlecht"}, hoch, title_supports=True)["outcome"] == "suggest"
    assert R.decide({"level": "gut"}, mittel, title_supports=False)["outcome"] == "suggest"
    assert R.decide({"level": "gut"}, gering, title_supports=True)["outcome"] == "review"
    assert R.decide({"level": "ausstehend"}, hoch, title_supports=True)["outcome"] == "wait"
    assert R.decide({"level": "gut"}, hoch, title_supports=False, version_of=3)["outcome"] == "version"


def test_terminology_conflict_lowers_classification():
    ev = R.classification(model_conf="hoch", subject="Mathematik", text=METALL * 2, pages=[], title="", file_names=[],
                          semantic=None, learning=None, existing_subjects=[])
    assert ev["level"] == "gering" or ev["level"] == "mittel"
    assert any("Fachbegriffe sprechen eher" in c for c in ev["conflict"])
    ok = R.classification(model_conf="hoch", subject="Mathematik", text=ABL, pages=[], title="", file_names=[],
                          semantic=None, learning=None, existing_subjects=[])
    assert ok["level"] == "hoch"


# ------------------------------------------------------------------------------------------------- duplicates
def test_three_readings_of_one_original_form_one_group(fake_engine, tmp_path):
    """V8: Test.pdf as a notebook import and two studio runs were three unrelated documents."""
    db, paths = fake_engine.db, fake_engine.paths
    src = _img(tmp_path / "Test.png")
    imp = N.create_import(db, paths, [src], title="Metallische Bindung")
    db.exec("UPDATE notes SET body=?, status='needs_review' WHERE id=?", (METALL, imp))
    db.exec("UPDATE note_pages SET needs_review=1 WHERE note_id=?", (imp,))
    a = _studio(db, paths, src, METALL + " Lesung eins", open_words=25)
    b = _studio(db, paths, src, METALL + " Lesung zwei, etwas anders", open_words=3)
    other = N.create_import(db, paths, [_img(tmp_path / "Anders.png", "x")], title="Anders")
    h0 = {p: p.read_bytes() for p in (paths.root / "handwritten").rglob("source/*")}
    r = DUP.scan(db)
    kinds = {(p["a"], p["b"]): p["kind"] for p in r["pairs"]}
    assert kinds[(imp, a)] == kinds[(imp, b)] == kinds[(a, b)] == "recognition_runs"
    assert not any(other in k for k in kinds)
    g = DUP.groups(db)[0]
    assert g["state"] == "proposed" and {m["id"] for m in g["members"]} == {imp, a, b}
    assert g["canonical_note_id"] == b                                           # fewest open items
    # readings that share a title are told apart (source, date, open items) and the choice is explained
    src = {m["id"]: m["source"] for m in g["members"]}
    assert src[imp] == "Notizbuch-Import" and src[a] == src[b] == "Handschrift-Studio"
    assert next(m for m in g["members"] if m["id"] == a)["open_items"]["words"] == 25
    assert g["canonical_reason"].startswith("Angezeigt wird")
    assert DUP.version_of(db, a) == b and DUP.version_of(db, b) is None
    # proposal only: all three are still listed until the user confirms
    assert {imp, a, b} <= {n["id"] for n in N.list_notes(db)}
    res = DUP.confirm(db, g["id"])
    listed = {n["id"] for n in N.list_notes(db)}
    assert b in listed and imp not in listed and a not in listed
    assert DUP.group_of(db, b)["state"] == "confirmed" and len(DUP.group_of(db, b)["members"]) == 3
    # nothing deleted: readings, their recognition items and source files are intact
    assert db.scalar("SELECT count(*) FROM hw_items WHERE doc_id=(SELECT hw_doc_id FROM notes WHERE id=?)", (a,)) == 25
    assert all(p.read_bytes() == v for p, v in h0.items())
    # undo through the restore point, then splitting for good
    T.rollback(db, res["snapshot"])
    assert {imp, a, b} <= {n["id"] for n in N.list_notes(db)}
    DUP.split(db, g["id"])
    DUP.scan(db)
    assert DUP.group_of(db, a) is None                                            # dismissed: not proposed again


def test_duplicate_classes(fake_engine, tmp_path):
    db, paths = fake_engine.db, fake_engine.paths
    src = _img(tmp_path / "Blatt.png")
    x = N.create_import(db, paths, [src], title="Blatt")
    y = N.create_import(db, paths, [src], title="Blatt (2)")
    for n in (x, y):
        db.exec("UPDATE notes SET body=?, content_hash='same' WHERE id=?", (METALL, n))
    assert DUP.compare(db, x, y)["kind"] == "exact_import"
    # a different file of the same page (re-saved, slightly brighter): visual page hashes match
    im = Image.open(src).point(lambda v: min(255, v + 3))
    im.save(tmp_path / "Blatt-neu.png")
    z = N.create_import(db, paths, [tmp_path / "Blatt-neu.png"], title="Blatt neu fotografiert")
    c = DUP.compare(db, x, z)
    assert c["kind"] == "rescan" and not c["signals"]["same_file_hash"] and c["signals"]["page_hash_distance"] <= DUP.PAGE_HASH_SAME


async def test_similar_text_alone_is_never_grouped(fake_engine):
    db = fake_engine.db
    a = N.create_typed(db, title="Ableitungen Theorie", body=ABL)
    b = N.create_typed(db, title="Ableitungen Zusammenfassung", body=ABL + " Kurz.")
    llm = Model()
    for n in (a, b):
        await _org(db, llm, n)
    r = DUP.scan(db)
    assert all(p["kind"] == "similar" for p in r["pairs"]) and not r["groups"]
    assert DUP.version_of(db, a) is None and DUP.version_of(db, b) is None


async def test_a_reading_is_not_filed_separately_and_delete_never_orphans(fake_engine, tmp_path):
    db, paths = fake_engine.db, fake_engine.paths
    src = _img(tmp_path / "S.png")
    a = _studio(db, paths, src, METALL, open_words=1)
    b = _studio(db, paths, src, METALL + " zweite Lesung", open_words=8)
    DUP.scan(db)
    out = await _org(db, Model(), b)
    assert out["decision"]["outcome"] == "version"
    assert db.scalar("SELECT count(*) FROM note_subjects WHERE note_id=?", (b,)) == 0
    gid = DUP.group_of(db, a)["id"]
    DUP.confirm(db, gid)
    U.delete_document(db, paths, a)
    assert db.scalar("SELECT status FROM notes WHERE id=?", (b,)) != "version"           # visible again


# ------------------------------------------------------------------------------------------------- normalisation
def test_normalisation_rules():
    assert NZ.normalize_name("Funktionsscharren und Extremwertaufgaben")[0] == "Funktionsscharen und Extremwertaufgaben"
    assert NZ.normalize_name("Elastizitaet von Metallen")[0] == "Elastizität von Metallen"
    for w in ("Integrale", "Ableitungen", "Vektoren", "Wendepunkte", "Masse", "komplexer"):   # real case: komplexer→komplexen
        assert NZ.normalize_name(w)[0] == w                                          # inflections are not typos
    assert NZ.contrast("Elastische Verformung", "Plastische Verformung")
    assert NZ.contrast("Mikroökonomie", "Makroökonomie") and NZ.contrast("Angebot", "Nachfrage")
    assert NZ.sibling_match("Elastische Verformung von Metallen", ["Elastische Verformung"])[0] == "Elastische Verformung"
    assert NZ.sibling_match("Metallische Bindung und Eigenschaften", ["Metallische Bindung und Elektronengas"])[0]
    assert NZ.sibling_match("Plastische Verformung", ["Elastische Verformung"])[0] is None
    assert NZ.same_subject("Religion", "Theologie") and not NZ.same_subject("Physik", "Chemie")
    assert not NZ.same_subject("Informatik", "Mathematik") and not NZ.same_subject("Wirtschaft", "Mathematik")


async def test_religion_continues_in_the_existing_theologie(fake_engine):
    db = fake_engine.db
    th = T.create(db, "Theologie", None, "user")
    T.create(db, "Erfahrungstheologie", th, "user")
    sid, new = await T.resolve_path(db, None, ["Religion", "Erfahrungstheologie"])
    assert T.label(db, sid) == "Theologie › Erfahrungstheologie" and new == []
    phys = T.create(db, "Physik", None, "user")
    with T.approved_creation():
        sid2, _ = await T.resolve_path(db, None, ["Chemie", "Metallbindung"])
    assert T.path_of(db, sid2)[0] == "Chemie" and sid2 != phys                   # subjects are never merged by rule


async def test_preview_does_not_create_near_duplicates_or_typo_folders(fake_engine):
    """V8 preview proposed 14 folders for 6 documents, incl. 'Funktionsscharren …', '… Elektronengas' next to
    '… Eigenschaften', and 'Religion' beside 'Theologie'."""
    db = fake_engine.db
    T.create(db, "Theologie", None, "user")

    class M(Model):
        async def chat_json(self, role, messages, schema, **k):
            r = await super().chat_json(role, messages, schema, **k)
            doc = messages[-1]["content"]
            if "Elektronengas" in doc and "Variante B" not in doc:
                r.update(fach="Physik", teilgebiet="Festkörperphysik", thema="Metallische Bindung und Elektronengas",
                         themen=[{"teilgebiet": "Festkörperphysik", "thema": "Elastische Verformung", "abschnitte": [1]},
                                 {"teilgebiet": "Festkörperphysik", "thema": "Plastische Verformung", "abschnitte": [1]}])
            elif "Variante B" in doc:
                r.update(fach="Physik", teilgebiet="Festkörperphysik", thema="Metallische Bindung und Eigenschaften",
                         themen=[{"teilgebiet": "Festkörperphysik", "thema": "Elastische Verformung von Metallen", "abschnitte": [1]}])
            elif "Funktionsschar" in doc:
                r.update(teilgebiet="Analysis", thema="Funktionsscharren")
            elif "Schleiermacher" in doc:
                r.update(fach="Religion", teilgebiet="Erfahrungstheologie", thema="")
            return r
    ids = [N.create_typed(db, title="Bindung", body=PHYS * 2),
           N.create_typed(db, title="Bindung B", body=PHYS * 2 + " Variante B"),
           N.create_typed(db, title="1.2 Diskussion von Funktionsscharren",
                          body="# 1.2 Diskussion von Funktionsscharren\nFunktionsschar f_a(x) = x^3 - 3ax, Nullstellen, Hochpunkt, Tiefpunkt, Ableitung. " * 3),
           N.create_typed(db, title="Religion", body="Schleiermacher: Gefühl schlechthinniger Abhängigkeit, Gott, Glaube, Frömmigkeit, Religion. " * 3)]
    llm = M()
    await RO.analyse_all(db, llm)
    pv = await RO.preview(db, llm)
    new = {c["path"] for c in pv["new_categories"]}
    assert not any("scharren" in p for p in new) and "Mathematik › Analysis › Funktionsscharen" in new
    assert not any(p.startswith("Religion") for p in new)                         # continues in Theologie
    festk = [p for p in new if p.startswith("Physik › Festkörperphysik › ")]
    assert "Physik › Festkörperphysik › Metallische Bindung und Eigenschaften" not in festk   # reuses the core folder
    assert "Physik › Festkörperphysik › Elastische Verformung von Metallen" not in festk      # the general one exists
    assert {"Physik › Festkörperphysik › Elastische Verformung", "Physik › Festkörperphysik › Plastische Verformung"} <= new
    assert not any({o["a_label"].split(" › ")[-1], o["b_label"].split(" › ")[-1]} ==
                   {"Elastische Verformung", "Plastische Verformung"} for o in pv["new_category_overlaps"])
    # the preview wrote nothing
    assert db.scalar("SELECT count(*) FROM subjects") == 1


async def test_unsupported_topic_becomes_a_keyword_not_a_folder(fake_engine):
    db = fake_engine.db

    class M(Model):
        async def chat_json(self, role, messages, schema, **k):
            r = await super().chat_json(role, messages, schema, **k)
            if "Ableitung" in messages[-1]["content"]:
                r["themen"] = [{"teilgebiet": "Analysis", "thema": "Taylorreihen", "abschnitte": [1]}]
            return r
    nid = N.create_typed(db, title="Ableitungen", body=ABL)
    out = await _org(db, M(), nid)
    assert not any(t["path"][-1] == "Taylorreihen" for t in out["topics"])
    assert "Taylorreihen" in out["tags"] and any("Taylorreihen" in x for x in out["normalised"])


async def test_classification_is_stable_when_the_model_rephrases(fake_engine):
    """The same document analysed twice with differently phrased topic names lands in the same folders."""
    db = fake_engine.db
    names = iter(["Elastische Verformung", "Elastische Verformung von Metallen"])

    class M(Model):
        async def chat_json(self, role, messages, schema, **k):
            r = await super().chat_json(role, messages, schema, **k)
            if "Elektronengas" in messages[-1]["content"] and "fach" in schema.get("properties", {}):
                r.update(fach="Physik", teilgebiet="Festkörperphysik", thema=next(names))
            return r
    llm = M()
    nid = N.create_typed(db, title="Bindung", body=PHYS * 2)
    await _org(db, llm, nid)
    first = {r["subject_id"] for r in db.q("SELECT subject_id FROM note_subjects WHERE note_id=?", (nid,))}
    await _org(db, llm, nid, force=True)
    second = {r["subject_id"] for r in db.q("SELECT subject_id FROM note_subjects WHERE note_id=?", (nid,))}
    assert first == second and db.scalar("SELECT count(*) FROM subjects WHERE name LIKE 'Elastische%'") == 1


def test_physics_chemistry_borderline_is_a_suggestion_not_certain():
    """The real Test.pdf (metallic bonding) has almost equally many physics and chemistry terms: V8 said 'hoch'."""
    ev = R.classification(model_conf="hoch", subject="Physik", text=METALL * 2, pages=[], title="", file_names=[],
                          semantic=None, learning=None, existing_subjects=[])
    assert ev["level"] == "mittel" and any("Grenzfall" in c and "Chemie" in c for c in ev["conflict"])


async def test_a_new_analysis_version_reclassifies_unchanged_documents(fake_engine):
    """Found on the real notebook: after the V8.1 upgrade every document was skipped as a 'small change' and kept its
    V8 classification (all 'hoch')."""
    db = fake_engine.db
    nid = N.create_typed(db, title="Ableitungen", body=ABL)
    await _org(db, Model(), nid)
    c = json.loads(db.scalar("SELECT classification FROM notes WHERE id=?", (nid,)))
    c["version"] = "v8"
    c.pop("decision", None)
    db.exec("UPDATE notes SET classification=?, analysed_hash='old' WHERE id=?", (json.dumps(c), nid))
    out = await RO.analyse_all(db, Model())
    assert out["analysed"] == 1 and out["skipped"] == 0
    assert "decision" in json.loads(db.scalar("SELECT classification FROM notes WHERE id=?", (nid,)))


async def test_search_tells_explains_exercises_solution_and_mentions_apart(fake_engine):
    """V8: an unrelated passage ranked almost as high as the right one; results did not say how a document relates."""
    from atlas_engine.notebook import search as SR
    db = fake_engine.db

    class M(Model):
        async def chat_json(self, role, messages, schema, **k):
            r = await super().chat_json(role, messages, schema, **k)
            doc = messages[-1]["content"]
            if "Lösung" in doc:
                r["art"] = "loesung"
            return r
    theory = N.create_typed(db, title="Ableitungen", body="<!-- page 1 -->\nVorwort.\n\n<!-- page 2 -->\n" + ABL)
    ex = N.create_typed(db, title="Übungsblatt Ableitungen", body="Aufgabe 1: Bestimme die Ableitung von $x^2$. " * 4)
    sol = N.create_typed(db, title="Lösung Blatt 3 Ableitungen", body="Lösung: Die Ableitung von $x^2$ ist $2x$. " * 4)
    mention = N.create_typed(db, title="Physik Kinematik", body="Die Geschwindigkeit ist die Ableitung des Weges nach der Zeit. "
                             "Kraft, Masse und Beschleunigung bestimmen die Bewegung. " * 3)
    llm = M()
    for n in (theory, ex, sol, mention):
        await _org(db, llm, n)
    r = await SR.search(db, llm, "Ableitungen")
    role = {x["note_id"]: x["role"] for x in r["results"]}
    assert role[theory] == "explains" and role[ex] == "exercises" and role[sol] == "solution" and role[mention] == "mentions"
    ids = [x["note_id"] for x in r["results"]]
    assert ids.index(mention) > max(ids.index(theory), ids.index(ex), ids.index(sol))     # mentioning ranks below treating
    hit = next(x for x in r["results"] if x["note_id"] == theory)
    assert hit["page"] == 2 and "Ableitung" in hit["excerpt"]
    r = await SR.search(db, llm, "Übungen zu Ableitungen")
    assert r["results"][0]["note_id"] == ex


def test_chemistry_ahead_of_proposed_physics_is_named_as_borderline():
    """Real Test.pdf: 12 chemistry vs 11 physics terms; V8.1 first said only 'keine unabhängige Bestätigung'."""
    text = ("Atom Atom Kation Kation Bindung Bindung Bindung Valenzelektron Atomrümpfe duktil. "
            "elektrisch, Spannung Spannung Spannung, Ladung Ladung, Kristallgitter, elastisch, plastisch, Verformung, Elektronengas.")
    w = {k: NZ.term_weight(text, v) for k, v in NZ.terminology(text).items()}
    assert w["Chemie"] > w["Physik"] and w["Chemie"] < 2 * w["Physik"]             # like the real page: 12 vs 11
    ev = R.classification(model_conf="hoch", subject="Physik", text=text, pages=[], title="", file_names=[],
                          semantic=None, learning=None, existing_subjects=[])
    assert ev["level"] == "mittel" and any("Grenzfall" in c and "Chemie" in c for c in ev["conflict"])


async def test_stale_v8_analyses_are_never_applied(fake_engine):
    """The real notebook still holds six pending V8 analyses (all 'hoch'); after the upgrade the preview showed them as
    automatic and applying would have filed them without the reliability check."""
    db = fake_engine.db
    nid = N.create_typed(db, title="Ableitungen", body=ABL)
    old = {"status": "ok", "version": "v8.1", "path": ["Mathematik", "Analysis"], "fach": "Mathematik", "teilgebiet": "Analysis",
           "confidence": "hoch", "pending": True, "topics": []}
    db.exec("UPDATE notes SET classification=? WHERE id=?", (json.dumps(old), nid))
    pv = await RO.preview(db, Model())
    d = next(x for x in pv["documents"] if x["note_id"] == nid)
    assert d["outcome"] == "stale" and pv["stats"].get("stale") == 1 and pv["stats"]["confident"] == 0
    res = await RO.apply_all(db, Model())
    assert res["documents"] == 0 and res["applied"]["stale_skipped"] == 1
    assert db.scalar("SELECT count(*) FROM note_subjects WHERE note_id=?", (nid,)) == 0



async def test_uncertain_recognition_never_creates_folders(fake_engine, tmp_path):
    """User decision after the V8.1 preview: no permanent categories from uncertain recognition results."""
    db, paths = fake_engine.db, fake_engine.paths
    phys = T.create(db, "Physik", None, "user")
    fk = T.create(db, "Festkörperphysik", phys, "user")

    class M(Model):
        async def chat_json(self, role, messages, schema, **k):
            r = await super().chat_json(role, messages, schema, **k)
            if "fach" in schema.get("properties", {}):
                r.update(fach="Physik", teilgebiet="Festkörperphysik", thema="Elektronengas",
                         themen=[{"teilgebiet": "Festkörperphysik", "thema": "Elastischer Bereich", "abschnitte": [1]}])
            return r
    nid = _studio(db, paths, _img(tmp_path / "x.png"), PHYS * 2, open_words=6, regions=(20, 19))
    n0 = db.scalar("SELECT count(*) FROM subjects")
    out = await _org(db, M(), nid)
    assert out["recognition_level"] == "eingeschraenkt"
    assert out["path"] == ["Physik", "Festkörperphysik"] and out["topics"] == []          # cut back to what exists
    assert "Elektronengas" in out["tags"] and "Elastischer Bereich" in out["tags"]
    assert db.scalar("SELECT count(*) FROM subjects") == n0                              # nothing created
    pv = await RO.preview(db, M())
    assert pv["new_categories"] == []
    assert db.scalar("SELECT subject_id FROM note_subjects WHERE note_id=? AND role='primary'", (nid,)) == fk


async def test_subject_borderline_stays_open(fake_engine):
    """User decision: metallic bonding stays between Chemie and Physik until reviewed — no suggestion for either."""
    db = fake_engine.db
    T.create(db, "Physik", None, "user")

    class M(Model):
        async def chat_json(self, role, messages, schema, **k):
            r = await super().chat_json(role, messages, schema, **k)
            if "fach" in schema.get("properties", {}):
                r.update(fach="Physik", teilgebiet="Festkörperphysik", thema="")
            return r
    text = ("Atom Atom Kation Kation Bindung Bindung Bindung Valenzelektron Atomrümpfe duktil. "
            "elektrisch, Spannung Spannung Spannung, Ladung Ladung, Kristallgitter, elastisch, plastisch, Verformung, Elektronengas.")
    nid = N.create_typed(db, title="Metallische Bindung", body=text * 2)
    out = await _org(db, M(), nid)
    assert out["decision"]["outcome"] == "review" and set(out["decision"]["subject_open"]) == {"Physik", "Chemie"}
    assert any("Fach offen" in x["text"] for x in out["decision"]["reasons"])
    assert db.scalar("SELECT count(*) FROM note_subjects WHERE note_id=? AND state IN ('auto','suggested')", (nid,)) == 0
    d = next(x for x in (await RO.preview(db, M()))["documents"] if x["note_id"] == nid)
    assert set(d["subject_open"]) == {"Physik", "Chemie"} and d["outcome"] == "review" and d["new_categories"] == []


async def test_a_side_remark_does_not_create_a_new_subject(fake_engine):
    """Installed V8.1.1 preview: 'nicht ethisch (Kant)' in the religion note created a new subject 'Philosophie'."""
    db = fake_engine.db
    T.create(db, "Theologie", None, "user")

    class M(Model):
        async def chat_json(self, role, messages, schema, **k):
            r = await super().chat_json(role, messages, schema, **k)
            if "fach" in schema.get("properties", {}):
                r.update(fach="Religion", teilgebiet="Erfahrungstheologie", thema="",
                         nebenfaecher=[{"fach": "Philosophie", "teilgebiet": ""}])
            return r
    body = "Schleiermacher: Gefühl schlechthinniger Abhängigkeit, Gott, Glaube, Frömmigkeit, Religion. " * 3 + "Nicht ethisch (Kant)."
    nid = N.create_typed(db, title="13-10-2026 Religion H", body=body)
    out = await _org(db, M(), nid)
    assert out["secondary"] == [] and "Philosophie" in out["tags"]
    assert not db.one("SELECT id FROM subjects WHERE name='Philosophie'")
    T.create(db, "Philosophie", None, "user")                                          # once the subject exists, it is linked
    out = await _org(db, M(), nid, force=True)
    assert out["secondary"] == ["Philosophie"]
