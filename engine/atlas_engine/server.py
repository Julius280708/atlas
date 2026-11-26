"""HTTP API consumed by the SwiftUI app. Binds to 127.0.0.1 only.

The app launches the engine with a random port and a random bearer token
(ATLAS_TOKEN) so other local processes cannot read the user's data.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

from .config import ENGINE_VERSION
from .engine import Engine
from .llm import ROLES, LLMError, OllamaUnavailable


def ndjson(gen):
    async def body():
        try:
            async for item in gen:
                yield json.dumps(item, ensure_ascii=False) + "\n"
        except (LLMError, OllamaUnavailable) as e:
            yield json.dumps({"error": str(e)}) + "\n"
    return StreamingResponse(body(), media_type="application/x-ndjson")


def create_app(engine: Engine | None = None) -> FastAPI:
    eng = engine or Engine()
    token = os.environ.get("ATLAS_TOKEN")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            eng.db.maybe_daily_backup()
        except Exception as e:  # noqa: BLE001
            logging.getLogger("atlas").warning("daily backup failed: %s", e)
        try:                      # V8: one Notizbuch — every handwritten document has its note (idempotent, snapshotted)
            from .notebook import unify as U
            inv = U.inventory(eng.db, eng.paths)
            if not eng.db.get_setting("notebook.unified_at") or inv["hw_without_note"] or inv["from_note_duplicates"]:
                U.migrate(eng.db, eng.paths)
        except Exception as e:  # noqa: BLE001
            logging.getLogger("atlas").warning("notebook unification failed: %s", e)
        if os.environ.get("ATLAS_NO_BACKGROUND") == "1":
            from .recovery import mark_interrupted_reports

            mark_interrupted_reports(eng.db)
        else:
            from .recovery import resume_all

            try:
                resume_all(eng)
            except Exception as e:  # noqa: BLE001
                logging.getLogger("atlas").warning("resuming interrupted work failed: %s", e)
            from .research import tumonline

            if tumonline.needs_sync(eng.db) and not any(j["kind"] == "catalogue_sync" for j in eng.jobs.active()):
                eng.jobs.start("catalogue_sync", lambda pr: tumonline.sync(eng.db, pr))
            from datetime import date as _date

            from .learning import daily

            if not eng.db.scalar("SELECT count(*) FROM discoveries WHERE day=?", (_date.today().isoformat(),)):
                async def _daily(pr):
                    await asyncio.sleep(20)          # let the app settle; interactive work goes first anyway
                    from .research.http import online
                    if await online():
                        return await daily.generate_today(eng.db, eng.llm, pr)
                    return {"skipped": "offline"}
                eng.jobs.start("daily_discoveries", _daily)
        from .notebook import texteller as _tt
        unloader = asyncio.create_task(_tt.idle_unloader())     # frees TexTeller's ~1.7 GB after 5 idle minutes
        yield
        unloader.cancel()
        for t in list(eng.jobs.tasks.values()):
            t.cancel()

    app = FastAPI(title="ATLAS Engine", version=ENGINE_VERSION, lifespan=lifespan)
    app.state.engine = eng

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if token and request.url.path != "/health":
            if not secrets.compare_digest(request.headers.get("authorization", ""), f"Bearer {token}"):
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)

    @app.exception_handler(OllamaUnavailable)
    async def _ollama_down(_: Request, e: OllamaUnavailable):
        return JSONResponse({"detail": str(e), "code": "ollama_unavailable"}, status_code=503)

    @app.exception_handler(LLMError)
    async def _llm_err(_: Request, e: LLMError):
        return JSONResponse({"detail": str(e), "code": "llm_error"}, status_code=502)

    @app.exception_handler(LookupError)
    async def _not_found(_: Request, e: LookupError):
        return JSONResponse({"detail": str(e) or "not found"}, status_code=404)

    # ---- core ------------------------------------------------------------
    @app.get("/health")
    async def health():
        return {"ok": True, "version": ENGINE_VERSION, "recovered_from": eng.db.recovered_from}

    @app.get("/jobs/{job_id}")
    async def job(job_id: int):
        j = eng.jobs.get(job_id)
        if not j:
            raise HTTPException(404)
        return j

    @app.get("/jobs")
    async def jobs():
        return eng.jobs.active()

    @app.get("/recovery")
    async def recovery_info():
        return eng.db.get_setting("recovery.last") or {}

    # ---- models & AI settings ---------------------------------------------
    @app.get("/ai/status")
    async def ai_status():
        return await eng.llm.status()

    @app.put("/ai/roles/{role}")
    async def set_role(role: str, body: dict[str, Any]):
        if role not in ROLES:
            raise HTTPException(404, f"unknown role {role}")
        return eng.llm.set_role_config(role, **body).__dict__

    @app.post("/ai/models/pull")
    async def pull(body: dict[str, Any]):
        name = body["name"]
        return ndjson(eng.llm.pull(name))

    @app.delete("/ai/models/{name:path}")
    async def delete_model(name: str):
        await eng.llm.delete_model(name)
        return {"ok": True}

    @app.get("/ai/formula-model")
    async def formula_model():
        from .notebook import formula_ocr as F
        return {"name": F.MODEL_NAME, "installed": F.available(), "size_mb": F.SIZE_MB, "license": "MIT",
                "source": "https://huggingface.co/breezedeus/pix2text-mfr-1.5",
                "running": next((j for j in eng.jobs.active() if j["kind"] == "formula_model"), None)}

    @app.get("/ai/texteller")
    async def texteller_status():
        from .notebook import texteller as T
        return {"installed": T.available(), "loaded": T.TexTeller.loaded(), "size_mb": T.SIZE_MB, "name": "TexTeller 3.0",
                "source": "https://huggingface.co/OleehyO/TexTeller", "revision": T.REVISION, "license": T.LICENSE,
                "memory_mb": 1780, "unload_after_s": T.UNLOAD_AFTER_S, "path": str(T.model_dir())}

    @app.post("/ai/texteller/download")
    async def texteller_download():
        from .notebook import texteller as T
        return {"job_id": eng.jobs.start("model_download", lambda pr: T.download(pr))}

    @app.post("/ai/texteller/unload")
    async def texteller_unload():
        from .notebook import texteller as T
        T.TexTeller.unload()
        return {"loaded": False}

    @app.post("/ai/formula-model/download")
    async def formula_model_download():
        from .notebook import formula_ocr as F
        running = next((j for j in eng.jobs.active() if j["kind"] == "formula_model"), None)
        if running:
            return {"job_id": running["id"]}
        return {"job_id": eng.jobs.start("formula_model", F.download)}

    @app.post("/ai/models/{name:path}/load")
    async def load_model(name: str):
        await eng.llm.load(name)
        return {"ok": True}

    @app.post("/ai/models/{name:path}/unload")
    async def unload_model(name: str):
        await eng.llm.unload(name)
        return {"ok": True}

    # ---- settings, backups, integrity ---------------------------------------
    @app.get("/settings")
    async def settings():
        rows = eng.db.q("SELECT key, value FROM settings WHERE key NOT LIKE 'role.%'")
        return {r["key"]: json.loads(r["value"]) for r in rows}

    @app.put("/settings")
    async def put_settings(body: dict[str, Any]):
        for k, v in body.items():
            if k.startswith("role."):
                continue
            eng.db.set_setting(k, v)
        return await settings()

    @app.get("/data/backups")
    async def backups():
        return {"backups": eng.db.list_backups(), "integrity": eng.db.integrity_report(), "data_dir": str(eng.paths.root)}

    @app.post("/data/backups")
    async def make_backup():
        p = eng.db.backup("manual")
        return {"name": p.name}

    @app.post("/data/restore")
    async def restore(body: dict[str, Any]):
        eng.db.restore(body["name"])
        return {"ok": True}

    from . import api  # noqa: E402  (domain routes)
    api.register(app, eng)
    return app


def _watch_parent() -> None:
    """Exit when the launching app goes away (crash, force quit)."""
    ppid = os.environ.get("ATLAS_PARENT_PID")
    if not ppid:
        return
    import threading
    import time

    def loop():
        while True:
            time.sleep(2)
            try:
                os.kill(int(ppid), 0)
            except OSError:
                os._exit(0)

    threading.Thread(target=loop, daemon=True).start()


def main() -> None:
    import uvicorn

    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("ATLAS_PORT", "8765")))
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _watch_parent()
    eng = Engine()
    fh = logging.FileHandler(eng.paths.logs / "engine.log")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(fh)
    uvicorn.run(create_app(eng), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
