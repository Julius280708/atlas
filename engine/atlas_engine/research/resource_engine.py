"""Resource intelligence: plan searches, run connectors, verify, rank, store, link."""
from __future__ import annotations

import asyncio
import re

from ..db import Database, jdumps, jloads, now_iso
from ..knowledge import concepts as C
from ..textutil import clip
from . import books, interactive, papers, ranking, universities, youtube

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "terms_en": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "terms_de": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "field_en": {"type": "string"},
        "field_de": {"type": "string"},
        "youtube_queries": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "paper_queries": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 2},
        "book_focus": {"type": "string"},
        "quantitative": {"type": "boolean"},
    },
    "required": ["terms_en", "terms_de", "field_en", "field_de", "youtube_queries", "paper_queries", "book_focus", "quantitative"],
}


async def plan(llm, topic: str, context: str) -> dict:
    return await llm.chat_json("research", [
        {"role": "system", "content": "You plan searches for learning resources. Use standard academic terminology."},
        {"role": "user", "content": f"Topic: {topic}\nContext: {context}\n"
         "terms_en / terms_de: the subject's standard name in English and German (as used in university course titles; "
         "most specific first, 1–3 words each). field_en / field_de: the name of the broader university course that "
         "teaches this topic (e.g. for 'Time evolution of quantum states' → 'Quantum mechanics' / 'Quantenmechanik'). youtube_queries: queries likely to find full university lecture "
         "series or high-quality explanations (e.g. '<topic> lecture course', '<topic> Vorlesung'). paper_queries: "
         "queries for review articles and landmark papers. book_focus: what books should cover. quantitative: true if "
         "the subject relies on mathematics."},
    ], PLAN_SCHEMA, priority="low")


def _upsert_resource(db: Database, r: dict) -> int:
    url = r.get("url")
    row = db.one("SELECT id FROM resources WHERE kind=? AND url=?", (r["kind"], url)) if url else None
    vals = (r["title"][:400], r.get("authors"), url, r.get("source"), r.get("institution"), r.get("year"),
            r.get("publisher"), clip(r.get("description"), 1500) or None, r.get("difficulty"), r.get("access"),
            r.get("language"), jdumps(r.get("metadata") or {}), jdumps(r.get("verification") or {}),
            r.get("accessed_at") or now_iso())
    if row:
        db.exec("UPDATE resources SET title=?, authors=?, url=?, source=?, institution=?, year=?, publisher=?, description=?, "
                "difficulty=?, access=?, language=?, metadata=?, verification=?, accessed_at=? WHERE id=?", (*vals, row["id"]))
        return row["id"]
    return db.exec("INSERT INTO resources(title, authors, url, source, institution, year, publisher, description, difficulty, "
                   "access, language, metadata, verification, accessed_at, kind, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (*vals, r["kind"], now_iso()))


def store(db: Database, programme_id: int | None, module_id: int | None, items: list[dict]) -> list[int]:
    ids = []
    for r in items:
        rid = _upsert_resource(db, r)
        ids.append(rid)
        if programme_id:
            db.exec("INSERT INTO programme_resources(programme_id, module_id, resource_id, rank_score, rationale, signals) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(programme_id, resource_id) DO UPDATE SET rank_score=excluded.rank_score, "
                    "rationale=excluded.rationale, signals=excluded.signals, module_id=coalesce(programme_resources.module_id, excluded.module_id)",
                    (programme_id, module_id, rid, r.get("score"), r.get("rationale"), jdumps(r.get("signals") or {})))
        for cname in r.get("concepts") or []:
            c = C.find(db, cname)
            if c:
                db.exec("INSERT OR IGNORE INTO resource_concepts(resource_id, concept_id) VALUES(?,?)", (rid, c["id"]))
    return ids


async def find_for(db: Database, llm, programme_id: int, module_id: int | None, progress) -> dict:
    p = db.one("SELECT * FROM programmes WHERE id=?", (programme_id,))
    if not p:
        raise LookupError("programme not found")
    m = db.one("SELECT * FROM modules WHERE id=?", (module_id,)) if module_id else None
    topic = f"{m['title']} ({p['subject']})" if m else p["subject"]
    concept_names = [c["name"] for c in jloads(m["concepts"], [])] if m else \
        [c["name"] for mm in db.q("SELECT concepts FROM modules WHERE programme_id=?", (programme_id,)) for c in jloads(mm["concepts"], [])][:20]
    depth = (m["depth"] if m else None) or p["depth"]
    lang = p["language"]

    def step(frac: float, msg: str, stage: int | None = None):
        progress(frac, msg, step=stage, steps=7 if stage is not None else None)

    step(0.03, "Suchen werden geplant", 0)
    pl = await plan(llm, topic, f"{p['title']}; level {depth}; concepts: {', '.join(concept_names[:10])}")
    found: list[dict] = []

    step(0.10, "Bücher werden in Bibliothekskatalogen gesucht und geprüft", 1)
    try:
        # German AND English: German subject names yield fewer verifiable textbook candidates than the English term
        # (measured: 2 vs 4 verified books for "Quantenmechanik" / "quantum mechanics")
        seen_b: set[str] = set()
        for subj, lg in ((p["subject"] if not m else topic, lang), (pl["terms_en"][0], "en")):
            for b in await books.find_books(llm, subj, pl["book_focus"], lg):
                k = re.sub(r"\W+", "", (b.get("title") or "").lower())[:40]
                if k not in seen_b:
                    seen_b.add(k)
                    found.append(b)
    except Exception as e:  # noqa: BLE001 - a failing connector must not sink the others
        progress(0.12, f"Büchersuche nicht verfügbar: {e}")

    step(0.25, "Suche Vorlesungsreihen und Erklärvideos auf YouTube", 2)
    vids: list[dict] = []
    for q in pl["youtube_queries"][:2]:
        vids += await youtube.search(q, "playlist", 6)
        vids += await youtube.search(q, "long", 6)
    seen = set()
    vids = [v for v in vids if not (v["id"] in seen or seen.add(v["id"]))][:16]
    for v in await youtube.verify(vids):
        mins = youtube.duration_minutes(v.get("duration"))
        found.append({
            "kind": v["kind"], "title": v["title"], "url": v["url"], "source": "youtube",
            "description": v.get("description"), "access": "free_online",
            "metadata": {"channel": v.get("channel"), "channel_url": v.get("channel_url"), "duration": v.get("duration"),
                         "minutes": mins, "videos": v.get("video_count"), "views": v.get("views"), "published": v.get("published")},
            "verification": v["verification"],
        })

    step(0.40, "Durchsuche TUM, LMU und weitere Hochschulen", 3)

    def uprog(msg: str):
        progress(0.45, msg)

    try:
        found += await universities.find_courses(llm, topic, pl["terms_de"] + [pl["field_de"]], pl["terms_en"] + [pl["field_en"]],
                                                 lang, progress=uprog, max_pages=8, db=db)
    except Exception as e:  # noqa: BLE001
        progress(0.6, f"Hochschulsuche unvollständig: {e}")

    step(0.70, "Durchsuche wissenschaftliche Publikationen (OpenAlex, arXiv)", 4)
    paper_items: list[dict] = []
    for q in pl["paper_queries"][:2]:
        paper_items += await papers.openalex(q, kind="review", limit=5)
        paper_items += await papers.openalex(q, kind="article", limit=5)
    # pedagogical literature (American/European Journal of Physics, tutorial reviews) suits learners best
    paper_items += await papers.openalex(f"{pl['terms_en'][0]} tutorial introduction", kind="article", limit=5)
    paper_items += await papers.openalex(pl["terms_en"][0], kind="any", limit=5, sort="cited_by_count:desc")
    if papers.STATUS["openalex_limited"] or not paper_items:
        for q in pl["paper_queries"][:2]:
            paper_items += await papers.crossref(q, 5)
    if pl.get("quantitative"):
        paper_items += await papers.arxiv(pl["terms_en"][0], 4)
    seen_t = set()
    for x in paper_items:
        k = x["title"].lower()
        if k not in seen_t:
            seen_t.add(k)
            found.append(x)

    step(0.78, "Suche Simulationen und interaktive Werkzeuge", 5)
    try:
        found += await interactive.find_interactive(llm, topic, pl["terms_en"])
    except Exception:  # noqa: BLE001
        pass

    step(0.85, f"Bewerte {len(found)} geprüfte Ressourcen", 6)
    await ranking.assess(llm, found, topic, depth, lang, concept_names)
    for r in found:
        if r["kind"] == "paper" and r.get("relevance", 0) < 0.45:
            r["drop"] = True  # keyword search returns many off-topic papers
        if r.get("relevance", 0.5) < 0.3:
            r["drop"] = True
        if r["kind"] in ("video", "playlist") and ranking.credibility(r) < 0.6 and r.get("relevance", 0.5) < 0.75:
            r["drop"] = True  # unknown channel: keep only if clearly on-topic
        r["score"], r["signals"] = ranking.score(r, depth, r.get("relevance", 0.5))
    dropped = [{"title": r["title"], "kind": r["kind"], "relevance": r.get("relevance")} for r in found if r.get("drop")]
    kept = sorted([r for r in found if not r.get("drop")], key=lambda r: -r["score"])
    # cap per kind so one type does not crowd out the rest
    caps = {"book": 8, "video": 6, "playlist": 6, "course": 10, "lecture": 10, "paper": 8, "interactive": 6, "website": 6}
    counts: dict[str, int] = {}
    final = []
    for r in kept:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
        if counts[r["kind"]] <= caps.get(r["kind"], 6):
            final.append(r)
    store(db, programme_id, module_id, final)
    db.set_setting(f"resources.searched.{programme_id}.{module_id or 0}", now_iso())
    step(1.0, "Fertig")
    by_kind: dict[str, int] = {}
    for r in final:
        by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + 1
    return {"found": len(found), "kept": len(final), "by_kind": by_kind, "dropped": dropped[:40]}


def list_for(db: Database, programme_id: int, module_id: int | None) -> list[dict]:
    if module_id:
        rows = db.q("SELECT r.*, pr.rank_score, pr.rationale, pr.signals, pr.module_id FROM programme_resources pr "
                    "JOIN resources r ON r.id=pr.resource_id WHERE pr.programme_id=? AND pr.module_id=? ORDER BY pr.rank_score DESC",
                    (programme_id, module_id))
    else:
        rows = db.q("SELECT r.*, pr.rank_score, pr.rationale, pr.signals, pr.module_id FROM programme_resources pr "
                    "JOIN resources r ON r.id=pr.resource_id WHERE pr.programme_id=? ORDER BY pr.module_id IS NOT NULL, pr.rank_score DESC",
                    (programme_id,))
    for r in rows:
        r["metadata"] = jloads(r["metadata"], {})
        r["verification"] = jloads(r["verification"], {})
        r["signals"] = jloads(r["signals"], {})
    return rows
