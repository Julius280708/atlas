"""University courses and academic material — Munich and Bavaria first.

Pipeline
  1. Candidate discovery
     * site-restricted web search on official domains (tum.de, lmu.de, hm.edu,
       unibw.de, TUM.live, other Bavarian universities), German and English terms;
     * the OPEN vhb catalogue (free courses of all Bavarian universities), parsed
       from its structured course pages.
  2. Every candidate page (HTML or PDF) is fetched. Pages that fail to load are dropped.
  3. Fields (course title, lecturer, department, semester, materials) are extracted
     by the local model from the fetched page text only; anything not stated on
     the page stays empty.
  4. Access type is decided by deterministic rules on the URL and page text
     first (module handbooks, Moodle, login pages → enrolment; public PDFs →
     open material; OPEN vhb → free with registration; TUM.live without login →
     public recording), with the model's reading as a secondary signal.
"""
from __future__ import annotations

import asyncio
import re
from urllib.parse import urljoin, urlparse

from ..textutil import clip, concept_key
from . import moocs, tumonline
from .http import FetchError, fetch
from .pages import fetch_page
from .search import domain_of, web_search

INSTITUTIONS = [
    # (domain suffix, display name, tier)
    ("tum.de", "Technical University of Munich (TUM)", 1),
    ("live.rbg.tum.de", "Technical University of Munich (TUM) — TUM.live", 1),
    ("lmu.de", "Ludwig-Maximilians-Universität München (LMU)", 1),
    ("uni-muenchen.de", "Ludwig-Maximilians-Universität München (LMU)", 1),
    ("hm.edu", "Hochschule München (HM)", 2),
    ("unibw.de", "Universität der Bundeswehr München", 2),
    ("open.vhb.org", "Virtuelle Hochschule Bayern (OPEN vhb)", 2),
    ("vhb.org", "Virtuelle Hochschule Bayern (vhb)", 2),
    ("fau.de", "Friedrich-Alexander-Universität Erlangen-Nürnberg", 3),
    ("uni-wuerzburg.de", "Universität Würzburg", 3),
    ("uni-regensburg.de", "Universität Regensburg", 3),
    ("uni-augsburg.de", "Universität Augsburg", 3),
    ("uni-bayreuth.de", "Universität Bayreuth", 3),
    ("uni-passau.de", "Universität Passau", 3),
    ("mpg.de", "Max Planck Society (Munich-area institutes)", 3),
    ("lrz.de", "Leibniz Supercomputing Centre (LRZ)", 3),
]

ACCESS_LABEL = {
    "open": "Open educational material",
    "public_lecture": "Public lecture / recording",
    "mooc": "MOOC",
    "registration": "Free, registration required",
    "enrolment": "University course — enrolment required",
    "unknown": "Access unclear",
}

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "item_type": {"type": "string", "enum": [
            "course_page", "module_description", "lecture_recording", "lecture_notes", "exercise_sheet", "slides",
            "reading_list", "public_lecture_event", "mooc", "research_group_page", "news", "other"]},
        "course_title": {"type": "string"},
        "lecturer": {"type": "string"},
        "department": {"type": "string"},
        "semester": {"type": "string"},
        "summary": {"type": "string"},
        "materials": {"type": "array", "items": {"type": "string"}},
        "registration_statement": {"type": "string"},
        "level": {"type": "string", "enum": ["foundation", "intermediate", "advanced", "unknown"]},
    },
    "required": ["relevant", "item_type", "course_title", "lecturer", "department", "semester", "summary", "materials",
                 "registration_statement", "level"],
}


def institution_for(url: str) -> tuple[str, int] | None:
    host = domain_of(url)
    best = None
    for suffix, name, tier in INSTITUTIONS:
        if host == suffix or host.endswith("." + suffix):
            if best is None or len(suffix) > len(best[0]):
                best = (suffix, name, tier)
    return (best[1], best[2]) if best else None


def access_rules(url: str, page: dict) -> tuple[str | None, str]:
    """Deterministic access classification. Returns (access, reason) or (None, '') if undecided."""
    u = url.lower()
    host = domain_of(url)
    text = (page.get("text") or "")[:6000].lower()
    final = (page.get("url") or url).lower()
    if any(k in final for k in ("login", "shibboleth", "/idp/", "sso.")) and final != u:
        return "enrolment", "The page redirects to a university login."
    if "wbmodhb" in u or "modulhandbuch" in u or "wbshowmhb" in u:
        return "enrolment", "TUMonline module description: part of a degree programme, attendance requires enrolment."
    if host.startswith("moodle") or "moodle" in host or host.startswith("ilias") or "/ilias" in u:
        return "enrolment", "Hosted on a university learning platform that requires a student account."
    if host == "open.vhb.org":
        return "registration", "OPEN vhb course: free and open to everyone, with a free OPEN vhb account."
    if host == "live.rbg.tum.de":
        if "/login" in final or "sign in" in text[:400]:
            return "enrolment", "TUM.live recording restricted to TUM students."
        return "public_lecture", "Public TUM.live lecture recording."
    if page.get("kind") == "pdf":
        return "open", "Publicly downloadable document on the official university website."
    if any(k in text for k in ("ringvorlesung", "öffentliche vorlesung", "public lecture", "eintritt frei", "für alle interessierten")):
        return "public_lecture", "The page describes a public lecture open to all."
    if any(k in u for k in ("edx.org", "coursera.org", "iversity", "/mooc")):
        return "mooc", "Massive open online course."
    if "studierende" in text and ("anmeldung über tumonline" in text or "anmeldung in lsf" in text or "einschreibung" in text):
        return "enrolment", "The page states registration through the university system (students only)."
    return None, ""


def item_to_kind(item_type: str) -> str:
    return {
        "lecture_recording": "video", "lecture_notes": "lecture", "exercise_sheet": "lecture", "slides": "lecture",
        "reading_list": "lecture", "public_lecture_event": "course", "mooc": "course", "module_description": "course",
        "course_page": "course",
    }.get(item_type, "website")


async def search_candidates(terms_de: list[str], terms_en: list[str], include_tier3: bool = True) -> list[dict]:
    """Site-restricted searches on official domains. Few, well-chosen queries (engines throttle)."""
    main_de = terms_de[0] if terms_de else (terms_en[0] if terms_en else "")
    main_en = terms_en[0] if terms_en else main_de
    queries = [
        f"site:tum.de {main_de} Vorlesung",
        f"site:lmu.de {main_de} Vorlesung",
        f"site:tum.de {main_de} Skript",
        f"site:lmu.de {main_de} Skript OR Vorlesungsunterlagen",
        f"site:live.rbg.tum.de {main_de}",
        f"site:hm.edu {main_de}",
        f"site:unibw.de {main_de} Vorlesung",
        f"site:open.vhb.org {main_de}",
        f"site:tum.de {main_en} lecture",
        f"site:lmu.de {main_de} Ringvorlesung OR öffentlicher Vortrag",
    ]
    if include_tier3:
        queries.append(f"(site:fau.de OR site:uni-regensburg.de OR site:uni-wuerzburg.de OR site:uni-augsburg.de) {main_de} Vorlesungsskript")
    if len(terms_de) > 1:
        queries.append(f"site:tum.de OR site:lmu.de {terms_de[1]} Vorlesung")
    found: dict[str, dict] = {}
    for q in queries:
        for r in await web_search(q, 8):
            inst = institution_for(r["url"])
            if not inst:
                continue
            if r["url"] not in found:
                found[r["url"]] = {**r, "institution": inst[0], "tier": inst[1], "query": q}
    return list(found.values())


async def vhb_catalogue() -> list[dict]:
    """Courses listed on the OPEN vhb start page, each parsed from its detail page."""
    try:
        r = await fetch("https://open.vhb.org/", ttl=7 * 86400, browser=True)
    except FetchError:
        return []
    ids = sorted(set(re.findall(r"detailpage\.php\?id=(\d+)", r["text"])), key=int)
    sem = asyncio.Semaphore(4)

    async def one(i: str) -> dict | None:
        async with sem:
            url = f"https://open.vhb.org/blocks/occoursemetaselect/detailpage.php?id={i}"
            try:
                p = await fetch(url, ttl=14 * 86400, browser=True)
            except FetchError:
                return None
            if p["status"] >= 400:
                return None
            return parse_vhb(p["text"], url)

    return [c for c in await asyncio.gather(*(one(i) for i in ids)) if c]


def parse_vhb(html: str, url: str) -> dict | None:
    def field(label: str) -> str:
        m = re.search(re.escape(label) + r"\s*:?\s*(?:</[^>]+>\s*)*(?:<[^>]+>\s*)*([^<]{2,200})", html)
        return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""

    t = re.search(r"<title>(.*?)</title>", html, re.S)
    title = re.sub(r"\s*\|\s*open\.vhb\.org\s*$", "", t.group(1)).strip() if t else ""
    if not title:
        return None
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    m = re.search(r"Was erwartet Sie in diesem Kurs\?(.{20,1200}?)(?:Hier geht|Kursportrait|Lernziele|$)", text)
    desc = m.group(1).strip() if m else ""

    def grab(label: str) -> str:
        mm = re.search(re.escape(label) + r":\s*(.+?)(?=\s(?:Angeboten von|Anbietende Hochschule|Kurssprache|Wissensgebiet|Kostenfrei|Durchschnittliche Bearbeitungszeit|Einschreiben|Bildnachweis):?|$)", text)
        return mm.group(1).strip()[:200] if mm else ""

    return {
        "title": title, "url": url, "lecturer": grab("Angeboten von"), "university": grab("Anbietende Hochschule"),
        "language": grab("Kurssprache"), "field": grab("Wissensgebiet"), "workload": grab("Durchschnittliche Bearbeitungszeit"),
        "free": "Kostenfrei" in text, "description": desc,
    }


async def extract(llm, url: str, page: dict, topic: str, language: str) -> dict | None:
    text = page.get("text") or ""
    if len(text) < 200:
        return None
    out = await llm.chat_json("research", [
        {"role": "system", "content": "You extract facts about university teaching material from a web page. Use ONLY "
         "information stated in the page text. If a field is not stated, return an empty string — never guess "
         "lecturer names, semesters or departments. relevant=true only if the page is substantially about the topic "
         "(not a passing mention)."},
        {"role": "user", "content": f"Topic: {topic}\nURL: {url}\nPage title: {page.get('title', '')}\n\n"
         f"Page text (truncated):\n\"\"\"\n{clip(text, 6000)}\n\"\"\"\n\n"
         "summary: 1–2 sentences describing what this course/material covers, in "
         f"{'German' if language == 'de' else 'English'}. materials: kinds of material available "
         "(e.g. 'lecture notes (PDF)', 'exercise sheets', 'video recordings'). registration_statement: quote what the "
         "page says about registration/enrolment/access, or empty."},
    ], EXTRACT_SCHEMA, priority="low")
    return out


def _lecturer_on_page(lecturer: str, text: str) -> str:
    """Keep a lecturer name only if (part of) it literally appears in the page text."""
    if not lecturer:
        return ""
    surname_parts = [p for p in re.split(r"[\s,.]+", lecturer) if len(p) > 3 and p[0].isupper()]
    return lecturer if any(p in text for p in surname_parts) else ""


SELECT_SCHEMA = {"type": "object", "properties": {"numbers": {"type": "array", "items": {"type": "integer"}, "maxItems": 8}},
                 "required": ["numbers"]}


async def select_relevant(llm, topic: str, titles: list[str], k: int = 6) -> list[int]:
    if not titles:
        return []
    listing = "\n".join(f"{i}. {t}" for i, t in enumerate(titles))
    out = await llm.chat_json("research", [
        {"role": "system", "content": "Select the items that directly teach the topic (not merely mention a related field). "
         "Return their numbers, most relevant first; an empty list if none fit."},
        {"role": "user", "content": f"Topic: {topic}\nItems:\n{listing}\nReturn at most {k} numbers."},
    ], SELECT_SCHEMA, priority="low")
    return [n for n in out.get("numbers", []) if 0 <= n < len(titles)][:k]


async def tum_catalogue_courses(db, llm, topic: str, terms_de: list[str], terms_en: list[str], progress=None) -> list[dict]:
    """Official TUM courses from the synced TUMonline catalogue, enriched with public course details."""
    tumonline.ensure_tables(db)
    if not db.scalar("SELECT count(*) FROM catalogue_courses WHERE source='tum'"):
        # The catalogue syncs in the background at startup; nothing to search yet.
        if progress:
            progress("Das TUM-Vorlesungsverzeichnis wird noch geladen – TUM-Kurse erscheinen bei der nächsten Suche")
        return []
    cands = tumonline.search(db, terms_de + terms_en, limit=25)
    if not cands:
        return []
    labels = [f"{c['title']}" + (f" / {c['title_en']}" if c.get("title_en") and c["title_en"] != c["title"] else "")
              + f" [{tumonline.TEACHING_TYPES.get(c['ctype'], c['ctype'])}]" for c in cands]
    picks = await select_relevant(llm, topic, labels, 5)
    out = []
    for i in picks:
        c = cands[i]
        try:
            d = await tumonline.detail(c["ext_id"])
        except Exception:  # noqa: BLE001
            d = {}
        materials = []
        if any("moodle" in u for u in d.get("urls", [])):
            materials.append("Moodle course (TUM login)")
        if any("live.rbg.tum.de" in u for u in d.get("urls", [])):
            materials.append("TUM.live recordings")
        out.append({
            "kind": "course",
            "title": c["title"].strip(),
            "url": tumonline.public_url(c["ext_id"]),
            "institution": "Technical University of Munich (TUM)",
            "description": clip(d.get("content") or "", 900),
            "access": "enrolment",
            "language": None,
            "source": "tumonline",
            "metadata": {
                "lecturer": c.get("lecturers") or None, "department": d.get("department") or None,
                "semester": c.get("term"), "course_type": tumonline.TEACHING_TYPES.get(c["ctype"], c["ctype"]),
                "hours_per_week": c.get("hours"), "objectives": d.get("objectives") or None,
                "prerequisites": d.get("prerequisites") or None, "reading_list": d.get("literature") or None,
                "materials": materials, "links": d.get("urls", [])[:5], "title_en": c.get("title_en"),
                "access_label": "University course — enrolment required",
                "access_reason": "Regular TUM course listed in TUMonline. Attendance and course materials require TUM "
                                 "enrolment; the description and reading list are public.",
                "tier": 1, "item_type": "course_page",
            },
            "verification": {"method": "TUMonline course catalogue (official REST API)", "source": "campus.tum.de"},
        })
    return out


async def mooc_courses(llm, topic: str) -> list[dict]:
    cat = await moocs.catalogue()
    picks = await select_relevant(llm, topic, [f"{c['title']} ({c['platform']})" for c in cat], 4)
    out = []
    for i in picks:
        c = cat[i]
        page = await fetch_page(c["url"], limit=4000)
        if not page.get("ok"):
            continue
        out.append({"kind": "course", "title": page.get("title", "").split("|")[0].strip() or c["title"], "url": page.get("url") or c["url"],
                    "institution": c["institution"], "description": clip(page.get("description") or "", 600), "access": "mooc",
                    "source": "mooc", "accessed_at": page.get("fetched_at"),
                    "metadata": {"platform": c["platform"], "item_type": "mooc",
                                 "access_label": "MOOC — free to audit, optional paid certificate",
                                 "access_reason": f"Official {c['platform']} course; auditing is free with an account.", "tier": 1},
                    "verification": {"method": "official partner catalogue + page fetched", "source": c["platform"], "http_status": page.get("status")}})
    return out


async def find_courses(llm, topic: str, terms_de: list[str], terms_en: list[str], language: str = "de",
                       progress=None, max_pages: int = 14, db=None) -> list[dict]:
    structured: list[dict] = []
    if db is not None:
        if progress:
            progress("Durchsuche das TUM-Vorlesungsverzeichnis (TUMonline)")
        try:
            structured += await tum_catalogue_courses(db, llm, topic, terms_de, terms_en, progress)
        except Exception as e:  # noqa: BLE001
            if progress:
                progress(f"Suche im TUM-Vorlesungsverzeichnis fehlgeschlagen: {e}")
    if progress:
        progress("Prüfe offizielle MOOCs von LMU und TUM (Coursera, edX)")
    try:
        structured += await mooc_courses(llm, topic)
    except Exception:  # noqa: BLE001
        pass
    if progress:
        progress("Durchsuche Webseiten von TUM, LMU und weiteren Hochschulen")
    cands = await search_candidates(terms_de, terms_en)
    if progress:
        progress(f"Prüfe den OPEN-vhb-Katalog (bisher {len(cands)} Hochschulseiten gefunden)")
    vhb = await vhb_catalogue()
    words = {w for t in terms_de + terms_en for w in concept_key(t).split() if len(w) > 3}
    vhb_idx = await select_relevant(llm, topic, [f"{c['title']} — {c['field']}" for c in vhb], 3) if vhb else []
    vhb_hits = [vhb[i] for i in vhb_idx]

    # prefer tier-1 (TUM/LMU), PDFs/course pages over news
    def prio(c):
        u = c["url"].lower()
        score = {1: 0, 2: 1, 3: 2}[c["tier"]]
        if any(k in u for k in ("news", "presse", "aktuelles", "stellen", "jobs")):
            score += 3
        if u.endswith(".pdf") or "wbmodhb" in u or "live.rbg" in u:
            score -= 0.5
        return score

    cands.sort(key=prio)
    cands = cands[:max_pages]
    results: list[dict] = []
    for i, c in enumerate(cands):
        if progress:
            progress(f"Lese {domain_of(c['url'])} ({i + 1}/{len(cands)})")
        page = await fetch_page(c["url"], limit=12000)
        if not page.get("ok"):
            continue
        text = page.get("text") or ""
        low = text.lower()
        if words and not any(w in low for w in words):
            continue  # cheap relevance pre-filter before using the model
        info = await extract(llm, c["url"], page, topic, language)
        if not info or not info.get("relevant"):
            continue
        rule_access, reason = access_rules(c["url"], page)
        access = rule_access
        if access is None:
            reg = (info.get("registration_statement") or "").lower()
            if info["item_type"] in ("lecture_notes", "exercise_sheet", "slides", "reading_list"):
                access, reason = "open", "Material is publicly accessible on the official website."
            elif info["item_type"] == "public_lecture_event":
                access, reason = "public_lecture", "Public event listed by the university."
            elif any(k in reg for k in ("tumonline", "lsf", "einschreib", "immatrikul", "enrol", "students only", "nur für studierende")):
                access, reason = "enrolment", f"Page states: “{clip(info['registration_statement'], 160)}”"
            elif info["item_type"] in ("course_page", "module_description"):
                access, reason = "enrolment", "Regular university course; attending and materials typically require enrolment."
            else:
                access, reason = "unknown", "The page does not state how the material can be accessed."
        lecturer = _lecturer_on_page(info.get("lecturer", ""), text)
        results.append({
            "kind": item_to_kind(info["item_type"]),
            "title": info.get("course_title") or page.get("title") or c["title"],
            "url": page.get("url") or c["url"],
            "institution": c["institution"],
            "description": info.get("summary") or c.get("snippet", ""),
            "difficulty": None if info.get("level") == "unknown" else info.get("level"),
            "access": access,
            "language": (page.get("lang") or "")[:2] or None,
            "source": "university",
            "accessed_at": page.get("fetched_at"),
            "metadata": {
                "lecturer": lecturer or None, "department": info.get("department") or None,
                "semester": info.get("semester") or None, "materials": info.get("materials") or [],
                "item_type": info["item_type"], "access_label": ACCESS_LABEL.get(access, access), "access_reason": reason,
                "registration": info.get("registration_statement") or None, "tier": c["tier"],
                "found_via": c.get("engine"),
            },
            "verification": {"method": "page fetched and read", "http_status": page.get("status"),
                             "source": domain_of(page.get("url") or c["url"])},
        })
    for v in vhb_hits[:4]:
        results.append({
            "kind": "course", "title": v["title"], "url": v["url"],
            "institution": f"{v['university']} via OPEN vhb" if v["university"] else "OPEN vhb",
            "description": v["description"][:600], "access": "registration", "source": "vhb",
            "language": "de" if v["language"].lower().startswith("deutsch") else ("en" if v["language"] else None),
            "metadata": {"lecturer": v["lecturer"] or None, "department": v["field"] or None, "workload": v["workload"],
                         "item_type": "mooc", "access_label": "Free online course, open to everyone (free OPEN vhb account)",
                         "access_reason": "OPEN vhb courses are non-curricular and free for all; enrolment needs a free account.",
                         "free": v["free"], "tier": 2},
            "verification": {"method": "OPEN vhb course page parsed", "source": "open.vhb.org"},
        })
    return structured + results
