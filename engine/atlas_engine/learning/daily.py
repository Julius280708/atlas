"""Daily intellectual discovery: a few verified, diverse suggestions each day.

Ingredients: what the learner already studies (for interdisciplinary bridges),
known gaps, fields never explored, and current science headlines from
reputable feeds (Quanta Magazine, Nature news, Max Planck Society). Every
suggestion is still verified against Wikipedia before it is shown.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date

from ..db import Database
from ..knowledge import mastery as M
from ..research.http import FetchError, fetch
from . import discover

FEEDS = [
    ("Quanta Magazine", "https://www.quantamagazine.org/feed/"),
    ("Nature", "https://www.nature.com/nature.rss"),
    ("Max Planck Society", "https://www.mpg.de/en/rss/news"),
]


async def headlines(limit: int = 12) -> list[dict]:
    out = []
    for name, url in FEEDS:
        try:
            r = await fetch(url, ttl=6 * 3600, browser=True)
        except FetchError:
            continue
        if r["status"] >= 400:
            continue
        try:
            root = ET.fromstring(r["text"].encode())
        except ET.ParseError:
            continue
        items = root.findall(".//item") or root.findall(".//{http://purl.org/rss/1.0/}item")
        for it in items[:6]:
            title = (it.findtext("title") or it.findtext("{http://purl.org/rss/1.0/}title") or "").strip()
            link = (it.findtext("link") or it.findtext("{http://purl.org/rss/1.0/}link") or "").strip()
            if title and link:
                out.append({"source": name, "title": re.sub(r"\s+", " ", title), "url": link})
    return out[:limit]


async def generate_today(db: Database, llm, progress=None, count: int = 4) -> list[dict]:
    today = date.today().isoformat()
    existing = discover.list_discoveries(db, day=today)
    if len(existing) >= count:
        return existing
    if progress:
        progress(0.1, "Lese die heutigen Wissenschaftsmeldungen")
    news = await headlines()
    studied = [r["title"] for r in db.q("SELECT title FROM programmes WHERE status != 'archived' ORDER BY updated_at DESC LIMIT 6")]
    gaps = [g["name"] for g in M.gaps(db, None, 5)]
    context = []
    if news:
        context.append("Current science headlines (one suggestion may be the underlying field of one of these): "
                       + "; ".join(f"{h['title']} ({h['source']})" for h in news[:10]))
    if studied:
        context.append("Make one suggestion an interdisciplinary bridge from what the learner studies to a different field.")
    if gaps:
        context.append("The learner struggles with: " + ", ".join(gaps) + ". A foundational subject that would help is welcome.")
    if progress:
        progress(0.3, "Wähle die Themen des Tages")
    from ..textutil import content_language
    lang = content_language(db)
    out = await discover.suggest(db, llm, count=count - len(existing), language=lang, day=today, context=" ".join(context))
    # attach a matching headline as evidence when the topic clearly relates to it
    for s in out:
        words = {w for w in re.findall(r"[a-z]{5,}", s["topic"].lower())}
        hit = next((h for h in news if words & set(re.findall(r"[a-z]{5,}", h["title"].lower()))), None)
        if hit and s.get("id"):
            db.exec("UPDATE discoveries SET reason=? WHERE id=?", (f"In the news: {hit['title']} ({hit['source']})", s["id"]))
    return discover.list_discoveries(db, day=today)
