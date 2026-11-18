"""Home screen aggregate: continue learning, progress, today's discoveries, revision."""
from __future__ import annotations

from datetime import date

from ..db import Database
from ..knowledge import mastery as M
from ..srs import scheduler
from . import curriculum, discover


def progress_stats(db: Database) -> dict:
    concept_ids = [r["concept_id"] for r in db.q("SELECT DISTINCT concept_id FROM concept_evidence")]
    mast = M.all_mastery(db, concept_ids)
    levels: dict[str, int] = {}
    for st in mast.values():
        levels[st["level"]] = levels.get(st["level"], 0) + 1
    minutes = db.scalar("SELECT coalesce(sum(minutes),0) FROM study_log") or 0
    due_now = scheduler.stats(db)["due_now"]
    weak = sum(1 for st in mast.values() if st["level"] in ("introduced", "developing"))
    return {
        "subjects": db.scalar("SELECT count(DISTINCT subject) FROM programmes WHERE status != 'archived'"),
        "programmes": db.scalar("SELECT count(*) FROM programmes WHERE status != 'archived'"),
        "learning_hours": round(minutes / 60, 1),
        "assessments": (db.scalar("SELECT count(*) FROM exams WHERE status='graded'") or 0)
                       + (db.scalar("SELECT count(*) FROM tutor_messages WHERE role='evaluation'") or 0),
        "concepts_total": db.scalar("SELECT count(*) FROM concepts"),
        "concepts_assessed": len(mast),
        "mastered": levels.get("mastered", 0),
        "proficient": levels.get("proficient", 0),
        "needs_revision": len({*(r["concept_id"] for r in scheduler.due(db, 500))}) if due_now else weak,
        "weak": weak,
        "due_now": due_now,
        "levels": levels,
    }


def home(db: Database) -> dict:
    today = date.today().isoformat()
    programmes = curriculum.list_programmes(db)
    active = [p for p in programmes if p["status"] in ("active", "generating")][:4]
    last_session = db.one("SELECT id, title, programme_id, module_id, mode, updated_at FROM tutor_sessions ORDER BY updated_at DESC LIMIT 1")
    return {
        "continue": active,
        "last_session": last_session,
        "stats": progress_stats(db),
        "discoveries": discover.list_discoveries(db, day=today),
        "revision": scheduler.due(db, 8, horizon_days=1),
        "revision_forecast": scheduler.forecast(db, 7),
    }
