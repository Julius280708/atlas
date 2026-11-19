"""Engine state shared by the API: database, model access and background jobs."""
from __future__ import annotations

import asyncio
import logging
import traceback
from typing import Any, Awaitable, Callable

from .config import Paths, get_paths
from .db import Database, jdumps, jloads, now_iso
from .llm import LLM

log = logging.getLogger("atlas")

ProgressFn = Callable[..., None]


class Jobs:
    """Long-running work (curricula, research, OCR) runs as tracked asyncio tasks."""

    def __init__(self, db: Database):
        self.db = db
        self.tasks: dict[int, asyncio.Task] = {}
        # Jobs left 'running' by a previous process can never finish.
        db.exec("UPDATE jobs SET status='failed', error='Interrupted (ATLAS was closed)' WHERE status IN ('queued','running')")
        # handwritten documents being processed when ATLAS closed: their last good .tex/.pdf are kept
        db.exec("UPDATE hw_documents SET status='interrupted', stage=NULL WHERE status='processing'")

    def start(self, kind: str, fn: Callable[[ProgressFn], Awaitable[Any]], ref_type: str | None = None, ref_id: int | None = None) -> int:
        ts = now_iso()
        job_id = self.db.exec(
            "INSERT INTO jobs(kind,status,ref_type,ref_id,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (kind, "running", ref_type, ref_id, ts, ts),
        )

        def progress(p: float, msg: str, step: int | None = None, steps: int | None = None) -> None:
            """p is an internal ordering hint only; the UI shows a determinate bar solely when real
            step counts are given (e.g. page 3 of 12), never an invented percentage."""
            ts = now_iso()
            prev = self.db.one("SELECT message FROM jobs WHERE id=?", (job_id,))
            stage_changed = not prev or prev["message"] != msg
            self.db.exec("UPDATE jobs SET progress=?, message=?, step=?, steps=?, updated_at=?, "
                         "stage_started_at=CASE WHEN ? THEN ? ELSE stage_started_at END WHERE id=?",
                         (max(0.0, min(1.0, p)), msg, step, steps, ts, 1 if stage_changed else 0, ts, job_id))

        async def run() -> None:
            try:
                result = await fn(progress)
                self.db.exec(
                    "UPDATE jobs SET status='done', progress=1, result=?, updated_at=? WHERE id=?",
                    (jdumps(result if result is not None else {}), now_iso(), job_id),
                )
            except Exception as e:  # noqa: BLE001 - surface every failure to the UI
                log.error("job %s (%s) failed: %s\n%s", job_id, kind, e, traceback.format_exc())
                self.db.exec(
                    "UPDATE jobs SET status='failed', error=?, updated_at=? WHERE id=?",
                    (str(e) or type(e).__name__, now_iso(), job_id),
                )
            finally:
                self.tasks.pop(job_id, None)

        self.tasks[job_id] = asyncio.get_running_loop().create_task(run())
        return job_id

    def get(self, job_id: int) -> dict | None:
        j = self.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if j:
            j["result"] = jloads(j["result"], {})
        return j

    def active(self) -> list[dict]:
        return self.db.q("SELECT id,kind,status,progress,message,ref_type,ref_id,step,steps,stage_started_at FROM jobs "
                         "WHERE status='running' ORDER BY id")

    async def wait(self, job_id: int, timeout: float | None = None) -> dict | None:
        t = self.tasks.get(job_id)
        if t:
            await asyncio.wait_for(asyncio.shield(t), timeout)
        return self.get(job_id)


class Engine:
    def __init__(self, paths: Paths | None = None, llm: LLM | None = None):
        self.paths = paths or get_paths()
        self.db = Database(self.paths)
        self.llm = llm or LLM(self.db)
        self.jobs = Jobs(self.db)
        # Optional overrides for tests (fake network / fake model).
        self.http_override = None
