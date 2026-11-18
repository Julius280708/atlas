"""Grounded review of generated module content.

A 9B local model writes fluent but occasionally wrong text (terminology slips,
inverted facts). After a module is written, each key concept is looked up on
Wikipedia in the programme's language; the evaluator compares the module with
those extracts and returns precise corrections, which are applied and kept as
a visible review record (what changed, why, against which source).
"""
from __future__ import annotations

import asyncio

from ..db import Database, jdumps, jloads, now_iso
from ..research import wikipedia
from ..textutil import LANG_NAME, clip

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "corrections": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "original": {"type": "string"},
                    "corrected": {"type": "string"},
                    "reason": {"type": "string"},
                    "source": {"type": "integer"},
                },
                "required": ["original", "corrected", "reason", "source"],
            },
        },
        "overall": {"type": "string"},
    },
    "required": ["corrections", "overall"],
}


async def _references(concepts: list[dict], lang: str) -> list[dict]:
    async def one(c):
        page = await wikipedia.resolve(c["name"], lang, fallback_query=c["name"])
        if not page and lang != "en":
            page = await wikipedia.resolve(c["name"], "en", fallback_query=c["name"])
        return page

    pages = await asyncio.gather(*(one(c) for c in concepts[:6]))
    seen, out = set(), []
    for p in pages:
        if p and p.get("extract") and p["url"] not in seen:
            seen.add(p["url"])
            out.append(p)
    return out


def _apply(obj, original: str, corrected: str):
    """Replace an exact substring anywhere in the module's text fields. Returns (new_obj, applied?)."""
    applied = False

    def walk(x):
        nonlocal applied
        if isinstance(x, str):
            if original in x:
                applied = True
                return x.replace(original, corrected)
            return x
        if isinstance(x, list):
            return [walk(i) for i in x]
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x

    return walk(obj), applied


async def review_module(db: Database, llm, module_id: int, priority: str = "low") -> dict:
    m = db.one("SELECT * FROM modules WHERE id=?", (module_id,))
    p = db.one("SELECT * FROM programmes WHERE id=?", (m["programme_id"],))
    concepts = jloads(m["concepts"], [])
    refs = await _references(concepts, p["language"])
    fields = {
        "summary": m["summary"], "objectives": jloads(m["objectives"], []), "concepts": concepts,
        "exercises": jloads(m["exercises"], []),
    }
    if not refs:
        rec = {"at": now_iso(), "sources": [], "corrections": [], "overall": "No reference articles could be retrieved (offline?)."}
        db.exec("UPDATE modules SET review=? WHERE id=?", (jdumps(rec), module_id))
        return rec
    ref_text = "\n\n".join(f"[{i}] {r['title']} ({r['url']}):\n{clip(r['extract'], 1200)}" for i, r in enumerate(refs))
    out = await llm.chat_json("evaluator", [
        {"role": "system", "content": "You are a meticulous subject-matter reviewer. Find factual errors, wrong technical "
         "terms, mistranslations and internally inconsistent exercise data (e.g. impossible numbers) in the module text. "
         "Use the reference extracts and solid textbook knowledge. 'original' must be copied EXACTLY from the module text "
         "(a short span, not a whole paragraph); 'corrected' replaces it. source: index of the reference that supports the "
         "correction, or -1 if it rests on general knowledge. Do not rewrite style; do not report non-errors. "
         f"Write corrections in {LANG_NAME.get(p['language'], 'English')}."},
        {"role": "user", "content": f"Module: {m['title']} (programme: {p['title']})\n\nModule text (JSON):\n"
         f"{jdumps(fields)[:7000]}\n\nReference extracts:\n{ref_text}"},
    ], REVIEW_SCHEMA, priority=priority)
    applied_list = []
    for c in out.get("corrections", []):
        orig, corr = c["original"].strip(), c["corrected"].strip()
        if not orig or orig == corr or len(orig) > 300:
            continue
        fields, ok = _apply(fields, orig, corr)
        if ok:
            src = refs[c["source"]] if 0 <= c.get("source", -1) < len(refs) else None
            applied_list.append({"original": orig, "corrected": corr, "reason": c["reason"],
                                 "source": {"title": src["title"], "url": src["url"]} if src else None})
    rec = {"at": now_iso(), "sources": [{"title": r["title"], "url": r["url"], "lang": r.get("lang")} for r in refs],
           "corrections": applied_list, "overall": out.get("overall", "")}
    with db.tx() as c:
        c.execute("UPDATE modules SET summary=?, objectives=?, concepts=?, exercises=?, review=? WHERE id=?",
                  (fields["summary"], jdumps(fields["objectives"]), jdumps(fields["concepts"]), jdumps(fields["exercises"]),
                   jdumps(rec), module_id))
    return rec
