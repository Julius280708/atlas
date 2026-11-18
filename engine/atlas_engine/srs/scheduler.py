"""Persistence for spaced repetition: enrolment, due queue, reviews, forecast."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..db import Database, jloads, now_iso
from ..knowledge import concepts as C
from . import fsrs


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _parse(ts: str) -> datetime:
    t = datetime.fromisoformat(ts)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def enroll(db: Database, concept_id: int, first_due_days: int = 1) -> int:
    row = db.one("SELECT id FROM srs_cards WHERE concept_id=?", (concept_id,))
    if row:
        return row["id"]
    now = _now()
    return db.exec(
        "INSERT INTO srs_cards(concept_id, state, due, learned_at) VALUES(?,?,?,?)",
        (concept_id, "new", (now + timedelta(days=first_due_days)).isoformat(), now.isoformat()),
    )


def enroll_module(db: Database, module_id: int) -> list[int]:
    m = db.one("SELECT concepts FROM modules WHERE id=?", (module_id,))
    ids = []
    for c in jloads(m["concepts"], []) if m else []:
        row = C.find(db, c["name"])
        if row:
            ids.append(enroll(db, row["id"]))
    return ids


def review(db: Database, concept_id: int, rating: int, source: str = "review", at: datetime | None = None) -> dict:
    at = at or _now()
    card = db.one("SELECT * FROM srs_cards WHERE concept_id=?", (concept_id,))
    if not card:
        enroll(db, concept_id)
        card = db.one("SELECT * FROM srs_cards WHERE concept_id=?", (concept_id,))
    st = fsrs.CardState(card["stability"], card["difficulty"], card["state"], card["reps"], card["lapses"])
    elapsed = (at - _parse(card["last_review"])).total_seconds() / 86400 if card["last_review"] else 0.0
    new, ivl = fsrs.review(st, rating, elapsed)
    due = at + timedelta(days=ivl)
    with db.tx() as c:
        c.execute(
            "UPDATE srs_cards SET state=?, stability=?, difficulty=?, due=?, last_review=?, reps=?, lapses=? WHERE id=?",
            (new.state, new.stability, new.difficulty, due.isoformat(), at.isoformat(), new.reps, new.lapses, card["id"]),
        )
        c.execute(
            "INSERT INTO srs_reviews(card_id, at, rating, source, elapsed_days, scheduled_days, stability, difficulty) VALUES(?,?,?,?,?,?,?,?)",
            (card["id"], at.isoformat(), rating, source, elapsed, ivl, new.stability, new.difficulty),
        )
    return {"card_id": card["id"], "concept_id": concept_id, "interval_days": ivl, "due": due.isoformat(),
            "stability": round(new.stability, 2), "difficulty": round(new.difficulty, 2), "state": new.state}


def due(db: Database, limit: int = 50, programme_id: int | None = None, horizon_days: float = 0) -> list[dict]:
    cutoff = (_now() + timedelta(days=horizon_days)).isoformat()
    sql = ("SELECT s.*, c.name, c.subject, c.description, c.programme_id, c.module_id, p.title AS programme_title "
           "FROM srs_cards s JOIN concepts c ON c.id=s.concept_id LEFT JOIN programmes p ON p.id=c.programme_id "
           "WHERE s.due <= ?")
    params: list = [cutoff]
    if programme_id:
        sql += " AND c.programme_id=?"
        params.append(programme_id)
    sql += " ORDER BY s.due LIMIT ?"
    params.append(limit)
    rows = db.q(sql, params)
    now = _now()
    for r in rows:
        if r["stability"] and r["last_review"]:
            r["retrievability"] = round(fsrs.retrievability((now - _parse(r["last_review"])).total_seconds() / 86400, r["stability"]), 3)
        else:
            r["retrievability"] = None
        r["overdue_days"] = round((now - _parse(r["due"])).total_seconds() / 86400, 1)
    return rows


def forecast(db: Database, days: int = 30) -> list[dict]:
    now = _now()
    rows = db.q("SELECT due FROM srs_cards")
    buckets = [0] * days
    overdue = 0
    for r in rows:
        d = (_parse(r["due"]).date() - now.date()).days
        if d < 0:
            overdue += 1
        elif d < days:
            buckets[d] += 1
    buckets[0] += overdue
    return [{"date": (now.date() + timedelta(days=i)).isoformat(), "count": c} for i, c in enumerate(buckets)]


def stats(db: Database) -> dict:
    return {
        "cards": db.scalar("SELECT count(*) FROM srs_cards"),
        "due_now": db.scalar("SELECT count(*) FROM srs_cards WHERE due <= ?", (now_iso(),)),
        "reviews_total": db.scalar("SELECT count(*) FROM srs_reviews"),
        "lapses": db.scalar("SELECT coalesce(sum(lapses),0) FROM srs_cards"),
    }


def card_history(db: Database, concept_id: int) -> dict | None:
    card = db.one("SELECT * FROM srs_cards WHERE concept_id=?", (concept_id,))
    if not card:
        return None
    card["reviews"] = db.q("SELECT at, rating, source, scheduled_days, stability, difficulty FROM srs_reviews WHERE card_id=? ORDER BY at", (card["id"],))
    return card
