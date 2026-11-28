"""ATLAS V8 — unified Notizbuch: content, classification, hierarchy, incremental organisation, relationships, search,
classification learning, unification of handwritten documents, bulk reorganisation, rollback, data integrity.

All synthetic (a scripted local model); real-document measurements are in tests/live/notebook_v8_eval.py."""
import hashlib
import json
import re

import pytest
from PIL import Image, ImageDraw

from atlas_engine.notebook import content as C
from atlas_engine.notebook import links as LK
from atlas_engine.db import jloads
from atlas_engine.notebook import notes as N
from atlas_engine.notebook import organize as ORG
from atlas_engine.notebook import reorganise as RO
from atlas_engine.notebook import search as SR
from atlas_engine.notebook import taxonomy as T
from atlas_engine.notebook import unify as U


class Model:
    """Scripted local model: classification by keywords of the digest, synonym answers, concept rows, embeddings."""

    def __init__(self, conf="hoch", same=None):
        self.conf = conf
        self.same = same or {}
        self.calls = []

    async def chat_json(self, role, messages, schema, **k):
        user = messages[-1]["content"]
        self.calls.append(user)
        if "\nA: " in user:                                          # taxonomy.ask_same (yes/no per candidate)
            a = re.search(r"A: (.*)", user).group(1).strip()
            b = re.search(r"B: (.*)", user).group(1).strip()
            return {"begruendung": "-", "gleich": self.same.get(a) == b}
        doc = user.split('"""')[1] if '"""' in user else user
        low = doc.lower()
        r = {"fach": "Mathematik", "teilgebiet": "Analysis", "thema": "", "art": "erklaerung", "konfidenz": self.conf,
             "begruendung": "Inhaltlicher Grund.", "themen": [], "nebenfaecher": [], "schlagwoerter": ["Test"]}
        if "ableitung" in low:
            r["thema"] = "Ableitungen"
        if "integral" in low and "ableitung" in low:
            n = next(int(m.group(1)) for m in re.finditer(r"\[(\d+)\][^\[]*integral", low))
            r["themen"] = [{"teilgebiet": "Analysis", "thema": "Integrale", "abschnitte": [n]}]
        elif "integral" in low:
            r["thema"] = "Integrale"
        if "aufgabe" in low:
            r["art"] = "uebungen"
        if "angebot" in low or "nachfrage" in low:
            r.update(fach="Wirtschaft", teilgebiet="Mikroökonomie", thema="Angebot und Nachfrage")
        if "kraft" in low or "impuls" in low:
            r.update(fach="Physik", teilgebiet="Mechanik", thema="")
        if "matrix" in low:
            r.update(teilgebiet="Lineare Algebra I", thema="Matrizen")
        if "zahnarzt" in low:
            r.update(fach="Allgemeinbildung", teilgebiet="Organisation", art="persoenliche_erinnerung")
        if "urnenmodell" in low:
            r["themen"] = [{"teilgebiet": "Analysis", "thema": "Bedingte Wahrscheinlichkeiten und Urnenmodelle mit Zurücklegen",
                            "abschnitte": [1]}]
        return r

    async def chat(self, role, messages, **k):
        return ""

    async def embed(self, texts, batch=16):
        out = []
        for t in texts:
            v = [0.0] * 4096                                   # bag of words; wide enough to avoid collisions
            for w in re.findall(r"\w+", t.lower()):
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 4096] += 1.0
            out.append(v)
        return out, "fake-embed"


ABL = ("# Ableitungen\nDie Ableitung $f'(x) = \\lim_{h \\to 0} \\frac{f(x+h)-f(x)}{h}$ misst die Steigung. "
       "Produktregel: $(uv)' = u'v + uv'$. Kettenregel für verkettete Funktionen. " * 2)


def _note(db, body, title="Notiz"):
    return N.create_typed(db, title=title, body=body)


async def _org(db, llm, nid, **k):
    """Analyse a document and — as the user would in "Notizbuch ordnen" — approve its proposal with "Ordnung
    übernehmen" (V8.2: nothing is filed without that approval). A filed document's differing proposal stays pending:
    bulk approval never replaces an existing filing."""
    from atlas_engine.notebook import reorganise as RO
    out = await ORG.organise(db, llm, nid, **k)
    if k.get("apply_now", True) and (jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (nid,)), {}) or {}).get("pending"):
        await RO.apply_all(db, llm, ids=[nid])
    return out


# ------------------------------------------------------------------------------------------------- content
def test_handwriting_text_keeps_page_numbers():
    tex = ("\\begin{document}\n% ===== Originalseite 1 =====\n\\originalseite{1}\nErste Seite über Grenzwerte.\n"
           "% ===== Originalseite 2 =====\n\\originalseite{2}\nZweite Seite: $\\int_0^1 x\\,dx = \\frac12$\n\\end{document}")
    pages = C.hw_pages_text(tex)
    assert [p for p, _ in pages] == [1, 2] and "Grenzwerte" in pages[0][1] and "\\int_0^1" in pages[1][1]
    body = C.hw_body(tex)
    assert body.count("<!-- page") == 2


def test_digest_represents_every_page_of_a_long_document(fake_engine):
    db = fake_engine.db
    body = "\n\n".join(f"<!-- page {p} -->\n## Abschnitt {p}\n" + ("Füllsatz über Analysis. " * 40) + (f"Ende Seite {p}." )
                       for p in range(1, 41)) + "\n\nLetzte Seite: SCHLUSSWORT Integralrechnung."
    nid = _note(db, body, "Skript")
    segs = C.segments(db, nid)
    assert {s["page"] for s in segs} == set(range(1, 41))
    dig, nsegs = C.digest("Skript", segs, budget=7000)
    assert len(dig) <= 7300                                                     # within the model's budget …
    assert all(f"S. {p}, Abschnitt {p})" in dig for p in range(1, 41))           # … and every page is represented


# ------------------------------------------------------------------------------------------------- classification
async def test_multi_topic_document_gets_topics_with_pages_and_genre(fake_engine):
    db = fake_engine.db
    body = "<!-- page 1 -->\n" + ABL + "\n\n<!-- page 2 -->\n## Integrale\nDas Integral $\\int_a^b f(x)\\,dx$ als Fläche. Stammfunktion."
    nid = _note(db, body, "Analysis Mitschrift")
    out = await _org(db, Model(), nid)
    assert out["path"] == ["Mathematik", "Analysis", "Ableitungen"]
    assert out["topics"] and out["topics"][0]["path"] == ["Mathematik", "Analysis", "Integrale"] and out["topics"][0]["pages"] == [2]
    v = ORG.view(db, nid)
    roles = {s["label"]: s["role"] for s in v["subjects"]}
    assert roles == {"Mathematik › Analysis › Ableitungen": "primary", "Mathematik › Analysis › Integrale": "topic"}
    assert v["genre"] == "explanation"
    # one document, two places — no copy; the tree counts it once for Analysis
    ana = next(c for c in T.tree(db)[0]["children"] if c["name"] == "Analysis")
    assert ana["total"] == 1 and {c["name"] for c in ana["children"]} == {"Ableitungen", "Integrale"}
    assert db.scalar("SELECT count(*) FROM notes") == 1
    # filtering by a parent category finds it at any depth; by the further topic too
    assert [n["id"] for n in N.list_notes(db, subject_id=T.find(db, "Mathematik", None))] == [nid]
    integ = T.find(db, "Integrale", T.find(db, "Analysis", T.find(db, "Mathematik", None)))
    assert [n["id"] for n in N.list_notes(db, subject_id=integ)] == [nid]


@pytest.mark.parametrize("conf,state", [("hoch", "auto"), ("mittel", "suggested"), ("gering", None)])
async def test_low_confidence_is_never_filed_as_certain(fake_engine, conf, state):
    db = fake_engine.db
    nid = _note(db, ABL)
    if state == "suggested":
        # V8.2 (C): a suggestion never creates a folder — with the folder present it is filed as a suggestion
        with T.approved_creation():
            await T.resolve_path(db, None, ["Mathematik", "Analysis", "Ableitungen"], origin="user")
    await _org(db, Model(conf), nid)
    prim = [s for s in ORG.view(db, nid)["subjects"] if s["role"] == "primary"]
    assert (prim[0]["state"] if prim else None) == state
    assert (nid in [n["id"] for n in N.list_notes(db, unassigned=True)]) == (state != "auto")


async def test_too_little_content_goes_to_review(fake_engine):
    db = fake_engine.db
    nid = _note(db, "Morgen 10 Uhr.")
    out = await _org(db, Model(), nid)
    assert out["status"] == "too_short" and not ORG.view(db, nid)["subjects"]


async def test_running_recognition_caps_confidence_and_is_reported_separately(fake_engine):
    db = fake_engine.db
    nid = _note(db, ABL)
    db.exec("UPDATE notes SET recognition_status='processing' WHERE id=?", (nid,))
    out = await _org(db, Model("hoch"), nid)
    # V8.1: no filing decision at all while recognition is still running (V8 allowed a suggestion)
    assert out["confidence"] == "gering" and out["recognition"] == "processing"
    assert out["decision"]["outcome"] == "wait" and out["recognition_level"] == "ausstehend"
    assert any("Erkennung" in n for n in out["notes"])


# ------------------------------------------------------------------------------------------------- hierarchy
def test_category_variants_and_non_variants():
    assert T.variants("Analysis I") & T.variants("Analysis")
    assert T.variants("Lineare Algebra 2") & T.variants("Lineare Algebra")
    assert T.variants("Integrale") & T.variants("Integralrechnung")
    assert T.variants("Ableitungen") & T.variants("Ableitung")
    assert T.variants("Wahrscheinlichkeitsrechnung") & T.variants("Wahrscheinlichkeit")
    assert T.variants("Elektrizitätslehre") & T.variants("Elektrizität")
    assert not (T.variants("Mikroökonomie") & T.variants("Makroökonomie"))
    assert not (T.variants("Ableitungen") & T.variants("Integrale"))
    assert not (T.variants("Folgen") & T.variants("Reihen"))


async def test_synonyms_do_not_create_duplicate_categories(fake_engine, monkeypatch):
    with T.approved_creation():  # taxonomy mechanics: folders are created as inside an explicit approval (V8.2)
        db = fake_engine.db
        monkeypatch.setattr(T, "SIBLING_ASK", -1.0)            # the toy embedding cannot tell; let the model decide every time
        llm = Model(same={"Stochastik": "Wahrscheinlichkeitsrechnung"})
        a, _ = await T.resolve_path(db, llm, ["Mathematik", "Wahrscheinlichkeitsrechnung"])
        b, new = await T.resolve_path(db, llm, ["Mathematik", "Stochastik"])          # model: same topic → alias
        assert a == b and new == []
        c, _ = await T.resolve_path(db, llm, ["Mathematik", "Wahrscheinlichkeitsrechnung", "Bedingte Wahrscheinlichkeit"])
        d, _ = await T.resolve_path(db, llm, ["Mathematik", "Stochastik", "Bedingte Wahrscheinlichkeit"])
        assert c == d
        e, _ = await T.resolve_path(db, llm, ["Mathematik", "Analysis I"])
        f, _ = await T.resolve_path(db, llm, ["Mathematik", "Analysis"])
        assert e == f
        g, _ = await T.resolve_path(db, llm, ["Wirtschaft", "Mikroökonomie"])
        h, _ = await T.resolve_path(db, llm, ["Wirtschaft", "Makroökonomie"])        # the model says "not the same"
        assert g != h
        # subjects are never merged by the model, even if it would say so
        llm2 = Model(same={"Physik": "Mathematik"})
        p, _ = await T.resolve_path(db, llm2, ["Physik", "Mechanik"])
        assert T.path_of(db, p) == ["Physik", "Mechanik"] and T.find(db, "Physik", None) != T.find(db, "Mathematik", None)


async def test_rename_merge_move_delete_keep_documents_and_are_remembered(fake_engine):
    db = fake_engine.db
    llm = Model()
    n1 = _note(db, ABL, "Ableitungen 1")
    await _org(db, llm, n1)
    abl = T.find(db, "Ableitungen", T.find(db, "Analysis", T.find(db, "Mathematik", None)))
    T.rename(db, abl, "Differentialrechnung")
    # a later document classified with the OLD name lands in the renamed category (stable id, alias)
    n2 = _note(db, ABL + " Zweite Fassung mit anderen Worten und Quotientenregel.", "Ableitungen 2")
    await _org(db, llm, n2)
    assert {s["subject_id"] for s in ORG.view(db, n2)["subjects"]} == {abl}
    # merge: Integrale → Differentialrechnung would be wrong in reality, but tests the mechanics
    n3 = _note(db, "## Integrale\nDas Integral als Fläche unter dem Graphen, Stammfunktion und Hauptsatz der Analysis.", "Int")
    await _org(db, llm, n3)
    ana = T.find(db, "Analysis", T.find(db, "Mathematik", None))
    integ = T.find(db, "Integrale", ana)
    T.merge(db, integ, abl)
    assert db.scalar("SELECT count(*) FROM subjects WHERE id=?", (integ,)) == 0
    assert {s["subject_id"] for s in ORG.view(db, n3)["subjects"]} == {abl}
    n4 = _note(db, "## Integrale\nIntegralrechnung: partielle Integration und Substitution an Beispielen erklärt.", "Int 2")
    await _org(db, llm, n4)
    assert T.find(db, "Integrale", ana) == abl                                    # never recreated after a merge
    # move and delete: documents are never deleted
    T.move(db, abl, T.find(db, "Mathematik", None))
    assert T.label(db, abl) == "Mathematik › Differentialrechnung"
    out = T.delete(db, abl)
    assert out["documents_moved"] == 4 and db.scalar("SELECT count(*) FROM notes") == 4
    assert all(ORG.view(db, n)["subjects"][0]["label"] == "Mathematik" for n in (n1, n2, n3, n4))
    fb = [r["action"] for r in db.q("SELECT action FROM org_feedback")]
    assert {"rename", "merge", "move", "delete"} <= set(fb)


async def test_rollback_restores_the_organisation_exactly(fake_engine):
    db = fake_engine.db
    llm = Model()
    ids = [_note(db, ABL, "A"), _note(db, "Kraft ist Masse mal Beschleunigung, Impuls bleibt erhalten. " * 3, "B")]
    for i in ids:
        await _org(db, llm, i)
    before = (db.q("SELECT * FROM subjects ORDER BY id"), db.q("SELECT * FROM note_subjects ORDER BY note_id, subject_id"))
    snap = T.snapshot(db, "test")
    T.delete(db, T.find(db, "Physik", None))
    T.rename(db, T.find(db, "Mathematik", None), "Mathe")
    T.rollback(db, snap)
    after = (db.q("SELECT * FROM subjects ORDER BY id"), db.q("SELECT * FROM note_subjects ORDER BY note_id, subject_id"))
    assert after == before


# ------------------------------------------------------------------------------------------------- continuous organisation
async def test_unchanged_and_small_edits_do_not_reclassify_large_edits_do(fake_engine):
    db = fake_engine.db
    llm = Model()
    nid = _note(db, ABL * 3)
    await _org(db, llm, nid)
    calls = len(llm.calls)
    out = await _org(db, llm, nid)
    assert out["skipped"] == "unchanged" and len(llm.calls) == calls             # no model call at all
    N.update(db, nid, {"body": ABL * 3 + " Tippfehler korrigiert."})
    out = await _org(db, llm, nid)
    assert out["skipped"] == "small_change" and len(llm.calls) == calls
    N.update(db, nid, {"body": "Angebot und Nachfrage bestimmen den Marktpreis; das Gleichgewicht liegt im Schnittpunkt. " * 4})
    out = await _org(db, llm, nid)
    assert not out.get("skipped") and out["path"][0] == "Wirtschaft"
    # V8.2 (D): the filing stays until the user approves the differing analysis
    assert ORG.view(db, nid)["subjects"][0]["label"].startswith("Mathematik") and out["pending"]
    await ORG.approve(db, llm, nid)
    assert ORG.view(db, nid)["subjects"][0]["label"].startswith("Wirtschaft")
    kinds = [r["kind"] for r in db.q("SELECT kind FROM org_log WHERE note_id=? ORDER BY id", (nid,))]
    assert kinds.count("skipped") >= 2 and kinds.count("applied") == 1 and kinds.count("pending") == 2 \
        and kinds.count("approved") == 1                                         # every decision is recorded


async def test_user_assignment_is_feedback_and_never_overwritten(fake_engine):
    db = fake_engine.db
    llm = Model()
    a = _note(db, ABL, "Meine Ableitungen")
    await _org(db, llm, a)
    ORG.assign_manual(db, a, {"path": ["Mathematik", "Differentialrechnung"]}, genre="summary")
    await _org(db, llm, a, force=True)
    v = ORG.view(db, a)
    assert [s["label"] for s in v["subjects"]] == ["Mathematik › Differentialrechnung"] and v["genre"] == "summary"
    # a very similar new document: the user's own decision is shown to the model, and a contradicting proposal is
    # not filed as certain
    b = _note(db, ABL + " ", "Ableitungen Kopie mit Zusatz")
    out = await _org(db, llm, b)
    prompt = [c for c in llm.calls if "Vorhandene Ordner" in c][-1]
    assert "Meine Ableitungen" in prompt and "Differentialrechnung" in prompt
    assert out["learning"]["disagree"] == 1 and out["confidence"] == "mittel"
    rep = ORG.learning_report(db)
    assert rep["decisions"]["assign"] == 1 and rep["verified_documents"] == 1
    assert db.scalar("SELECT count(*) FROM hw_samples") == 0                    # separate from handwriting learning


# ------------------------------------------------------------------------------------------------- relationships
async def test_relationships_need_evidence(fake_engine):
    db = fake_engine.db
    llm = Model()
    theory = _note(db, ABL, "Ableitungen Theorie")
    exercises = _note(db, "Aufgabe 1: Bestimme die Ableitung von $x^2 \\sin x$. Aufgabe 2: Ableitung von $e^{3x}$. " * 3,
                      "Ableitungen Übungsblatt")
    other = _note(db, "Das Integral misst Flächen. Integralrechnung mit Stammfunktionen und Riemann-Summen. " * 3, "Integrale")
    for n in (theory, exercises, other):
        await _org(db, llm, n)
    rel = {r["note_id"]: [l["kind"] for l in r["links"]] for r in LK.for_note(db, theory)}
    assert "theory_exercises" in rel.get(exercises, [])
    assert other not in rel or "theory_exercises" not in rel[other]             # same subject, different topic: no link
    ev = next(l for r in LK.for_note(db, theory) for l in r["links"] if l["kind"] == "theory_exercises")["evidence"]
    assert ev["topic"] == ["Mathematik › Analysis › Ableitungen"]


async def test_continuation_and_shared_formula(fake_engine):
    db = fake_engine.db
    llm = Model()
    a = _note(db, ABL, "VL 3 Analysis")
    b = _note(db, "# Ableitungen höherer Ordnung\nWir wiederholen $(uv)' = u'v + uv'$ und leiten zweimal ab: Krümmung, "
                  "Wendepunkte, Taylorpolynom zweiten Grades und Beispiele mit Exponentialfunktionen. " * 2, "VL 4 Analysis")
    for n in (a, b):
        await _org(db, llm, n)
    kinds = {l["kind"] for r in LK.for_note(db, a) if r["note_id"] == b for l in r["links"]}
    assert {"continuation", "shared_formula"} <= kinds
    lab = next(l["label"] for r in LK.for_note(db, a) for l in r["links"] if l["kind"] == "continuation")
    assert lab == "Fortsetzung"


# ------------------------------------------------------------------------------------------------- search
async def test_search_understands_questions_genres_pages_and_formulas(fake_engine):
    db = fake_engine.db
    llm = Model()
    theory = _note(db, "<!-- page 1 -->\nEinleitung.\n\n<!-- page 2 -->\n" + ABL, "Skript Analysis")
    ex = _note(db, "Aufgabe 1: Bestimme die Ableitung von $x^2$. Aufgabe 2: Kettenregel üben. " * 3, "Blatt 3")
    econ = _note(db, "Angebot und Nachfrage bestimmen den Preis im Marktgleichgewicht. " * 3, "Markt")
    for n in (theory, ex, econ):
        await _org(db, llm, n)
    u = SR.understand("Where did I write about the chain rule?")
    assert u["core"].lower() == "chain rule"
    r = await SR.search(db, llm, "Wo habe ich über die Kettenregel geschrieben?")
    ids = [x["note_id"] for x in r["results"]]
    # V8.1: an unrelated document is absent or, if listed at all, only as "nur inhaltlich ähnlich" below every real match
    assert theory in ids and (econ not in ids or (next(x for x in r["results"] if x["note_id"] == econ)["role"] == "similar"
                                                  and ids.index(econ) > ids.index(theory)))
    hit = next(x for x in r["results"] if x["note_id"] == theory)
    assert hit["page"] == 2 and "Kettenregel" in hit["excerpt"] and hit["subject"] == "Mathematik › Analysis › Ableitungen"
    r = await SR.search(db, llm, "Zeige mir alle Übungen zu Ableitungen")
    assert r["understood"]["genres"] == ["exercises"] and r["results"][0]["note_id"] == ex
    r = await SR.search(db, llm, "Finde meine Notizen über Angebot und Nachfrage")
    assert r["results"][0]["note_id"] == econ
    r = await SR.search(db, llm, "(uv)' = u'v + uv'")
    assert r["results"][0]["note_id"] == theory and "Formel" in r["results"][0]["matched"]


# ------------------------------------------------------------------------------------------------- unification
def _page(path, text="Kraft F = m a"):
    img = Image.new("RGB", (600, 300), "white")
    ImageDraw.Draw(img).text((30, 100), text, fill="black")
    img.save(path)
    return path


def test_handwritten_document_is_a_note_from_import_on(fake_engine, tmp_path):
    from atlas_engine.handwriting import store as S
    db, paths = fake_engine.db, fake_engine.paths
    f = _page(tmp_path / "Mechanik 01-10-2026.png")
    h0 = hashlib.sha256(f.read_bytes()).hexdigest()
    did = S.create(db, paths, [f], title="Mechanik")
    nid = U.attach_hw(db, paths, did)
    n = db.one("SELECT * FROM notes WHERE id=?", (nid,))
    assert n["hw_doc_id"] == did and n["doc_type"] == "handwritten" and n["source_format"] == "image"
    assert n["recognition_status"] == "none" and json.loads(n["source_path"]) == ["Mechanik 01-10-2026.png"]
    # recognition finished: the note gets the page-tagged text, recognition status complete
    doc = S.get(db, did)
    S.write_source(paths, doc, "\\begin{document}\n% ===== Originalseite 1 =====\n\\originalseite{1}\nKraft ist Masse mal "
                   "Beschleunigung.\n\\end{document}", reason="test")
    S.set_status(db, did, status="ready", review_open=0)
    U.sync_hw(db, paths, did)
    n = db.one("SELECT * FROM notes WHERE id=?", (nid,))
    assert "<!-- page 1 -->" in n["body"] and "Kraft ist Masse" in n["body"] and n["recognition_status"] == "complete"
    assert db.scalar("SELECT count(*) FROM notes") == 1                         # one document, one record
    assert U.attach_hw(db, paths, did) == nid
    assert hashlib.sha256(f.read_bytes()).hexdigest() == h0                    # the original is untouched
    # deleting the notebook document deletes it as a whole
    U.delete_document(db, paths, nid)
    assert not db.one("SELECT id FROM hw_documents WHERE id=?", (did,)) and not db.one("SELECT id FROM notes WHERE id=?", (nid,))


def test_migration_links_existing_documents_and_resolves_the_old_duplicate(fake_engine, tmp_path):
    from atlas_engine.handwriting import store as S
    db, paths = fake_engine.db, fake_engine.paths
    # an old notebook import with page images, turned into a handwriting document the old way (second note)
    imp = N.create_import(db, paths, [_page(tmp_path / "scan.png")], title="Vorkurs")
    img = db.scalar("SELECT image_path FROM note_pages WHERE note_id=?", (imp,))
    from pathlib import Path
    did = S.create(db, paths, [Path(img)], title="Vorkurs")
    old_index = N.create_typed(db, title="Vorkurs", body="Text aus der Handschrift.")
    S.set_status(db, did, note_id=old_index, status="ready")
    # a handwriting document without any note (imported before V8, never processed)
    did2 = S.create(db, paths, [_page(tmp_path / "Religion.png")], title="Religion")
    typed = N.create_typed(db, title="Getippt", body="Normale Notiz über Ethik und Moral in der Philosophie.")
    db.exec("UPDATE notes SET source_format=NULL WHERE id=?", (typed,))
    inv = U.inventory(db, paths)
    assert inv["hw_without_note"] == [did2] and inv["from_note_duplicates"][0]["original_note"] == imp
    rep = U.migrate(db, paths)
    assert rep["merged_index_notes"] == 1 and rep["created_notes"] == 1
    assert S.get(db, did)["note_id"] == imp and db.scalar("SELECT hw_doc_id FROM notes WHERE id=?", (imp,)) == did
    assert db.scalar("SELECT status FROM notes WHERE id=?", (old_index,)) == "merged"     # kept, not deleted
    assert old_index not in [n["id"] for n in N.list_notes(db)]
    assert db.scalar("SELECT source_format FROM notes WHERE id=?", (typed,)) == "typed"
    after = U.inventory(db, paths)
    assert after["hw_without_note"] == [] and after["from_note_duplicates"] == []
    assert U.migrate(db, paths)["created_notes"] == 0                           # idempotent
    # rollback of the unification restores the old links
    T.rollback(db, rep["snapshot"])
    assert S.get(db, did)["note_id"] == old_index and db.scalar("SELECT status FROM notes WHERE id=?", (old_index,)) != "merged"
    # starting again after the rollback (the engine migrates on start) must not create a second note for a document
    # that already has one (found on a rehearsal of the real notebook: 2 handwritten documents → 4 notes)
    count = db.scalar("SELECT count(*) FROM notes")
    assert U.migrate(db, paths)["created_notes"] == 0
    assert db.scalar("SELECT count(*) FROM notes") == count
    assert db.scalar("SELECT count(*) FROM notes WHERE hw_doc_id=?", (did2,)) == 1


def test_markdown_import_keeps_the_original_markdown(fake_engine, tmp_path):
    db, paths = fake_engine.db, fake_engine.paths
    md = tmp_path / "zusammenfassung.md"
    src = "# Mechanik\n\n## Newton\n- $F = ma$\n- Impuls $p = mv$\n\n```python\nprint(1)\n```\n"
    md.write_text(src)
    nid = N.import_text(db, paths, md)
    n = db.one("SELECT * FROM notes WHERE id=?", (nid,))
    assert n["body"] == src and n["title"] == "Mechanik" and n["source_format"] == "markdown" and n["doc_type"] == "markdown"
    assert (paths.notebook_files / str(nid) / "originals" / "zusammenfassung.md").read_text() == src
    assert md.read_text() == src
    assert [s["section"] for s in C.segments(db, nid)] == [None, "Newton"] or "Newton" in [s["section"] for s in C.segments(db, nid)]


def test_import_route_text_pdf_vs_scan(tmp_path):
    import pymupdf as fitz
    t = tmp_path / "typed.pdf"
    d = fitz.open()
    for _ in range(2):
        d.new_page().insert_textbox(fitz.Rect(72, 72, 520, 760), "Getippter Text über Mechanik und Kräfte. " * 30)
    d.save(t)
    s = tmp_path / "scan.pdf"
    d = fitz.open()
    pg = d.new_page()
    pg.insert_image(pg.rect, filename=str(_page(tmp_path / "p.png")))
    d.save(s)
    assert U.import_route([t]) == "notebook" and U.import_route([s]) == "handwriting"
    assert U.import_route([_page(tmp_path / "foto.jpg")]) == "handwriting"


# ------------------------------------------------------------------------------------------------- bulk reorganisation
async def test_bulk_preview_then_apply_then_rollback(fake_engine):
    db = fake_engine.db
    llm = Model()
    ids = [_note(db, ABL, f"Ableitungen {k}") for k in range(3)] + \
          [_note(db, "Kraft ist Masse mal Beschleunigung, Impuls bleibt erhalten. " * 3, "Mechanik"),
           _note(db, "Kurz.", "Zettel")]
    out = await RO.analyse_all(db, llm)
    assert out["analysed"] == 5 and db.scalar("SELECT count(*) FROM note_subjects") == 0     # nothing applied yet
    pv = await RO.preview(db, llm)
    assert pv["stats"]["analysed"] == 5 and pv["stats"]["confident"] == 4 and pv["stats"]["review"] == 1
    new = {c["path"]: c["documents"] for c in pv["new_categories"]}
    assert new["Mathematik › Analysis › Ableitungen"] == 3 and "Physik › Mechanik" in new      # counted once, with documents
    assert db.scalar("SELECT count(*) FROM subjects") == 0                                    # preview writes nothing
    res = await RO.apply_all(db, llm)
    assert res["applied"]["auto"] == 4 and res["applied"]["not_filed"] == 1
    assert db.scalar("SELECT count(*) FROM subjects WHERE parent_id IS NULL") == 2
    again = await RO.analyse_all(db, llm)
    assert again["skipped"] == 5 and again["analysed"] == 0                                  # resumable / incremental
    T.rollback(db, res["snapshot"])
    assert db.scalar("SELECT count(*) FROM note_subjects") == 0 and db.scalar("SELECT count(*) FROM notes") == 5


async def test_bulk_analysis_can_be_cancelled_and_resumed(fake_engine):
    db = fake_engine.db
    llm = Model()
    for k in range(4):
        _note(db, ABL + f" Variante {k} " * 20, f"N{k}")
    calls = {"n": 0}

    def progress(p, msg, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            RO.cancel(db)
    out = await RO.analyse_all(db, llm, progress)
    assert out["cancelled"] and out["analysed"] < 4
    rest = await RO.analyse_all(db, llm)
    assert rest["analysed"] + out["analysed"] == 4 and rest["skipped"] == out["analysed"]


async def test_preview_shows_near_duplicates_among_categories_it_would_create(fake_engine):
    # found on the real notebook: one preview proposed "Metallische Bindung und Elektronengas" and "… und Eigenschaften"
    # side by side, and "Religion" next to the existing "Theologie" — the merge list only looked at existing categories
    db = fake_engine.db
    with T.approved_creation():                                          # folders an earlier approved run created
        phys = T.create(db, "Physik", None, "auto")
        T.create(db, "Mechanik", phys, "auto")
        T.create(db, "Optik", phys, "auto")                               # existing pair: not this check's business
    new = {"Physik › Klassische Mechanik": 1, "Physik › Festkörperphysik": 2,
           "Mathematik › Analysis › Integrale": 1, "Mathematik › Analysis › Ableitungen": 1}

    class Sim(Model):
        async def embed(self, texts, batch=16):            # Festkörperphysik ≈ Optik (0.95), everything else orthogonal
            out = []
            for i, t in enumerate(texts):
                v = [0.0] * 64
                v[i] = 1.0
                if t.endswith(": Festkörperphysik") or t.endswith(": Optik"):
                    v = [0.0] * 64
                    v[60], v[61 if t.endswith("Optik") else 62] = 1.0, 0.33
                out.append(v)
            return out, "sim"

    ov = await RO._new_category_overlaps(db, Sim(), new)
    got = {(o["a_label"], o["b_label"]): o["why"] for o in ov}
    assert got[("Physik › Mechanik", "Physik › Klassische Mechanik")] == "ein Name ist im anderen enthalten"
    assert got[("Physik › Optik", "Physik › Festkörperphysik")].startswith("sehr ähnlicher Name")
    assert not any("Integrale" in a + b for a, b in got)                  # different topics are not proposed
    assert ("Physik › Mechanik", "Physik › Optik") not in got
    # the embedding model being unavailable leaves the deterministic rules working
    class NoEmbed(Model):
        async def embed(self, texts, batch=16):
            raise ConnectionError("offline")
    assert [o["b_label"] for o in await RO._new_category_overlaps(db, NoEmbed(), new)] == ["Physik › Klassische Mechanik"]
    pv = await RO.preview(db, Model())
    assert "new_category_overlaps" in pv


def test_same_scan_recognised_twice_is_a_duplicate(fake_engine):
    # found on the real notebook: Test.pdf as a notebook import and two studio runs (similarity 0.88 / 0.96) — not flagged
    import numpy as np
    from atlas_engine.knowledge.retrieval import vec_to_blob
    db = fake_engine.db

    def doc(src, vec):
        nid = _note(db, "Metallische Bindung und Elektronengas " * 5, "Test")
        v = np.asarray(vec, dtype=np.float32)
        db.exec("UPDATE notes SET source_path=?, vector=? WHERE id=?",
                (json.dumps(src), vec_to_blob(v / np.linalg.norm(v)), nid))
        return nid
    a = doc(["Test.pdf"], [1, 0, 0])
    b = doc(["/Users/x/Downloads/test.pdf"], [0.9, 0.436, 0])           # same file, cos 0.90
    c = doc(["Andere.pdf"], [0.9, 0.436, 0])                            # as similar, different file: not a duplicate
    d = doc(["Test.pdf"], [0.5, 0, 0.866])                              # same (generic) name, different content
    got = {o["note_id"]: o["kind"] for o in ORG.duplicates(db, a)}
    assert got == {b: "gleiche Quelldatei"}
    assert c not in got and d not in got


async def test_analysis_while_the_model_is_offline_is_retried(fake_engine):
    # found on a rehearsal of the real notebook with Ollama stopped: every document was reported as "analysed" and the
    # next run skipped them all as unchanged, leaving them in "Zu überprüfen"
    db = fake_engine.db

    class Offline(Model):
        async def chat_json(self, role, messages, schema, **k):
            raise ConnectionError("ollama not running")

        async def embed(self, texts, batch=16):
            raise ConnectionError("ollama not running")

    ids = [_note(db, ABL, f"Ableitungen {k}") for k in range(2)]
    out = await RO.analyse_all(db, Offline())
    assert out["failed"] == 2 and out["analysed"] == 0
    assert db.scalar("SELECT count(*) FROM chunks WHERE embedding IS NOT NULL") == 0
    again = await RO.analyse_all(db, Model())
    assert again["analysed"] == 2 and again["skipped"] == 0
    assert all(json.loads(db.scalar("SELECT classification FROM notes WHERE id=?", (i,)))["status"] == "ok" for i in ids)
    # the embeddings lost in the offline run are back: document vectors, duplicate check and semantic search work
    for i in ids:
        assert db.scalar("SELECT count(*) FROM chunks WHERE note_id=? AND embedding IS NULL", (i,)) == 0
        assert db.scalar("SELECT vector IS NOT NULL FROM notes WHERE id=?", (i,))
    assert (await RO.analyse_all(db, Model()))["skipped"] == 2                             # and then incremental again


async def test_broken_document_does_not_stop_the_run(fake_engine, monkeypatch):
    db = fake_engine.db
    llm = Model()
    good = _note(db, ABL, "gut")
    bad = _note(db, ABL + " kaputt", "kaputt")
    real = ORG.organise

    async def flaky(db_, llm_, nid, *a, **k):
        if nid == bad:
            raise RuntimeError("defektes PDF")
        return await real(db_, llm_, nid, *a, **k)
    monkeypatch.setattr(ORG, "organise", flaky)
    out = await RO.analyse_all(db, llm)
    assert out["failed"] == 1 and out["analysed"] == 1
    assert db.scalar("SELECT classification FROM notes WHERE id=?", (good,))


async def test_personal_notes_are_never_filed_as_a_school_subject(fake_engine):
    db = fake_engine.db
    nid = _note(db, "Nicht vergessen: Mittwoch Zahnarzt 14 Uhr, Bücher zurückgeben, Mama anrufen und Brot kaufen.")
    out = await _org(db, Model(), nid)
    assert out["path"] == ["Persönliches"] and out["genre"] == "reminder"
    assert [s["label"] for s in ORG.view(db, nid)["subjects"]] == ["Persönliches"]
    assert not T.find(db, "Allgemeinbildung", None)


async def test_document_specific_descriptions_do_not_become_folders(fake_engine):
    db = fake_engine.db
    nid = _note(db, ABL + " Urnenmodell als Anwendung.")
    out = await _org(db, Model(), nid)
    assert out["topics"] == []                                  # a 7-word description is not a category
    assert db.scalar("SELECT count(*) FROM subjects WHERE length(name) > 40") == 0


def test_corrupt_pdf_is_refused_cleanly(fake_engine, tmp_path):
    db, paths = fake_engine.db, fake_engine.paths
    bad = tmp_path / "kaputt.pdf"
    bad.write_bytes(b"%PDF-1.4 this is not really a pdf")
    assert U.import_route([bad]) == "notebook"                                   # → the importer, which refuses it
    with pytest.raises(ValueError):
        N.create_import(db, paths, [bad], title="kaputt")
    assert db.scalar("SELECT count(*) FROM notes") == 0                        # nothing half-created
    assert bad.read_bytes().startswith(b"%PDF-1.4 this")                       # the original is untouched


def test_formula_extraction_never_shifts_pairs():
    t = "Eine Kraft $F$ auf die Masse $m$ verrichtet $W = F \\cdot s$, also $E_{kin} = \\frac{1}{2} m v^2$."
    assert C.formulas(t) == ["W = F \\cdot s", "E_{kin} = \\frac{1}{2} m v^2"]


async def test_area_given_as_subject_and_containment_merge_proposals(fake_engine):
    with T.approved_creation():  # taxonomy mechanics: folders are created as inside an explicit approval (V8.2)
        db = fake_engine.db
        llm = Model()
        a, _ = await T.resolve_path(db, llm, ["Mathematik", "Stochastik"])
        b, _ = await T.resolve_path(db, llm, ["Stochastik", "Wahrscheinlichkeitstheorie"])   # model wrote the area as subject
        assert T.path_of(db, b) == ["Mathematik", "Stochastik", "Wahrscheinlichkeitstheorie"] and not T.find(db, "Stochastik", None)
        await T.resolve_path(db, llm, ["Mathematik", "Analysis", "Folgen"])
        await T.resolve_path(db, llm, ["Mathematik", "Analysis", "Folgen und Grenzwerte"])
        m = T.merge_candidates(db)
        assert any({x["a_label"].split(" › ")[-1], x["b_label"].split(" › ")[-1]} == {"Folgen", "Folgen und Grenzwerte"} for x in m)
        assert not any("Stochastik" in x["a_label"] and "Analysis" in x["b_label"] for x in m)


async def test_numbered_lectures_of_one_subject_continue_each_other_even_in_different_areas(fake_engine):
    db = fake_engine.db
    llm = Model()
    a = _note(db, "Angebot und Nachfrage bestimmen den Preis, der Markt findet ein Gleichgewicht. " * 3, "Mikro VL 3")
    b = _note(db, "Kraft und Impuls in der Mechanik, Bewegung von Körpern. " * 3, "Mikro VL 4")   # other subject: no link
    c = _note(db, "Nachfrage reagiert elastisch auf Preise; das Angebot ebenso im Markt. " * 3, "Mikro VL 4 Elastizität")
    for n in (a, b, c):
        await _org(db, llm, n)
    rel = {r["note_id"]: [l["kind"] for l in r["links"]] for r in LK.for_note(db, a)}
    assert "continuation" in rel.get(c, []) and "continuation" not in rel.get(b, [])
