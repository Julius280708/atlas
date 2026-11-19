"""Research 2.0 — the best learning resources for a subject, beyond academic literature.

Categories and where they come from (German and English searches for every category):
  B  University courses and lectures
       TUM course catalogue (local copy of TUMonline), official pages of TUM, LMU, HM and other universities
       (course pages, lecture notes, exercise sheets, reading lists, TUM.live recordings — page fetched and
       read), MIT OpenCourseWare (complete course packages: syllabus, notes, problem sets), and lecture-note
       pages of ETH Zürich, Cambridge, Oxford, Stanford and Harvard found by site-restricted search.
  C  Complete online courses
       MITx (MIT Learn API), official LMU/TUM MOOCs (Coursera, edX), OPEN vhb (free courses of Bavarian
       universities).
  D  Educational videos and lecture series
       YouTube (playlists and long videos, existence confirmed via oEmbed), German and English queries.
  E  Additional learning material
       PhET simulations, OpenStax open textbooks, MIT OCW problem sets and other interactive material.
(A — academic literature — is searched only in the LMU and BSB catalogues; see report.py / institutions.py.)

Evaluation: every resource is judged on named criteria with categorical values (relevance, quality, depth,
teaching quality, difficulty, completeness, practical value) by the local model from the resource's own
metadata and description; accessibility and language come from the metadata itself. The ranking is an
ordinal ordering over these categories (RANK_ORDER) — no invented numeric scores.
"""
from __future__ import annotations

import asyncio
import re
from urllib.parse import urlparse

from ..textutil import clip
from . import books, interactive, mitlearn, tumonline, universities, youtube
from .pages import fetch_page
from .search import web_search

CATEGORY_DE = {"lectures": "Universitäre Vorlesungen", "online_courses": "Vollständige Online-Kurse",
               "videos": "Lehrvideos und Videoreihen", "extras": "Ergänzende Lernmaterialien"}

ACCESS_DE = {
    "open": "Frei zugänglich", "public_lecture": "Öffentlich zugänglich (Aufzeichnung / Vortrag)",
    "free_online": "Kostenlos online", "mooc": "Online-Kurs, offen für alle", "registration": "Kostenlos nach Registrierung",
    "enrolment": "Nur für eingeschriebene Studierende", "members": "Nur für Hochschulangehörige", "paid": "Kostenpflichtig",
    "library": "Über die Bibliothek", "unknown": "Zugang unklar",
}
ACCESS_RANK = {"open": 0, "free_online": 0, "public_lecture": 0, "mooc": 1, "registration": 1, "library": 2,
               "unknown": 3, "paid": 3, "enrolment": 4, "members": 4}

INTERNATIONAL = [
    ("ethz.ch", "ETH Zürich"), ("cam.ac.uk", "University of Cambridge"), ("ox.ac.uk", "University of Oxford"),
    ("stanford.edu", "Stanford University"), ("harvard.edu", "Harvard University"), ("mit.edu", "MIT"),
]

LEVEL3 = ["hoch", "mittel", "gering"]
CRITERIA = {
    "relevance": LEVEL3, "quality": LEVEL3, "depth": ["umfassend", "solide", "oberflaechlich"],
    "teaching": LEVEL3, "difficulty": ["foundation", "intermediate", "advanced"],
    "completeness": ["vollstaendig", "teilweise", "einzeln"], "practical": LEVEL3,
    # how the resource covers the topic: dedicated to it / a broader course with a unit on it / only in passing
    "coverage": ["direkt", "umfasst", "randlich"],
}
CRITERIA_DE = {"relevance": "Relevanz", "quality": "Qualität", "depth": "Tiefe", "teaching": "Lehrqualität",
               "difficulty": "Schwierigkeit", "completeness": "Vollständigkeit", "practical": "Praktischer Nutzen",
               "coverage": "Themenabdeckung",
               "access": "Zugänglichkeit", "language": "Sprache"}
VALUE_DE = {"hoch": "hoch", "mittel": "mittel", "gering": "gering", "umfassend": "umfassend", "solide": "solide",
            "oberflaechlich": "oberflächlich", "vollstaendig": "vollständiger Kurs", "teilweise": "Teil eines Kurses",
            "einzeln": "Einzelne Einheit", "foundation": "Einsteiger", "intermediate": "Mittelstufe", "advanced": "Fortgeschritten",
            "direkt": "eigens zum Thema", "umfasst": "Teil eines umfassenderen Kurses", "randlich": "nur am Rande"}
RANK_ORDER = "Relevanz › Themenabdeckung › Qualität › Lehrqualität › Vollständigkeit › Zugänglichkeit"

# evidence that a book teaches its subject (not merely has the word in its title): catalogue form heading
# "Lehrbuch" or a textbook-type title
TEXTBOOK = re.compile(r"\b(lehrbuch|einführung|einfuehrung|grundlagen|grundkurs|grundriss|kompendium|handbuch|"
                      r"introduction|introductory|principles|textbook|fundamentals|foundations|lectures on|vorlesungen über|"
                      r"theorie der|theory of|course in|a first course)\b", re.I)


def teaches_evidence(r: dict) -> bool:
    if NOT_PRIMARY.search(r.get("title") or ""):
        return False
    return bool(TEXTBOOK.search(r.get("title") or "") or re.search(r"Schlagwörter:[^\n]*\bLehrbuch\b", r.get("description") or ""))


def topic_evidence(r: dict, terms: list[str]) -> str | None:
    """The sentence of a resource's own title/description/topics that names the topic, or None. A fact the evaluator
    is shown (and the ranking uses), instead of letting the model guess from a title."""
    meta = r.get("metadata") or {}
    text = " ".join(str(x) for x in [r.get("title"), r.get("description"), ", ".join(meta.get("topics") or [])] if x)
    stems = {w.lower()[:7] for t in terms for w in re.findall(r"[\wÄÖÜäöüß]{5,}", t)}
    if not stems:
        return None
    for sent in re.split(r"(?<=[.!?;])\s+|\n", text):
        low = sent.lower()
        if any(st in low for st in stems):
            return clip(sent.strip(), 200)
    return None


# ---------------------------------------------------------------------------- gathering
def _inst_for(url: str) -> str | None:
    host = urlparse(url).netloc.lower()
    for dom, name in INTERNATIONAL:
        if host == dom or host.endswith("." + dom):
            return name
    return None


async def international_lecture_notes(terms_en: list[str], limit: int = 6) -> list[dict]:
    """Lecture notes / course pages of leading international universities (site-restricted search, page fetched)."""
    term = terms_en[0] if terms_en else ""
    if not term:
        return []
    queries = [f'(site:ethz.ch OR site:cam.ac.uk OR site:ox.ac.uk) "{term}" lecture notes',
               f'(site:stanford.edu OR site:harvard.edu) "{term}" course lecture notes']
    out, seen = [], set()
    for q in queries:
        try:
            hits = await web_search(q, 8)
        except Exception:  # noqa: BLE001 - search engines throttle; the other categories still work
            hits = []
        for h in hits:
            inst = _inst_for(h["url"])
            if not inst or h["url"] in seen:
                continue
            seen.add(h["url"])
            page = await fetch_page(h["url"], limit=8000)
            if not page.get("ok"):
                continue
            text = (page.get("text") or "").lower()
            if term.lower().split()[0] not in text:
                continue
            is_pdf = h["url"].lower().endswith(".pdf") or page.get("kind") == "pdf"
            out.append({"category": "lectures", "kind": "lecture", "title": page.get("title") or h["title"], "url": page.get("url") or h["url"],
                        "institution": inst, "description": clip(h.get("snippet") or page.get("description") or text[:400], 500),
                        "access": "open" if is_pdf or "lecture notes" in text[:3000] else "unknown",
                        "language": "en", "source": "university_web",
                        "metadata": {"item_type": "lecture_notes" if is_pdf else "course_page"},
                        "verification": {"method": "Seite abgerufen und gelesen", "source": urlparse(h["url"]).netloc}})
            if len(out) >= limit:
                return out
    return out


OYC = "https://oyc.yale.edu"


async def open_yale_courses(db, terms: list[str], limit: int = 4) -> list[dict]:
    """Open Yale Courses: ~40 complete, free lecture series with syllabus, transcripts and (for many) problem sets.
    The catalogue and each course description are fetched once and cached for 30 days (polite: one request per
    second, robots.txt permits /courses and course pages)."""
    import json
    import time
    from .http import fetch
    cache = db.get_setting("oyc.catalogue") if db is not None else None
    if not cache or time.time() - cache.get("at", 0) > 30 * 86400:
        r = await fetch(f"{OYC}/courses", timeout=20)
        if r is None or r.status_code != 200:
            raise RuntimeError("Open Yale Courses nicht erreichbar")
        rows = re.findall(r'<a href="(/[a-z\-]+/[a-z0-9\-]+)"[^>]*>([^<]{5,140})</a>', r.text)
        courses: dict[str, dict] = {}
        for path, text in rows:
            c = courses.setdefault(path, {"path": path, "code": None, "title": None})
            if re.fullmatch(r"[A-Z]{2,5} \d{2,3}[a-z]?", text.strip()):
                c["code"] = text.strip()
            else:
                c["title"] = text.strip()
        courses = {k: v for k, v in courses.items() if v["title"] and v["code"]}
        for c in courses.values():
            await asyncio.sleep(1.0)
            pg = await fetch(OYC + c["path"], timeout=20)
            if pg is not None and pg.status_code == 200:
                m = re.search(r'<meta name="description" content="([^"]{20,})"', pg.text) or \
                    re.search(r'(?s)field--name-body[^>]*>(.*?)</div>', pg.text)
                c["description"] = clip(re.sub(r"<[^>]+>|\s+", " ", m.group(1)).strip(), 900) if m else ""
                c["problem_sets"] = "problem set" in pg.text.lower() or "problem-set" in pg.text.lower()
        cache = {"at": time.time(), "courses": list(courses.values())}
        if db is not None:
            db.set_setting("oyc.catalogue", cache)
    stems = {w.lower()[:7] for t in terms for w in re.findall(r"[\wÄÖÜäöüß]{5,}", t)}
    out = []
    for c in cache["courses"]:
        text = f"{c['title']} {c.get('description') or ''}".lower()
        hits = sum(1 for st in stems if st in text)
        if hits:
            out.append((hits, c))
    out.sort(key=lambda x: -x[0])
    return [{"kind": "course", "title": c["title"], "url": OYC + c["path"], "institution": "Yale University (Open Yale Courses)",
             "description": c.get("description") or "", "access": "open", "language": "en", "source": "open_yale",
             "metadata": {"item_type": "lecture_series", "course_number": c["code"], "platform": "Open Yale Courses",
                          "problem_sets": c.get("problem_sets")},
             "verification": {"method": "Kurskatalog und Kursseite von Open Yale Courses abgerufen", "source": "oyc.yale.edu"}}
            for _, c in out[:limit]]


async def gather(db, llm, topic: str, terms_de: list[str], terms_en: list[str], progress,
                 broader_de: list[str] | None = None, broader_en: list[str] | None = None) -> dict[str, list[dict]]:
    """Search every category in German and English. A failing source never stops the others. Courses are also
    searched under the broader names the subject is taught under (broader_de/broader_en)."""
    broader_de, broader_en = broader_de or [], broader_en or []
    course_de = list(dict.fromkeys(terms_de + broader_de))[:4]
    course_en = list(dict.fromkeys(terms_en + broader_en))[:4]
    found: dict[str, list[dict]] = {k: [] for k in CATEGORY_DE}
    status: dict[str, str] = {}

    def add(cat: str, items: list[dict]):
        for it in items:
            it["category"] = cat
            found[cat].append(it)

    # B/C: university courses, lecture material, MOOCs (TUM catalogue, TUM/LMU/HM pages, OPEN vhb, LMU/TUM MOOCs)
    progress("Suche Vorlesungen und Kurse an TUM, LMU, HM und weiteren Hochschulen")
    try:
        uni = await universities.find_courses(llm, topic, course_de, course_en, "de", progress=lambda m: progress(m),
                                              max_pages=6, db=db)
        status["Hochschulen in Bayern (TUM, LMU, HM, OPEN vhb)"] = f"{len(uni)} Treffer"
    except Exception as e:  # noqa: BLE001
        uni = []
        status["Hochschulen in Bayern (TUM, LMU, HM, OPEN vhb)"] = f"nicht erreichbar ({type(e).__name__})"
    for u in uni:
        it = (u.get("metadata") or {}).get("item_type")
        cat = "online_courses" if it == "mooc" or u.get("access") in ("mooc", "registration") else "lectures"
        add(cat, [u])

    # MIT OpenCourseWare / MITx
    progress("Suche bei MIT OpenCourseWare und MITx")
    mit = []
    for q in dict.fromkeys(terms_en[:2] + broader_en[:2]):
        mit += await mitlearn.search(q, limit=6)
    seen = set()
    for m in mit:
        if m["url"] in seen:
            continue
        seen.add(m["url"])
        ocw = (m.get("platform") or "").lower().startswith("mit opencourseware") or "ocw.mit.edu" in m["url"]
        add("lectures" if ocw else "online_courses", [{
            "kind": "course", "title": m["title"], "url": m["url"], "institution": "Massachusetts Institute of Technology (MIT)",
            "description": m.get("description"), "access": "open" if ocw else ("free_online" if m.get("free") else "paid"),
            "language": "en", "source": "mit_learn",
            "metadata": {"platform": m.get("platform"), "semester": m.get("semester"), "topics": m.get("topics"),
                         "item_type": "ocw_course" if ocw else "mooc", "course_number": m.get("course_number")},
            "verification": {"method": "MIT Learn API", "source": "api.learn.mit.edu"}}])
    status["MIT OpenCourseWare / MITx"] = f"{len(seen)} Treffer"

    # international lecture notes (ETH, Cambridge, Oxford, Stanford, Harvard)
    progress("Suche Vorlesungsskripte internationaler Universitäten (ETH, Cambridge, Oxford, Stanford, Harvard)")
    intl = await international_lecture_notes(terms_en)
    add("lectures", intl)
    status["Internationale Universitäten (ETH, Cambridge, Oxford, Stanford, Harvard)"] = f"{len(intl)} Treffer"

    # Open Yale Courses: complete recorded lecture series (economics, history, philosophy, political science …)
    progress("Suche vollständige Vorlesungsreihen bei Open Yale Courses")
    try:
        oyc = await open_yale_courses(db, course_en + course_de)
        status["Open Yale Courses"] = f"{len(oyc)} Treffer"
    except Exception as e:  # noqa: BLE001
        oyc = []
        status["Open Yale Courses"] = f"nicht erreichbar ({type(e).__name__})"
    add("lectures", oyc)

    # D: videos — German and English
    progress("Suche Vorlesungsaufzeichnungen und Lehrvideos (deutsch und englisch)")
    vids: list[dict] = []
    vq = [f"{terms_de[0]} Vorlesung" if terms_de else None, f"{terms_en[0]} lecture" if terms_en else None,
          f"{terms_en[0]} course" if terms_en else None,
          f"{broader_de[0]} Vorlesung" if broader_de else None, f"{broader_en[0]} lecture" if broader_en else None]
    for q in [q for q in vq if q]:
        try:
            vids += await youtube.search(q, "playlist", 6)
            vids += await youtube.search(q, "long", 6)
        except Exception:  # noqa: BLE001
            continue
    seen_v: set[str] = set()
    vids = [v for v in vids if not (v["id"] in seen_v or seen_v.add(v["id"]))][:24]
    verified = await youtube.verify(vids) if vids else []
    for v in verified:
        add("videos", [{
            "kind": v["kind"], "title": v["title"], "url": v["url"], "source": "youtube",
            "institution": v.get("channel"), "description": v.get("description"), "access": "free_online",
            "language": "de" if re.search(r"vorlesung|einführung|grundlagen|teil \d", (v["title"] or "").lower()) else None,
            "metadata": {"channel": v.get("channel"), "duration": v.get("duration"), "minutes": youtube.duration_minutes(v.get("duration")),
                         "videos": v.get("video_count"), "views": v.get("views"), "published": v.get("published")},
            "verification": v["verification"]}])
    status["YouTube"] = f"{len(verified)} geprüfte Videos/Playlists"

    # E: additional material — simulations, open textbooks
    progress("Suche Simulationen, offene Lehrbücher und Übungsmaterial")
    try:
        add("extras", await interactive.find_interactive(llm, topic, terms_en))
    except Exception:  # noqa: BLE001
        pass
    try:
        ox = await books.openstax_catalog()
        words = {w.lower() for t in terms_en for w in re.findall(r"[A-Za-z]{4,}", t)}
        for b in ox:
            if words and any(w in (b.get("title") or "").lower() for w in words):
                add("extras", [{"kind": "book", "title": b["title"], "access": "open", "source": "openstax", "language": "en",
                                "url": b.get("webview_rex_link") or f"https://openstax.org/details/books/{b.get('slug')}",
                                "institution": "OpenStax (Rice University)",
                                "description": "Offenes, peer-reviewtes Lehrbuch (CC BY), vollständig kostenlos online und als PDF.",
                                "metadata": {"item_type": "open_textbook", "pdf": b.get("high_resolution_pdf_url")},
                                "verification": {"method": "OpenStax-Katalog", "source": "openstax.org"}}])
    except Exception:  # noqa: BLE001
        pass
    status["Simulationen & offene Lehrbücher (PhET, OpenStax)"] = f"{len(found['extras'])} Treffer"
    found["_status"] = status          # type: ignore[assignment]
    return found


# ---------------------------------------------------------------------------- evaluation
def _rank_key(r: dict) -> tuple:
    """Ordinal key: relevance › coverage › (videos: completeness first — a complete lecture series before a single
    clip) › quality › teaching › completeness › access."""
    e = r.get("evaluation") or {}
    lv = {"hoch": 0, "mittel": 1, "gering": 2}
    comp = {"vollstaendig": 0, "teilweise": 1, "einzeln": 2}
    cov = {"direkt": 0, "umfasst": 1, "randlich": 2}
    c = comp.get(e.get("completeness"), 3)
    head = (lv.get(e.get("relevance"), 3), cov.get(e.get("coverage"), 1))
    if r.get("category") == "videos":
        return (*head, c, lv.get(e.get("quality"), 3), lv.get(e.get("teaching"), 3), ACCESS_RANK.get(r.get("access") or "unknown", 3))
    return (*head, lv.get(e.get("quality"), 3), lv.get(e.get("teaching"), 3), c, ACCESS_RANK.get(r.get("access") or "unknown", 3))


def base_title(t: str) -> str:
    t = t.lower()
    t = re.sub(r"[,.;:]?\s*(part|teil|band|bd\.?|vol\.?|volume|nr\.?)\s*[ivxlcdm\d]+\b.*$", "", t)
    t = re.sub(r"[.,;:]\s*\d+\s*$", "", t)
    return re.sub(r"\W+", " ", t).strip()[:80]


NOT_PRIMARY = re.compile(r"\b(proceedings|conference|tagungsband|tagung|kongress|symposium|journal|zeitschrift|"
                         r"jahrbuch|workshop|lecture notes in)\b", re.I)


def language_of(r: dict) -> str | None:
    lang = (r.get("language") or "").lower()[:2]
    if lang in ("de", "en"):
        return lang
    t = (r.get("title") or "") + " " + (r.get("description") or "")
    if re.search(r"\b(der|die|das|und|einführung|vorlesung|grundlagen)\b", t.lower()):
        return "de"
    if re.search(r"\b(the|and|introduction|lecture|course)\b", t.lower()):
        return "en"
    return None


async def evaluate(llm, items: list[dict], topic: str, chat_rows, terms: list[str] | None = None) -> None:
    """Categorical judgement per resource from its own metadata; accessibility/language from the metadata itself.
    The model is shown the sentence of the resource's own description that names the topic (or that none does)."""
    fields = ["n", "reason", "relevance", "coverage", "quality", "depth", "teaching", "difficulty", "completeness", "practical"]
    terms = [t for t in (terms or [topic]) if t]
    for r in items:
        r["topic_evidence"] = topic_evidence(r, terms)
    for start in range(0, len(items), 10):
        batch = items[start:start + 10]
        def line(i, r):
            meta = r.get("metadata") or {}
            desc = re.sub(r"\s+", " ", clip(r.get("description") or "", 260))      # one line per item
            ev = r.get("topic_evidence")
            ev_s = f" · Beleg zum Thema: „{re.sub(chr(10), ' ', ev)}“" if ev else " · KEIN Beleg zum Thema in Titel/Beschreibung"
            return (f"{i}. [{r['category']}/{r['kind']}] „{r['title']}“ — {r.get('institution') or ''}"
                    f"{' · ' + str(meta.get('duration')) if meta.get('duration') else ''}"
                    f"{' · ' + str(meta.get('videos')) + ' Videos' if meta.get('videos') else ''}"
                    f"{' · Übungsaufgaben vorhanden' if meta.get('problem_sets') else ''}: {desc}{ev_s}")
        listing = "\n".join(line(i, r) for i, r in enumerate(batch))
        msgs = [
            {"role": "system", "content": "Du bewertest Lernressourcen für jemanden, der ein Thema gründlich verstehen will. "
             "Urteile NUR aus den angegebenen Angaben; behaupte nichts, was dort nicht steht. relevance: behandelt die "
             "Ressource direkt das Thema (nicht nur ein Stichwort im Titel)? quality: akademische Vertrauenswürdigkeit "
             "(Universität, renommierte Lehrende, etablierter Verlag/Kanal). coverage: direkt = eigens diesem Thema "
             "gewidmet; umfasst = umfassenderer Kurs/umfassenderes Buch, das das Thema als eigenen Teil behandelt (z. B. "
             "eine Makroökonomik-Vorlesung für Geldpolitik); randlich = erwähnt es nur. Ohne Beleg zum Thema ist "
             "relevance höchstens mittel. depth: umfassend/solide/oberflaechlich. "
             "teaching: Eignung zum Lernen (strukturiert, erklärend). completeness: vollstaendig = ganzer Kurs/ganze Reihe, "
             "teilweise = Teil eines Kurses, einzeln = einzelnes Video/Dokument. practical: Übungen, Beispiele, Anwendungen. "
             "reason: ein deutscher Satz (höchstens 25 Wörter), was man mit dieser Ressource lernt."},
            {"role": "user", "content": f"Thema: {topic}\nRessourcen:\n{listing}"},
        ]
        by_n: dict[int, dict] = {}

        def take(rows):
            for x in rows:
                try:
                    n = int(str(x["n"]).strip(". "))
                except (ValueError, KeyError):
                    continue
                if 0 <= n < len(batch):
                    by_n.setdefault(n, x)
        take(await chat_rows(llm, "evaluator", msgs, fields, CRITERIA, schema=None, tolerant=True))
        missing = [i for i in range(len(batch)) if i not in by_n]
        if missing:                      # re-ask only for malformed rows; never guess a judgement
            sub = "\n".join(line(i, batch[i]) for i in missing)
            take(await chat_rows(llm, "evaluator", msgs[:-1] + [{"role": "user", "content": f"Thema: {topic}\nRessourcen:\n{sub}"}],
                                 fields, CRITERIA, schema=None, tolerant=True))
        for i, r in enumerate(batch):
            x = by_n.get(i)
            if x:
                r["evaluation"] = {k: x[k] for k in CRITERIA if x.get(k)}
                r["rationale"] = x["reason"]
            r["language"] = language_of(r)


def rank(found: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Keep resources judged at least moderately relevant; order by the ordinal criteria."""
    out = {}
    for cat, items in found.items():
        if cat.startswith("_"):
            continue
        for r in items:
            e = r.get("evaluation") or {}
            # a judgement of "hoch" needs the resource's own text to name the topic (or a broader course name)
            if e.get("relevance") == "hoch" and "topic_evidence" in r and not r["topic_evidence"]:
                e["relevance"] = "mittel"
                r["evaluation_note"] = "Relevanz auf „mittel“ gesetzt: Titel und Beschreibung nennen das Thema nicht."
        keep = [r for r in items if (r.get("evaluation") or {}).get("relevance") in ("hoch", "mittel")
                and (r.get("evaluation") or {}).get("coverage") != "randlich"]
        high = [r for r in keep if r["evaluation"]["relevance"] == "hoch"]
        if cat == "books" and len(high) >= 3:
            keep = high                  # weakly related catalogue hits ("Journal of polymer science") only as a fallback
        seen, uniq = set(), []
        # ties broken by open access (readable now) — never above a better-judged resource
        for r in sorted(keep, key=lambda r: (*_rank_key(r)[:-1], 0 if r.get("access") == "open" or r.get("_read") else 1, _rank_key(r)[-1])):
            # volumes of one multi-part work count once (seven parts of the same proceedings were listed separately)
            k = base_title(r["title"]) if cat == "books" else (r.get("url") or r["title"]).lower().rstrip("/")
            if k in seen:
                continue
            seen.add(k)
            uniq.append(r)
        out[cat] = uniq[:8]
    return out


def describe(r: dict) -> dict:
    """German presentation fields (original titles are never translated)."""
    e = r.get("evaluation") or {}
    return {
        "title": r["title"], "url": r.get("url"), "kind": r.get("kind"), "category": r.get("category"),
        "institution": r.get("institution"), "source": r.get("source"),
        "access": r.get("access") or "unknown", "access_label": ACCESS_DE.get(r.get("access") or "unknown", r.get("access")),
        "language": r.get("language"), "language_label": {"de": "Deutsch", "en": "Englisch"}.get(r.get("language") or "", "unbekannt"),
        "evaluation": {CRITERIA_DE[k]: VALUE_DE.get(v, v) for k, v in e.items()},
        "evaluation_raw": e, "rationale": r.get("rationale"), "topic_evidence": r.get("topic_evidence"),
        "evaluation_note": r.get("evaluation_note"),
        "duration": (r.get("metadata") or {}).get("duration"), "videos": (r.get("metadata") or {}).get("videos"),
        "detail": ", ".join(str(x) for x in [(r.get("metadata") or {}).get("semester"), (r.get("metadata") or {}).get("lecturer"),
                                             (r.get("metadata") or {}).get("platform")] if x) or None,
        "verification": (r.get("verification") or {}).get("method"),
    }
