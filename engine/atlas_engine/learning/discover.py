"""Subject discovery: diverse, non-repetitive suggestions grounded in real sources.

Every suggestion is checked against Wikipedia before it is shown: the topic
must resolve to a real article, which becomes the verified starting resource
(Wikipedia's own extract is kept as evidence). Topics the learner has already
seen or studied are excluded, and categories rotate so suggestions stay
intellectually diverse.
"""
from __future__ import annotations

import asyncio
import random
from datetime import date, timedelta

from ..db import Database, jdumps, jloads, now_iso
from ..research import wikipedia
from ..textutil import LANG_NAME, topic_key
from .curriculum import CATEGORIES

SUGGEST_SCHEMA = {
    "type": "object",
    "properties": {
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "wikipedia_title": {"type": "string"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "introduction": {"type": "string"},
                    "why_interesting": {"type": "string"},
                    "what_you_learn": {"type": "string"},
                    "applications": {"type": "string"},
                    "estimated_hours": {"type": "number"},
                    "difficulty": {"type": "string", "enum": ["foundation", "intermediate", "advanced"]},
                },
                "required": ["topic", "wikipedia_title", "category", "introduction", "why_interesting",
                             "what_you_learn", "applications", "estimated_hours", "difficulty"],
            },
        }
    },
    "required": ["suggestions"],
}


def _seen_keys(db: Database, days: int = 120) -> set[str]:
    since = (date.today() - timedelta(days=days)).isoformat()
    keys = {r["key"] for r in db.q("SELECT key FROM discoveries WHERE day >= ?", (since,))}
    keys |= {topic_key(r["subject"]) for r in db.q("SELECT subject FROM programmes")}
    keys |= {topic_key(r["title"]) for r in db.q("SELECT title FROM programmes")}
    return keys


def choose_categories(db: Database, n: int, rng: random.Random | None = None) -> list[str]:
    """Prefer categories the learner has not explored or not recently been shown."""
    rng = rng or random.Random()
    studied = {r["category"] for r in db.q("SELECT category FROM programmes WHERE category IS NOT NULL")}
    recent = [r["category"] for r in db.q("SELECT category FROM discoveries ORDER BY id DESC LIMIT 30")]
    weights = []
    for c in CATEGORIES:
        w = 1.0
        if c not in studied:
            w *= 1.6
        w /= 1 + recent.count(c)
        weights.append(w)
    chosen: list[str] = []
    pool = list(zip(CATEGORIES, weights))
    while pool and len(chosen) < n:
        total = sum(w for _, w in pool)
        x = rng.random() * total
        for i, (c, w) in enumerate(pool):
            x -= w
            if x <= 0:
                chosen.append(c)
                pool.pop(i)
                break
    return chosen


async def suggest(db: Database, llm, *, count: int = 5, category: str | None = None, query: str | None = None,
                  language: str = "en", day: str | None = None, store: bool = True, context: str = "") -> list[dict]:
    seen = _seen_keys(db)
    cats = [category] * count if category else choose_categories(db, count)
    studied = [r["title"] for r in db.q("SELECT title FROM programmes ORDER BY updated_at DESC LIMIT 10")]
    avoid = sorted(seen)[:80]
    lang_name = LANG_NAME.get(language, "English")
    ask = count + 4  # over-generate: some will fail verification or be duplicates
    prompt = (
        f"Suggest {ask} specific, intellectually substantial subjects worth learning"
        + (f" related to: \"{query}\"" if query else "")
        + (f" in the category {category}." if category else f", spread across these categories: {', '.join(cats)}.")
        + "\nRules:\n- Be specific (e.g. 'Information theory', 'The Bronze Age collapse', 'Mechanism design'), not "
          "generic ('Science', 'History of the world').\n- Vary scale and style: some foundational fields, some "
          "surprising niches, some interdisciplinary bridges.\n- wikipedia_title must be the exact title of the "
          f"English Wikipedia article on the subject.\n- Avoid these topics, already seen or studied: {', '.join(avoid) or 'none'}.\n"
        + (f"- The learner has studied: {', '.join(studied)}. Include at least one suggestion that connects to that "
           "knowledge in a non-obvious way.\n" if studied else "")
        + (f"- {context}\n" if context else "")
        + f"- estimated_hours: realistic time to reach a solid foundation.\nWrite topic and all descriptions in {lang_name}."
    )
    raw = await llm.chat_json("research", [
        {"role": "system", "content": "You are an erudite academic advisor with broad knowledge across the sciences and humanities."},
        {"role": "user", "content": prompt},
    ], SUGGEST_SCHEMA, options={"temperature": 0.9})
    candidates = []
    keys_here: set[str] = set()
    for s in raw.get("suggestions", []):
        k = topic_key(s["topic"])
        wk = topic_key(s["wikipedia_title"])
        if not k or k in seen or wk in seen or k in keys_here:
            continue
        keys_here.add(k)
        candidates.append(s)

    async def verify(s: dict) -> dict | None:
        page = await wikipedia.resolve(s["wikipedia_title"], "en", fallback_query=s["topic"])
        if not page or not page.get("extract"):
            return None
        if topic_key(page["title"]) in seen:
            return None
        s["key"] = topic_key(page["title"])
        s["starting_resource"] = {"kind": "website", "title": f"Wikipedia: {page['title']}", "url": page["url"],
                                  "source": "wikipedia", "verified": True, "accessed_at": page["accessed_at"]}
        if language == "de":
            de = await wikipedia.resolve(page["title"], "de")  # exact German title rarely matches; search
            if de and de.get("extract"):
                s["starting_resource_de"] = {"title": f"Wikipedia: {de['title']}", "url": de["url"]}
        s["evidence"] = {"wikipedia_extract": page["extract"], "wikipedia_description": page.get("description")}
        return s

    verified = [v for v in await asyncio.gather(*(verify(s) for s in candidates)) if v]
    # one per key after resolution (two topics can map to the same article)
    out, used = [], set()
    for v in verified:
        if v["key"] in used:
            continue
        used.add(v["key"])
        out.append(v)
        if len(out) >= count:
            break
    if store:
        d = day or date.today().isoformat()
        for s in out:
            s["id"] = db.exec(
                "INSERT INTO discoveries(day, topic, key, category, introduction, why_interesting, what_you_learn, applications, "
                "estimated_hours, difficulty, starting_resource, evidence, reason, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (d, s["topic"], s["key"], s["category"], s["introduction"], s["why_interesting"], s["what_you_learn"],
                 s["applications"], s["estimated_hours"], s["difficulty"], jdumps(s["starting_resource"]),
                 jdumps(s["evidence"]), s.get("reason") or (f"Related to: {query}" if query else "Discovery"), now_iso()),
            )
    return out


def list_discoveries(db: Database, day: str | None = None, limit: int = 30) -> list[dict]:
    if day:
        rows = db.q("SELECT * FROM discoveries WHERE day=? AND status != 'dismissed' ORDER BY id", (day,))
    else:
        rows = db.q("SELECT * FROM discoveries WHERE status != 'dismissed' ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["starting_resource"] = jloads(r["starting_resource"], {})
        r["evidence"] = jloads(r["evidence"], {})
    return rows
