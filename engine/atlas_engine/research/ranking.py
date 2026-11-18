"""Transparent resource ranking.

The score is a weighted combination of named signals, each derived from real
metadata (source type, access, citations, editions, recency, institution) plus
one model judgement — topical relevance — which is labelled as such. Nothing
here claims a resource has been academically reviewed by anyone.
"""
from __future__ import annotations

import math
from datetime import date

from ..textutil import clip

EDU_CHANNELS = {
    "mit opencourseware", "stanford", "yale courses", "harvard university", "uc berkeley", "princeton university",
    "oxford mathematics", "cambridge university", "caltech", "nptel", "khan academy", "3blue1brown", "tum", "lmu",
    "technische universität münchen", "ludwig-maximilians-universität münchen", "perimeter institute", "ias",
    "institute for advanced study", "the royal institution", "crashcourse", "mathologer", "pbs space time",
    "numberphile", "sixty symbols", "minutephysics", "veritasium", "richard e. feynman", "steve brunton",
    "imperial college london", "eth zürich", "eth zurich", "edx", "coursera", "lex fridman", "andrej karpathy",
    "statquest with josh starmer", "mathe by daniel jung", "lehrerschmidt", "simpleclub", "terra x lesch & co",
    "alpha centauri", "the economist", "marginal revolution university", "yalecourses", "mit", "ucl", "lse",
}

ACCESS_SCORE = {"open": 1.0, "free_online": 1.0, "public_lecture": 1.0, "mooc": 0.85, "registration": 0.8,
                "unknown": 0.6, "paid": 0.55, "enrolment": 0.35}

WEIGHTS = {"relevance": 0.28, "credibility": 0.30, "depth_fit": 0.14, "accessibility": 0.12, "impact": 0.10, "recency": 0.06}
ACADEMIC_MARKERS = ("university", "universität", "universitaet", "college", "institute", "institut", "prof.", "professor",
                    "lecture", "vorlesung", "opencourseware", "ocw", "academy", "akademie", "school of", "hochschule")


def credibility(r: dict) -> float:
    meta = r.get("metadata") or {}
    src = r.get("source")
    if src == "university":
        return {1: 0.95, 2: 0.9, 3: 0.85}.get(meta.get("tier", 3), 0.85)
    if src == "vhb":
        return 0.9
    if r["kind"] == "paper":
        if meta.get("peer_reviewed"):
            return 0.95
        return 0.65 if meta.get("preprint") else 0.75
    if src == "openstax":
        return 0.95
    if r["kind"] == "book":
        return 0.85
    if r["kind"] in ("video", "playlist"):
        ch = (meta.get("channel") or "").lower()
        title = (r.get("title") or "").lower()
        if any(e == ch or (len(e) > 4 and e in ch) for e in EDU_CHANNELS):
            return 0.9
        if any(m in ch for m in ACADEMIC_MARKERS):
            return 0.8
        if any(m in title for m in ACADEMIC_MARKERS):
            return 0.65
        return 0.5
    if src == "phet":
        return 0.95
    if src == "wikipedia":
        return 0.7
    return 0.7


def impact(r: dict) -> float:
    meta = r.get("metadata") or {}
    if r["kind"] == "paper" and meta.get("citations") is not None:
        return min(1.0, math.log10(1 + meta["citations"]) / 3.5)
    if r["kind"] == "book" and meta.get("editions"):
        return min(1.0, math.log10(1 + meta["editions"]) / 2.0)
    if r["kind"] == "playlist":
        return 0.7
    return 0.5


def recency(r: dict) -> float:
    y = r.get("year")
    if not y or r["kind"] == "book":
        return 0.6
    age = max(0, date.today().year - int(y))
    return max(0.2, 1 - age / 25)


def depth_fit(r: dict, target: str) -> float:
    order = {"foundation": 0, "intermediate": 1, "advanced": 2}
    d = r.get("difficulty")
    if d not in order or target not in order:
        return 0.6
    return {0: 1.0, 1: 0.7, 2: 0.35}[abs(order[d] - order[target])]


def score(r: dict, target_depth: str, relevance: float) -> tuple[float, dict]:
    signals = {
        "relevance": round(relevance, 2),
        "credibility": round(credibility(r), 2),
        "depth_fit": round(depth_fit(r, target_depth), 2),
        "accessibility": round(ACCESS_SCORE.get(r.get("access") or "unknown", 0.6), 2),
        "impact": round(impact(r), 2),
        "recency": round(recency(r), 2),
    }
    total = sum(WEIGHTS[k] * v for k, v in signals.items())
    return round(total, 3), signals


ASSESS_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer"},
                    "relevance": {"type": "number"},
                    "difficulty": {"type": "string", "enum": ["foundation", "intermediate", "advanced"]},
                    "why": {"type": "string"},
                    "concepts": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
                },
                "required": ["n", "relevance", "difficulty", "why", "concepts"],
            },
        }
    },
    "required": ["items"],
}


async def assess(llm, items: list[dict], topic: str, depth: str, language: str, concepts: list[str]) -> None:
    """Model judgement of relevance + a one-sentence rationale grounded in each item's metadata."""
    lang = "German" if language == "de" else "English"
    for start in range(0, len(items), 8):
        batch = items[start : start + 8]
        listing = "\n".join(
            f"{i}. [{r['kind']}] {r['title']} — {r.get('authors') or r.get('institution') or (r.get('metadata') or {}).get('channel') or ''}"
            f" ({r.get('year') or ''}) {clip(r.get('description') or r.get('rationale_hint') or '', 300)}"
            for i, r in enumerate(batch))
        try:
            out = await llm.chat_json("research", [
                {"role": "system", "content": "You assess learning resources for a learner. Judge only from the given metadata; "
                 "do not claim facts about a resource that are not in its description. relevance: 0–1, how directly it "
                 "teaches the topic at a level useful for study (research papers far beyond the learner's level score low). "
                 "The learner reads both English and German: never treat the language as a drawback. "
                 "why: one sentence on what the learner gains from it (no hype)."},
                {"role": "user", "content": f"Topic: {topic}\nLearner level: {depth}\nKey concepts: {', '.join(concepts[:12])}\n"
                 f"Resources:\n{listing}\n\nReturn one entry per resource number. Write 'why' in {lang}. "
                 "concepts: which of the key concepts it covers (exact names), if any."},
            ], ASSESS_SCHEMA, priority="low")
        except Exception:  # noqa: BLE001 - assessment is optional; fall back to neutral relevance
            out = {"items": []}
        by_n = {x["n"]: x for x in out.get("items", [])}
        for i, r in enumerate(batch):
            a = by_n.get(i)
            if a:
                r["relevance"] = max(0.0, min(1.0, float(a["relevance"])))
                r.setdefault("difficulty", a["difficulty"])
                if not r.get("difficulty"):
                    r["difficulty"] = a["difficulty"]
                r["rationale"] = a["why"]
                r["concepts"] = a.get("concepts", [])
            else:
                r.setdefault("relevance", 0.5)
                r.setdefault("rationale", r.get("rationale_hint"))
