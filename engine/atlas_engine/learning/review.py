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


_UNIT_WORDS = {"milliarden", "millionen", "billionen", "euro", "prozent", "percent", "billion", "million", "dollar", "text", "mathrm"}


def _words(t: str) -> set[str]:
    import re
    return {w for w in re.findall(r"[a-zäöüß]{3,}", (t or "").lower())}


def style_only(original: str, corrected: str) -> bool:
    """Formatting/unit rewrites ('$10$ Mrd. €' → '10 Milliarden Euro') are not corrections."""
    import re
    new = _words(corrected) - _words(original)
    digits_same = re.findall(r"\d+", original) == re.findall(r"\d+", corrected)
    return digits_same and new <= _UNIT_WORDS


def supported_by(original: str, corrected: str, extract: str) -> bool:
    """The reference must actually contain the wording the correction introduces."""
    new = {w for w in _words(corrected) - _words(original) if len(w) >= 5}
    if not new:
        return False
    ref = _words(extract)
    return len(new & ref) / len(new) >= 0.5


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
    fields = {
        "title": m["title"], "summary": m["summary"], "objectives": jloads(m["objectives"], []), "concepts": concepts,
        "exercises": jloads(m["exercises"], []),
    }
    terminology: list[dict] = []
    term_fixes = 0
    if p["language"] == "de":
        # German academic terminology: independent sources (IATE, Wikidata, TUM catalogue, DWDS, OpenAlex)
        from . import terminology as T

        text = "\n".join([m["title"], m["summary"] or ""] + fields["objectives"] +
                         [f"{c['name']}: {c.get('description', '')}" for c in concepts] + [e["prompt"] for e in fields["exercises"]])
        try:
            terminology = await T.validate(db, llm, text, p["category"] or p["subject"])
            fields, term_fixes = T.apply_corrections(fields, terminology)
            concepts = fields["concepts"]
        except Exception as e:  # noqa: BLE001 - terminology check is a refinement
            terminology = [{"term": "", "status": "unverified", "reason": f"Terminology check failed: {e}", "evidence": [], "sources": []}]
    refs = await _references(concepts, p["language"])
    if not refs:
        rec = {"at": now_iso(), "sources": [], "corrections": [], "terminology": terminology,
               "overall": "No reference articles could be retrieved (offline?)."}
        with db.tx() as c:
            c.execute("UPDATE modules SET title=?, summary=?, objectives=?, concepts=?, exercises=?, review=? WHERE id=?",
                      (fields["title"], fields["summary"], jdumps(fields["objectives"]), jdumps(fields["concepts"]), jdumps(fields["exercises"]),
                       jdumps(rec), module_id))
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
    applied_list, suggested = [], []
    for c in out.get("corrections", []):
        orig, corr = c["original"].strip(), c["corrected"].strip()
        if not orig or orig == corr or len(orig) > 300 or style_only(orig, corr):
            continue
        src = refs[c["source"]] if 0 <= c.get("source", -1) < len(refs) else None
        entry = {"original": orig, "corrected": corr, "reason": c["reason"],
                 "source": {"title": src["title"], "url": src["url"]} if src else None}
        if not (src and supported_by(orig, corr, src.get("extract", ""))):
            suggested.append(entry)     # shown to the learner, not applied: no reference contains the new wording
            continue
        fields, ok = _apply(fields, orig, corr)
        if ok:
            applied_list.append(entry)
    rec = {"at": now_iso(), "sources": [{"title": r["title"], "url": r["url"], "lang": r.get("lang")} for r in refs],
           "corrections": applied_list, "suggestions": suggested, "overall": out.get("overall", ""),
           "terminology": terminology, "terminology_fixes": term_fixes}
    with db.tx() as c:
        c.execute("UPDATE modules SET title=?, summary=?, objectives=?, concepts=?, exercises=?, review=? WHERE id=?",
                  (fields["title"], fields["summary"], jdumps(fields["objectives"]), jdumps(fields["concepts"]), jdumps(fields["exercises"]),
                   jdumps(rec), module_id))
    return rec
