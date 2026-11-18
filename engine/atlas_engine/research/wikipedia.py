"""Wikipedia (en/de): verified topic summaries used as grounding and starting points."""
from __future__ import annotations

from urllib.parse import quote

from .http import FetchError, fetch, fetch_json


async def summary(title: str, lang: str = "en") -> dict | None:
    """REST summary for an exact title (follows redirects). None if the page does not exist."""
    url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'), safe='')}"
    r = await fetch(url, ttl=7 * 86400)
    if r["status"] == 404:
        return None
    if r["status"] >= 400:
        raise FetchError(url, r["status"], "wikipedia error")
    import json

    d = json.loads(r["text"])
    if d.get("type") == "disambiguation":
        return None
    return {
        "title": d.get("title"),
        "description": d.get("description"),
        "extract": d.get("extract"),
        "url": d.get("content_urls", {}).get("desktop", {}).get("page"),
        "lang": lang,
        "accessed_at": r["fetched_at"],
    }


async def search(query: str, lang: str = "en", limit: int = 5) -> list[dict]:
    d = await fetch_json(f"https://{lang}.wikipedia.org/w/api.php", {
        "action": "query", "list": "search", "srsearch": query, "srlimit": limit, "format": "json", "srprop": "snippet",
    }, ttl=7 * 86400)
    return [{"title": s["title"]} for s in d.get("query", {}).get("search", [])]


async def resolve(title: str, lang: str = "en", fallback_query: str | None = None) -> dict | None:
    """Exact title first; otherwise the best search hit whose summary exists."""
    try:
        s = await summary(title, lang)
        if s:
            return s
        for hit in await search(fallback_query or title, lang, 3):
            s = await summary(hit["title"], lang)
            if s:
                return s
    except FetchError:
        return None
    return None


async def featured(lang: str = "en", day=None) -> dict:
    """Today's featured article and 'in the news' (English Wikipedia feed)."""
    import datetime as dt

    d = day or dt.date.today()
    return await fetch_json(f"https://{lang}.wikipedia.org/api/rest_v1/feed/featured/{d:%Y/%m/%d}", ttl=6 * 3600)
