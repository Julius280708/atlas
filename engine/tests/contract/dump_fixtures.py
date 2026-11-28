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
    # institutional reports (shape produced by report._record_dict — the real serializer)
    from atlas_engine.research import institutions as I
    from atlas_engine.research import report as RP
    rec = I.Record(title="Geschichte der Einkommensteuer", authors=["Muster, Max"], year="1999", bv="BV012345678",
                   institutions={"lmu", "bsb"}, found_via={"B3Kat SRU (LMU holdings)", "BSB OPACplus"}, medium="digitised",
                   mdz_id="bsb10000001", licence="https://rightsstatements.org/vocab/NoC-NC/1.0/")
    src = {"n": 1, **RP._record_dict(rec, "read", {"document_url": "https://www.digitale-sammlungen.de/en/view/bsb10000001",
                                                   "location": "BSB digital collections (MDZ)", "pages_read": [11, 12, 13],
                                                   "page_kind": "scan", "position": "Reform als Vorbild.", "limitations": "",
                                                   "findings": [{"claim": "c", "quote": "q", "sub_question": 1, "page": 12, "page_kind": "scan"}]})}
    cat = [RP._record_dict(I.Record(title="Steuern im Kaiserreich", bv="BV000000002", institutions={"lmu"}), "restricted"),
           RP._record_dict(I.Record(title="Steuerreform Preußen", bv="BV000000003", institutions={"bsb"}), "catalogue_only")]
    meta = {"institutions": {"lmu": {"status": "ok", "results": 12, "errors": []}, "bsb": {"status": "partial", "results": 20,
            "errors": ["Bayerische Staatsbibliothek: digital collections unavailable (network error)"]}},
            "counts": {"found": 32, "unique": 18, "lmu": 9, "bsb": 12, "accessible": 3, "retrieved": 2, "read": 2, "used": 1},
            "catalogue": cat, "search_log": []}
    rid_new = db.exec("INSERT INTO research_reports(query, status, report, sources, meta, created_at, finished_at) VALUES(?,?,?,?,?,?,?)",
                      ("Geschichte der Steuern", "completed", "# Geschichte der Steuern\n\n## Executive summary\n\nText [1, Scan 12].",
                       json.dumps([src]), json.dumps(meta), "2026-11-18T00:00:00+00:00", "2026-11-18T00:05:00+00:00"))
    fmeta = dict(meta, failure={"code": "model_unavailable", "stage": "analysing", "message": "The local AI model (Ollama) is not running.",
                                "detail": "OllamaUnavailable(...)", "at": "2026-11-18T00:03:00+00:00"},
                 attempts=[{"at": "2026-11-18T00:03:00+00:00", "code": "model_unavailable", "stage": "analysing"}])
    rid_failed = db.exec("INSERT INTO research_reports(query, status, sources, meta, error, created_at, finished_at) VALUES(?,?,?,?,?,?,?)",
                         ("taxes", "failed", "[]", json.dumps(fmeta), "The local AI model (Ollama) is not running.",
                          "2026-11-18T00:00:00+00:00", "2026-11-18T00:03:00+00:00"))
    # equation checks with the current statuses on a page of the imported note
    page = db.scalar("SELECT id FROM note_pages WHERE note_id=? ORDER BY page_no LIMIT 1", (imp,))
    db.exec("UPDATE note_pages SET math_checks=? WHERE id=?", (json.dumps([
        {"segment": 0, "page_reading": "x^2", "second_reading": "x^2", "formula_ocr": "x^{2}", "formula_reader": "texteller-3.0",
         "formula_confidence": 0.97, "distance": 0.0, "status": "consistent", "machine_status": "consistent", "chosen": "x^{2}", "crop": "/nonexistent.png"},
        {"segment": 1, "page_reading": "\\begin{pmatrix}a&b\\\\c&d\\end{pmatrix}", "second_reading": "ab cd", "formula_ocr": "\\begin{pmatrix}a&b\\\\c&d\\end{pmatrix}",
         "formula_reader": "texteller-3.0", "formula_confidence": 0.93, "distance": 0.6, "status": "needs_correction",
         "machine_status": "needs_correction", "chosen": "\\begin{pmatrix}a&b\\\\c&d\\end{pmatrix}", "crop": "/nonexistent.png"},
        {"segment": 2, "page_reading": "y", "second_reading": "y", "formula_ocr": "y", "formula_reader": "texteller-3.0",
         "formula_confidence": 0.99, "distance": 0.0, "status": "confirmed", "machine_status": "consistent", "chosen": "y", "user_latex": "y"}]), page))
    # Research 2.0: resources by category + recommendation (shape produced by learning_resources.describe)
    from atlas_engine.research import learning_resources as LR
    lr = {"category": "lectures", "kind": "course", "title": "Electromagnetic Fields and Waves", "url": "https://ocw.mit.edu/x",
          "institution": "MIT", "access": "open", "language": "en", "source": "mit_learn", "rid": "R2",
          "evaluation": {"relevance": "hoch", "quality": "hoch", "depth": "umfassend", "teaching": "hoch", "difficulty": "intermediate",
                         "completeness": "vollstaendig", "practical": "hoch"}, "rationale": "Vollständiger Kurs mit Übungen."}
    m2 = dict(meta, version=2, resources={"lectures": [{"rid": "R2", **LR.describe(lr)}], "videos": [], "books": []},
              recommendation={"primary": None, "lecture": "R2", "video": None, "practice": "R2"},
              resource_search={"MIT OpenCourseWare / MITx": "6 Treffer"}, literature={"status": "no_fulltext", "message": "x"})
    rid_v2 = db.exec("INSERT INTO research_reports(query, status, report, sources, meta, created_at, finished_at) VALUES(?,?,?,?,?,?,?)",
                     ("Elektromagnetische Felder", "completed", "# Elektromagnetische Felder\n\n## 1. Zusammenfassung des Themas\n\nText [R2].",
                      "[]", json.dumps(m2), "2026-11-19T00:00:00+00:00", "2026-11-19T00:09:00+00:00"))
    # Discover v2 row
    db.exec("INSERT INTO discoveries(day, topic, key, category, introduction, why_interesting, what_you_learn, applications, "
            "estimated_hours, difficulty, starting_resource, evidence, reason, created_at, query, topic_en, relation, relevance, "
            "assessment, sources) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("2026-11-19", "Maxwell-Gleichungen", "maxwell gleichungen", "Physics", "Grundgleichungen der Elektrodynamik.",
             "Mathematisches Fundament der Feldtheorie.", "", "", None, "intermediate", "{}", "{}", "x", "2026-11-19T00:00:00+00:00",
             "Elektromagnetische Felder", "Maxwell's equations", "grundlage", "sehr_hoch",
             json.dumps({"similarity": 0.72, "criteria": {"direct": "hoch", "conceptual": "eng", "academic": "hoch",
                                                          "learning_value": "hoch", "difficulty_fit": "passend"}}),
             json.dumps([{"kind": "course", "title": "Electricity and Magnetism: Maxwell’s Equations", "institution": "MIT",
                          "url": "https://learn.mit.edu/x", "detail": "MITx Online", "access": "free_online", "source": "mit_learn"}])))
    # organisation of the typed note, as approved by the user ("Ordnung übernehmen", V8.2)
    from atlas_engine.notebook import organize as ORG
    from atlas_engine.notebook import taxonomy as T
    with T.approved_creation():
        await ORG.apply_result(db, None, nid, {"status": "ok", "fach": "Physik", "teilgebiet": "Quantenmechanik", "confidence": "hoch",
                                               "reason": "Hilbertraum", "secondary": ["Mathematik › Funktionalanalysis"], "tags": ["Hilbertraum"],
                                               "genre": "theory", "topics": [{"path": ["Physik", "Quantenmechanik", "Hilbertraum"], "pages": [1]}]})
    db.exec("UPDATE notes SET favorite=1 WHERE id=?", (nid,))
    from atlas_engine.notebook import links as LK
    LK.compute(db, nid)
    db.exec("UPDATE notes SET classification=? WHERE id=?", (json.dumps({"status": "ok", "fach": "Physik", "teilgebiet": "Quantenmechanik",
            "confidence": "hoch", "reason": "Hilbertraum"}), nid))
    # V8.2: a new document analysed with automatic filing OFF — a pending proposal in the organiser preview
    prop = N.create_typed(db, title="Wellenfunktion", body="Die Wellenfunktion im Hilbertraum beschreibt den Zustand. " * 5)
    await ORG.organise(db, llm, prop)
    ORG._pending(db, prop, {"status": "ok", "version": ORG.VERSION, "fach": "Physik", "teilgebiet": "Quantenmechanik",
                            "path": ["Physik", "Quantenmechanik", "Wellenfunktion"], "confidence": "hoch", "reason": "Wellenfunktion",
                            "decision": {"outcome": "auto", "reasons": []}, "recognition_level": "nicht_noetig", "genre": "theory"},
                 "new", "Automatisches Einordnen ist aus – Vorschlag unter „Notizbuch ordnen“")
    return {"pid": pid, "nid": nid, "imp": imp, "open_exam": open_exam, "graded": graded, "rid": rid,
            "rid_new": rid_new, "rid_failed": rid_failed, "rid_v2": rid_v2,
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
        "research_report_new": f"/research/{ids['rid_new']}", "research_report_failed": f"/research/{ids['rid_failed']}",
        "research_report_v2": f"/research/{ids['rid_v2']}", "discover_history": "/discover/history",
        "subjects": "/subjects", "note_organisation": f"/notes/{ids['nid']}/organisation", "notes_by_subject": "/notes?unassigned=false",
        "programme": f"/programmes/{ids['pid']}", "programmes": "/programmes", "home": "/home",
        "notebook_overview": "/notebook/overview", "notebook_search": "/notebook/search?q=Wo%20steht%20etwas%20%C3%BCber%20den%20Hilbertraum%3F",
        "notebook_categories": "/notebook/categories", "notebook_inventory": "/notebook/inventory",
        "notebook_preview": "/notebook/reorganise/preview", "notebook_learning": "/notebook/learning",
        "notebook_snapshots": "/notebook/snapshots", "notes_favorites": "/notes?favorites=true",
        "notebook_duplicates": "/notebook/duplicates", "note_versions": f"/notes/{ids['nid']}/versions",
        "note_reliability": f"/notes/{ids['nid']}/reliability", "notebook_settings": "/notebook/settings",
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
