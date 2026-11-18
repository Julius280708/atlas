"""Concept mastery from accumulated evidence.

Mastery is not a single percentage of one test. Each piece of evidence (exam
answer, Feynman explanation, revision rating, placement test) carries a score
in [0,1] and optional per-dimension scores. Mastery combines:

  * a recency-weighted mean of evidence scores (half-life 30 days),
  * a reliability factor that grows with the amount and variety of evidence,
  * calibration: the gap between self-reported confidence and actual score.

The resulting level is one of: unassessed, introduced, developing, proficient, mastered.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

from ..db import Database, jdumps, jloads, now_iso

HALF_LIFE_DAYS = 30.0
DIMENSIONS = ("accuracy", "completeness", "reasoning", "understanding", "application")


def _age_days(ts: str, now: datetime) -> float:
    try:
        t = datetime.fromisoformat(ts)
    except ValueError:
        return 0.0
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return max(0.0, (now - t).total_seconds() / 86400)


def record_evidence(db: Database, concept_id: int, source: str, score: float, *, source_id: int | None = None,
                    dimensions: dict | None = None, confidence: int | None = None, at: str | None = None) -> int:
    score = max(0.0, min(1.0, float(score)))
    return db.exec(
        "INSERT INTO concept_evidence(concept_id, at, source, source_id, score, dimensions, confidence) VALUES(?,?,?,?,?,?,?)",
        (concept_id, at or now_iso(), source, source_id, score, jdumps(dimensions or {}), confidence),
    )


def compute(evidence: list[dict], now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    if not evidence:
        return {"level": "unassessed", "score": None, "reliability": 0.0, "evidence_count": 0,
                "dimensions": {}, "calibration": None, "trend": None}
    wsum = 0.0
    acc = 0.0
    dims: dict[str, list[tuple[float, float]]] = {}
    calib = []
    for e in evidence:
        w = 0.5 ** (_age_days(e["at"], now) / HALF_LIFE_DAYS)
        # placement and exam evidence count more than a single self-rated review
        w *= {"exam": 1.0, "feynman": 1.0, "placement": 0.8, "review": 0.6}.get(e["source"], 0.7)
        wsum += w
        acc += w * e["score"]
        for k, v in (jloads(e.get("dimensions"), {}) or {}).items():
            if isinstance(v, (int, float)):
                dims.setdefault(k, []).append((w, float(v)))
        if e.get("confidence"):
            calib.append((e["confidence"] - 1) / 3 - e["score"])
    score = acc / wsum if wsum else 0.0
    n = len(evidence)
    kinds = len({e["source"] for e in evidence})
    reliability = min(1.0, (1 - math.exp(-n / 3)) * (0.75 + 0.125 * min(kinds, 3)))
    effective = score * (0.75 + 0.25 * reliability)   # used for ranking weakest-first
    # Mastery needs both a high score and enough independent evidence.
    if score >= 0.85 and reliability >= 0.5 and n >= 2:
        level = "mastered"
    elif score >= 0.7:
        level = "proficient"
    elif score >= 0.45:
        level = "developing"
    else:
        level = "introduced"
    ordered = sorted(evidence, key=lambda e: e["at"])
    trend = None
    if len(ordered) >= 3:
        half = len(ordered) // 2
        early = sum(e["score"] for e in ordered[:half]) / half
        late = sum(e["score"] for e in ordered[half:]) / (len(ordered) - half)
        trend = round(late - early, 3)
    return {
        "level": level,
        "score": round(score, 3),
        "effective": round(effective, 3),
        "reliability": round(reliability, 3),
        "evidence_count": n,
        "dimensions": {k: round(sum(w * v for w, v in vs) / sum(w for w, _ in vs), 3) for k, vs in dims.items()},
        "calibration": round(sum(calib) / len(calib), 3) if calib else None,   # >0 overconfident
        "trend": trend,
        "last_assessed": ordered[-1]["at"],
    }


def concept_mastery(db: Database, concept_id: int) -> dict:
    ev = db.q("SELECT * FROM concept_evidence WHERE concept_id=? ORDER BY at", (concept_id,))
    return compute(ev)


def all_mastery(db: Database, concept_ids: list[int] | None = None) -> dict[int, dict]:
    if concept_ids is not None and not concept_ids:
        return {}
    if concept_ids is None:
        rows = db.q("SELECT * FROM concept_evidence ORDER BY at")
    else:
        marks = ",".join("?" * len(concept_ids))
        rows = db.q(f"SELECT * FROM concept_evidence WHERE concept_id IN ({marks}) ORDER BY at", concept_ids)
    by: dict[int, list[dict]] = {}
    for r in rows:
        by.setdefault(r["concept_id"], []).append(r)
    return {cid: compute(ev) for cid, ev in by.items()}


def gaps(db: Database, programme_id: int | None = None, limit: int = 10) -> list[dict]:
    """Concepts with evidence showing weak understanding, weakest first."""
    if programme_id:
        concepts = db.q("SELECT id, name FROM concepts WHERE programme_id=?", (programme_id,))
    else:
        concepts = db.q("SELECT DISTINCT c.id, c.name FROM concepts c JOIN concept_evidence e ON e.concept_id=c.id")
    m = all_mastery(db, [c["id"] for c in concepts])
    out = []
    for c in concepts:
        st = m.get(c["id"])
        if st and st["level"] in ("introduced", "developing"):
            out.append({"concept_id": c["id"], "name": c["name"], **st})
    out.sort(key=lambda x: x["effective"])
    return out[:limit]
