"""TUM's official course catalogue via TUMonline's public CAMPUSonline REST API.

The list endpoint ignores search filters, so ATLAS syncs the whole catalogue of
the current (and previous) semester into a local table once every 14 days
(≈330 small requests per semester at a polite rate) and searches it offline.
Course detail (description, objectives, prerequisites, recommended
literature, responsible chair, Moodle/website links) is fetched on demand.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import date, datetime, timezone

import httpx

from ..db import Database, jdumps, jloads, now_iso
from .http import BROWSER_UA

BASE = "https://campus.tum.de/tumonline/ee/rest"
PUBLIC_COURSE_URL = "https://campus.tum.de/tumonline/ee/ui/ca2/app/desktop/#/slc.tm.cp/student/courses/{id}?$ctx=design=ca;lang=de"
TEACHING_TYPES = {"VO": "Lecture", "VI": "Lecture with integrated exercises", "UE": "Exercise class", "SE": "Seminar",
                  "VU": "Lecture and exercise", "PR": "Practical course", "TT": "Tutorial", "WS": "Workshop", "KO": "Colloquium"}
PAGE = 20

DDL = """
CREATE TABLE IF NOT EXISTS catalogue_courses (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    ext_id TEXT NOT NULL,
    term TEXT,
    title TEXT NOT NULL,
    title_en TEXT,
    ctype TEXT,
    lecturers TEXT,
    hours TEXT,
    data TEXT NOT NULL DEFAULT '{}',
    synced_at TEXT NOT NULL,
    UNIQUE(source, ext_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS catalogue_fts USING fts5(title, title_en, lecturers, content='catalogue_courses', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
"""


def ensure_tables(db: Database) -> None:
    for stmt in [s for s in DDL.split(";\n") if s.strip()]:
        db.exec(stmt)


def _lang(o: dict | None, lang: str = "de") -> str:
    if not o:
        return ""
    for t in (o.get("translations") or {}).get("translation", []) or []:
        if t.get("lang") == lang and t.get("value"):
            return t["value"].strip()
    return (o.get("value") or "").strip()


async def _get(client: httpx.AsyncClient, path: str, params: dict | None = None) -> dict:
    for attempt in range(3):
        try:
            r = await client.get(f"{BASE}{path}", params=params)
            if r.status_code == 200:
                return r.json()
            if r.status_code in (429, 503):
                await asyncio.sleep(3 * (attempt + 1))
                continue
            raise RuntimeError(f"TUMonline HTTP {r.status_code}")
        except (httpx.TransportError, httpx.TimeoutException):
            await asyncio.sleep(2 * (attempt + 1))
    raise RuntimeError("TUMonline ist nicht erreichbar")


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30, headers={"User-Agent": BROWSER_UA, "Accept": "application/json"})


async def current_terms(n: int = 2) -> list[dict]:
    async with _client() as c:
        d = await _get(c, "/slc.lib.tm/semesters/student")
    today = date.today().isoformat()
    terms = []
    for s in d.get("semesters", []):
        start = (s.get("startOfAcademicSemester") or {}).get("value")
        end = (s.get("endOfAcademicSemester") or {}).get("value")
        if start and end:
            terms.append({"id": s["id"], "key": s["key"], "name": _lang(s.get("semesterDesignation")), "start": start, "end": end})
    terms.sort(key=lambda t: t["start"])
    cur = [t for t in terms if t["start"] <= today]
    return cur[-n:] if cur else terms[:n]


def needs_sync(db: Database, days: int = 14) -> bool:
    ensure_tables(db)
    last = db.get_setting("catalogue.tum.synced_at")
    if not last:
        return True
    t = datetime.fromisoformat(last)
    t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).days >= days


async def sync(db: Database, progress=None, terms: int = 2, delay: float = 0.25) -> dict:
    ensure_tables(db)
    ts = list(reversed(await current_terms(terms)))   # newest first
    total = 0
    async with _client() as c:
        for ti, term in enumerate(ts):
            first = await _get(c, "/slc.tm.cp/student/courses", {"$filter": f"termId-eq={term['id']}", "$skip": 0, "$top": PAGE})
            count = first.get("totalCount", 0)
            pages = (count + PAGE - 1) // PAGE
            batch = first.get("courses", [])
            for p in range(pages):
                if p > 0:
                    await asyncio.sleep(delay)
                    batch = (await _get(c, "/slc.tm.cp/student/courses",
                                        {"$filter": f"termId-eq={term['id']}", "$skip": p * PAGE, "$top": PAGE})).get("courses", [])
                with db.tx() as conn:
                    for co in batch:
                        _store(conn, co, term)
                total += len(batch)
                if p == pages - 1 and ti == 0:
                    db.exec("INSERT INTO catalogue_fts(catalogue_fts) VALUES('rebuild')")   # searchable after the first term
                    db.set_setting("catalogue.tum.partial", term["name"])
                if progress and p % 10 == 0:
                    progress((ti + p / max(1, pages)) / len(ts), f"TUM-Vorlesungsverzeichnis wird geladen – {term['name']}",
                             step=p * PAGE, steps=count)
    db.exec("INSERT INTO catalogue_fts(catalogue_fts) VALUES('rebuild')")
    db.set_setting("catalogue.tum.synced_at", now_iso())
    db.set_setting("catalogue.tum.terms", [t["name"] for t in ts])
    return {"courses": total, "terms": [t["name"] for t in ts]}


def _store(conn, co: dict, term: dict) -> None:
    lect = ", ".join(
        f"{(l.get('identityLibDto') or {}).get('firstName', '')} {(l.get('identityLibDto') or {}).get('lastName', '')}".strip()
        for l in co.get("lectureships") or [])
    hours = next((x.get("value") for x in co.get("courseNormConfigs") or [] if x.get("key") == "SST"), None)
    ctype = (co.get("courseTypeDto") or {}).get("key")
    conn.execute(
        "INSERT INTO catalogue_courses(source, ext_id, term, title, title_en, ctype, lecturers, hours, data, synced_at) "
        "VALUES('tum',?,?,?,?,?,?,?,?,?) ON CONFLICT(source, ext_id) DO UPDATE SET term=excluded.term, title=excluded.title, "
        "title_en=excluded.title_en, ctype=excluded.ctype, lecturers=excluded.lecturers, hours=excluded.hours, data=excluded.data, synced_at=excluded.synced_at",
        (str(co["id"]), term["name"], _lang(co.get("courseTitle"), "de"), _lang(co.get("courseTitle"), "en"), ctype, lect, hours,
         jdumps({"registration": _lang(co.get("registrationInfo")), "number": (co.get("courseNumber") or {}).get("courseNumber")}),
         now_iso()))


def search(db: Database, terms: list[str], limit: int = 25, types=("VO", "VI", "VU", "SE", "UE")) -> list[dict]:
    ensure_tables(db)
    words, parts = [], []
    for t in terms:
        ws = re.findall(r"[\wäöüß]{3,}", t.lower())
        if not ws:
            continue
        words += [w for w in ws if len(w) >= 4]
        # single word: prefix match ("Quantenmechanik" → "Quantenmechanik 2"); several words: all must occur
        parts.append(f'"{ws[0]}"*' if len(ws) == 1 else "(" + " AND ".join(f'"{w}"*' for w in ws) + ")")
    if not parts:
        return []
    q = " OR ".join(dict.fromkeys(parts))
    rows = db.q("SELECT c.*, bm25(catalogue_fts) AS rank FROM catalogue_fts f JOIN catalogue_courses c ON c.id=f.rowid "
                "WHERE catalogue_fts MATCH ? ORDER BY rank LIMIT 200", (q,))
    out = []
    for r in rows:
        if types and r["ctype"] not in types:
            continue
        text = (r["title"] + " " + (r["title_en"] or "")).lower()
        r["hits"] = sum(1 for w in set(words) if w in text)
        out.append(r)
    out.sort(key=lambda r: (-r["hits"], r["rank"]))
    seen, uniq = set(), []
    for r in out:
        k = (r["title"].strip().lower(), r["ctype"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    return uniq[:limit]


async def detail(ext_id: str) -> dict:
    async with _client() as c:
        d = await _get(c, f"/slc.tm.cp/student/courses/{ext_id}")
    res = (d.get("resource") or [{}])[0].get("content", {}).get("cpCourseDetailDto", {})
    co = res.get("cpCourseDto", {})
    desc = res.get("cpCourseDescriptionDto", {}) or {}
    add = desc.get("additionalInformation") or {}
    urls = []
    for g in add.get("cpCourseUrlGroupDtos") or []:
        for u in g.get("courseUrlDtoList") or []:
            if u.get("url"):
                urls.append(u["url"])
    lang_list = [(_lang(x.get("name") if isinstance(x, dict) else None)) for x in (co.get("courseLanguageDtos") or [])]
    return {
        "content": _lang(desc.get("courseContent")),
        "objectives": _lang(desc.get("courseObjective")),
        "prerequisites": _lang(desc.get("previousKnowledge")),
        "literature": _lang(add.get("recommendedLiterature")),
        "teaching_method": _lang(desc.get("teachingMethod")),
        "department": _lang((co.get("organisationResponsibleDto") or {}).get("name")),
        "urls": urls,
        "languages": [l for l in lang_list if l],
    }


def public_url(ext_id: str) -> str:
    return PUBLIC_COURSE_URL.format(id=ext_id)
