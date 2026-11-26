"""Domain routes. Each stage registers its endpoints here."""
from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile

from . import library
from .knowledge import exams as X
from .knowledge import graph as KG
from .learning import daily
from .notebook import notes as N
from .db import jdumps, jloads, now_iso
from .knowledge import concepts as C
from .knowledge import mastery as M
from .learning import curriculum, discover, home, review, tutor
from .research import report as research_report
from .research import resource_engine
from .srs import scheduler


def _ndjson(gen):
    from .server import ndjson
    return ndjson(gen)


def register(app: FastAPI, eng) -> None:  # noqa: ANN001, C901
    db, llm, jobs = eng.db, eng.llm, eng.jobs
    from .handwriting import api as hw_api
    hw_api.register(app, eng)
    from .notebook import api as notebook_api
    notebook_api.register(app, eng)

    # ---- Home -----------------------------------------------------------------
    @app.get("/home")
    async def get_home():
        return home.home(db)

    @app.post("/intent")
    async def intent(body: dict[str, Any]):
        """Interpret free text from the Home field and act on it."""
        text = (body.get("text") or "").strip()
        if not text:
            raise HTTPException(400, "empty request")
        it = await curriculum.interpret(llm, text, db)
        if it["intent"] == "learn_subject":
            depth = body.get("depth") or it.get("depth") or "foundation"
            pid = curriculum.create_programme_row(db, text, it["subject"], depth, it["language"], it.get("category"))
            job = jobs.start("curriculum", lambda pr: curriculum.generate(db, llm, pid, pr), "programme", pid)
            return {"action": "programme", "programme_id": pid, "job_id": job, "interpretation": it}
        if it["intent"] == "discover":
            return {"action": "discover", "query": it.get("focus") or it.get("subject"), "interpretation": it}
        s = tutor.create_session(db, title=text[:60])
        return {"action": "tutor", "session_id": s["id"], "question": text, "interpretation": it}

    # ---- Programmes / curriculum ---------------------------------------------
    @app.get("/programmes")
    async def programmes(status: str | None = None):
        return curriculum.list_programmes(db, status)

    @app.post("/programmes")
    async def create_programme(body: dict[str, Any]):
        subject = body["subject"].strip()
        depth = body.get("depth", "foundation")
        if depth not in curriculum.DEPTHS:
            raise HTTPException(400, "depth must be foundation, intermediate or advanced")
        goal = body.get("goal") or subject
        from .textutil import detect_language
        from .textutil import content_language
        lang = body.get("language") or content_language(db)
        pid = curriculum.create_programme_row(db, goal, subject, depth, lang, body.get("category"))
        if body.get("discovery_id"):
            db.exec("UPDATE discoveries SET status='started' WHERE id=?", (body["discovery_id"],))
        job = jobs.start("curriculum", lambda pr: curriculum.generate(db, llm, pid, pr), "programme", pid)
        return {"programme_id": pid, "job_id": job}

    @app.get("/programmes/{pid}")
    async def get_programme(pid: int):
        db.exec("UPDATE programmes SET last_opened_at=? WHERE id=?", (now_iso(), pid))
        return curriculum.programme_view(db, pid)

    @app.patch("/programmes/{pid}")
    async def patch_programme(pid: int, body: dict[str, Any]):
        allowed = {k: v for k, v in body.items() if k in ("title", "status")}
        for k, v in allowed.items():
            db.exec(f"UPDATE programmes SET {k}=?, updated_at=? WHERE id=?", (v, now_iso(), pid))
        return curriculum.programme_view(db, pid)

    @app.delete("/programmes/{pid}")
    async def delete_programme(pid: int):
        db.exec("DELETE FROM programmes WHERE id=?", (pid,))
        return {"ok": True}

    @app.post("/programmes/{pid}/extend")
    async def extend_programme(pid: int, body: dict[str, Any]):
        depth = body.get("depth", "advanced")
        job = jobs.start("curriculum_extend", lambda pr: curriculum.extend(db, llm, pid, depth, pr), "programme", pid)
        return {"job_id": job}

    @app.post("/programmes/{pid}/retry")
    async def retry_programme(pid: int):
        """Resume generation for modules that never received detail (e.g. app closed mid-generation)."""
        p = db.one("SELECT * FROM programmes WHERE id=?", (pid,))
        if not p:
            raise LookupError("programme not found")
        mods = db.q("SELECT * FROM modules WHERE programme_id=? ORDER BY position", (pid,))
        if not mods:
            db.exec("UPDATE programmes SET status='generating' WHERE id=?", (pid,))
            job = jobs.start("curriculum", lambda pr: curriculum.generate(db, llm, pid, pr), "programme", pid)
            return {"job_id": job}

        async def resume(pr):
            outline = {"title": p["title"], "modules": [{"title": m["title"], "position": m["position"]} for m in mods]}
            covered = [c["name"] for m in mods if m["status"] != "pending" for c in jloads(m["concepts"], [])]
            pending = [m for m in mods if m["status"] == "pending"]
            for i, m in enumerate(pending):
                pr(i / max(1, len(pending)), f"Modul {m['position']} wird geschrieben: {m['title']}")
                await curriculum.generate_module(db, llm, p, outline, m, covered)
            db.exec("UPDATE programmes SET status='active' WHERE id=?", (pid,))
            return {"resumed": len(pending)}

        return {"job_id": jobs.start("curriculum", resume, "programme", pid)}

    @app.post("/modules/{mid}/status")
    async def module_status(mid: int, body: dict[str, Any]):
        st = body["status"]
        if st not in ("available", "in_progress", "completed", "skipped"):
            raise HTTPException(400, "bad status")
        return curriculum.set_module_status(db, mid, st)

    @app.post("/modules/{mid}/support")
    async def module_support(mid: int):
        job = jobs.start("module_support", lambda pr: curriculum.add_support(db, llm, mid), "module", mid)
        return {"job_id": job}

    # ---- Discover ---------------------------------------------------------------
    @app.get("/discover/categories")
    async def categories():
        counts = {r["category"]: r["n"] for r in db.q("SELECT category, count(*) n FROM programmes GROUP BY category")}
        return [{"name": c, "programmes": counts.get(c, 0)} for c in curriculum.CATEGORIES]

    @app.post("/discover/suggest")
    async def suggest(body: dict[str, Any]):
        from .textutil import content_language
        lang = body.get("language") or content_language(db)

        async def run(pr):
            from .research.http import online
            if not await online():
                raise RuntimeError("Entdecken braucht eine Internetverbindung, um Vorschläge an echten Quellen zu prüfen.")
            out = await discover.suggest(db, llm, count=int(body.get("count", 8)), category=body.get("category"),
                                         query=body.get("query"), language=lang, progress=pr)
            return {"suggestions": out}

        return {"job_id": jobs.start("discover", run)}

    @app.get("/discover/history")
    async def discover_history(limit: int = 40):
        return discover.list_discoveries(db, limit=limit)

    @app.post("/discoveries/{did}/dismiss")
    async def dismiss(did: int):
        db.exec("UPDATE discoveries SET status='dismissed' WHERE id=?", (did,))
        return {"ok": True}

    # ---- Tutor / AI Professor -------------------------------------------------
    @app.get("/tutor/sessions")
    async def sessions(programme_id: int | None = None):
        return tutor.list_sessions(db, programme_id=programme_id)

    @app.post("/tutor/sessions")
    async def new_session(body: dict[str, Any]):
        return tutor.create_session(db, programme_id=body.get("programme_id"), module_id=body.get("module_id"),
                                    concept=body.get("concept"), mode=body.get("mode", "tutor"), title=body.get("title"))

    @app.get("/tutor/sessions/{sid}")
    async def get_session(sid: int):
        return tutor.get_session(db, sid)

    @app.delete("/tutor/sessions/{sid}")
    async def delete_session(sid: int):
        db.exec("DELETE FROM tutor_sessions WHERE id=?", (sid,))
        return {"ok": True}

    @app.post("/tutor/sessions/{sid}/ask")
    async def ask(sid: int, body: dict[str, Any]):
        return _ndjson(tutor.ask(db, llm, sid, body.get("text", ""), body.get("action")))

    @app.post("/tutor/feynman")
    async def feynman(body: dict[str, Any]):
        return await tutor.feynman_evaluate(
            db, llm, concept=body["concept"], explanation=body["explanation"], programme_id=body.get("programme_id"),
            session_id=body.get("session_id"), level=body.get("level", "foundation"))

    # ---- Concepts & mastery -------------------------------------------------------
    @app.get("/concepts/{cid}")
    async def concept(cid: int):
        c = db.one("SELECT c.*, p.title AS programme_title, m.title AS module_title FROM concepts c "
                   "LEFT JOIN programmes p ON p.id=c.programme_id LEFT JOIN modules m ON m.id=c.module_id WHERE c.id=?", (cid,))
        if not c:
            raise LookupError("concept not found")
        c["mastery"] = M.concept_mastery(db, cid)
        c["evidence"] = db.q("SELECT at, source, score, dimensions, confidence FROM concept_evidence WHERE concept_id=? ORDER BY at", (cid,))
        for e in c["evidence"]:
            e["dimensions"] = jloads(e["dimensions"], {})
        c["srs"] = scheduler.card_history(db, cid)
        c["related"] = db.q(
            "SELECT c2.id, c2.name, e.relation, 'out' AS dir FROM concept_edges e JOIN concepts c2 ON c2.id=e.dst WHERE e.src=? "
            "UNION SELECT c2.id, c2.name, e.relation, 'in' FROM concept_edges e JOIN concepts c2 ON c2.id=e.src WHERE e.dst=?", (cid, cid))
        c["notes"] = db.q("SELECT n.id, n.title, nc.evidence FROM note_concepts nc JOIN notes n ON n.id=nc.note_id WHERE nc.concept_id=?", (cid,))
        c["resources"] = db.q("SELECT r.id, r.title, r.kind, r.url FROM resource_concepts rc JOIN resources r ON r.id=rc.resource_id WHERE rc.concept_id=?", (cid,))
        return c

    @app.get("/mastery/gaps")
    async def mastery_gaps(programme_id: int | None = None):
        return M.gaps(db, programme_id, 20)

    # ---- Revision (spaced repetition) -------------------------------------------
    @app.get("/revision/due")
    async def revision_due(horizon_days: float = 0, programme_id: int | None = None):
        return scheduler.due(db, 100, programme_id, horizon_days)

    @app.get("/revision/forecast")
    async def revision_forecast(days: int = 30):
        return {"forecast": scheduler.forecast(db, days), "stats": scheduler.stats(db)}

    @app.post("/revision/rate")
    async def revision_rate(body: dict[str, Any]):
        cid = int(body["concept_id"])
        rating = int(body["rating"])
        res = scheduler.review(db, cid, rating, source="review")
        M.record_evidence(db, cid, "review", {1: 0.2, 2: 0.6, 3: 0.85, 4: 1.0}[rating], confidence=rating)
        db.exec("INSERT INTO study_log(at, activity, minutes) VALUES(?,?,?)", (now_iso(), "review", 1.5))
        return res

    @app.post("/concepts/{cid}/enroll")
    async def enroll(cid: int):
        return {"card_id": scheduler.enroll(db, cid)}

    @app.post("/modules/{mid}/review")
    async def module_review(mid: int):
        job = jobs.start("module_review", lambda pr: review.review_module(db, llm, mid, priority="normal"), "module", mid)
        return {"job_id": job}

    # ---- Resources (Stage 3) -------------------------------------------------------
    @app.get("/programmes/{pid}/resources")
    async def programme_resources(pid: int, module_id: int | None = None):
        searched = db.get_setting(f"resources.searched.{pid}.{module_id or 0}")
        tag = f"resources:{pid}:{module_id or 0}"
        running = next((j for j in eng.jobs.active() if j["ref_type"] == tag), None)
        return {"resources": resource_engine.list_for(db, pid, module_id), "searched_at": searched,
                "job": eng.jobs.get(running["id"]) if running else None}

    @app.post("/programmes/{pid}/resources/find")
    async def find_resources(pid: int, body: dict[str, Any]):
        mid = body.get("module_id")
        tag = f"resources:{pid}:{mid or 0}"
        running = next((j for j in eng.jobs.active() if j["ref_type"] == tag), None)
        if running:
            return {"job_id": running["id"]}
        job = jobs.start("resources", lambda pr: resource_engine.find_for(db, llm, pid, mid, pr), tag, pid)
        return {"job_id": job}

    @app.patch("/resources/{rid}")
    async def patch_resource(rid: int, body: dict[str, Any]):
        if "favourite" in body:
            db.exec("UPDATE resources SET favourite=? WHERE id=?", (1 if body["favourite"] else 0, rid))
        if "reading_status" in body:
            if body["reading_status"] not in ("none", "planned", "reading", "finished"):
                raise HTTPException(400, "bad reading_status")
            db.exec("UPDATE resources SET reading_status=? WHERE id=?", (body["reading_status"], rid))
        return db.one("SELECT id, favourite, reading_status FROM resources WHERE id=?", (rid,))

    # ---- Research workspace -------------------------------------------------------
    @app.post("/research")
    async def start_research(body: dict[str, Any]):
        q = (body.get("query") or "").strip()
        if len(q) < 3:
            raise HTTPException(400, "Bitte gib ein Thema oder eine Forschungsfrage ein.")
        rid = research_report.create(db, q, body.get("programme_id"))
        return {"report_id": rid, "job_id": _start_research_job(rid)}

    def _start_research_job(rid: int) -> int:
        async def run(pr):
            # report.run records failures itself (stage, cause, everything found so far)
            return await research_report.run(db, llm, rid, pr)

        return jobs.start("research", run, "report", rid)

    @app.post("/research/{rid}/retry")
    async def retry_research(rid: int):
        r = research_report.get(db, rid)
        if r["status"] not in ("failed", "interrupted"):
            raise HTTPException(409, "Nur fehlgeschlagene oder unterbrochene Berichte können erneut gestartet werden.")
        research_report.reset_for_retry(db, rid)
        return {"report_id": rid, "job_id": _start_research_job(rid)}

    @app.post("/research/{rid}/programme")
    async def programme_from_research(rid: int, body: dict[str, Any] | None = None):
        """Lernprogramm aus Recherche erstellen: modules built on the resources the report actually found."""
        from .textutil import content_language
        r = research_report.get(db, rid)
        if r["status"] != "completed":
            raise HTTPException(409, "Nur aus abgeschlossenen Berichten kann ein Lernprogramm erstellt werden.")
        depth = (body or {}).get("depth") or "foundation"
        pid = curriculum.create_programme_row(db, f"Lernprogramm aus der Recherche „{r['query']}“", r["query"], depth,
                                              content_language(db))
        meta = r.get("meta") or {}
        meta["programme_id"] = pid
        db.exec("UPDATE research_reports SET meta=? WHERE id=?", (jdumps(meta), rid))

        async def run(pr):
            # the subject field comes from the research topic itself; left to the outline step it was guessed from
            # the programme goal ("Lernprogramm aus der Recherche …") and came out as Wirtschaft for electrodynamics
            try:
                it = await curriculum.interpret(llm, r["query"], db)
                if it.get("category"):
                    db.exec("UPDATE programmes SET category=? WHERE id=?", (it["category"], pid))
            except Exception:  # noqa: BLE001 — the outline step still sets one
                pass
            return await curriculum.generate_from_research(db, llm, pid, rid, pr)

        return {"programme_id": pid, "job_id": jobs.start("curriculum", run, "programme", pid)}

    @app.get("/research")
    async def list_research():
        rows = db.q("SELECT id, query, status, created_at, finished_at, error, meta FROM research_reports ORDER BY id DESC LIMIT 50")
        for r in rows:
            m = jloads(r.pop("meta"), {}) or {}
            r["status"] = {"done": "completed", "running": "searching"}.get(r["status"], r["status"])
            r["failure_code"] = (m.get("failure") or {}).get("code")
        return rows

    @app.get("/research/{rid}")
    async def get_research(rid: int):
        return research_report.get(db, rid)

    @app.delete("/research/{rid}")
    async def delete_research(rid: int):
        db.exec("DELETE FROM research_reports WHERE id=?", (rid,))
        return {"ok": True}

    # ---- Library -------------------------------------------------------------------
    @app.get("/library")
    async def get_library(kind: str | None = None, q: str | None = None, favourite: bool = False, status: str | None = None,
                          collection: int | None = None, tag: str | None = None):
        return {"resources": library.list_resources(db, kind=kind, q=q, favourite=favourite, status=status,
                                                    collection=collection, tag=tag),
                "collections": library.collections(db), "tags": library.all_tags(db)}

    @app.get("/resources/{rid}")
    async def get_resource(rid: int):
        return library.get_resource(db, rid)

    @app.post("/library/url")
    async def add_url(body: dict[str, Any]):
        try:
            return await library.add_url(db, body["url"], body.get("kind"))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/library/files")
    async def add_files(files: list[UploadFile] = File(...)):
        import tempfile
        from pathlib import Path

        out = []
        for f in files:
            with tempfile.TemporaryDirectory() as td:
                p = Path(td) / Path(f.filename or "document.pdf").name
                p.write_bytes(await f.read())
                out.append(library.import_file(db, eng.paths, p))
        return out

    @app.delete("/resources/{rid}")
    async def delete_resource(rid: int):
        r = db.one("SELECT local_path FROM resources WHERE id=?", (rid,))
        db.exec("DELETE FROM resources WHERE id=?", (rid,))
        if r and r["local_path"]:
            from pathlib import Path
            p = Path(r["local_path"])
            if eng.paths.root in p.parents:
                p.unlink(missing_ok=True)
        return {"ok": True}

    @app.put("/resources/{rid}/tags")
    async def put_tags(rid: int, body: dict[str, Any]):
        return {"tags": library.set_tags(db, rid, body.get("tags", []))}

    @app.post("/resources/{rid}/annotations")
    async def add_annotation(rid: int, body: dict[str, Any]):
        aid = db.exec("INSERT INTO annotations(resource_id, page, body, created_at) VALUES(?,?,?,?)",
                      (rid, body.get("page"), body["body"], now_iso()))
        return db.one("SELECT * FROM annotations WHERE id=?", (aid,))

    @app.delete("/annotations/{aid}")
    async def delete_annotation(aid: int):
        db.exec("DELETE FROM annotations WHERE id=?", (aid,))
        return {"ok": True}

    @app.post("/collections")
    async def new_collection(body: dict[str, Any]):
        name = body["name"].strip()
        if not name:
            raise HTTPException(400, "name required")
        db.exec("INSERT OR IGNORE INTO collections(name, created_at) VALUES(?,?)", (name, now_iso()))
        return db.one("SELECT * FROM collections WHERE name=?", (name,))

    @app.delete("/collections/{cid}")
    async def delete_collection(cid: int):
        db.exec("DELETE FROM collections WHERE id=?", (cid,))
        return {"ok": True}

    @app.post("/collections/{cid}/items")
    async def add_to_collection(cid: int, body: dict[str, Any]):
        db.exec("INSERT OR IGNORE INTO collection_items(collection_id, resource_id) VALUES(?,?)", (cid, body["resource_id"]))
        return {"ok": True}

    @app.delete("/collections/{cid}/items/{rid}")
    async def remove_from_collection(cid: int, rid: int):
        db.exec("DELETE FROM collection_items WHERE collection_id=? AND resource_id=?", (cid, rid))
        return {"ok": True}

    @app.post("/catalogue/sync")
    async def catalogue_sync():
        from .research import tumonline
        running = next((j for j in eng.jobs.active() if j["kind"] == "catalogue_sync"), None)
        if running:
            return {"job_id": running["id"]}
        return {"job_id": jobs.start("catalogue_sync", lambda pr: tumonline.sync(db, pr))}

    @app.get("/catalogue/status")
    async def catalogue_status():
        from .research import tumonline
        tumonline.ensure_tables(db)
        return {"tum_courses": db.scalar("SELECT count(*) FROM catalogue_courses WHERE source='tum'"),
                "synced_at": db.get_setting("catalogue.tum.synced_at"), "terms": db.get_setting("catalogue.tum.terms", []),
                "running": next((j for j in eng.jobs.active() if j["kind"] == "catalogue_sync"), None)}

    # ---- Notebook -------------------------------------------------------------------
    @app.get("/notes")
    async def list_notes(q: str | None = None, subject: str | None = None, programme_id: int | None = None, tag: str | None = None,
                         subject_id: int | None = None, unassigned: bool = False, doc_type: str | None = None, since: str | None = None,
                         modified_since: str | None = None, favorites: bool = False, genre: str | None = None,
                         source_format: str | None = None, order: str = "updated"):
        return N.list_notes(db, q=q, subject=subject, programme_id=programme_id, tag=tag, subject_id=subject_id,
                            unassigned=unassigned, doc_type=doc_type, since=since, modified_since=modified_since,
                            favorites=favorites, genre=genre, source_format=source_format, order=order)

    @app.get("/notes/search")
    async def search_notes(q: str):
        return N.search_passages(db, q)

    @app.post("/notes")
    async def create_note(body: dict[str, Any]):
        nid = N.create_typed(db, title=body.get("title") or "Ohne Titel", body=body.get("body", ""), subject=body.get("subject"),
                             programme_id=body.get("programme_id"), module_id=body.get("module_id"), chapter=body.get("chapter"),
                             tags=body.get("tags"))
        if body.get("body"):
            async def finish(pr):
                pr(0.2, "Wird indiziert")
                from .knowledge.index import index_note
                await index_note(db, llm, nid)
                pr(0.6, "LaTeX wird erzeugt")
                out = await N.build_latex(db, llm, nid)
                _organise_later(nid)
                return out
            jobs.start("note_build", finish, "note", nid)
        return N.get(db, nid)

    @app.get("/notes/{nid}")
    async def get_note(nid: int):
        return N.get(db, nid)

    @app.patch("/notes/{nid}")
    async def patch_note(nid: int, body: dict[str, Any]):
        N.update(db, nid, body)
        if "body" in body:
            _organise_later(nid)
        return N.get(db, nid)

    @app.delete("/notes/{nid}")
    async def delete_note(nid: int):
        from .notebook import unify as U
        if any(j["ref_type"] == "hw_document" for j in jobs.active()
               if j["ref_id"] == db.scalar("SELECT hw_doc_id FROM notes WHERE id=?", (nid,))):
            raise HTTPException(409, "Die Handschrift wird gerade erkannt – bitte danach löschen.")
        try:
            U.delete_document(db, eng.paths, nid)      # one document: note, files and its handwriting representation
        except LookupError:
            raise HTTPException(404, "Notiz nicht gefunden")
        return {"ok": True}

    @app.post("/notes/import")
    async def import_notes(files: list[UploadFile] = File(...), title: str | None = Form(None), subject: str | None = Form(None),
                           programme_id: int | None = Form(None)):
        import tempfile
        from pathlib import Path

        from .notebook import unify as U
        with tempfile.TemporaryDirectory() as td:
            paths_ = []
            for f in files:
                p = Path(td) / Path(f.filename or "page.png").name
                p.write_bytes(await f.read())
                paths_.append(p)
            # Markdown / text: each file is its own note (original Markdown kept), organised right away
            texts = [p for p in paths_ if p.suffix.lower() in U.TEXT_EXT]
            others = [p for p in paths_ if p not in texts]
            created = []
            for p in texts:
                nid = N.import_text(db, eng.paths, p, subject=subject, programme_id=programme_id)
                created.append({"note_id": nid, "job_id": _organise_later(nid), "route": "text"})
            if others:
                try:
                    route = U.import_route(others)
                except Exception:  # noqa: BLE001 - unreadable PDF: let the importer report it
                    route = "notebook"
                if route == "handwriting":
                    # scans and photos of handwriting → the handwriting pipeline (V7), same notebook document
                    from .handwriting import store as HS
                    try:
                        did = HS.create(db, eng.paths, others, title=title, subject=subject)
                    except ValueError as e:
                        raise HTTPException(400, str(e))
                    nid = U.attach_hw(db, eng.paths, did)
                    created.append({"note_id": nid, "job_id": _start_hw(did), "route": "handwriting", "doc_id": did})
                else:
                    try:
                        nid = N.create_import(db, eng.paths, others, title=title, subject=subject, programme_id=programme_id)
                    except ValueError as e:
                        raise HTTPException(400, str(e))

                    async def import_and_organise(pr, nid=nid):
                        out = await N.process(db, llm, nid, pr)
                        _organise_later(nid)       # subject classification runs as its own background job
                        return out
                    created.append({"note_id": nid, "job_id": jobs.start("note_import", import_and_organise, "note", nid),
                                    "route": "notebook"})
        if not created:
            raise HTTPException(400, "Keine Dateien")
        return {"note_id": created[0]["note_id"], "job_id": created[0]["job_id"], "documents": created}

    def _start_hw(did: int) -> int:
        """Start the handwriting pipeline the same way the handwriting API does (it re-syncs and organises the note)."""
        from .handwriting import pipeline as PL
        from .handwriting import store as HS
        from .notebook import unify as U
        HS.set_status(db, did, status="processing", stage="Warteschlange")
        U.attach_hw(db, eng.paths, did)                 # the notebook shows "wird erkannt" right away

        async def run(pr):
            try:
                out = await PL.process(db, llm, eng.paths, did, pr)
            except Exception:
                HS.set_status(db, did, status="failed", stage=None)
                U.sync_hw(db, eng.paths, did)
                raise
            nid = U.sync_hw(db, eng.paths, did)
            _organise_later(nid)
            return out
        return jobs.start("hw_process", run, "hw_document", did)

    def _organise_later(nid: int) -> int:
        from .notebook import service as SV
        return SV.organise_later(eng, nid)

    # ---- subjects and automatic organisation ------------------------------------------------------------
    @app.get("/subjects")
    async def subjects_tree():
        from .notebook import organize as ORG
        unassigned = db.scalar("SELECT count(*) FROM notes n WHERE NOT EXISTS (SELECT 1 FROM note_subjects ns WHERE "
                               "ns.note_id=n.id AND ns.state IN ('auto','user'))")
        suggested = db.scalar("SELECT count(DISTINCT note_id) FROM note_subjects WHERE state='suggested'")
        return {"tree": ORG.tree(db), "unassigned": unassigned, "suggested": suggested}

    @app.get("/notes/{nid}/organisation")
    async def note_organisation(nid: int):
        from .notebook import organize as ORG
        return ORG.view(db, nid)

    @app.post("/notes/{nid}/organise")
    async def note_organise(nid: int):
        return {"job_id": _organise_later(nid)}

    @app.put("/notes/{nid}/subjects")
    async def note_subjects_set(nid: int, body: dict[str, Any]):
        from .notebook import organize as ORG
        from .notebook import links as LK
        ORG.assign_manual(db, nid, body.get("primary") or {}, body.get("secondary") or [], body.get("topics") or [],
                          body.get("genre"))
        LK.compute(db, nid)
        return ORG.view(db, nid)

    @app.post("/notes/{nid}/subjects/accept")
    async def note_subjects_accept(nid: int):
        from .notebook import organize as ORG
        ORG.accept_suggestion(db, nid)
        return ORG.view(db, nid)

    @app.post("/notes/{nid}/process")
    async def reprocess(nid: int):
        return {"job_id": jobs.start("note_import", lambda pr: N.process(db, llm, nid, pr), "note", nid)}

    @app.put("/notes/pages/{page_id}")
    async def correct_page(page_id: int, body: dict[str, Any]):
        N.correct_page(db, page_id, body["text"])
        return {"job_id": _rebuild_note(db.scalar("SELECT note_id FROM note_pages WHERE id=?", (page_id,)))}

    @app.post("/notes/pages/{page_id}/equations/{idx}")
    async def confirm_equation(page_id: int, idx: int, body: dict[str, Any]):
        try:
            res = N.confirm_equation(db, page_id, idx, body.get("latex") or "")
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        nid = db.scalar("SELECT note_id FROM note_pages WHERE id=?", (page_id,))
        return {"remaining": res["remaining"], "job_id": _rebuild_note(nid)}

    @app.get("/notes/pages/{page_id}/equations/{idx}/crop")
    async def equation_crop(page_id: int, idx: int):
        from fastapi.responses import FileResponse
        checks = jloads(db.scalar("SELECT math_checks FROM note_pages WHERE id=?", (page_id,)), []) or []
        if not (0 <= idx < len(checks)) or not checks[idx].get("crop") or not Path(checks[idx]["crop"]).exists():
            raise HTTPException(404, "crop not available")
        return FileResponse(checks[idx]["crop"], media_type="image/png")

    def _rebuild_note(nid: int) -> int:
        async def rebuild(pr):
            pr(0.1, "Wird neu strukturiert")
            await N.restructure(db, llm, nid)
            from .knowledge.index import index_note
            pr(0.4, "Wird indiziert")
            await index_note(db, llm, nid)
            pr(0.6, "LaTeX wird neu erstellt")
            await N.build_latex(db, llm, nid)
            left = db.scalar("SELECT count(*) FROM note_pages WHERE note_id=? AND needs_review=1", (nid,))
            db.exec("UPDATE notes SET status=? WHERE id=?", ("needs_review" if left else "ready", nid))
            return {"remaining_review": left}

        return jobs.start("note_rebuild", rebuild, "note", nid)

    @app.get("/notes/pages/{page_id}/image")
    async def page_image(page_id: int):
        from fastapi.responses import FileResponse
        p = db.one("SELECT image_path FROM note_pages WHERE id=?", (page_id,))
        if not p or not p["image_path"]:
            raise HTTPException(404)
        return FileResponse(p["image_path"], media_type="image/png")

    @app.post("/notes/{nid}/latex")
    async def rebuild_latex(nid: int, body: dict[str, Any] | None = None):
        return {"job_id": jobs.start("note_latex", lambda pr: N.build_latex(db, llm, nid, (body or {}).get("author", "")), "note", nid)}

    @app.post("/notes/{nid}/clarify")
    async def clarify(nid: int):
        return {"job_id": jobs.start("note_clarify", lambda pr: N.add_clarifications(db, llm, nid), "note", nid)}

    @app.post("/notes/{nid}/verify")
    async def verify(nid: int):
        return {"job_id": jobs.start("note_verify", lambda pr: N.verify_against_sources(db, llm, nid), "note", nid)}

    @app.post("/notes/{nid}/remove-generated")
    async def remove_generated(nid: int, body: dict[str, Any]):
        """Remove AI clarifications and/or verified corrections."""
        kinds = set(body.get("origins", ["ai"]))
        note = db.one("SELECT document FROM notes WHERE id=?", (nid,))
        doc = jloads(note["document"], {}) or {}
        doc["blocks"] = [b for b in doc.get("blocks", []) if b.get("origin", "original") not in kinds]
        from .notebook.structure import to_markdown
        db.exec("UPDATE notes SET document=?, body=?, latex_status=NULL WHERE id=?", (jdumps(doc), to_markdown(doc["blocks"]), nid))
        await N.build_latex(db, llm, nid)
        return N.get(db, nid)

    @app.get("/notes/{nid}/export/{fmt}")
    async def export(nid: int, fmt: str):
        from fastapi.responses import Response
        note = db.one("SELECT title, latex, latex_status FROM notes WHERE id=?", (nid,))
        if not note:
            raise HTTPException(404)
        from .textutil import slugify
        slug = slugify(note["title"])
        if fmt == "tex":
            return Response(note["latex"] or "", media_type="application/x-tex",
                            headers={"Content-Disposition": f'attachment; filename="{slug}.tex"'})
        if fmt == "zip":
            data, name = N.export_zip(db, nid)
            return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})
        if fmt == "pdf":
            p = eng.paths.notebook_files / str(nid) / "document.pdf"
            if not p.exists():
                raise HTTPException(409, "Das PDF wurde noch nicht kompiliert.")
            return Response(p.read_bytes(), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{slug}.pdf"'})
        if fmt == "overleaf":
            return Response(N.overleaf_html(db, nid), media_type="text/html")
        raise HTTPException(404, "unknown format")

    # ---- Examinations ----------------------------------------------------------------
    @app.get("/exams")
    async def exams_list():
        return {"exams": X.list_exams(db), "kinds": {k: v["label"] for k, v in X.KINDS.items()}}

    @app.post("/exams")
    async def exams_create(body: dict[str, Any]):
        kind = body.get("kind", "quick")
        try:
            eid = X.create(db, kind, programme_id=body.get("programme_id"), module_id=body.get("module_id"),
                           note_id=body.get("note_id"), concept_ids=body.get("concept_ids"), title=body.get("title"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        job = jobs.start("exam_generate", lambda pr: X.generate(db, llm, eid, pr), "exam", eid)
        return {"exam_id": eid, "job_id": job}

    @app.get("/exams/{eid}")
    async def exams_get(eid: int):
        e = X.view(db, eid)
        running = next((j for j in eng.jobs.active() if j["ref_type"] == "exam" and j["ref_id"] == eid), None)
        e["job"] = eng.jobs.get(running["id"]) if running else None
        return e

    @app.put("/exams/{eid}/answers/{qid}")
    async def exams_answer(eid: int, qid: int, body: dict[str, Any]):
        try:
            X.save_answer(db, eid, qid, str(body.get("response", "")), body.get("confidence"))
        except ValueError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @app.post("/exams/{eid}/submit")
    async def exams_submit(eid: int):
        if db.scalar("SELECT status FROM exams WHERE id=?", (eid,)) != "open":
            raise HTTPException(409, "Diese Prüfung ist nicht offen.")
        return {"job_id": jobs.start("exam_grade", lambda pr: X.grade(db, llm, eid, pr), "exam", eid)}

    @app.post("/exams/{eid}/practice")
    async def exams_practice(eid: int):
        e = db.one("SELECT * FROM exams WHERE id=?", (eid,))
        res = jloads(e["result"], {})
        weak = [c["concept_id"] for c in res.get("concepts", []) if c["score"] < 0.7] or \
               [c["concept_id"] for c in res.get("concepts", [])][:4]
        if not weak:
            raise HTTPException(400, "Es gibt noch keine bewerteten Konzepte zum Üben.")
        nid = X.create(db, "practice", programme_id=e["programme_id"], module_id=e["module_id"], concept_ids=weak,
                       title="Gezielte Übung: " + ", ".join(c["name"] for c in res.get("concepts", []) if c["concept_id"] in weak)[:120])
        return {"exam_id": nid, "job_id": jobs.start("exam_generate", lambda pr: X.generate(db, llm, nid, pr), "exam", nid)}

    @app.delete("/exams/{eid}")
    async def exams_delete(eid: int):
        db.exec("DELETE FROM exams WHERE id=?", (eid,))
        return {"ok": True}

    # ---- Daily discoveries & knowledge graph (Stage 6) --------------------------------
    @app.post("/discoveries/daily")
    async def daily_discoveries():
        running = next((j for j in eng.jobs.active() if j["kind"] == "daily_discoveries"), None)
        if running:
            return {"job_id": running["id"]}
        return {"job_id": jobs.start("daily_discoveries", lambda pr: daily.generate_today(db, llm, pr))}

    @app.get("/graph")
    async def graph(include: str | None = None):
        inc = set(include.split(",")) if include else None
        return KG.build(db, inc)

    @app.post("/graph/bridges")
    async def graph_bridges():
        return {"job_id": jobs.start("graph_bridges", lambda pr: KG.find_bridges(db, llm, pr))}
