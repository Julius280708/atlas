import json

from atlas_engine.knowledge import exams as X
from atlas_engine.knowledge import mastery as M
from atlas_engine.learning import curriculum
from atlas_engine.notebook import notes as N
from atlas_engine.knowledge.index import index_note

NOTE = """## Entropie

Definition (Entropie): Die Entropie misst die Anzahl der Mikrozustände, $S = k_B \\ln \\Omega$.

Satz (Zweiter Hauptsatz): In einem abgeschlossenen System gilt $\\Delta S \\geq 0$.
"""


def _q(type_, source, concept="Entropie", correct=1):
    return {"type": type_, "prompt": f"{type_} question?", "options": ["a", "b", "c", "d"] if type_ == "mcq" else [],
            "correct_option": correct if type_ == "mcq" else -1, "answer": "model answer", "rubric": ["point 1", "point 2"],
            "concept": concept, "source": source, "difficulty": "medium"}


async def test_note_exam_grounding_discards_unmapped(fake_engine):
    db, llm = fake_engine.db, fake_engine.llm
    nid = N.create_typed(db, title="Thermo", body=NOTE)
    await index_note(db, llm, nid)
    llm.responses["Source excerpts"] = {"questions": [_q("mcq", 0), _q("explain", 1), _q("open", 99), _q("mcq", 0, correct=7)]}
    eid = X.create(db, "quick", note_id=nid)
    res = await X.generate(db, llm, eid, lambda *a, **k: None)
    assert res["questions"] == 2 and res["discarded"] == 2      # bad source index + invalid mcq dropped
    view = X.view(db, eid)
    assert view["status"] == "open"
    q0 = view["questions"][0]
    assert q0["source_ref"]["note_id"] == nid and "excerpt" in q0["source_ref"]
    assert q0["answer_key"] is None and q0["correct_option"] is None     # hidden until graded


async def test_grading_updates_mastery_srs_and_calibration(fake_engine):
    db, llm = fake_engine.db, fake_engine.llm
    nid = N.create_typed(db, title="Thermo", body=NOTE)
    await index_note(db, llm, nid)
    llm.responses["Source excerpts"] = {"questions": [_q("mcq", 0, correct=2), _q("explain", 1)]}
    eid = X.create(db, "quick", note_id=nid)
    await X.generate(db, llm, eid, lambda *a, **k: None)
    qs = X.view(db, eid)["questions"]
    X.save_answer(db, eid, qs[0]["id"], "1", 4)        # wrong, very confident
    X.save_answer(db, eid, qs[1]["id"], "Entropy counts microstates...", 2)
    llm.responses["Student's answer"] = {"accuracy": 0.9, "completeness": 0.7, "reasoning": 0.8, "understanding": 0.8,
                                          "application": 0, "overall": 0.8, "covered": ["point 1"], "missing": ["point 2"],
                                          "misconceptions": [], "feedback": "Good."}
    res = await X.grade(db, llm, eid, lambda *a, **k: None)
    assert res["total"] == 2 and res["answered"] == 2
    assert 0.3 < res["overall"] < 0.6
    assert res["calibration"] > 0          # over-confident on the wrong MCQ
    v = X.view(db, eid)
    assert v["status"] == "graded" and v["questions"][0]["correct_option"] == 2
    assert v["questions"][0]["answer"]["score"] == 0.0
    cid = v["questions"][0]["concept_id"]
    assert cid and M.concept_mastery(db, cid)["evidence_count"] == 2
    assert db.scalar("SELECT count(*) FROM srs_reviews") >= 1
    # dimension scores only for dimensions the question type measures
    explain_scores = v["questions"][1]["answer"]["scores"]
    assert "application" not in explain_scores and "understanding" in explain_scores


async def test_placement_skips_module(fake_engine):
    db, llm = fake_engine.db, fake_engine.llm
    pid = curriculum.create_programme_row(db, "x", "Economics", "foundation", "en")
    await curriculum.generate(db, llm, pid, lambda *a, **k: None)
    mod = curriculum.programme_view(db, pid)["modules"][0]
    llm.responses["Source excerpts"] = {"questions": [_q("mcq", 0, concept=mod["concepts"][0]["name"], correct=0)] * 3}
    eid = X.create(db, "placement", module_id=mod["id"])
    await X.generate(db, llm, eid, lambda *a, **k: None)
    for q in X.view(db, eid)["questions"]:
        X.save_answer(db, eid, q["id"], "0", 3)
    res = await X.grade(db, llm, eid, lambda *a, **k: None)
    assert res["overall"] == 1.0 and "passed" in res["placement"]
    assert db.scalar("SELECT status FROM modules WHERE id=?", (mod["id"],)) == "skipped"


async def test_exam_without_material_fails_cleanly(fake_engine):
    import pytest
    db, llm = fake_engine.db, fake_engine.llm
    nid = N.create_typed(db, title="Empty", body="")
    eid = X.create(db, "quick", note_id=nid)
    with pytest.raises(RuntimeError):
        await X.generate(db, llm, eid, lambda *a, **k: None)
    assert db.scalar("SELECT status FROM exams WHERE id=?", (eid,)) == "failed"
