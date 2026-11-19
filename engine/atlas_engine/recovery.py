"""Recovery of work interrupted by a quit, crash or power loss.

Background jobs live in the engine process; when it stops, they stop. On the next
start ATLAS finds what was left half-done and either resumes it (curricula,
note imports, examinations being written) or marks it clearly as interrupted
(research reports, which are cheap to restart and depend on the internet).
"""
from __future__ import annotations

import logging

from .db import jdumps, jloads, now_iso

log = logging.getLogger("atlas")


def interrupted(db) -> dict:
    return {
        "programmes": [r["id"] for r in db.q(
            "SELECT DISTINCT p.id FROM programmes p LEFT JOIN modules m ON m.programme_id=p.id "
            "WHERE p.status='generating' OR m.status='pending'")],
        "notes": [r["id"] for r in db.q("SELECT id FROM notes WHERE status='processing'")],
        "exams": [r["id"] for r in db.q("SELECT id FROM exams WHERE status IN ('generating','submitted')")],
        "reports": [r["id"] for r in db.q("SELECT id FROM research_reports WHERE status IN "
                                          "('running','queued','searching','reading','analysing')")],
    }


def resume_all(eng) -> dict:
    """Start resume jobs for everything interrupted. Returns what was done (for the log and the app)."""
    from .knowledge import exams as X
    from .learning import curriculum
    from .notebook import notes as N

    db, llm, jobs = eng.db, eng.llm, eng.jobs
    found = interrupted(db)
    done: dict[str, list] = {"programmes": [], "notes": [], "exams": [], "reports": []}
    for pid in found["programmes"]:
        p = db.one("SELECT * FROM programmes WHERE id=?", (pid,))
        mods = db.q("SELECT * FROM modules WHERE programme_id=? ORDER BY position", (pid,))
        if not mods:
            jobs.start("curriculum", lambda pr, pid=pid: curriculum.generate(db, llm, pid, pr), "programme", pid)
        else:
            async def resume(pr, p=p, mods=mods):
                outline = {"title": p["title"], "modules": [{"title": m["title"], "position": m["position"]} for m in mods]}
                covered = [c["name"] for m in mods if m["status"] != "pending" for c in jloads(m["concepts"], [])]
                pending = [m for m in mods if m["status"] == "pending"]
                for i, m in enumerate(pending):
                    pr(i / max(1, len(pending)), f"Wird fortgesetzt: Modul {m['position']} von {len(mods)} wird geschrieben: {m['title']}",
                       step=i, steps=len(pending))
                    await curriculum.generate_module(db, llm, p, outline, m, covered, priority="low")
                    covered += [c["name"] for c in jloads(db.scalar("SELECT concepts FROM modules WHERE id=?", (m["id"],)), [])]
                db.exec("UPDATE programmes SET status='active' WHERE id=?", (p["id"],))
                await curriculum.review_all(db, llm, p["id"], pr)
                return {"resumed_modules": len(pending)}

            jobs.start("curriculum", resume, "programme", pid)
        done["programmes"].append(pid)
    for nid in found["notes"]:
        jobs.start("note_import", lambda pr, nid=nid: N.process(db, llm, nid, pr), "note", nid)
        done["notes"].append(nid)
    for eid in found["exams"]:
        st = db.scalar("SELECT status FROM exams WHERE id=?", (eid,))
        if st == "generating":
            db.exec("DELETE FROM questions WHERE exam_id=?", (eid,))
            jobs.start("exam_generate", lambda pr, eid=eid: X.generate(db, llm, eid, pr), "exam", eid)
        else:  # submitted but not graded: grade again (answers are saved)
            db.exec("UPDATE exams SET status='open' WHERE id=?", (eid,))
            jobs.start("exam_grade", lambda pr, eid=eid: X.grade(db, llm, eid, pr), "exam", eid)
        done["exams"].append(eid)
    done["reports"] = mark_interrupted_reports(db, found["reports"])
    if any(done.values()):
        log.info("resumed interrupted work: %s", done)
        db.set_setting("recovery.last", {"at": now_iso(), **done})
    return done


def mark_interrupted_reports(db, rids: list | None = None) -> list:
    """Research left running by a quit is marked as interrupted (never restarted silently). Cheap, no background
    work — so it also runs when background resumption is disabled."""
    out = []
    for rid in (interrupted(db)["reports"] if rids is None else rids):
        # keep what was found; the user can inspect it and press Retry (research depends on the internet,
        # so it is not restarted silently)
        meta = jloads(db.scalar("SELECT meta FROM research_reports WHERE id=?", (rid,)), {}) or {}
        stage = db.scalar("SELECT status FROM research_reports WHERE id=?", (rid,))
        meta["failure"] = {"code": "interrupted", "stage": stage, "at": now_iso(),
                           "message": "Unterbrochen, weil ATLAS während der Recherche beendet wurde.", "detail": ""}
        meta.setdefault("attempts", []).append({"at": now_iso(), "code": "interrupted", "stage": stage})
        db.exec("UPDATE research_reports SET status='failed', error=?, meta=?, finished_at=? WHERE id=?",
                ("Unterbrochen, weil ATLAS während der Recherche beendet wurde. Mit „Erneut versuchen“ neu starten.",
                 jdumps(meta), now_iso(), rid))
        out.append(rid)
    return out
