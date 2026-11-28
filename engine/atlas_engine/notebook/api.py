"""HTTP API of the unified Notizbuch (V8): overview, search, categories, bulk reorganisation, rollback, feedback."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI, HTTPException

from . import links as LK
from . import organize as ORG
from . import reorganise as RO
from . import search as SR
from . import service as SV
from . import taxonomy as T
from . import unify as U


def register(app: FastAPI, eng) -> None:  # noqa: ANN001, C901
    db, llm, jobs, paths = eng.db, eng.llm, eng.jobs, eng.paths

    def _ago(days: int) -> str:
        return (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()

    @app.get("/notebook/overview")
    async def overview():
        live = "coalesce(status,'') NOT IN ('merged','version')"
        return {
            "all": db.scalar(f"SELECT count(*) FROM notes WHERE {live}"),
            "recent": db.scalar(f"SELECT count(*) FROM notes WHERE {live} AND created_at >= ?", (_ago(14),)),
            "modified": db.scalar(f"SELECT count(*) FROM notes WHERE {live} AND updated_at >= ?", (_ago(14),)),
            "favorites": db.scalar(f"SELECT count(*) FROM notes WHERE {live} AND favorite=1"),
            "review": db.scalar(f"SELECT count(*) FROM notes n WHERE {live} AND NOT EXISTS (SELECT 1 FROM note_subjects ns "
                                "WHERE ns.note_id=n.id AND ns.state IN ('auto','user'))"),
            "suggested": db.scalar("SELECT count(DISTINCT note_id) FROM note_subjects WHERE state='suggested'"),
            "processing": db.scalar(f"SELECT count(*) FROM notes WHERE {live} AND recognition_status='processing'"),
            "tree": T.tree(db),
            "pending": db.scalar(f"SELECT count(*) FROM notes WHERE {live} AND json_valid(classification) AND json_extract(classification, '$.pending') = 1"),   # top level only (V8.2: a nested old record said "pending" too)
            "never_analysed": db.scalar(f"SELECT count(*) FROM notes WHERE {live} AND analysed_hash IS NULL"),
            "bulk": next(({"id": j["id"], "kind": j["kind"], "message": j["message"], "progress": j["progress"]}
                          for j in jobs.active() if j["kind"] in ("notebook_analyse", "notebook_apply")), None),
        }

    @app.get("/notebook/search")
    async def notebook_search(q: str, genre: str | None = None, subject_id: int | None = None, doc_type: str | None = None):
        if not q.strip():
            return {"understood": {"query": q, "core": "", "genres": []}, "results": []}
        return await SR.search(db, llm, q, genre=genre, subject_id=subject_id, doc_type=doc_type)

    @app.post("/notes/{nid}/favorite")
    async def favorite(nid: int, body: dict[str, Any]):
        db.exec("UPDATE notes SET favorite=? WHERE id=?", (1 if body.get("favorite") else 0, nid))
        return {"favorite": bool(body.get("favorite"))}

    @app.get("/notes/{nid}/links")
    async def note_links(nid: int):
        return LK.for_note(db, nid)

    @app.post("/notes/{nid}/subjects/reject")
    async def reject(nid: int):
        ORG.reject_suggestion(db, nid)
        return ORG.view(db, nid)

    # ---- categories ------------------------------------------------------------------------------------------------
    @app.get("/notebook/categories")
    async def categories():
        return {"tree": T.tree(db), "all": [{"id": r["id"], "label": T.label(db, r["id"]), "depth": len(T.path_of(db, r["id"]))}
                                            for r in db.q("SELECT id FROM subjects")]}

    def _guard(fn, *a):
        try:
            return fn(db, *a)
        except LookupError as e:
            raise HTTPException(404, str(e))
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/notebook/categories")
    async def create_category(body: dict[str, Any]):
        name = T.clean_name(str(body.get("name") or ""))
        if not name:
            raise HTTPException(400, "Name fehlt")
        parent = body.get("parent_id")
        sid = T.find(db, name, parent) or T.create(db, name, parent, "user")
        return {"id": sid, "label": T.label(db, sid)}

    @app.post("/notebook/categories/{sid}/rename")
    async def rename_category(sid: int, body: dict[str, Any]):
        return _guard(T.rename, sid, str(body.get("name") or ""))

    @app.post("/notebook/categories/{sid}/merge")
    async def merge_category(sid: int, body: dict[str, Any]):
        return _guard(T.merge, sid, int(body.get("into") or 0))

    @app.post("/notebook/categories/{sid}/move")
    async def move_category(sid: int, body: dict[str, Any]):
        return _guard(T.move, sid, body.get("parent_id"))

    @app.delete("/notebook/categories/{sid}")
    async def delete_category(sid: int):
        return _guard(T.delete, sid)

    # ---- existing documents: unification, bulk analysis, preview, apply, rollback ---------------------------------
    @app.get("/notebook/inventory")
    async def inventory():
        return U.inventory(db, paths)

    @app.post("/notebook/migrate")
    async def migrate():
        return U.migrate(db, paths)

    def _bulk_running():
        return next((j for j in jobs.active() if j["kind"] in ("notebook_analyse", "notebook_apply")), None)

    @app.post("/notebook/reorganise/analyse")
    async def analyse_all():
        if (r := _bulk_running()):
            return {"job_id": r["id"]}
        return {"job_id": jobs.start("notebook_analyse", lambda pr: RO.analyse_all(db, llm, pr))}

    @app.post("/notebook/reorganise/cancel")
    async def cancel():
        RO.cancel(db)
        return {"ok": True}

    @app.get("/notebook/reorganise/preview")
    async def preview():
        return await RO.preview(db, llm)

    @app.post("/notebook/reorganise/apply")
    async def apply_all(body: dict[str, Any] | None = None):
        """"Ordnung übernehmen": the explicit approval of the preview — optionally only the selected documents."""
        if (r := _bulk_running()):
            raise HTTPException(409, "Eine Neuordnung läuft bereits.")
        ids = [int(x) for x in (body or {}).get("ids") or []] or None
        return {"job_id": jobs.start("notebook_apply", lambda pr: RO.apply_all(db, llm, pr, ids=ids))}

    # ---- V8.2: the setting and per-document approval ---------------------------------------------------------------
    @app.get("/notebook/settings")
    async def notebook_settings():
        return {"auto_file": ORG.auto_file_enabled(db)}

    @app.put("/notebook/settings")
    async def set_notebook_settings(body: dict[str, Any]):
        if "auto_file" in body:
            ORG.set_auto_file(db, bool(body["auto_file"]))
        return {"auto_file": ORG.auto_file_enabled(db)}

    @app.post("/notebook/proposals/{nid}/approve")
    async def approve_proposal(nid: int):
        if _bulk_running():
            raise HTTPException(409, "Eine Neuordnung läuft gerade.")
        try:
            return await ORG.approve(db, llm, nid)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/notebook/proposals/{nid}/folders")
    async def proposal_folders(nid: int):
        # V8.2: folders approving this one proposal would create (loaded separately: resolving may ask the model)
        return {"new_folders": await ORG.proposal_folders(db, llm, nid), "confirms": await ORG.proposal_confirms(db, llm, nid)}

    @app.post("/notebook/proposals/{nid}/reject")
    async def reject_proposal(nid: int):
        try:
            return ORG.reject(db, nid)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/notebook/snapshots")
    async def snapshots():
        return T.snapshots(db)

    @app.post("/notebook/snapshots/{snap}/rollback")
    async def rollback(snap: int):
        if _bulk_running():
            raise HTTPException(409, "Erst die laufende Neuordnung abwarten oder abbrechen.")
        return _guard(T.rollback, snap)

    @app.get("/notebook/learning")
    async def learning():
        return ORG.learning_report(db)

    @app.get("/notebook/log")
    async def log(note_id: int | None = None, limit: int = 50):
        from ..db import jloads
        rows = db.q("SELECT id, note_id, kind, data, created_at FROM org_log " + ("WHERE note_id=? " if note_id else "") +
                    "ORDER BY id DESC LIMIT ?", ((note_id, limit) if note_id else (limit,)))
        for r in rows:
            r["data"] = jloads(r["data"], {})
        return rows

    # ---- V8.1: duplicates and recognition versions ----------------------------------------------------------------
    from . import duplicates as DUP
    from . import reliability as R

    @app.get("/notebook/duplicates")
    async def duplicate_groups():
        return {"groups": [g for g in DUP.groups(db) if g]}

    @app.post("/notebook/duplicates/scan")
    async def duplicate_scan():
        r = DUP.scan(db)
        return {"pairs": r["pairs"], "groups": [g for g in DUP.groups(db) if g]}

    @app.post("/notebook/duplicates/{gid}/confirm")
    async def duplicate_confirm(gid: int, body: dict[str, Any] | None = None):
        return _guard(DUP.confirm, gid, (body or {}).get("canonical"))

    @app.post("/notebook/duplicates/{gid}/split")
    async def duplicate_split(gid: int, body: dict[str, Any] | None = None):
        return _guard(DUP.split, gid, bool((body or {}).get("dismiss", True)))

    @app.post("/notebook/duplicates/{gid}/canonical")
    async def duplicate_canonical(gid: int, body: dict[str, Any]):
        return _guard(DUP.set_canonical, gid, int(body.get("note_id") or 0))

    @app.get("/notes/{nid}/versions")
    async def note_versions(nid: int):
        return {"group": DUP.group_of(db, nid)}

    @app.get("/notes/{nid}/reliability")
    async def note_reliability(nid: int):
        rec = R.recognition(db, nid)
        c = ORG.jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (nid,)), {}) or {}
        return {"recognition": {**rec, "label": R.LEVEL_LABEL.get(rec.get("level"))},
                "classification": c.get("classification_evidence"), "decision": c.get("decision"),
                "version_of": DUP.version_of(db, nid)}

    @app.post("/notes/{nid}/organise/force")
    async def organise_force(nid: int):
        return {"job_id": SV.organise_later(eng, nid, force=True)}
