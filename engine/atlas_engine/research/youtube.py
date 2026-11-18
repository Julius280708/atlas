"""YouTube: lecture series and individual explanations, without an API key.

Search uses the public results page (its embedded ytInitialData JSON). Every
video or playlist kept is verified through YouTube's official oEmbed endpoint,
which confirms the item exists and returns its canonical title and channel.
"""
from __future__ import annotations

import asyncio
import json
import re
from urllib.parse import quote_plus

from .http import FetchError, fetch, fetch_json

FILTER_PLAYLIST = "EgIQAw%3D%3D"
FILTER_LONG_VIDEO = "EgQQARgC"   # videos, longer than 20 minutes


def _text(o) -> str:
    if not o:
        return ""
    if isinstance(o, str):
        return o
    if "simpleText" in o:
        return o["simpleText"]
    if "runs" in o:
        return "".join(r.get("text", "") for r in o["runs"])
    if "content" in o:
        return o["content"]
    return ""


def _walk(o, out):
    if isinstance(o, dict):
        if "videoRenderer" in o:
            out.append(("video", o["videoRenderer"]))
        if "playlistRenderer" in o:
            out.append(("playlist", o["playlistRenderer"]))
        if "lockupViewModel" in o:
            out.append(("lockup", o["lockupViewModel"]))
        for v in o.values():
            _walk(v, out)
    elif isinstance(o, list):
        for v in o:
            _walk(v, out)


def parse_results(html: str) -> list[dict]:
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S) or re.search(r'ytInitialData"\]\s*=\s*(\{.*?\});', html, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
    except ValueError:
        return []
    items: list = []
    _walk(data, items)
    out = []
    for kind, r in items:
        if kind == "video" and r.get("videoId"):
            out.append({
                "kind": "video", "id": r["videoId"], "url": f"https://www.youtube.com/watch?v={r['videoId']}",
                "title": _text(r.get("title")), "channel": _text(r.get("ownerText") or r.get("longBylineText")),
                "duration": _text(r.get("lengthText")), "views": _text(r.get("viewCountText")),
                "published": _text(r.get("publishedTimeText")),
                "description": _text((r.get("detailedMetadataSnippets") or [{}])[0].get("snippetText")) if r.get("detailedMetadataSnippets") else "",
            })
        elif kind == "playlist" and r.get("playlistId"):
            out.append({
                "kind": "playlist", "id": r["playlistId"], "url": f"https://www.youtube.com/playlist?list={r['playlistId']}",
                "title": _text(r.get("title")), "channel": _text(r.get("shortBylineText") or r.get("longBylineText")),
                "video_count": r.get("videoCount"),
            })
        elif kind == "lockup":
            cid = r.get("contentId")
            ctype = r.get("contentType", "")
            meta = r.get("metadata", {}).get("lockupMetadataViewModel", {})
            title = _text(meta.get("title"))
            rows = meta.get("metadata", {}).get("contentMetadataViewModel", {}).get("metadataRows", [])
            parts = [_text(p.get("text")) for row in rows for p in row.get("metadataParts", [])]
            badge = re.search(r'"text":\s*"(\d+ (?:videos|lessons|Videos))"', json.dumps(r.get("contentImage", {})))
            if cid and "PLAYLIST" in ctype:
                out.append({"kind": "playlist", "id": cid, "url": f"https://www.youtube.com/playlist?list={cid}",
                            "title": title, "channel": parts[0] if parts else "",
                            "video_count": badge.group(1) if badge else None})
            elif cid and "VIDEO" in ctype:
                out.append({"kind": "video", "id": cid, "url": f"https://www.youtube.com/watch?v={cid}",
                            "title": title, "channel": parts[0] if parts else "", "views": parts[1] if len(parts) > 1 else ""})
    seen, uniq = set(), []
    for x in out:
        if x["id"] in seen or not x["title"]:
            continue
        seen.add(x["id"])
        uniq.append(x)
    return uniq


async def search(query: str, kind: str = "video", limit: int = 12) -> list[dict]:
    sp = {"playlist": FILTER_PLAYLIST, "long": FILTER_LONG_VIDEO}.get(kind, "")
    url = f"https://www.youtube.com/results?search_query={quote_plus(query)}" + (f"&sp={sp}" if sp else "")
    try:
        r = await fetch(url, ttl=3 * 86400, browser=True, headers={"Accept-Language": "en-US,en;q=0.9,de;q=0.8"})
    except FetchError:
        return []
    if r["status"] >= 400:
        return []
    items = parse_results(r["text"])
    if kind == "playlist":
        items = [i for i in items if i["kind"] == "playlist"]
    elif kind in ("video", "long"):
        items = [i for i in items if i["kind"] == "video"]
    return items[:limit]


async def oembed(url: str) -> dict | None:
    try:
        return await fetch_json("https://www.youtube.com/oembed", {"url": url, "format": "json"}, ttl=14 * 86400)
    except FetchError:
        return None


async def verify(items: list[dict]) -> list[dict]:
    async def one(x):
        o = await oembed(x["url"])
        if not o:
            return None
        x["title"] = o.get("title") or x["title"]
        x["channel"] = o.get("author_name") or x.get("channel")
        x["channel_url"] = o.get("author_url")
        x["verification"] = {"method": "YouTube oEmbed", "source": "youtube.com/oembed"}
        return x

    return [x for x in await asyncio.gather(*(one(i) for i in items)) if x]


def duration_minutes(d: str | None) -> float | None:
    if not d:
        return None
    parts = [int(p) for p in d.split(":") if p.isdigit()]
    if not parts:
        return None
    mins = 0.0
    for p in parts:
        mins = mins * 60 + p
    return mins / 60 if len(parts) >= 2 else None
