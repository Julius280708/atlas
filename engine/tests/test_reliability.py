"""Reliability: interrupted work, Ollama outages, missing models, offline research, concurrency, big PDFs."""
import asyncio
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from atlas_engine import recovery
from atlas_engine.db import now_iso
from atlas_engine.engine import Jobs
from atlas_engine.learning import curriculum
from atlas_engine.llm import LLM
from atlas_engine.notebook import notes as N
from atlas_engine.server import create_app

GEN = Path(__file__).parent / "data" / "generated"


async def test_restart_during_curriculum_generation_resumes(fake_engine):
    db, llm = fake_engine.db, fake_engine.llm
    pid = curriculum.create_programme_row(db, "x", "Optics", "foundation", "en")
    await curriculum.generate(db, llm, pid, lambda *a, **k: None)
    # simulate a quit after module 2: later modules never received detail
    mods = db.q("SELECT id FROM modules WHERE programme_id=? ORDER BY position", (pid,))
    for m in mods[2:]:
        db.exec("UPDATE modules SET status='pending', concepts='[]', objectives='[]' WHERE id=?", (m["id"],))
    db.exec("INSERT INTO jobs(kind,status,ref_type,ref_id,created_at,updated_at) VALUES('curriculum','running','programme',?,?,?)",
            (pid, now_iso(), now_iso()))
    jobs = Jobs(db)                       # new process: stale job marked failed
    assert db.scalar("SELECT status FROM jobs WHERE kind='curriculum'") == "failed"
    fake_engine.jobs = jobs
    done = recovery.resume_all(fake_engine)
    assert pid in done["programmes"]
    await asyncio.gather(*list(jobs.tasks.values()))
    assert db.scalar("SELECT count(*) FROM modules WHERE programme_id=? AND status='pending'", (pid,)) == 0
    assert db.scalar("SELECT status FROM programmes WHERE id=?", (pid,)) == "active"


async def test_interrupted_note_and_report_recovery(fake_engine):
    db = fake_engine.db
    nid = N.create_import(db, fake_engine.paths, [GEN / "long_typed.pdf"], title="Thermo")   # status 'processing'
    rid = db.exec("INSERT INTO research_reports(query, status, created_at) VALUES('q','running',?)", (now_iso(),))
    done = recovery.resume_all(fake_engine)
    assert nid in done["notes"] and rid in done["reports"]
    await asyncio.gather(*list(fake_engine.jobs.tasks.values()))
    assert db.scalar("SELECT status FROM notes WHERE id=?", (nid,)) == "ready"
    assert "Interrupted" in db.scalar("SELECT error FROM research_reports WHERE id=?", (rid,))


def test_ollama_down_gives_clear_503(paths):
    from atlas_engine.engine import Engine
    eng = Engine(paths, llm=None)
    eng.llm = LLM(eng.db, base_url="http://127.0.0.1:9")          # nothing listens there
    eng.llm.set_role_config("tutor", model="qwen3.5:9b")
    with TestClient(create_app(eng)) as c:
        s = c.post("/tutor/sessions", json={}).json()
        lines = c.post(f"/tutor/sessions/{s['id']}/ask", json={"text": "hi"}).text
        import json as _j
        assert any("Ollama läuft nicht" in (_j.loads(l).get("error") or "") for l in lines.splitlines() if l.strip())
        st = c.get("/ai/status").json()
        assert st["ollama"] is False and "nicht erreichbar" in st["error"]


async def test_missing_model_reports_how_to_fix(paths):
    """A model that is not installed produces an actionable message, not a stack trace."""
    import json as _json
    from atlas_engine.db import Database

    async def handler(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        body = _json.dumps({"error": "model 'nope:1b' not found"}).encode()
        writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Type: application/json\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    llm = LLM(Database(paths), base_url=f"http://127.0.0.1:{port}")
    llm.set_role_config("tutor", model="nope:1b")
    from atlas_engine.llm import LLMError
    with pytest.raises(LLMError, match="nicht installiert"):
        await llm.chat("tutor", [{"role": "user", "content": "x"}])
    server.close()


async def test_research_offline_fails_cleanly(fake_engine):
    from atlas_engine.research import report
    rid = report.create(fake_engine.db, "How do batteries store energy?")
    with pytest.raises(RuntimeError, match="could be reached|internet"):
        await report.run(fake_engine.db, fake_engine.llm, rid, lambda *a, **k: None)
    r = report.get(fake_engine.db, rid)
    assert r["status"] == "failed" and r["meta"]["failure"]["stage"] == "searching"
    assert r["meta"]["institutions"]["lmu"]["status"] == "unavailable" and r["meta"]["institutions"]["bsb"]["status"] == "unavailable"


async def test_resource_search_survives_dead_network(fake_engine):
    from atlas_engine.research import resource_engine
    pid = curriculum.create_programme_row(fake_engine.db, "x", "Optics", "foundation", "en")
    await curriculum.generate(fake_engine.db, fake_engine.llm, pid, lambda *a, **k: None)
    res = await resource_engine.find_for(fake_engine.db, fake_engine.llm, pid, None, lambda *a, **k: None)
    assert res["kept"] == 0          # nothing found, but no crash; the search records its attempt
    assert fake_engine.db.get_setting(f"resources.searched.{pid}.0")


async def test_multiple_simultaneous_notebook_documents(fake_engine):
    eng = fake_engine
    ids = [N.create_import(eng.db, eng.paths, [GEN / "long_typed.pdf"], title=f"Copy {i}") for i in range(3)]
    jobs = [eng.jobs.start("note_import", lambda pr, n=n: N.process(eng.db, eng.llm, n, pr), "note", n) for n in ids]
    await asyncio.gather(*list(eng.jobs.tasks.values()))
    assert all(eng.jobs.get(j)["status"] == "done" for j in jobs)
    assert eng.db.scalar("SELECT count(*) FROM notes WHERE status='ready'") == 3
    assert eng.db.scalar("SELECT count(DISTINCT note_id) FROM chunks") == 3


@pytest.mark.skipif(not N.L.tex_available(), reason="no TeX")
async def test_concurrent_latex_builds_of_one_note_are_serialised(fake_engine):
    eng = fake_engine
    nid = N.create_typed(eng.db, title="T", body="Definition (X): $a^2$.\n\n$$b = c$$")
    results = await asyncio.gather(*(N.build_latex(eng.db, eng.llm, nid) for _ in range(3)))
    assert all(r["ok"] for r in results)
    pdf = eng.paths.notebook_files / str(nid) / "document.pdf"
    assert pdf.read_bytes()[:4] == b"%PDF" and not pdf.with_suffix(".pdf.tmp").exists()


def test_large_pdf_import(fake_engine, tmp_path):
    import pymupdf
    big = tmp_path / "big.pdf"
    doc = pymupdf.open()
    for i in range(150):
        page = doc.new_page()
        page.insert_text((72, 72), f"Chapter {i}: " + "Entropy and free energy. " * 40, fontsize=10)
    doc.save(big)
    t = time.time()
    nid = N.create_import(fake_engine.db, fake_engine.paths, [big], title="Big")
    elapsed = time.time() - t
    pages = fake_engine.db.scalar("SELECT count(*) FROM note_pages WHERE note_id=?", (nid,))
    size = sum(p.stat().st_size for p in (fake_engine.paths.notebook_files / str(nid) / "pages").glob("*.png"))
    assert pages == 150
    assert elapsed < 60, elapsed
    assert size < 150 * 400_000, size        # text pages are rendered as light previews only
