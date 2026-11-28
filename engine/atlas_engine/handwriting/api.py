"""HTTP API of the handwritten-notes studio (/hw/...)."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response

from ..db import jloads, now_iso
from . import personal as PS
from . import pipeline as PL
from . import store as S
from . import training as TR


def register(app: FastAPI, eng) -> None:  # noqa: ANN001, C901
    db, llm, jobs, paths = eng.db, eng.llm, eng.jobs, eng.paths

    def _doc(did: int) -> dict:
        d = S.get(db, did)
        if not d:
            raise HTTPException(404, "Dokument nicht gefunden")
        return d

    def _running(did: int) -> dict | None:
        return next((j for j in jobs.active() if j["ref_type"] == "hw_document" and j["ref_id"] == did), None)

    def _resync(did: int, organise: bool = True) -> None:
        """Unified Notizbuch: the document's note follows every change of the handwritten document."""
        from ..notebook import service as SV
        from ..notebook import unify as U
        try:
            nid = U.sync_hw(db, paths, did)
        except Exception:  # noqa: BLE001 - the note is derived from the document
            return
        if organise:
            SV.organise_later(eng, nid)

    def _start(did: int) -> int:
        running = _running(did)
        if running:
            return running["id"]
        S.set_status(db, did, status="processing", stage="Warteschlange")
        if db.scalar("SELECT note_id FROM hw_documents WHERE id=?", (did,)):
            from ..notebook import unify as U
            U.attach_hw(db, paths, did)                 # the notebook shows "wird erkannt"

        async def run(pr):
            try:
                out = await PL.process(db, llm, paths, did, pr)
            except Exception:
                S.set_status(db, did, status="failed", stage=None)
                _resync(did)
                raise
            _resync(did)                                # the notebook entry is analysed and filed afterwards
            return out
        return jobs.start("hw_process", run, "hw_document", did)

    @app.get("/hw/status")
    async def hw_status():
        from . import compiler as C
        from ..notebook.texteller import available as tt_available
        return {"latex": C.tex_available(), "vision_model": llm.role_config("vision").model,
                "reader_model": llm.handwriting_model(), "reading": db.get_setting("hw.reading") or "regions",
                "profile_mode": PS.profile_mode(db), "formula_pass": bool(db.get_setting("hw.formula_pass", False)),
                "segmentation": db.get_setting("hw.segmentation") or "v5", "recognition": db.get_setting("hw.recognition") or "adaptive", "texteller": tt_available(), "texteller_check": db.get_setting("hw.texteller_check", True)}

    @app.get("/hw/documents")
    async def hw_list():
        rows = S.list_docs(db)
        active = {j["ref_id"]: j for j in jobs.active() if j["ref_type"] == "hw_document"}
        for r in rows:
            j = active.get(r["id"])
            r["job"] = {"id": j["id"], "message": j["message"], "step": j["step"], "steps": j["steps"]} if j else None
        return rows

    @app.post("/hw/documents")
    async def hw_import(files: list[UploadFile] = File(...), title: str | None = Form(None), subject: str | None = Form(None),
                        lang: str = Form("de"), process: bool = Form(True)):
        with tempfile.TemporaryDirectory() as td:
            ps = []
            for f in files:
                p = Path(td) / Path(f.filename or "seite.png").name
                p.write_bytes(await f.read())
                ps.append(p)
            try:
                did = S.create(db, paths, ps, title=title, subject=subject, lang=lang if lang in ("de", "en") else "de")
            except ValueError as e:
                raise HTTPException(400, str(e))
        from ..notebook import unify as U
        nid = U.attach_hw(db, paths, did)              # in the Notizbuch at once, while it is being recognised
        job = _start(did) if process else None
        return {"doc_id": did, "job_id": job, "note_id": nid}

    @app.get("/hw/notebook-candidates")
    async def hw_notebook_candidates():
        """Notebook notes with page images (scans, photos) that can be turned into a LaTeX document here."""
        return db.q("SELECT n.id, n.title, n.created_at, COUNT(p.id) AS pages FROM notes n JOIN note_pages p ON p.note_id=n.id "
                    "WHERE p.image_path IS NOT NULL AND p.kind IN ('pdf_scan','image') GROUP BY n.id ORDER BY n.created_at DESC LIMIT 200")

    @app.post("/hw/documents/from-note")
    async def hw_from_note(body: dict[str, Any]):
        nid = int(body.get("note_id") or 0)
        note = db.one("SELECT id, title FROM notes WHERE id=?", (nid,))
        if not note:
            raise HTTPException(404, "Notiz nicht gefunden")
        imgs = [Path(r["image_path"]) for r in db.q("SELECT image_path FROM note_pages WHERE note_id=? AND image_path IS NOT NULL "
                                                    "ORDER BY page_no", (nid,)) if Path(r["image_path"]).exists()]
        if not imgs:
            raise HTTPException(400, "Diese Notiz hat keine Seitenbilder.")
        did = S.create(db, paths, imgs, title=note["title"], subject=body.get("subject"))
        from ..notebook import unify as U
        U.attach_hw(db, paths, did, note_id=nid)        # the same notebook document — no second note
        return {"doc_id": did, "job_id": _start(did) if body.get("process", True) else None, "note_id": nid}

    @app.post("/hw/documents/{did}/process")
    async def hw_process(did: int):
        _doc(did)
        return {"job_id": _start(did)}

    @app.get("/hw/documents/{did}")
    async def hw_get(did: int):
        d = _doc(did)
        d["items"] = S.items(db, did)
        d["recognition"] = S.load_recognition(paths, d)
        d["pages"] = [p.name for p in S.page_images(paths, d)]
        d["tex_file"] = str(S.tex_path(paths, d))
        d["pdf_file"] = str(S.pdf_path(paths, d)) if S.pdf_path(paths, d).exists() else None
        d["history"] = S.history(paths, d)[:20]
        j = _running(did)
        d["job"] = {"id": j["id"], "message": j["message"], "step": j["step"], "steps": j["steps"]} if j else None
        return d

    @app.get("/hw/documents/{did}/layout")
    async def hw_layout(did: int):
        """V5: what ATLAS found on each original page — regions (text / formula / mixed / unread, frame, confirmed),
        drawings (graph, sketch), frames — in page pixels, for the overlay on the original pages."""
        d = _doc(did)
        return layout_view(S.load_recognition(paths, d) or {}, S.page_images(paths, d))

    @app.patch("/hw/documents/{did}")
    async def hw_patch(did: int, body: dict[str, Any]):
        _doc(did)
        kw = {k: v for k, v in body.items() if k in ("title", "subject", "lang", "doc_date")}
        S.set_status(db, did, **kw)
        if "title" in kw:
            _resync(did, organise=False)
        return S.get(db, did)

    @app.delete("/hw/documents/{did}")
    async def hw_delete(did: int):
        if _running(did):
            raise HTTPException(409, "Das Dokument wird gerade verarbeitet.")
        nid = db.scalar("SELECT note_id FROM hw_documents WHERE id=?", (did,))
        if nid and db.one("SELECT id FROM notes WHERE id=?", (nid,)):
            from ..notebook import unify as U
            U.delete_document(db, paths, nid)          # one document: the note goes with it
        else:
            S.delete(db, paths, did)
        return {"ok": True}

    @app.get("/hw/documents/{did}/source")
    async def hw_source(did: int):
        d = _doc(did)
        return Response(S.read_source(paths, d), media_type="text/plain; charset=utf-8")

    @app.put("/hw/documents/{did}/source")
    async def hw_save_source(did: int, body: dict[str, Any]):
        d = _doc(did)
        text = body.get("text")
        if not isinstance(text, str):
            raise HTTPException(400, "text fehlt")
        S.write_source(paths, d, text, reason="edit")
        S.set_status(db, did, source_edited_at=now_iso())
        _resync(did)
        return {"ok": True}

    @app.post("/hw/documents/{did}/compile")
    async def hw_compile(did: int, body: dict[str, Any] | None = None):
        import asyncio
        _doc(did)
        if _running(did):
            raise HTTPException(409, "Das Dokument wird gerade verarbeitet.")
        text = (body or {}).get("text")
        out = await asyncio.to_thread(PL.save_and_compile, db, paths, did, text if isinstance(text, str) else None)
        _resync(did)
        return out

    @app.get("/hw/documents/{did}/pdf")
    async def hw_pdf(did: int):
        d = _doc(did)
        p = S.pdf_path(paths, d)
        if not p.exists():
            raise HTTPException(404, "Noch kein PDF")
        return FileResponse(p, media_type="application/pdf", filename=p.name)

    @app.get("/hw/documents/{did}/file")
    async def hw_file(did: int, rel: str):
        d = _doc(did)
        p = S.resolve_file(paths, d, rel)
        if not p:
            raise HTTPException(404, "Datei nicht gefunden")
        return FileResponse(p)

    @app.get("/hw/documents/{did}/history/{name}")
    async def hw_history_version(did: int, name: str):
        d = _doc(did)
        p = S.resolve_file(paths, d, f"history/{name}")
        if not p:
            raise HTTPException(404, "Version nicht gefunden")
        return Response(p.read_text(), media_type="text/plain; charset=utf-8")

    @app.post("/hw/items/{iid}/resolve")
    async def hw_resolve(iid: int, body: dict[str, Any]):
        import asyncio
        try:
            out = await asyncio.to_thread(PL.resolve_item, db, paths, iid, str(body.get("action") or ""), body.get("text"),
                                          new_kind=body.get("kind"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        did = db.scalar("SELECT doc_id FROM hw_items WHERE id=?", (iid,))
        if did and isinstance(out, dict) and out.get("source_changed", out.get("sourceChanged")):
            _resync(did)                                # a corrected reading changes the notebook text
        return out

    # ---- V6 learning from corrections ----------------------------------------------------------------------------------
    @app.get("/hw/learning")
    async def hw_learning():
        from . import learning as LE
        return LE.report(db)

    @app.post("/hw/learning/{sid}/active")
    async def hw_learning_active(sid: int, body: dict[str, Any]):
        from . import learning as LE
        if not db.one("SELECT id FROM hw_samples WHERE id=?", (sid,)):
            raise HTTPException(404, "Beispiel nicht gefunden")
        LE.set_active(db, sid, bool(body.get("active")), str(body.get("note") or ""))
        return {"ok": True}

    @app.get("/hw/learning/log")
    async def hw_learning_log():
        return {"log": db.q("SELECT * FROM hw_learning_log ORDER BY id DESC LIMIT 200"),
                "uses": db.q("SELECT * FROM hw_learning_uses ORDER BY id DESC LIMIT 200")}

    @app.post("/hw/documents/{did}/figures/{n}/redo")
    async def hw_redo_figure(did: int, n: int):
        _doc(did)
        return {"job_id": jobs.start("hw_figure", lambda pr: PL.redo_figure(db, llm, paths, did, n), "hw_document", did)}

    # ---- personal handwriting profile ---------------------------------------------------------------------------------
    @app.get("/hw/profile")
    async def hw_profile():
        return {**PS.stats(db, paths.hw_profile), "evaluations": TR.evaluations(db), "validation": TR.validation_status(db)}

    @app.get("/hw/samples")
    async def hw_samples(status: str | None = None, limit: int = 200, offset: int = 0):
        sql = "SELECT id,kind,machine,text,status,origin,source,doc_id,confidence,created_at,confirmed_at FROM hw_samples"
        args: list = []
        if status:
            sql += " WHERE status=?"
            args.append(status)
        sql += " ORDER BY (status='pending') DESC, id DESC LIMIT ? OFFSET ?"
        return db.q(sql, (*args, limit, offset))

    @app.get("/hw/samples/{sid}/image")
    async def hw_sample_image(sid: int):
        r = db.one("SELECT image FROM hw_samples WHERE id=?", (sid,))
        p = (paths.hw_profile / r["image"]) if r else None
        if not p or not p.exists():
            raise HTTPException(404, "Bild nicht gefunden")
        return FileResponse(p, media_type="image/png")

    @app.post("/hw/samples/{sid}/confirm")
    async def hw_sample_confirm(sid: int, body: dict[str, Any]):
        try:
            PS.confirm_sample(db, sid, str(body.get("text") or ""))
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    @app.post("/hw/samples/{sid}/reject")
    async def hw_sample_reject(sid: int):
        db.exec("UPDATE hw_samples SET status='rejected' WHERE id=?", (sid,))
        return {"ok": True}

    @app.delete("/hw/samples/{sid}")
    async def hw_sample_delete(sid: int):
        r = db.one("SELECT image FROM hw_samples WHERE id=?", (sid,))
        if r and r["image"]:
            (paths.hw_profile / r["image"]).unlink(missing_ok=True)
        db.exec("DELETE FROM hw_samples WHERE id=?", (sid,))
        return {"ok": True}

    @app.get("/hw/training/folder")
    async def hw_training_folder(path: str):
        try:
            return TR.analyse_folder(Path(path).expanduser())
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/hw/training/prepare")
    async def hw_training_prepare(body: dict[str, Any]):
        folder = Path(str(body.get("path") or "")).expanduser()
        limit = int(body.get("max_lines") or 120)
        if not folder.is_dir():
            raise HTTPException(400, "Ordner nicht gefunden")
        return {"job_id": jobs.start("hw_training_prepare",
                                     lambda pr: TR.prepare_samples(db, llm, paths, folder, pr, max_lines=limit))}

    @app.post("/hw/training/evaluate")
    async def hw_training_evaluate(body: dict[str, Any] | None = None):
        return {"job_id": jobs.start("hw_training_evaluate", lambda pr: TR.evaluate_profile(db, llm, paths, pr))}

    @app.post("/hw/settings")
    async def hw_settings(body: dict[str, Any]):
        if "texteller_check" in body:
            db.set_setting("hw.texteller_check", bool(body["texteller_check"]))
        if body.get("reading") in ("regions", "strips"):
            db.set_setting("hw.reading", body["reading"])          # strips = V1 reading (kept for comparison)
        if "reader_model" in body:
            db.set_setting("hw.reader_model", str(body["reader_model"] or ""))
        if "formula_pass" in body:
            db.set_setting("hw.formula_pass", bool(body["formula_pass"]))   # hybrid: extra formula reading (default off)
        if body.get("segmentation") in ("v5", "v3", "v3-lines", "v3-para", "v2"):
            db.set_setting("hw.segmentation", body["segmentation"])
        if body.get("recognition") in ("adaptive", "blocks"):
            db.set_setting("hw.recognition", body["recognition"])   # V4 adaptive (default) or V3 blocks
        if body.get("profile_mode") in PS.PROFILE_MODES:
            db.set_setting("hw.profile_mode", body["profile_mode"])  # legacy = image examples on every line (old)
        from . import learning as LE
        if body.get("learning") in LE.LEARNING_MODES:
            db.set_setting("hw.learning", body["learning"])          # V6: off | text | text_math (default)
        return {"texteller_check": db.get_setting("hw.texteller_check", True), "learning": LE.learning_mode(db),
                "reading": db.get_setting("hw.reading") or "regions", "profile_mode": PS.profile_mode(db),
                "formula_pass": bool(db.get_setting("hw.formula_pass", False)), "segmentation": db.get_setting("hw.segmentation") or "v5", "recognition": db.get_setting("hw.recognition") or "adaptive",
                "reader_model": llm.handwriting_model(), "second_reader": llm.role_config("vision").model}


def layout_view(rec: dict, page_images: list) -> dict:
    """Overlay data per page (pure function, tested). Region kinds from the final text: formula (only maths), mixed
    (words and maths), text; unread = no reading in the document (original crop only)."""
    import re as _re

    from PIL import Image as _Image

    from ..textutil import de_count as _dc
    from . import latexfix as _LF
    checks = {c["rid"]: c for c in ((rec.get("verification") or {}).get("regions") or {}).get("items") or []}
    out = []
    for k, pg in enumerate(rec.get("pages") or []):
        w = h = None
        if k < len(page_images):
            try:
                with _Image.open(page_images[k]) as im:
                    w, h = im.size
            except OSError:
                pass
        regs = []
        for r in pg.get("regions") or []:
            st = r.get("status")
            if st in ("noise", "empty", "in_figure_dropped", "contained"):
                continue
            final = r.get("final")
            if final is None:
                # readings from before V5 (V2–V4 records) have no "final": the text is the main reading, or the second
                # reading where only the second reader read it — without this every such region showed as unread
                final = r.get("second") if st == "second_only" else (r.get("primary") if st == "read" else "")
            final = final or ""
            words = _re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", _re.sub(r"\\[A-Za-z]+", " ", _LF._MATH_SEG.sub(" ", final)))
            has_math = bool(_LF._MATH_SEG.search(final))
            kind = ("unread" if st in ("unread",) or not final.strip() else
                    "formula" if has_math and len(words) < 2 else "mixed" if has_math else "text")
            c = checks.get(r["rid"]) or {}
            regs.append({"rid": r["rid"], "box": r.get("box"), "kind": kind, "status": st, "frame": r.get("frame"),
                         # stored reasons were written as "1 offene Stelle(n)" before V8.1.3
                         "verified": bool(c.get("verified")), "reasons": [_dc(x) for x in c.get("reasons") or []],
                         # what was read there (shown when the region is selected on the original page) — without the
                         # review markers the document uses
                         "reading": _re.sub(r"\\pruefen\{[^{}]*\}", "", final).strip()[:600] or None,
                         "second": ((r.get("second") or "")[:600] or None) if (r.get("second") or "").strip() != final.strip() else None,
                         "open_items": r.get("items") or 0})
        st_ = pg.get("structure") or {}
        out.append({"page": pg.get("page", k + 1), "width": w, "height": h, "regions": regs,
                    "figures": [{"n": f.get("n"), "box": f.get("box"), "kind": f.get("kind")} for f in pg.get("figures") or []],
                    "frames": st_.get("frames") or [], "graphs": st_.get("graphs") or [],
                    "segmentation": st_.get("segmentation"),
                    "uncovered": pg.get("uncovered") or []})
    return {"pages": out}

