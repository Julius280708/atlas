"""MIT Learn — MIT's public catalogue of open learning resources (MIT OpenCourseWare, MITx, MIT Open Learning).

Public JSON API (no key): https://api.learn.mit.edu/api/v1/learning_resources_search/
Each result states whether it is free; OCW courses are complete course packages (syllabus, lecture notes,
problem sets, often video lectures). Used by Discover (to verify subjects against real university courses)
and by Research (university courses / lecture series).
"""
from __future__ import annotations

import re

from .http import FetchError, fetch_json

API = "https://api.learn.mit.edu/api/v1/learning_resources_search/"
TTL = 7 * 86400


def _plain(s: str | None, n: int = 600) -> str:
    t = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", t).strip()[:n]


async def search(query: str, limit: int = 8, resource_type: str = "course") -> list[dict]:
    try:
        d = await fetch_json(API, {"q": query, "resource_type": resource_type, "limit": limit}, ttl=TTL, timeout=30)
    except FetchError:
        return []
    out = []
    for r in d.get("results") or []:
        platform = r.get("platform") or {}
        offered = r.get("offered_by") or {}
        runs = r.get("runs") or []
        sem = ", ".join(x for x in [(runs[0].get("semester") or ""), str(runs[0].get("year") or "")] if x) if runs else ""
        out.append({
            "title": r.get("title") or "", "url": r.get("url") or "",
            "platform": platform.get("name") if isinstance(platform, dict) else platform,
            "institution": "Massachusetts Institute of Technology (MIT)",
            "offered_by": offered.get("name") if isinstance(offered, dict) else None,
            "free": bool(r.get("free")), "certification": bool(r.get("certification")),
            "description": _plain(r.get("description")),
            "topics": [t.get("name") for t in r.get("topics") or [] if isinstance(t, dict)][:6],
            "departments": [x.get("name") for x in r.get("departments") or [] if isinstance(x, dict)][:3],
            "semester": sem, "course_number": ((r.get("course") or {}).get("course_numbers") or [{}])[0].get("value")
            if isinstance(r.get("course"), dict) else None,
            "level": [x.get("name") for x in (runs[0].get("level") or [])] if runs and isinstance(runs[0].get("level"), list) else [],
            "source": "mit_learn",
        })
    return [x for x in out if x["title"] and x["url"]]
