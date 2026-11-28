"""Automatic note organisation: confidence policy, secondary subjects, manual reassignment, duplicates, graph evidence."""
import pytest

from atlas_engine.notebook import notes as N
from atlas_engine.notebook import organize as ORG
from tests.test_notebook_v8 import _org

TEXT_QM = ("Die Schrödinger-Gleichung beschreibt die Zeitentwicklung eines Quantenzustands. Der Hamilton-Operator ist "
           "ein hermitescher Operator auf einem Hilbertraum, seine Eigenwerte sind die Energien. Die lineare Algebra "
           "liefert Eigenvektoren und Basen.")


class LLM:
    def __init__(self, conf="hoch", fach="Physik", teil="Quantenmechanik"):
        self.conf, self.fach, self.teil = conf, fach, teil

    async def chat_json(self, role, messages, schema, **k):
        return {"fach": self.fach, "teilgebiet": self.teil, "konfidenz": self.conf, "begruendung": "Behandelt die Schrödinger-Gleichung.",
                "nebenfaecher": [{"fach": "Mathematik", "teilgebiet": "Lineare Algebra"}],
                "schlagwoerter": ["Schrödinger-Gleichung", "Hamilton-Operator", "Hilbertraum"]}

    async def chat(self, role, messages, **k):
        return ("Schrödinger-Gleichung | Die Schrödinger-Gleichung beschreibt die Zeitentwicklung eines Quantenzustands\n"
                "Erfundener Begriff | dieser Satz steht nirgends im Dokument")

    async def embed(self, texts):
        raise RuntimeError("no embedding model in unit tests")


def _note(db, text=TEXT_QM, title="QM Vorlesung 3"):
    return N.create_typed(db, title=title, body=text)


@pytest.mark.parametrize("conf,state", [("hoch", "auto"), ("mittel", "suggested"), ("gering", None)])
async def test_confidence_policy(fake_engine, conf, state):
    db = fake_engine.db
    nid = _note(db)
    if state == "suggested":
        # V8.2 (C): a suggestion never creates a folder; with its folders present it is filed as a suggestion
        from atlas_engine.notebook import taxonomy as T
        with T.approved_creation():
            for p in (["Physik", "Quantenmechanik"], ["Mathematik", "Lineare Algebra"]):
                await T.resolve_path(db, None, p, origin="user")
    out = await _org(db, LLM(conf), nid)
    v = ORG.view(db, nid)
    if state is None:
        assert v["subjects"] == [] and out["applied"]["applied"] is False      # → "Noch nicht zugeordnet"
        assert nid in [n["id"] for n in N.list_notes(db, unassigned=True)]
    else:
        prim = [s for s in v["subjects"] if s["role"] == "primary"][0]
        assert prim["state"] == state and prim["label"] == "Physik › Quantenmechanik"
        sec = [s for s in v["subjects"] if s["role"] == "secondary"]
        assert sec and sec[0]["label"] == "Mathematik › Lineare Algebra"            # secondary category
        in_unassigned = nid in [n["id"] for n in N.list_notes(db, unassigned=True)]
        assert in_unassigned == (state == "suggested")                               # suggestions are not yet filed


async def test_manual_reassignment_is_kept_and_persists(fake_engine):
    db = fake_engine.db
    nid = _note(db)
    await _org(db, LLM("hoch"), nid)
    ORG.assign_manual(db, nid, {"fach": "Mathematik", "teilgebiet": "Funktionalanalysis"})
    await _org(db, LLM("hoch"), nid)                                       # re-classification must not undo it
    v = ORG.view(db, nid)
    assert [s["label"] for s in v["subjects"]] == ["Mathematik › Funktionalanalysis"] and v["subjects"][0]["state"] == "user"
    from atlas_engine.db import Database
    db2 = Database(fake_engine.paths)                                              # "restart": a new connection
    sid = db2.scalar("SELECT id FROM subjects WHERE name='Mathematik'")
    assert nid in [n["id"] for n in N.list_notes(db2, subject_id=sid)]             # browsing a subject includes subtopics
    tree = ORG.tree(db2)
    assert any(t["name"] == "Mathematik" and t["children"][0]["name"] == "Funktionalanalysis" for t in tree)


async def test_exact_duplicate_detected_and_original_kept(fake_engine):
    db = fake_engine.db
    a = _note(db, title="A")
    b = _note(db, title="B (Kopie)")
    await _org(db, LLM(), a)
    out = await _org(db, LLM(), b)
    assert out["duplicates"] and out["duplicates"][0]["note_id"] == a
    assert db.scalar("SELECT duplicate_of FROM notes WHERE id=?", (b,)) == a
    assert db.scalar("SELECT count(*) FROM notes") == 2                             # nothing deleted


async def test_concept_links_need_a_passage_from_the_note(fake_engine):
    db = fake_engine.db
    nid = _note(db)
    await _org(db, LLM(), nid)
    rows = db.q("SELECT c.name, nc.evidence FROM note_concepts nc JOIN concepts c ON c.id=nc.concept_id WHERE nc.note_id=? "
                "AND nc.evidence IS NOT NULL", (nid,))
    assert [r["name"] for r in rows] == ["Schrödinger-Gleichung"]                   # the invented term was rejected
    assert "Zeitentwicklung" in rows[0]["evidence"]


async def test_empty_subtopics_are_not_listed_after_reassignment(fake_engine):
    db = fake_engine.db
    nid = _note(db)
    await _org(db, LLM("hoch"), nid)                         # → Physik › Quantenmechanik
    ORG.assign_manual(db, nid, {"fach": "Physik", "teilgebiet": "Atomphysik"})
    physik = next(t for t in ORG.tree(db) if t["name"] == "Physik")
    assert [c["name"] for c in physik["children"]] == ["Atomphysik"]


def test_subtopic_never_repeats_the_subject():
    assert ORG._clean_path("Philosophie", "Philosophie › Ethik") == ("Philosophie", "Ethik")
    assert ORG._clean_path("Wirtschaft", "Ökonometrie > Regression") == ("Wirtschaft", "Ökonometrie")
    assert ORG._clean_path("Physik", "Physik") == ("Physik", "Allgemein")
