import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from atlas_engine.knowledge import concepts as C
from atlas_engine.knowledge import mastery as M
from atlas_engine.learning import curriculum, discover, tutor
from atlas_engine.server import create_app
from atlas_engine.srs import fsrs, scheduler
from atlas_engine.textutil import concept_key, detect_language


def test_language_detection():
    assert detect_language("Ich möchte Quantenmechanik verstehen") == "de"
    assert detect_language("I want to understand quantum mechanics") == "en"
    assert detect_language("Erkläre mir die Geschichte des Römischen Reiches") == "de"


def test_concept_key():
    assert concept_key("Eigenvalues") == concept_key("eigenvalue")
    assert concept_key("Schrödinger equation") == concept_key("Schrodinger Equation")
    assert concept_key("Wave–particle duality (physics)") == "wave particle duality"


async def test_curriculum_generation(fake_engine):
    db, llm = fake_engine.db, fake_engine.llm
    pid = curriculum.create_programme_row(db, "I want to understand quantum mechanics", "Quantum mechanics", "foundation", "en")
    msgs = []
    res = await curriculum.generate(db, llm, pid, lambda p, m, **k: msgs.append((p, m)))
    view = curriculum.programme_view(db, pid)
    assert view["status"] == "active"
    assert len(view["modules"]) == res["modules"] >= 4
    m1 = view["modules"][0]
    assert m1["objectives"] and m1["concepts"] and m1["exercises"] and m1["readings"] and m1["check_questions"]
    assert all(c["id"] for c in m1["concepts"])
    assert m1["revision_plan"][0]["offset_days"] == 1
    assert view["current_module_id"] == m1["id"]
    assert msgs[0][1].startswith("Die Gliederung")
    # no resource fabrication requested from the model
    sys_prompt = llm.calls[0]["messages"][0]["content"]
    assert "Never invent specific book titles" in sys_prompt


async def test_module_completion_enrolls_srs_and_advances(fake_engine):
    db, llm = fake_engine.db, fake_engine.llm
    pid = curriculum.create_programme_row(db, "econ", "Economics", "foundation", "en")
    await curriculum.generate(db, llm, pid, lambda *a, **k: None)
    mods = curriculum.programme_view(db, pid)["modules"]
    curriculum.set_module_status(db, mods[0]["id"], "completed")
    p = db.one("SELECT * FROM programmes WHERE id=?", (pid,))
    assert p["current_module_id"] == mods[1]["id"]
    assert db.scalar("SELECT count(*) FROM srs_cards") >= 1
    curriculum.set_module_status(db, mods[1]["id"], "skipped")
    view = curriculum.programme_view(db, pid)
    assert view["progress"]["modules_done"] == 2


async def test_support_material(fake_engine):
    db, llm = fake_engine.db, fake_engine.llm
    pid = curriculum.create_programme_row(db, "x", "Thermodynamics", "foundation", "en")
    await curriculum.generate(db, llm, pid, lambda *a, **k: None)
    mid = curriculum.programme_view(db, pid)["modules"][0]["id"]
    v = await curriculum.add_support(db, llm, mid)
    assert v["supplementary"][0]["round"] == 1
    assert v["supplementary"][0]["worked_examples"]
    v2 = await curriculum.add_support(db, llm, mid)
    assert len(v2["supplementary"]) == 2


def test_fsrs_intervals_grow_and_lapse():
    st, ivl1 = fsrs.review(fsrs.CardState(), fsrs.GOOD, 0)
    assert ivl1 >= 2
    st2, ivl2 = fsrs.review(st, fsrs.GOOD, ivl1)
    assert ivl2 > ivl1
    st3, ivl3 = fsrs.review(st2, fsrs.GOOD, ivl2)
    assert ivl3 > ivl2
    lapsed, ivl_l = fsrs.review(st3, fsrs.AGAIN, ivl3)
    assert ivl_l == 1 and lapsed.lapses == 1 and lapsed.stability < st3.stability
    easy, ivl_e = fsrs.review(st, fsrs.EASY, ivl1)
    hard, ivl_h = fsrs.review(st, fsrs.HARD, ivl1)
    assert ivl_e > ivl2 > ivl_h
    assert abs(fsrs.retrievability(st.stability, st.stability) - 0.9) < 1e-9


def test_fsrs_rating_from_score():
    assert fsrs.rating_from_score(0.2) == 1
    assert fsrs.rating_from_score(0.6) == 2
    assert fsrs.rating_from_score(0.8) == 3
    assert fsrs.rating_from_score(0.8, confidence=1) == 2
    assert fsrs.rating_from_score(0.95) == 4


def test_scheduler_due_and_forecast(engine):
    db = engine.db
    cid = C.upsert(db, "Entropy", subject="Physics")
    scheduler.enroll(db, cid)
    assert scheduler.due(db) == []
    assert len(scheduler.due(db, horizon_days=1.01)) == 1
    t0 = datetime.now(timezone.utc)
    r = scheduler.review(db, cid, 3, at=t0)
    r2 = scheduler.review(db, cid, 3, at=t0 + timedelta(days=r["interval_days"]))
    assert r2["interval_days"] > r["interval_days"]
    fc = scheduler.forecast(db, 60)
    assert sum(x["count"] for x in fc) == 1


def test_mastery_model():
    now = datetime.now(timezone.utc)
    iso = lambda d: (now - timedelta(days=d)).isoformat()
    assert M.compute([])["level"] == "unassessed"
    one_good = M.compute([{"at": iso(0), "source": "exam", "score": 0.95}])
    assert one_good["level"] == "proficient"  # a single result cannot prove mastery
    many = M.compute([{"at": iso(d), "source": s, "score": 0.92} for d, s in [(20, "exam"), (10, "feynman"), (1, "exam")]])
    assert many["level"] == "mastered"
    weak = M.compute([{"at": iso(1), "source": "exam", "score": 0.3}])
    assert weak["level"] == "introduced"
    # recency: old good, new bad → developing at best
    mixed = M.compute([{"at": iso(120), "source": "exam", "score": 1.0}, {"at": iso(1), "source": "exam", "score": 0.4}])
    assert mixed["score"] < 0.6
    over = M.compute([{"at": iso(1), "source": "exam", "score": 0.3, "confidence": 4}])
    assert over["calibration"] > 0.5


async def test_feynman_records_evidence(fake_engine):
    db, llm = fake_engine.db, fake_engine.llm
    llm.responses["Learner's explanation"] = {
        "scores": {"accuracy": 0.9, "completeness": 0.6, "understanding": 0.7, "logic": 0.8},
        "verdict": "good", "correct_points": ["a"], "errors": [], "misconceptions": [],
        "missing_relationships": ["link to energy"], "jargon_without_explanation": [],
        "follow_up_questions": ["Why?"], "feedback": "Well done."}
    res = await tutor.feynman_evaluate(db, llm, concept="Entropy", explanation="Entropy measures how many microstates...")
    assert 0.7 < res["overall"] < 0.85
    assert db.scalar("SELECT count(*) FROM concept_evidence") == 1
    assert db.scalar("SELECT count(*) FROM srs_reviews") == 1
    sess = tutor.get_session(db, res["session_id"])
    assert [m["role"] for m in sess["messages"]] == ["user", "evaluation"]
    # errors cap the score
    llm.responses["Learner's explanation"]["errors"] = ["claims entropy always decreases"]
    llm.responses["Learner's explanation"]["scores"] = {"accuracy": 1, "completeness": 1, "understanding": 1, "logic": 1}
    res2 = await tutor.feynman_evaluate(db, llm, concept="Entropy", explanation="x", session_id=res["session_id"])
    assert res2["overall"] <= 0.75


async def test_tutor_stream_persists(fake_engine):
    db, llm = fake_engine.db, fake_engine.llm
    s = tutor.create_session(db, concept="Superposition")
    events = [e async for e in tutor.ask(db, llm, s["id"], "What is superposition?")]
    assert events[0]["type"] == "start" and events[-1]["type"] == "done"
    sess = tutor.get_session(db, s["id"])
    assert [m["role"] for m in sess["messages"]] == ["user", "assistant"]
    assert sess["messages"][1]["content"] == "Fake streamed answer."
    events = [e async for e in tutor.ask(db, llm, s["id"], "", action="simpler")]
    assert "never studied" in tutor.get_session(db, s["id"])["messages"][2]["content"]
    assert db.scalar("SELECT count(*) FROM study_log") == 2


async def test_discover_verifies_and_dedupes(fake_engine, monkeypatch):
    """Only candidates confirmed by a real source are shown; duplicates and already-seen topics are not repeated."""
    db = fake_engine.db

    class LLM:
        async def chat_json(self, role, messages, schema, **k):
            mk = lambda de, en: {"title_de": de, "title_en": en, "search_de": de, "search_en": en, "relation": "kernthema",
                                 "category": "Mathematics", "description": "d", "what_you_learn": "l", "applications": "a",
                                 "difficulty": "intermediate", "estimated_hours": 20}
            return {"candidates": [mk("Informationstheorie", "Information theory"), mk("Xyzzy-Lehre", "Xyzzy studies"),
                                   mk("Informationstheorie", "Shannon theory")]}

        async def chat(self, role, messages, **k):
            return "\n".join(f"{i} | lohnend | hoch | eng | hoch | hoch | passend | intermediate" for i in range(3))

        async def embed(self, texts):
            return [[1.0, 0.0]] * len(texts), "x"

    async def fake_verify(db_, cand, log=None):
        if "Xyzzy" in cand["title_de"]:
            return []
        return [{"kind": "course", "title": "Information Theory", "institution": "MIT", "url": "https://ocw.mit.edu/x",
                 "detail": "OCW", "access": "free_online", "source": "mit_learn"}]

    monkeypatch.setattr(discover, "verify", fake_verify)
    out = await discover.suggest(db, LLM(), count=5)
    assert [s["topic"] for s in out] == ["Informationstheorie"]      # unverified dropped, duplicate dropped
    assert out[0]["sources"][0]["source"] == "mit_learn" and "wikipedia" not in str(out[0]).lower()
    out2 = await discover.suggest(db, LLM(), count=5)                # the next round must not repeat it
    assert out2 == []


def test_api_programme_flow(fake_engine):
    app = create_app(fake_engine)
    with TestClient(app) as c:
        r = c.post("/programmes", json={"subject": "Economics", "depth": "intermediate"})
        assert r.status_code == 200
        job = r.json()["job_id"]
        import time
        for _ in range(50):
            j = c.get(f"/jobs/{job}").json()
            if j["status"] != "running":
                break
            time.sleep(0.05)
        assert j["status"] == "done", j
        pid = r.json()["programme_id"]
        p = c.get(f"/programmes/{pid}").json()
        assert p["modules"]
        h = c.get("/home").json()
        assert h["continue"][0]["id"] == pid
        assert h["stats"]["programmes"] == 1
        mid = p["modules"][0]["id"]
        assert c.post(f"/modules/{mid}/status", json={"status": "completed"}).status_code == 200
        s = c.post("/tutor/sessions", json={"programme_id": pid, "module_id": p["modules"][1]["id"]}).json()
        lines = c.post(f"/tutor/sessions/{s['id']}/ask", json={"text": "Explain demand"}).text.strip().splitlines()
        assert '"done"' in lines[-1]
        assert c.get("/programmes/999").status_code == 404


async def test_graph_structure(fake_engine):
    from atlas_engine.knowledge import graph as KG
    from atlas_engine.notebook import notes as N
    from atlas_engine.knowledge.index import index_note
    db, llm = fake_engine.db, fake_engine.llm
    p1 = curriculum.create_programme_row(db, "x", "Linear algebra", "foundation", "en", "Mathematics")
    await curriculum.generate(db, llm, p1, lambda *a, **k: None)
    p2 = curriculum.create_programme_row(db, "y", "Quantum mechanics", "foundation", "en", "Physics")
    await curriculum.generate(db, llm, p2, lambda *a, **k: None)
    nid = N.create_typed(db, title="Eigen", body="Definition (Eigenwert): $Av = \\lambda v$.", programme_id=p1)
    await index_note(db, llm, nid)
    g = KG.build(db)
    types = {n["type"] for n in g["nodes"]}
    assert {"subject", "programme", "concept", "note"} <= types
    ids = {n["id"] for n in g["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in g["edges"])
    # bridges between programmes use the model's answer with exact concept names
    ca, cb = "Eigenvalue", "Observable"
    C.upsert(db, ca, programme_id=p1)
    C.upsert(db, cb, programme_id=p2)
    llm.responses["Subject A"] = {"links": [{"a": ca, "b": cb, "relation": "provides the mathematics for"}, {"a": "nonexistent", "b": cb, "relation": "x"}]}
    res = await KG.find_bridges(db, llm)
    assert res["links"] == 1
    assert any(e["type"] == "provides the mathematics for" for e in KG.build(db)["edges"])
