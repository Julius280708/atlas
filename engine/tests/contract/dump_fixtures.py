"""Dump the JSON the app's screens consume, from realistic data built with the fake model.

The Swift contract tests (app/Tests/ATLASTests) decode every fixture into the screen's own
types, so a field the engine renames or makes nullable fails a test instead of silently
emptying a list in the UI.

    .venv/bin/python tests/contract/dump_fixtures.py
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

os.environ["ATLAS_DATA_DIR"] = os.environ.get("ATLAS_FIXTURE_DIR") or tempfile.mkdtemp(prefix="atlas-fixtures-")
os.environ["ATLAS_NO_BACKGROUND"] = "1"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
OUT = ROOT.parent / "app" / "Tests" / "ATLASTests" / "Fixtures"


async def build(eng):
    from atlas_engine.knowledge import exams as X
    from atlas_engine.knowledge.index import index_note
    from atlas_engine.learning import curriculum
    from atlas_engine.notebook import notes as N
    from atlas_engine.research.resource_engine import store
    db, llm = eng.db, eng.llm
    pid = curriculum.create_programme_row(db, "I want to understand quantum mechanics", "Quantum mechanics", "foundation", "en", "Physics")
    await curriculum.generate(db, llm, pid, lambda *a, **k: None)
    store(db, pid, None, [
        {"kind": "book", "title": "Introduction to Quantum Mechanics", "authors": "David J. Griffiths", "url": "https://openlibrary.org/works/OL1W",
         "source": "openlibrary", "year": 1994, "access": "paid", "difficulty": "foundation", "metadata": {"chapters": "1–3", "editions": 12},
         "verification": {"method": "catalogue match", "source": "Open Library"}, "score": 0.8, "rationale": "Standard text.", "signals": {"relevance": 0.9}},
        {"kind": "course", "title": "Theoretische Physik 3 (Quantenmechanik)", "url": "https://campus.tum.de/x", "source": "tumonline",
         "institution": "Technical University of Munich (TUM)", "access": "enrolment",
         "metadata": {"lecturer": "N. Kaiser", "semester": "WiSe 2026/27", "materials": ["Moodle course (TUM login)"]},
         "verification": {"method": "TUMonline"}, "score": 0.7},
        {"kind": "paper", "title": "A review", "url": "https://doi.org/10.1/x", "source": "openalex", "year": 2020, "access": "open",
         "metadata": {"peer_reviewed": True, "citations": 12}, "verification": {}, "score": 0.6},
        {"kind": "video", "title": "Lecture 1", "url": "https://www.youtube.com/watch?v=x", "source": "youtube", "access": "free_online",
         "metadata": {"channel": "MIT OpenCourseWare", "duration": "1:02:03"}, "verification": {"method": "YouTube oEmbed"}, "score": 0.9},
    ])
    nid = N.create_typed(db, title="Hilbertraum", body="## Hilbertraum\n\nDefinition (Hilbertraum): vollständiger Raum $\\langle x,y\\rangle$.\n\n$$\\|x\\|^2 = \\langle x, x\\rangle$$",
                         subject="Physik", programme_id=pid, tags=["qm"])
    await index_note(db, llm, nid)
    await N.build_latex(db, llm, nid)
    imp = N.create_import(db, eng.paths, [ROOT / "tests/data/generated/long_typed.pdf"], title="Thermo")
    await N.process(db, llm, imp, lambda *a, **k: None)
    llm.responses["Source excerpts"] = {"questions": [
        {"type": "mcq", "prompt": "Which property defines a Hilbert space?", "options": ["Finite dimension only", "Completeness with an inner product", "Every operator is bounded", "Orthogonal basis of size two"], "correct_option": 1, "answer": "b",
         "rubric": ["p"], "concept": "Hilbertraum", "source": 0, "difficulty": "easy"},
        {"type": "explain", "prompt": "Explain completeness.", "options": [], "correct_option": -1, "answer": "Cauchy sequences converge.",
         "rubric": ["Cauchy"], "concept": "Hilbertraum", "source": 0, "difficulty": "medium"}]}
    open_exam = X.create(db, "quick", note_id=nid)
    await X.generate(db, llm, open_exam, lambda *a, **k: None)
    graded = X.create(db, "quick", note_id=nid)
    await X.generate(db, llm, graded, lambda *a, **k: None)
    for q in X.view(db, graded)["questions"]:
        X.save_answer(db, graded, q["id"], "1" if q["qtype"] == "mcq" else "Every Cauchy sequence converges.", 3)
    await X.grade(db, llm, graded, lambda *a, **k: None)
    rid = db.exec("INSERT INTO research_reports(query, status, report, sources, meta, created_at, finished_at) VALUES(?,?,?,?,?,?,?)",
                  ("How does X work?", "done", "## Summary\n\nIt works [1].\n\n## Sources\n\n1. A.", json.dumps([{
                      "n": 1, "title": "A", "url": "https://arxiv.org/abs/1", "type": "preprint", "year": 2024, "authors": "B",
                      "accessed_at": "2026-11-18T00:00:00+00:00", "abstract_only": False,
                      "findings": [{"claim": "c", "quote": "q", "sub_question": 1}], "limitations": None}]),
                   json.dumps({"documents_read": 5, "preprints": 1}), "2026-11-18T00:00:00+00:00", "2026-11-18T00:05:00+00:00"))
    return {"pid": pid, "nid": nid, "imp": imp, "open_exam": open_exam, "graded": graded, "rid": rid,
            "resource": db.scalar("SELECT id FROM resources LIMIT 1"),
            "concept": db.scalar("SELECT id FROM concepts LIMIT 1")}


def main():
    from fakes import FakeLLM
    from fastapi.testclient import TestClient
    from atlas_engine.engine import Engine
    from atlas_engine.server import create_app
    eng = Engine()
    eng.llm = FakeLLM(eng.db)
    ids = asyncio.run(build(eng))
    endpoints = {
        "notes": "/notes", "note": f"/notes/{ids['nid']}", "note_import": f"/notes/{ids['imp']}",
        "exams": "/exams", "exam_open": f"/exams/{ids['open_exam']}", "exam_graded": f"/exams/{ids['graded']}",
        "revision_due": "/revision/due?horizon_days=60", "revision_forecast": "/revision/forecast?days=30",
        "graph": "/graph", "concept": f"/concepts/{ids['concept']}",
        "library": "/library", "resource": f"/resources/{ids['resource']}", "programme_resources": f"/programmes/{ids['pid']}/resources",
        "research_list": "/research", "research_report": f"/research/{ids['rid']}",
        "programme": f"/programmes/{ids['pid']}", "programmes": "/programmes", "home": "/home",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    with TestClient(create_app(eng)) as c:
        for name, path in endpoints.items():
            r = c.get(path)
            assert r.status_code == 200, (path, r.text[:200])
            (OUT / f"{name}.json").write_text(json.dumps(r.json(), indent=1, ensure_ascii=False))
    print(f"wrote {len(endpoints)} fixtures to {OUT}")
    (Path(os.environ["ATLAS_DATA_DIR"]) / "fixture_ids.json").write_text(json.dumps(ids))


if __name__ == "__main__":
    main()
