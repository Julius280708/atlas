"""Entdecken — relevance-ranked subject recommendations, each verified against a real academic source.

Pipeline for a query (e.g. "Elektromagnetische Felder"):
  1. Expansion: canonical German name plus German and English search terms (Maxwell-Gleichungen,
     Electromagnetic field theory, …). Searches use both languages; everything shown is German.
  2. Candidates: the local model proposes subjects with an explicit relation to the query
     (Kernthema, Teilgebiet, Grundlage, Vertiefung, Anwendung, Nachbargebiet).
  3. Semantic similarity: cosine similarity of query and candidate embeddings (local embedding model).
  4. Judgement: the model rates each candidate on named criteria — direct topical relevance, conceptual
     relationship, academic relevance, learning value, difficulty — with a German reason. Categories,
     not invented numbers.
  5. Verification: every candidate is looked up in real sources — TUM course catalogue (local copy of
     TUMonline), MIT OpenCourseWare / MITx (MIT Learn API) and textbooks (Open Library). A candidate is
     shown only if a source's own title or topics contain the subject. Wikipedia is not used.
  6. Relevance category, decided by fixed rules from 3–5 (see classify()):
       sehr_hoch  — shown first
       hoch       — shown
       ergaenzend — optional section
     Loosely related or unverified candidates are not shown (kept in the diagnostics).

Daily discoveries (no query) use the same verification; relevance is then not query-based.
"""
from __future__ import annotations

import asyncio
import math
import random
import re
from datetime import date, timedelta

from ..db import Database, jdumps, jloads, now_iso
from ..research import mitlearn, tumonline
from ..research.http import MIN_INTERVAL, FetchError, fetch_json

MIN_INTERVAL.update({"api.learn.mit.edu": 0.5, "openlibrary.org": 0.5})
from ..textutil import topic_key
from .curriculum import CATEGORIES

RELATIONS = ["kernthema", "teilgebiet", "grundlage", "vertiefung", "anwendung", "nachbargebiet"]
RELATION_DE = {"kernthema": "Kernthema", "teilgebiet": "Teilgebiet", "grundlage": "Grundlage", "vertiefung": "Vertiefung",
               "anwendung": "Anwendung", "nachbargebiet": "Nachbargebiet"}
RELEVANCE_DE = {"sehr_hoch": "Sehr hohe Relevanz", "hoch": "Hohe Relevanz", "ergaenzend": "Ergänzendes Thema"}
# what kind of recommendation it is — shown as separate groups, each item with the reason it is in its group
GROUP_DE = {"direkt": "Direkte Treffer", "verwandt": "Fachlich verwandte Themen",
            "voraussetzung": "Sinnvolle Voraussetzungen", "ergaenzend": "Ergänzende Themen"}
GROUP_ORDER = {"direkt": 0, "verwandt": 1, "voraussetzung": 2, "ergaenzend": 3}

EXPAND_SCHEMA = {
    "type": "object",
    "properties": {
        "canonical_de": {"type": "string"},
        "canonical_en": {"type": "string"},
        "terms_de": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 4},
        "terms_en": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 4},
        "category": {"type": "string", "enum": CATEGORIES},
        # a whole discipline ("Philosophie", "Volkswirtschaftslehre") or one topic within it ("Geldpolitik")
        "breadth": {"type": "string", "enum": ["fach", "thema"]},
        # names of the field and its main branches, German and English — the domain a verifying source must belong to
        "field_terms": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
    },
    # breadth/field_terms required — when optional the model left them out
    "required": ["canonical_de", "canonical_en", "terms_de", "terms_en", "category", "breadth", "field_terms"],
}

CANDIDATE_SCHEMA = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array", "minItems": 4, "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "title_de": {"type": "string"},
                    "title_en": {"type": "string"},
                    "search_de": {"type": "string"},
                    "search_en": {"type": "string"},
                    "relation": {"type": "string", "enum": RELATIONS},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "description": {"type": "string"},
                    "what_you_learn": {"type": "string"},
                    "applications": {"type": "string"},
                    "difficulty": {"type": "string", "enum": ["foundation", "intermediate", "advanced"]},
                    "estimated_hours": {"type": "number"},
                },
                "required": ["title_de", "title_en", "search_de", "search_en", "relation", "category", "description", "what_you_learn",
                             "applications", "difficulty", "estimated_hours"],
            },
        }
    },
    "required": ["candidates"],
}

QUERY_CANDIDATE_SCHEMA = {
    "type": "object",
    "properties": {
        "candidates": {
            "type": "array", "minItems": 4, "maxItems": 14,
            "items": {
                "type": "object",
                "properties": {
                    "title_de": {"type": "string"}, "title_en": {"type": "string"},
                    "search_de": {"type": "string"}, "search_en": {"type": "string"},
                    "relation": {"type": "string", "enum": RELATIONS}, "description": {"type": "string"},
                },
                "required": ["title_de", "title_en", "search_de", "search_en", "relation", "description"],
            },
        }
    },
    "required": ["candidates"],
}

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "n": {"type": "integer"},
                    "direct": {"type": "string", "enum": ["hoch", "mittel", "gering"]},
                    "conceptual": {"type": "string", "enum": ["eng", "mittel", "lose"]},
                    "academic": {"type": "string", "enum": ["hoch", "mittel", "gering"]},
                    "learning_value": {"type": "string", "enum": ["hoch", "mittel", "gering"]},
                    "difficulty_fit": {"type": "string", "enum": ["passend", "zu_leicht", "zu_schwer"]},
                    "level": {"type": "string", "enum": ["foundation", "intermediate", "advanced"]},
                    "reason": {"type": "string"},
                },
                "required": ["n", "direct", "conceptual", "academic", "learning_value", "difficulty_fit", "level", "reason"],
            },
        }
    },
    "required": ["items"],
}

# Similarity thresholds (qwen3-embedding:0.6b), calibrated on the user's own examples for "Elektromagnetische
# Felder": recommended topics 0.53–0.70 (Maxwell-Gleichungen 0.65, Elektrodynamik 0.66, Magnetostatik 0.53),
# rejected topics 0.28–0.41 (Elektrochemische Zellen 0.41, Haftungsfragen Telekommunikation 0.29).
SIM_VERY_HIGH = 0.60
SIM_HIGH = 0.50
SIM_SUPPLEMENT = 0.40
# a verifying source must itself be close to the search (titles of good sources 0.60–0.79, keyword-only matches
# such as "Measurement Problems in Criminal Justice" for Quantenmechanik 0.39–0.51); a prerequisite's source may be
# from another field but must then match the prerequisite itself closely
SRC_MIN_QUERY = 0.55
SRC_MIN_TOPIC = 0.65
# a source (nearly) identical to the topic itself — the TUM course "Ethik" for the branch "Ethik" of "Philosophie"
# (topic 0.96, search 0.51) — verifies it if it is still in the search's field; measured keyword-only matches stay
# below: "Gut symmetries" topic 0.82 / search 0.51, "A history of modern psychology" 0.80
SRC_SAME_TOPIC = 0.85
SRC_FIELD_FLOOR = 0.40          # "Introduction to Quantum Optics" for Quantenoptik: search 0.42, topic 0.88


# ---------------------------------------------------------------------------- helpers
def _seen_keys(db: Database, days: int = 120) -> set[str]:
    since = (date.today() - timedelta(days=days)).isoformat()
    keys = {r["key"] for r in db.q("SELECT key FROM discoveries WHERE day >= ? AND query IS NULL", (since,))}
    keys |= {topic_key(r["subject"]) for r in db.q("SELECT subject FROM programmes")}
    keys |= {topic_key(r["title"]) for r in db.q("SELECT title FROM programmes")}
    return keys


def choose_categories(db: Database, n: int, rng: random.Random | None = None) -> list[str]:
    """Prefer categories the learner has not explored or not recently been shown."""
    rng = rng or random.Random()
    studied = {r["category"] for r in db.q("SELECT category FROM programmes WHERE category IS NOT NULL")}
    recent = [r["category"] for r in db.q("SELECT category FROM discoveries ORDER BY id DESC LIMIT 30")]
    weights = []
    for c in CATEGORIES:
        w = 1.0
        if c not in studied:
            w *= 1.6
        w /= 1 + recent.count(c)
        weights.append(w)
    chosen: list[str] = []
    pool = list(zip(CATEGORIES, weights))
    while pool and len(chosen) < n:
        total = sum(w for _, w in pool)
        x = rng.random() * total
        for i, (c, w) in enumerate(pool):
            x -= w
            if x <= 0:
                chosen.append(c)
                pool.pop(i)
                break
    return chosen


SYNONYMS = {"foundational": "grundlage", "foundation_topic": "grundlage", "prerequisite": "grundlage", "applied": "anwendung",
            "application": "anwendung", "core": "kernthema", "core_topic": "kernthema", "subfield": "teilgebiet",
            "subtopic": "teilgebiet", "advanced": "vertiefung", "deepening": "vertiefung", "related": "nachbargebiet",
            "neighbouring": "nachbargebiet", "high": "hoch", "medium": "mittel", "low": "gering", "close": "eng",
            "loose": "lose", "suitable": "passend", "too_easy": "zu_leicht", "too_hard": "zu_schwer",
            "grundlagen": "foundation", "mittelstufe": "intermediate", "fortgeschritten": "advanced",
            "sehr_hoch": "hoch", "very_high": "hoch", "very_advanced": "advanced", "beginner": "foundation",
            "niedrig": "gering", "gut": "hoch", "schlecht": "gering", "sehr_gering": "gering", "einsteiger": "foundation",
            "anfänger": "foundation", "anfaenger": "foundation", "mittel_": "mittel", "complete": "vollstaendig",
            "partial": "teilweise", "single": "einzeln", "comprehensive": "umfassend", "solid": "solide", "superficial": "oberflaechlich"}


def _enum_value(v: str, allowed: list[str]) -> str | None:
    v = v.lower().strip(" .*").replace(" ", "_")
    for cand in [v] + v.replace("|", "/").split("/"):
        c = cand.strip("_")
        if c in allowed:                 # a valid value is never re-mapped ("advanced" is a level, not "vertiefung")
            return c
        c = SYNONYMS.get(c, c)
        if c not in allowed:
            c = c.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
        if c in allowed:
            return c
    return None


def _tolerant_row(parts: list[str], fields: list[str], enums: dict[str, list[str]]) -> dict | None:
    """Free-text fields first (in order), then enum values matched to the enum fields in order; one enum field may
    be missing (left None — never guessed). Echoed field names ('reason') are dropped."""
    parts = [p for p in parts if p.strip().lower() not in fields]
    free = [f for f in fields if f not in enums]
    efs = [f for f in fields if f in enums]
    if len(parts) < len(free):
        return None
    row = dict(zip(free, parts[: len(free)]))
    vals = parts[len(free):]
    i = 0
    missing = 0
    for k, f in enumerate(efs):
        v = _enum_value(vals[i], enums[f]) if i < len(vals) else None
        if v is not None:
            row[f] = v
            i += 1
            continue
        row[f] = None
        missing += 1
        nxt = efs[k + 1] if k + 1 < len(efs) else None
        if i < len(vals) and not (nxt and _enum_value(vals[i], enums[nxt])):
            i += 1                       # an invalid value for this field — skip it, do not shift the rest
    return row if missing <= 1 and all(row.get(f) for f in free) else None


async def chat_rows(llm, role: str, messages: list[dict], fields: list[str], enums: dict[str, list[str]],
                    min_rows: int = 3, schema: dict | None = None, options: dict | None = None,
                    tolerant: bool = False) -> list[dict]:
    """Ask for one pipe-separated line per item instead of JSON: the same content in less than half the tokens
    (measured: 527 vs 1182 tokens, 36 s vs 80 s for 8 topics). Every row is validated; malformed rows are
    dropped, and if too few survive, the call is repeated as JSON with the schema."""
    spec = " | ".join(f"{f} ({'/'.join(enums[f])})" if f in enums else f for f in fields)
    instr = (f"\n\nAntworte NUR mit Zeilen im Format:\n{spec}\nEine Zeile pro Eintrag, Felder durch ' | ' getrennt, "
             "für Felder mit Auswahl genau einen der angegebenen Werte, keine Überschrift, keine Nummerierung außer im Feld n.")
    msgs = messages[:-1] + [{**messages[-1], "content": messages[-1]["content"] + instr}]
    raw = await llm.chat(role, msgs, options=options)
    rows = []
    for line in raw.splitlines():
        parts = [p.strip() for p in line.strip().strip("|").split("|")]
        if tolerant:
            r = _tolerant_row(parts, fields, enums)
            if r:
                rows.append(r)
            continue
        if len(parts) < len(fields):
            continue
        if len(parts) > len(fields) and fields[-1] in enums:      # free text containing '|' sits before the enums
            free = next(i for i, f in reversed(list(enumerate(fields))) if f not in enums)
            extra = len(parts) - len(fields)
            parts = parts[:free] + [" | ".join(parts[free:free + extra + 1])] + parts[free + extra + 1:]
        elif len(parts) > len(fields):                    # a '|' inside the last free-text field
            parts = parts[: len(fields) - 1] + [" | ".join(parts[len(fields) - 1:])]
        row = dict(zip(fields, parts))
        ok = True
        for f, allowed in enums.items():
            v = _enum_value(row.get(f, ""), allowed) or ""
            if v not in allowed:
                ok = False
                break
            row[f] = v
        if ok and all(row.get(f) for f in fields):
            rows.append(row)
    if len(rows) >= min_rows or schema is None:
        return rows
    key = next(iter(schema["properties"]))
    return (await llm.chat_json(role, messages, schema, options=options)).get(key, [])


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


_STOP = {"und", "der", "die", "das", "des", "von", "im", "in", "the", "and", "of", "to", "for", "an", "a", "mit", "with",
         "zur", "zum", "ein", "eine", "einführung", "introduction", "grundlagen", "fundamentals"}


def _stems(text: str) -> list[str]:
    return [w.lower()[:8] for w in re.findall(r"[\wÄÖÜäöüß]{4,}", (text or "").replace("’", "'")) if w.lower() not in _STOP]


def supports(source_text: str, titles: list[str]) -> bool:
    """A source supports a subject if its own title/topics contain (most of) the subject's words in either language."""
    hay = (source_text or "").lower()
    for t in titles:
        st = list(dict.fromkeys(_stems(t)))
        if not st:
            continue
        hit = sum(1 for s in st if s in hay)
        if (len(st) <= 2 and hit == len(st)) or (len(st) > 2 and hit / len(st) >= 0.66):
            return True
    return False


async def _openlibrary_books(query: str, limit: int = 6) -> list[dict]:
    try:
        d = await fetch_json("https://openlibrary.org/search.json", {
            "q": query, "limit": limit, "fields": "key,title,author_name,first_publish_year,edition_count,publisher"},
            ttl=14 * 86400, timeout=25)
    except FetchError:
        return []
    return d.get("docs", [])


async def verify(db: Database, cand: dict, log: list | None = None) -> list[dict]:
    """Real sources whose own metadata covers the subject (university courses first, then textbooks)."""
    log = log if log is not None else []
    titles = [cand["title_de"], cand["title_en"]]
    anchor = _stems(cand["title_de"] + " " + cand["title_en"] + " " + (cand.get("_query_terms") or ""))
    for t in (cand.get("search_de"), cand.get("search_en")):
        # a catalogue search term counts only if it shares a word stem with the subject or the query
        # (otherwise "Finite-Elemente-Methode" would verify "Numerische Elektrodynamik" through a mechanics course)
        if t and any(a in t.lower() for a in anchor):
            titles.append(t)
    found: list[dict] = []
    # the source itself (title/topics) must belong to the searched domain — otherwise "Measurement Problems in
    # Criminal Justice" would verify "Messprozess und Dekohärenz" and "Gut symmetries" "Symmetrien der Quantentheorie"
    domain = set(_stems(cand.get("_query_terms") or ""))
    if cand.get("relation") in ("grundlage", "nachbargebiet"):
        # a prerequisite is taught in its own field (linear algebra for AI): its own name is its domain; the
        # semantic check afterwards keeps such sources honest
        domain |= set(_stems(cand["title_de"] + " " + cand["title_en"]))

    def in_domain(text: str) -> bool:
        if not domain:
            return True
        low = (text or "").lower()
        return any(d in low for d in domain)
    try:
        for c in tumonline.search(db, titles, limit=6):
            text = c["title"] + " " + (c.get("title_en") or "")
            if supports(text, titles) and in_domain(text + " " + cand["title_de"]):
                found.append({"kind": "course", "title": c["title"], "institution": "Technische Universität München (TUM)",
                              "url": tumonline.public_url(c["ext_id"]) if c.get("ext_id") else None,
                              "detail": f"Lehrveranstaltung im TUM-Vorlesungsverzeichnis ({c.get('term') or ''})".strip(),
                              "access": "enrolment", "source": "tumonline"})
                break
    except Exception:  # noqa: BLE001 - catalogue may not be synced yet
        pass
    mq = cand.get("search_en") if cand.get("search_en") in titles else titles[1]
    mit = await mitlearn.search(mq, limit=5)
    log.append(f"MIT Learn '{mq}': {len(mit)} Treffer")
    if cand.get("_canonical_en") and cand["_canonical_en"].lower() != mq.lower():
        # the field's main courses ("Quantum Physics I") — they verify a subtopic only through their own
        # description (tunnelling, spin … listed there), checked below
        main = await mitlearn.search(cand["_canonical_en"], limit=5)
        log.append(f"MIT Learn '{cand['_canonical_en']}': {len(main)} Treffer")
        mit += [m for m in main if m["url"] not in {x["url"] for x in mit}]
    for m in mit:
        head = m["title"] + " " + " ".join(m.get("topics") or [])
        if not in_domain(head):
            continue
        in_title = supports(head, titles)
        # the course's own description is legitimate evidence that it covers a subtopic (e.g. Faraday's law in 8.02)
        in_desc = not in_title and supports(m.get("description") or "", titles)
        if in_title or in_desc:
            found.append({"kind": "course", "title": m["title"], "institution": "MIT", "url": m["url"],
                          "detail": f"{m.get('platform') or 'MIT'}{' · ' + m['semester'] if m.get('semester') else ''}"
                                    + (" · Thema laut Kursbeschreibung" if in_desc else ""),
                          "access": "free_online" if m.get("free") else "paid", "source": "mit_learn"})
            break
    for q in list(dict.fromkeys(titles))[:3]:
        books = await _openlibrary_books(q)
        log.append(f"Open Library '{q}': {len(books)} Treffer")
        # established textbooks only (≥3 editions) — single research monographs are not evidence for a subject
        b = next((b for b in books if supports(b.get("title", ""), titles) and in_domain(b.get("title", ""))
                  and (b.get("edition_count") or 0) >= 3), None)
        if b:
            found.append({"kind": "book", "title": b["title"], "institution": ", ".join((b.get("author_name") or [])[:2]),
                          "url": f"https://openlibrary.org{b['key']}", "detail":
                          f"Lehrbuch · {b.get('edition_count')} Ausgaben{' · seit ' + str(b['first_publish_year']) if b.get('first_publish_year') else ''}",
                          "access": "library", "source": "openlibrary"})
            break
    return found


def classify(j: dict | None, sim: float | None, verified: bool, has_query: bool, relation: str | None = None,
             broad: bool = False) -> str | None:
    """Relevance category from the judged criteria, the measured similarity and verification. None = not shown.
    Prerequisites are by nature less similar to the search than its subtopics (Lineare Algebra for KI), and the
    branches of a whole discipline less similar to the discipline's name than a subtopic to a topic — both get a
    lower similarity floor, never a lower bar for the judged criteria or for verification."""
    if not verified or j is None:
        return None
    if not has_query:
        return "hoch" if j["academic"] != "gering" and j["learning_value"] != "gering" else None
    if j["conceptual"] == "lose" and j["direct"] == "gering":
        return None
    s = sim if sim is not None else 0.0
    if j["learning_value"] == "gering":
        # judged of little help for understanding the search: never above "ergänzend" (Metaphysik for Philosophie was
        # shown as a high-relevance direct hit with "Lernwert gering")
        return "ergaenzend" if s >= SIM_SUPPLEMENT and j["conceptual"] != "lose" else None
    # the measured similarity separates core topics well (calibration above); the judged criteria must not contradict it
    if j["conceptual"] == "eng" and j["direct"] != "gering" and s >= SIM_VERY_HIGH and j["academic"] != "gering":
        return "sehr_hoch"
    high_floor = SIM_HIGH - (0.05 if broad and relation == "teilgebiet" else 0.0)
    if j["conceptual"] in ("eng", "mittel") and j["direct"] != "gering" and s >= high_floor and j["academic"] != "gering":
        return "hoch"
    if relation == "grundlage" and j["conceptual"] in ("eng", "mittel") and j["learning_value"] == "hoch" \
            and j["academic"] != "gering" and s >= SIM_SUPPLEMENT:
        return "hoch"
    if (j["conceptual"] != "lose" or j["direct"] != "gering") and s >= SIM_SUPPLEMENT:
        return "ergaenzend"
    return None


GENERIC = re.compile(r"^\s*(einleitung|einführung und|überblick|zusammenfassung|ausblick|grundbegriffe$|historische entwicklung|"
                     r"introduction and|overview|summary|outlook|historical development)\b", re.I)
_EN_WORDS = re.compile(r"\b(theory|analysis|algebra|algebraic|structures?|geometry|learning|methods|equations|processing|history|"
                       r"policy|the|and|of)\b", re.I)


def _looks_english(de: str, en: str) -> bool:
    de, en = (de or "").strip(), (en or "").strip()
    if not de:
        return False
    from ..textutil import detect_language
    german_marks = re.search(r"[äöüß]|ung\b|ik\b|ie\b|en\b|che[nrs]?\b|isch", de.lower())
    return de.lower() == en.lower() or (not german_marks and (bool(_EN_WORDS.search(de)) or detect_language(de) == "en"))


async def _german_titles(llm, rows: list[dict]) -> list[dict]:
    """title_de must be the German term ("Zahlentheorie", not "Number Theory"); re-ask only for the English ones."""
    bad = [i for i, c in enumerate(rows) if _looks_english(c.get("title_de", ""), c.get("title_en", ""))]
    if not bad:
        return rows
    listing = "\n".join(f"{n}. {rows[i]['title_en']}" for n, i in enumerate(bad))
    try:
        got = await chat_rows(llm, "research", [
            {"role": "system", "content": "Gib für jeden englischen Fachbegriff den üblichen deutschen Fachbegriff an, wie er "
             "in deutschen Vorlesungsverzeichnissen steht (z. B. Number Theory → Zahlentheorie, Linear Algebra → Lineare "
             "Algebra). Englische Begriffe, die im Deutschen üblich sind (Deep Learning), bleiben."},
            {"role": "user", "content": listing}], ["n", "title_de"], {}, min_rows=1, schema=None)
        for x in got:
            try:
                n = int(str(x["n"]).strip(". "))
            except (ValueError, KeyError):
                continue
            t = (x.get("title_de") or "").strip()
            # only a plausible term replaces the title (a malformed reply must not become a topic name)
            if 0 <= n < len(bad) and t and "|" not in t and len(t) <= 80 and len(t.split()) <= 8:
                rows[bad[n]]["title_de"] = t
    except Exception:  # noqa: BLE001 — keep the model's original titles
        pass
    return rows


async def _semantic_source_check(llm, qtext: str, cands: list[dict], sources: list[list[dict]], logs: list[list],
                                 query: str = "") -> list[list[dict]]:
    """Drop verifying sources that only share a keyword with the search.
    Clear cases are decided by measured similarity of the source title to the search and to the topic; the
    ambiguous zone — close to the topic but not clearly to the search — is judged by the local model in one batch
    call, because the numbers alone do not separate them: "Financial Stability and Interest-Rate Policy" for
    Zinspolitik (search 0.50, topic 0.81) and the novel "Gut symmetries" for Symmetrien (0.51 / 0.82)."""
    titles = sorted({s["title"] for ss in sources for s in ss})
    if not titles:
        return sources
    try:
        texts = [qtext] + [f"{c['title_de']} ({c['title_en']})" for c in cands] + titles
        vecs, _ = await llm.embed(texts)
    except Exception:  # noqa: BLE001 — without the embedding model the lexical checks alone apply
        return sources
    qv, cv, tv = vecs[0], vecs[1:1 + len(cands)], dict(zip(titles, vecs[1 + len(cands):]))
    decided: list[list[tuple[dict, bool | None]]] = []
    ask: list[tuple[int, dict]] = []
    for i, ss in enumerate(sources):
        row = []
        for s in ss:
            sq, st = round(cosine(qv, tv[s["title"]]), 3), round(cosine(cv[i], tv[s["title"]]), 3)
            s["match"] = {"query": sq, "topic": st}
            other_field = cands[i].get("relation") in ("grundlage", "nachbargebiet")
            clear = sq >= SRC_MIN_QUERY or (st >= SRC_SAME_TOPIC and (sq >= SRC_FIELD_FLOOR or other_field))
            if clear or (st >= SRC_MIN_TOPIC and (sq >= SRC_FIELD_FLOOR or other_field)):
                # every source that passes the numbers is still checked by the model: high similarity did not
                # stop "Engineering Cotton Yarns with Artificial Neural Networks" from verifying "Neuronale Netze"
                s["_clear"] = clear
                row.append((s, None))
                ask.append((i, s))
            else:
                row.append((s, False))
        decided.append(row)
    verdict: dict[int, bool] = {}
    if ask:
        listing = "\n".join(f"{n}. Thema „{cands[i]['title_de']}“ – Quelle: „{s['title']}“ ({s.get('kind')}, "
                            f"{s.get('institution') or s.get('source') or ''})" for n, (i, s) in enumerate(ask))
        try:
            rows = await chat_rows(llm, "evaluator", [
                {"role": "system", "content": "Prüfe für jede Zeile, ob die Quelle (Lehrveranstaltung oder Buch) das Thema "
                 f"im Fachgebiet „{query}“ tatsächlich lehrt. passt = eine Lehrveranstaltung oder ein Lehrbuch dieses Fachs, "
                 "das das Thema behandelt – eigens oder als eines seiner Kapitel (z. B. 'Electromagnetic Fields and Energy' "
                 "für Feldenergie); passt_nicht = teilt nur ein Wort, wendet das Thema in einem anderen Fach an (z. B. "
                 "neuronale Netze für Baumwollgarne, maschinelles Lernen in der Atomphysik), ist Didaktik, ein "
                 "Roman/Essay oder behandelt etwas anderes. grund: ein kurzer deutscher Satz."},
                {"role": "user", "content": listing}], ["n", "urteil", "grund"], {"urteil": ["passt", "passt_nicht"]},
                min_rows=1, schema=None)
            for x in rows:
                try:
                    verdict[int(str(x["n"]).strip(". "))] = x.get("urteil") == "passt"
                except (ValueError, KeyError):
                    continue
        except Exception:  # noqa: BLE001 — model unavailable: only numerically clear sources stay
            verdict = {n: bool(s.get("_clear")) for n, (_, s) in enumerate(ask)}
    out = []
    k = 0
    for i, row in enumerate(decided):
        keep = []
        for s, ok in row:
            if ok is None:
                ok = verdict.get(k, False)       # no verdict for this row: not accepted
                s["match"]["judged"] = ok
                s.pop("_clear", None)
                k += 1
            if ok:
                keep.append(s)
            else:
                logs[i].append(f"Quelle verworfen (Suche {s['match']['query']}, Thema {s['match']['topic']}"
                               f"{', vom Modell geprüft' if 'judged' in s['match'] else ''}): {s['title']}")
        out.append(keep)
    return out


def group_of(relevance: str | None, relation: str | None) -> str | None:
    if not relevance:
        return None
    if relevance == "ergaenzend":
        return "ergaenzend"
    if relation == "grundlage":
        return "voraussetzung"
    if relation in ("kernthema", "teilgebiet"):
        return "direkt"
    return "verwandt"


def _dec(x: float | None) -> str:
    return f"{x:.2f}".replace(".", ",") if x is not None else "–"


def group_reason(group: str, relation: str | None, query: str, sim: float | None, j: dict | None, sources: list[dict]) -> str:
    """Why an item is in its group — assembled from the measured and judged facts, not written by the model."""
    rel = RELATION_DE.get(relation or "", relation or "")
    head = {"direkt": f"{rel} von „{query}“", "verwandt": f"{rel} – fachlich mit „{query}“ verbunden",
            "voraussetzung": f"Grundlage, die man für „{query}“ braucht",
            "ergaenzend": "Ergänzend: fachlicher Bezug vorhanden, aber nicht zentral"}[group]
    crit = j or {}
    bez = {"eng": "eng", "mittel": "deutlich", "lose": "lose"}.get(crit.get("conceptual") or "", "–")
    src = sources[0] if sources else {}
    return (f"{head}. Semantische Nähe {_dec(sim)}, fachlicher Bezug {bez}, Lernwert {crit.get('learning_value') or '–'}. "
            f"Geprüft an: {src.get('title', '–')} ({src.get('institution') or src.get('source') or ''}).")


# ---------------------------------------------------------------------------- main
async def suggest(db: Database, llm, *, count: int = 8, category: str | None = None, query: str | None = None,
                  language: str = "de", day: str | None = None, store: bool = True, context: str = "",
                  progress=None) -> list[dict]:
    pr = progress or (lambda *a, **k: None)
    query = (query or "").strip() or None
    seen = _seen_keys(db) if not query else set()
    expansion = None
    if query:
        pr(0.05, "Suchbegriffe auf Deutsch und Englisch werden bestimmt", step=0, steps=5)
        expansion = await llm.chat_json("research", [
            {"role": "system", "content": "Du bist ein akademischer Studienberater. Bestimme für ein Thema den üblichen "
             "deutschen Fachbegriff (wie in deutschen Vorlesungsverzeichnissen), den englischen Fachbegriff und je 2–4 "
             "Suchbegriffe auf Deutsch und Englisch (Synonyme, zentrale Teilbegriffe, z. B. für 'Elektromagnetische "
             "Felder': Elektromagnetisches Feld, Maxwell-Gleichungen / Electromagnetic fields, Electromagnetic field theory). "
             "breadth: 'fach' für ein ganzes Fach (Philosophie, Mathematik, Volkswirtschaftslehre, Europäische Geschichte), "
             "sonst 'thema'. field_terms: 4–8 Namen des Fachgebiets und seiner Hauptteilgebiete, deutsch und englisch "
             "gemischt (z. B. Philosophie → Philosophie, philosophy, Erkenntnistheorie, epistemology, Ethik, ethics, Logik, logic)."},
            {"role": "user", "content": f"Thema: {query}"},
        ], EXPAND_SCHEMA)
    cats = [category] if category else (choose_categories(db, 4) if not query else [])
    studied = [r["title"] for r in db.q("SELECT title FROM programmes ORDER BY updated_at DESC LIMIT 8")]
    pr(0.15, "Themenkandidaten werden erarbeitet", step=1, steps=5)
    if query:
        broad = expansion.get("breadth") == "fach"
        ask = (f"Thema der Suche: „{expansion['canonical_de']}“ (englisch: {expansion['canonical_en']}; Suchbegriffe: "
               f"{', '.join(expansion['terms_de'] + expansion['terms_en'])}).\n"
               + ("Das ist ein ganzes Fach. Schlage 12–14 akademische Themen vor: die zentralen Teilgebiete des Fachs "
                  "(relation 'teilgebiet', mindestens sechs), zwei bis drei Grundlagen, die man vorher braucht ('grundlage'), "
                  "und einige Nachbargebiete oder Anwendungen. " if broad else
                  "Schlage 10–12 akademische Themen vor, die jemand studieren sollte, der dieses Thema wirklich verstehen "
                  "will: das Kernthema selbst, seine Teilgebiete, zwei bis drei notwendige Grundlagen ('grundlage'), "
                  "Vertiefungen und wichtige Anwendungen – in dieser Reihenfolge der Wichtigkeit. ")
               + "Jedes Thema so breit wie ein Vorlesungskapitel oder eine eigene Lehrveranstaltung (z. B. 'Drehimpuls "
               "und Spin', nicht 'Spin-1/2-Systeme'; 'Störungstheorie', nicht 'Entartete Störungstheorie'). Nur Themen "
               "mit echtem fachlichem Bezug; kein Thema, das nur ein Wort teilt. relation: wie das Thema zur Suche steht.")
    else:
        ask = (f"Schlage {count + 4} konkrete, gehaltvolle Studienthemen aus diesen Fachgebieten vor: {', '.join(cats)}. "
               "Mische Grundlagenfächer, überraschende Spezialgebiete und interdisziplinäre Brücken. relation: "
               "'kernthema'. Vermeide bereits gesehene Themen: " + (", ".join(sorted(seen)[:60]) or "keine") + "."
               + (f" Der Lernende hat studiert: {', '.join(studied)}; mindestens ein Vorschlag soll daran auf nicht "
                  "offensichtliche Weise anknüpfen." if studied else "") + (f" {context}" if context else ""))
    cand_messages = [
        {"role": "system", "content": "Du bist ein gelehrter akademischer Studienberater. Antworte auf Deutsch. title_de: "
         "knapper Name des Themas, wie er als Vorlesungs- oder Kapitelname üblich ist (z. B. 'Elektromagnetische Wellen', "
         "'Magnetostatik und das Biot-Savart-Gesetz' – keine Satzteile wie 'und ihre Interpretation'). title_en: der "
         "englische Fachbegriff. search_de / search_en: 1–3 Wörter, unter denen das Thema in Vorlesungsverzeichnissen und "
         "Lehrbuchtiteln steht (z. B. 'Magnetostatik' / 'Magnetostatics'). "
         "description: EIN Satz, was das Thema ist. what_you_learn: EIN kurzer Satz. applications: EIN kurzer Satz. "
         "estimated_hours: realistische Zeit bis zu soliden Grundkenntnissen."},
        {"role": "user", "content": ask},
    ]
    if query:
        rows = await chat_rows(llm, "research", cand_messages, ["title_de", "title_en", "search_de", "search_en", "relation",
                               "description"], {"relation": RELATIONS}, schema=QUERY_CANDIDATE_SCHEMA, options={"temperature": 0.2})
    else:
        rows = (await llm.chat_json("research", cand_messages, CANDIDATE_SCHEMA, options={"temperature": 0.9})).get("candidates", [])
    rows = await _german_titles(llm, rows) if language == "de" else rows
    cands, keys = [], set()
    for c in rows:
        for f in ("search_de", "search_en"):          # one catalogue term, not a list
            c[f] = re.split(r"[,;/]| – ", c.get(f) or "")[0].strip() or None
        if query:
            c.update(category=expansion["category"], what_you_learn="", applications="", estimated_hours=None, difficulty=None)
        k = topic_key(c["title_de"])
        if not k or k in keys or k in seen or topic_key(c["title_en"]) in seen:
            continue
        if GENERIC.match(c["title_de"]) or GENERIC.match(c.get("title_en") or ""):
            continue                       # "Einleitung und historische Entwicklung" is not a subject to study
        keys.add(k)
        cands.append(c)
    if not cands:
        return []

    # semantic similarity (measured, local embedding model)
    sims: list[float | None] = [None] * len(cands)
    qtext = ""
    if query:
        pr(0.35, "Semantische Nähe wird gemessen", step=2, steps=5)
        qtext = f"{query} – {expansion['canonical_de']} ({expansion['canonical_en']}): " + ", ".join(expansion["terms_de"] + expansion["terms_en"])
        try:
            vecs, _ = await llm.embed([qtext] + [f"{c['title_de']} ({c['title_en']}): {c['description']}" for c in cands])
            sims = [round(cosine(vecs[0], v), 3) for v in vecs[1:]]
        except Exception:  # noqa: BLE001 - embedding model missing: rely on the judged criteria
            sims = [None] * len(cands)

    # criteria judgement
    pr(0.5, "Relevanz wird nach Kriterien bewertet", step=3, steps=5)
    listing = "\n".join(f"{i}. {c['title_de']} ({c['title_en']}) — {c['relation']}: {c['description']}" for i, c in enumerate(cands))
    judge_messages = [
        {"role": "system", "content": "Du bewertest Themenvorschläge streng. direct: Wie direkt behandelt das Thema die "
         "Suche? conceptual: eng = gehört fachlich zum Kern oder ist unverzichtbare Grundlage; mittel = klarer fachlicher "
         "Bezug; lose = nur entfernt oder über ein gemeinsames Wort verbunden (z. B. 'Elektrochemische Zellen' zu "
         "'Elektromagnetische Felder'). academic: Ist es ein ernsthaftes akademisches Thema? learning_value: Hilft es, die "
         "Suche wirklich zu verstehen? difficulty_fit: für jemanden, der das Thema erlernen will. reason: ein deutscher "
         "Satz (höchstens 20 Wörter), warum das Thema (nicht) empfohlen wird. level: Niveau des Themas."} if query else
        {"role": "system", "content": "Du bewertest Studienvorschläge. Gibt es kein Suchthema, setze direct=hoch und "
         "conceptual=eng; beurteile academic und learning_value streng. reason: ein deutscher Satz, warum das Thema "
         "lohnend ist. level: Niveau des Themas."},
        {"role": "user", "content": (f"Suche: {query}\n" if query else "") + f"Vorschläge:\n{listing}"},
    ]
    jfields = ["n", "reason", "direct", "conceptual", "academic", "learning_value", "difficulty_fit", "level"]
    jenums = {"direct": ["hoch", "mittel", "gering"], "conceptual": ["eng", "mittel", "lose"],
              "academic": ["hoch", "mittel", "gering"], "learning_value": ["hoch", "mittel", "gering"],
              "difficulty_fit": ["passend", "zu_leicht", "zu_schwer"], "level": ["foundation", "intermediate", "advanced"]}
    by_n: dict[int, dict] = {}

    def take(rows):
        for x in rows:
            try:
                n = int(str(x["n"]).strip(". "))
            except (ValueError, KeyError):
                continue
            if 0 <= n < len(cands):
                by_n.setdefault(n, x)
    take(await chat_rows(llm, "evaluator", judge_messages, jfields, jenums, schema=None))
    missing = [i for i in range(len(cands)) if i not in by_n]
    if missing:                                   # re-ask only for items whose row was malformed — never guess a value
        sub = "\n".join(f"{i}. {cands[i]['title_de']} ({cands[i]['title_en']}) — {cands[i]['relation']}: {cands[i]['description']}" for i in missing)
        take(await chat_rows(llm, "evaluator", judge_messages[:-1] + [{"role": "user", "content": (f"Suche: {query}\n" if query else "")
                                                                        + f"Vorschläge:\n{sub}"}], jfields, jenums, schema=None))
        still = [i for i in range(len(cands)) if i not in by_n]
        if still:                                 # last resort for the few remaining items: structured JSON (slower, reliable)
            sub = "\n".join(f"{i}. {cands[i]['title_de']} ({cands[i]['title_en']}) — {cands[i]['relation']}: {cands[i]['description']}" for i in still)
            try:
                take((await llm.chat_json("evaluator", judge_messages[:-1] + [{"role": "user", "content": (f"Suche: {query}\n" if query else "")
                      + f"Vorschläge:\n{sub}"}], JUDGE_SCHEMA)).get("items", []))
            except Exception:  # noqa: BLE001
                pass

    # verification against real sources
    pr(0.65, f"{len(cands)} Themen werden an Hochschulkursen und Lehrbüchern geprüft", step=4, steps=5)
    sem = asyncio.Semaphore(3)

    logs: list[list] = [[] for _ in cands]

    async def ver(i, c):
        async with sem:
            try:
                return await verify(db, c, logs[i])
            except Exception as e:  # noqa: BLE001
                logs[i].append(f"Fehler: {type(e).__name__}: {e}")
                return []
    qterms = " ".join([query or ""] + ((expansion or {}).get("terms_de") or []) + ((expansion or {}).get("terms_en") or [])
                      + ((expansion or {}).get("field_terms") or []))
    for c in cands:
        c["_query_terms"] = qterms
        c["_canonical_en"] = (expansion or {}).get("canonical_en")
    sources = await asyncio.gather(*(ver(i, c) for i, c in enumerate(cands)))
    if query:
        sources = await _semantic_source_check(llm, qtext, cands, list(sources), logs, query)

    results, hidden = [], []
    for i, c in enumerate(cands):
        j = by_n.get(i)
        rel = classify(j, sims[i], bool(sources[i]), bool(query), c.get("relation"), bool(query) and (expansion or {}).get("breadth") == "fach")
        grp = group_of(rel, c.get("relation")) if query else None
        item = {
            "topic": c["title_de"], "topic_en": c["title_en"], "relation": c["relation"],
            "relation_label": RELATION_DE.get(c["relation"], c["relation"]), "category": c["category"],
            "introduction": c["description"], "what_you_learn": c["what_you_learn"], "applications": c["applications"],
            "why_interesting": (j or {}).get("reason", ""), "difficulty": c.get("difficulty") or (j or {}).get("level"),
            "estimated_hours": c["estimated_hours"], "key": topic_key(c["title_de"]),
            "relevance": rel, "relevance_label": RELEVANCE_DE.get(rel or "", None),
            "assessment": {"similarity": sims[i], "criteria": {k: (j or {}).get(k) for k in
                           ("direct", "conceptual", "academic", "learning_value", "difficulty_fit")},
                           "group": grp, "group_label": GROUP_DE.get(grp or ""),
                           "group_reason": group_reason(grp, c.get("relation"), query, sims[i], j, sources[i]) if grp else None,
                           "method": "Kriterienbewertung durch das lokale Modell + gemessene semantische Ähnlichkeit "
                                     "(Embedding) + Prüfung an realen Quellen"},
            "sources": sources[i],
            "starting_resource": sources[i][0] if sources[i] else {},
            "evidence": {"verified_by": [s["source"] for s in sources[i]], "ai_generated": ["introduction", "what_you_learn",
                         "applications", "why_interesting"]},
        }
        if not rel:
            item.update(_search_de=c.get("search_de"), _search_en=c.get("search_en"), _log=logs[i])
        (results if rel else hidden).append(item)
    order = {"sehr_hoch": 0, "hoch": 1, "ergaenzend": 2}
    results.sort(key=lambda x: (GROUP_ORDER.get(x["assessment"].get("group") or "", 0), order[x["relevance"]],
                                -(x["assessment"]["similarity"] or 0)))
    if not query:
        results = results[:count]
    pr(0.95, "Ergebnisse werden gesichert")
    if store:
        d = day or date.today().isoformat()
        for s in results:
            s["id"] = db.exec(
                "INSERT INTO discoveries(day, topic, key, category, introduction, why_interesting, what_you_learn, applications, "
                "estimated_hours, difficulty, starting_resource, evidence, reason, created_at, query, topic_en, relation, "
                "relevance, assessment, sources) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (d, s["topic"], s["key"], s["category"], s["introduction"], s["why_interesting"], s["what_you_learn"],
                 s["applications"], s["estimated_hours"], s["difficulty"], jdumps(s["starting_resource"]), jdumps(s["evidence"]),
                 s["why_interesting"], now_iso(), query, s["topic_en"], s["relation"], s["relevance"],
                 jdumps(s["assessment"]), jdumps(s["sources"])))
    if query:
        db.set_setting("discover.last", {"query": query, "expansion": expansion, "hidden": [
            {"topic": h["topic"], "relevance": h["relevance"], "similarity": h["assessment"]["similarity"],
             "criteria": h["assessment"]["criteria"], "verified": bool(h["sources"]), "reason": h["why_interesting"],
             "search": [h.get("_search_de"), h.get("_search_en")], "verification_log": h.get("_log")}
            for h in hidden], "at": now_iso()})
    return results


def list_discoveries(db: Database, day: str | None = None, limit: int = 30, query: str | None = None) -> list[dict]:
    if query:
        rows = db.q("SELECT * FROM discoveries WHERE query=? AND status != 'dismissed' ORDER BY id DESC LIMIT ?", (query, limit))
    elif day:
        rows = db.q("SELECT * FROM discoveries WHERE day=? AND status != 'dismissed' AND query IS NULL ORDER BY id", (day,))
    else:
        rows = db.q("SELECT * FROM discoveries WHERE status != 'dismissed' ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        r["starting_resource"] = jloads(r["starting_resource"], {})
        r["evidence"] = jloads(r["evidence"], {})
        r["assessment"] = jloads(r.get("assessment"), {})
        r["sources"] = jloads(r.get("sources"), [])
        r["relevance_label"] = RELEVANCE_DE.get(r.get("relevance") or "")
        r["relation_label"] = RELATION_DE.get(r.get("relation") or "")
    return rows
