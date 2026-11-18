"""German academic terminology validation.

Generated German text from a 9B model can contain plausible-looking but wrong
technical terms ("Hauptleitungszinssatz" instead of "Hauptrefinanzierungssatz").
Each technical term is checked against independent German-language evidence:

  * IATE — the EU's official interinstitutional terminology database (bilingual,
    authoritative for economics/ECB, law, science and technology);
  * Wikidata — concept labels and aliases in German and English;
  * the TUM course catalogue (official university course titles, synced locally);
  * DWDS — corpus frequency in the Digital Dictionary of the German Language
    (Berlin-Brandenburg Academy of Sciences);
  * OpenAlex — use in German-language academic publications.

Verdicts
  valid                   authoritative entry, or well attested in the corpus
  unusual                 legitimate but rare: attested in corpus or academic literature, no termbase entry
  incorrect               unattested, and a verified alternative exists (shown as a correction with sources)
  uncertain_translation   the German term exists but its claimed English equivalent could not be confirmed
  unverified              no evidence either way — shown to the learner, never silently "corrected"
"""
from __future__ import annotations

import asyncio
import re
import unicodedata

from ..db import Database
from ..research.http import FetchError, fetch, fetch_json

SUBJECTS = ("Economics", "Physics", "Mathematics", "Computer Science", "Biology", "Chemistry")

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {"terms": {"type": "array", "maxItems": 30, "items": {"type": "object", "properties": {
        "term": {"type": "string"}, "english": {"type": "string"}}, "required": ["term", "english"]}}},
    "required": ["terms"],
}
CANDIDATE_SCHEMA = {
    "type": "object",
    "properties": {"candidates": {"type": "array", "maxItems": 4, "items": {"type": "string"}}},
    "required": ["candidates"],
}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s or "").strip().lower()
    return re.sub(r"\s+", " ", re.sub(r"[()\[\]{}.,;:]", " ", s)).strip()


# ---------------------------------------------------------------------------
# Evidence sources

async def _retrying(make, attempts: int = 2, pause: float = 3.0):
    """Run a lookup; on a network error or server refusal wait and try once more. Returns None if it never
    succeeded, so callers can tell 'source unavailable' from 'source has no entry'."""
    for i in range(attempts):
        try:
            r = await make()
            if isinstance(r, dict) and r.get("status", 200) >= 429:
                raise FetchError(r.get("url", ""), r["status"], "refused")
            return r
        except FetchError:
            if i + 1 < attempts:
                await asyncio.sleep(pause * (i + 1))
    return None


async def iate(term: str, source: str = "de", target: str = "en") -> list[dict] | None:
    r = await _retrying(lambda: fetch("https://iate.europa.eu/em-api/entries/_search", {"expand": "true", "limit": 8, "offset": 0},
                                      method="POST", data=None, ttl=30 * 86400, timeout=20,
                                      headers={"Content-Type": "application/json", "Accept": "application/json"},
                                      json_body={"query": term, "source": source, "targets": [target]}))
    if r is None:
        return None
    if r["status"] >= 400:
        return []
    import json

    try:
        d = json.loads(r["text"])
    except ValueError:
        return []
    out = []
    for it in d.get("items", []):
        lang = it.get("language", {})
        out.append({
            "id": it.get("id"),
            "de": [t.get("term_value") for t in lang.get("de", {}).get("term_entries", []) if t.get("term_value")],
            "en": [t.get("term_value") for t in lang.get("en", {}).get("term_entries", []) if t.get("term_value")],
        })
    return out


async def wikidata(term: str, lang: str = "de") -> list[dict] | None:
    d = await _retrying(lambda: fetch_json("https://www.wikidata.org/w/api.php", {
        "action": "wbsearchentities", "search": term, "language": lang, "uselang": lang, "format": "json", "limit": 5},
        ttl=30 * 86400))
    if d is None:
        return None
    hits = [h for h in d.get("search", []) if _norm(h.get("match", {}).get("text", "")) == _norm(term)]
    if not hits:
        return []
    ids = "|".join(h["id"] for h in hits[:4])
    e = await _retrying(lambda: fetch_json("https://www.wikidata.org/w/api.php", {
        "action": "wbgetentities", "ids": ids, "props": "labels|aliases|descriptions", "languages": "de|en", "format": "json"},
        ttl=30 * 86400))
    if e is None:
        return None
    out = []
    for qid, ent in e.get("entities", {}).items():
        def names(l):
            lab = ent.get("labels", {}).get(l, {}).get("value")
            return ([lab] if lab else []) + [a["value"] for a in ent.get("aliases", {}).get(l, [])]
        out.append({"id": qid, "de": names("de"), "en": names("en"),
                    "description": ent.get("descriptions", {}).get("de", {}).get("value") or ent.get("descriptions", {}).get("en", {}).get("value")})
    return out


async def dwds_hits(term: str) -> int | None:
    try:
        d = await fetch_json("https://www.dwds.de/api/frequency/", {"q": term}, ttl=30 * 86400)
    except (FetchError, ValueError):
        return None
    return int(d.get("hits") or 0)


async def openalex_de(term: str) -> int | None:
    try:
        d = await fetch_json("https://api.openalex.org/works", {"filter": f"language:de,title.search:\"{term}\"", "per-page": 1,
                                                                "select": "id"}, ttl=30 * 86400)
    except FetchError:
        return None
    return int(d.get("meta", {}).get("count") or 0)


async def dewiki_phrase_hits(term: str) -> int | None:
    """Occurrences of the exact phrase in German Wikipedia's article text (one corpus signal among several)."""
    try:
        d = await fetch_json("https://de.wikipedia.org/w/api.php", {"action": "query", "list": "search", "srsearch": f'"{term}"',
                                                                    "srlimit": 1, "srinfo": "totalhits", "format": "json"}, ttl=30 * 86400)
    except FetchError:
        return None
    return int(d.get("query", {}).get("searchinfo", {}).get("totalhits") or 0)


FUGEN = ("", "s", "n", "en", "es", "er", "e")
PART_MIN_HITS = 200      # real words: hundreds+ corpus hits; fragments like "Privatspar" (12) or "Geldmehr" (32) are not


async def compound_parts_attested(term: str) -> list[str] | None:
    """For an unattested German word or phrase: are its parts ordinary attested words?
    'Einlagengeldbestand' → ['Einlagengeld', 'bestand']; 'zweistufiges Bankensystem' → both words.
    Returns the attested parts, or None."""
    words = re.findall(r"[A-Za-zÄÖÜäöüß]+", term)
    if len(words) > 1:
        content = [w for w in words if len(w) >= 4]
        hits = await asyncio.gather(*(dwds_hits(w) for w in content))
        return content if content and all((h or 0) >= PART_MIN_HITS for h in hits) else None
    w = words[0] if words else ""
    if len(w) < 9:
        return None
    for i in range(len(w) - 4, 3, -1):          # prefer the longest attested first part
        head, tail = w[:i], w[i:]
        for f in FUGEN:
            if f and not head.endswith(f):
                continue
            first = head[: len(head) - len(f)] if f else head
            if len(first) < 4 or len(tail) < 4:
                continue
            h1, h2 = await asyncio.gather(dwds_hits(first.capitalize()), dwds_hits(tail.capitalize()))
            if (h1 or 0) >= PART_MIN_HITS and (h2 or 0) >= PART_MIN_HITS:
                return [first.capitalize(), tail]
    return None


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w


def _content_words(s: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z]{4,}", (s or "").lower()) if w not in ("with", "from", "that", "this", "into", "often", "referred")}


def clean_english(english: str) -> str:
    """'main refinancing rate / main policy rate (anchor)' → 'main refinancing rate'."""
    e = re.sub(r"\([^)]*\)", "", english or "")
    return re.split(r"\s*/\s*|;|,", e)[0].strip()


def lookup_form(term: str) -> str:
    """'Offenmarktoperationen (OMOs)' → 'Offenmarktoperationen'."""
    return re.sub(r"\s*\([^)]*\)", "", term).strip()


# Generic head nouns: sharing only one of these ('Bilanzverlängerungseffekt' / 'Multiplikatoreffekt') says
# nothing about the concept.
_GENERIC_HEADS = ("effekt", "effekte", "rahmen", "politik", "maßnahme", "maßnahmen", "system", "prozess", "modell",
                  "theorie", "struktur", "funktion", "bereich", "ebene", "faktor", "faktoren", "mechanismus", "prinzip",
                  "konzept", "instrument", "instrumente", "verfahren", "problem", "analyse", "entwicklung")


def _strip_generic(term: str) -> str:
    out = []
    for w in term.lower().split():
        for h in sorted(_GENERIC_HEADS, key=len, reverse=True):
            if w.endswith(h) and len(w) > len(h) + 3:
                w = w[: -len(h)]
                break
            if w == h:
                w = ""
                break
        out.append(w)
    return " ".join(x for x in out if x)


def lexical_overlap(a: str, b: str, n: int = 4) -> bool:
    """Do two German terms share a word stem (any common substring of n letters, generic head nouns excluded)?
    Guards against termbase aliases that name a different concept ('geldpolitische Rahmen' → 'Wirtschafts- und
    Währungsunion') and against matches on a generic head only ('…effekt')."""
    a, b = _strip_generic(a), _strip_generic(b)
    grams = {a[i:i + n] for i in range(len(a) - n + 1) if a[i:i + n].isalpha()}
    return any(b[i:i + n] in grams for i in range(len(b) - n + 1))


def same_concept(english: str, ev: dict) -> bool:
    """Does an authoritative source pair the candidate with (roughly) the same English concept?"""
    want = _content_words(clean_english(english))
    pairs = [x for e in ev["iate"] + ev["wikidata"] for x in e["en"]]
    for p in pairs:
        have = _content_words(p)
        if want and (want <= have or len(want & have) / len(want | have) >= 0.6):
            return True
    return False


def tum_catalogue(db: Database | None, term: str) -> int:
    if db is None:
        return 0
    try:
        words = [w for w in re.findall(r"[\wäöüß]{3,}", term.lower())]
        if not words:
            return 0
        q = " AND ".join(f'"{w}"' for w in words)
        return int(db.scalar("SELECT count(*) FROM catalogue_fts WHERE catalogue_fts MATCH ?", (q,)) or 0)
    except Exception:  # noqa: BLE001 - catalogue may not be synced
        return 0


async def evidence(db: Database | None, term: str) -> dict:
    multi = " " in term.strip()
    ia, wd, dw, oa, wp = await asyncio.gather(iate(term), wikidata(term), dwds_hits(term), openalex_de(term),
                                             dewiki_phrase_hits(term) if multi else asyncio.sleep(0, result=None))
    unavailable = [n for n, v in (("IATE", ia), ("Wikidata", wd)) if v is None]
    ia, wd = ia or [], wd or []
    iate_exact = [e for e in ia if any(_norm(x) == _norm(term) for x in e["de"])]
    return {
        "unavailable": unavailable,
        "term": term,
        "iate": iate_exact[:3],
        "wikidata": wd[:3],
        "dwds_hits": dw if not multi else None,       # DWDS frequency is a single-lemma service
        "dewiki_phrase": wp,
        "openalex_de": oa,
        "tum_courses": tum_catalogue(db, term),
        "online": not (dw is None and oa is None and not ia and not wd),
    }


def attested(ev: dict) -> tuple[bool, bool]:
    """(authoritative, attested-at-all)."""
    authoritative = bool(ev["iate"]) or bool(ev["wikidata"]) or ev["tum_courses"] > 0
    corpus = (ev["dwds_hits"] or 0) + (ev["openalex_de"] or 0) + (ev.get("dewiki_phrase") or 0)
    return authoritative, authoritative or corpus > 0


def translation_status(ev: dict, english: str) -> str:
    """confirmed | contradicted | unknown — does an authoritative source pair the term with this English equivalent?"""
    english = clean_english(english)
    if not english:
        return "unknown"
    en = _norm(english)
    pairs = [x for e in ev["iate"] + ev["wikidata"] for x in e["en"]]
    if not pairs:
        return "unknown"
    if any(_norm(p) == en or en in _norm(p) or _norm(p) in en for p in pairs):
        return "confirmed"
    if any(_content_words(english) & _content_words(p) for p in pairs):
        return "confirmed"
    return "contradicted"


def summarise(ev: dict) -> list[str]:
    s = []
    for e in ev["iate"][:1]:
        s.append(f"IATE entry {e['id']}: {', '.join(e['de'][:2])} = {', '.join(e['en'][:2])}")
    for e in ev["wikidata"][:1]:
        s.append(f"Wikidata {e['id']}: {', '.join(e['de'][:2])}" + (f" = {', '.join(e['en'][:2])}" if e["en"] else ""))
    if ev["tum_courses"]:
        s.append(f"{ev['tum_courses']} TUM course title(s)")
    if ev["dwds_hits"] is not None:
        s.append(f"DWDS corpus: {ev['dwds_hits']} occurrence(s)")
    if ev.get("dewiki_phrase") is not None:
        s.append(f"German Wikipedia text: {ev['dewiki_phrase']} article(s) use the phrase")
    if ev["openalex_de"] is not None:
        s.append(f"OpenAlex: {ev['openalex_de']} German-language publication title(s)")
    return s


def source_links(term: str, ev: dict) -> list[dict]:
    from urllib.parse import quote

    links = [{"title": "DWDS", "url": f"https://www.dwds.de/wb/{quote(term)}"}]
    for e in ev["iate"][:1]:
        links.append({"title": f"IATE {e['id']}", "url": f"https://iate.europa.eu/entry/result/{e['id']}"})
    for e in ev["wikidata"][:1]:
        links.append({"title": f"Wikidata {e['id']}", "url": f"https://www.wikidata.org/wiki/{e['id']}"})
    return links


async def reverse_candidates(english: str) -> list[str]:
    """Official German terms for an English term (IATE, Wikidata) — the most reliable correction source."""
    if not english:
        return []
    out: list[str] = []
    for e in (await iate(english, source="en", target="de")) or []:
        if any(_norm(x) == _norm(english) for x in e["en"]):
            out += e["de"][:2]
    for e in (await wikidata(english, lang="en")) or []:
        out += e["de"][:2]
    seen, uniq = set(), []
    for t in out:
        if t and _norm(t) not in seen:
            seen.add(_norm(t))
            uniq.append(t)
    return uniq[:5]


# ---------------------------------------------------------------------------
# Validation of a text

async def extract_terms(llm, text: str, subject: str) -> list[dict]:
    out = await llm.chat_json("evaluator", [
        {"role": "system", "content": "List the German technical terms (Fachbegriffe) used in the text: nouns or noun phrases "
         "with a specific academic meaning in the subject. Copy each term EXACTLY as written in the text (same spelling and "
         "inflection as it appears), and give the standard English academic equivalent. Skip everyday words, names of "
         "people and mathematical symbols."},
        {"role": "user", "content": f"Subject: {subject}\n\nText:\n{text[:6000]}"},
    ], EXTRACT_SCHEMA, priority="low")
    terms, seen = [], set()
    for t in out.get("terms", []):
        term = t["term"].strip().strip("„“\"'")
        if len(term) < 4 or _norm(term) in seen or term not in text:
            continue                     # only terms literally present in the text can be checked and corrected
        if len(term.split()) > 4 or len(term) > 45 or re.search(r"\d|%", term):
            continue                     # sentences and numbers are not terminology
        seen.add(_norm(term))
        terms.append({"term": term, "english": t.get("english", "").strip()})
    return terms


async def validate(db: Database | None, llm, text: str, subject: str = "", progress=None) -> list[dict]:
    terms = await extract_terms(llm, text, subject)
    sem = asyncio.Semaphore(4)

    async def one(t):
        async with sem:
            return t, await evidence(db, lookup_form(t["term"]))

    results = await asyncio.gather(*(one(t) for t in terms))
    findings = []
    for t, ev in results:
        if not ev["online"]:
            findings.append({"term": t["term"], "english": t["english"], "status": "unverified",
                             "reason": "Sources unreachable (offline).", "evidence": [], "sources": []})
            continue
        authoritative, attested_any = attested(ev)
        trans = translation_status(ev, t["english"])
        item = {"term": t["term"], "english": t["english"], "evidence": summarise(ev), "sources": source_links(t["term"], ev)}
        if attested_any:
            if trans == "contradicted":
                pairs = sorted({x for e in ev["iate"] + ev["wikidata"] for x in e["en"]})[:3]
                item.update(status="uncertain_translation",
                            reason=f"The German term is attested, but sources pair it with “{', '.join(pairs)}”, not “{t['english']}”.")
            elif authoritative or (ev["dwds_hits"] or 0) >= 20 or (ev.get("dewiki_phrase") or 0) >= 5:
                item.update(status="valid", reason="Attested in an authoritative termbase or well attested in German usage.")
            else:
                item.update(status="unusual", reason="Rare but attested in German usage or academic literature.")
            findings.append(item)
            continue
        # unattested: a regular German compound of attested words is legitimate, just uncommon
        parts = await compound_parts_attested(lookup_form(t["term"]))
        # look for a verified alternative (official reverse lookups first)
        reverse = await reverse_candidates(clean_english(t["english"]))
        cands = list(reverse)
        if len(cands) < 2:
            try:
                more = await llm.chat_json("evaluator", [
                    {"role": "system", "content": "Suggest the correct standard German academic term(s) for a possibly wrong "
                     "term. Only established terms used in German university teaching or official institutions."},
                    {"role": "user", "content": f"Subject: {subject}\nTerm as written: {t['term']}\nIntended English concept: {t['english']}\n"
                     f"Context: {_context(text, t['term'])}"},
                ], CANDIDATE_SCHEMA, priority="low")
                cands += [c for c in more.get("candidates", []) if _norm(c) != _norm(t["term"])]
            except Exception:  # noqa: BLE001
                pass
        best, best_conf = None, False
        for c in cands[:5]:
            cev = await evidence(db, c)
            auth, att = attested(cev)
            if auth or (cev["dwds_hits"] or 0) >= 20:
                # replace automatically only if an authoritative termbase ties the candidate to the same concept
                # and the two terms share a word stem (termbase aliases can name a related but different concept)
                # "used nowhere" is only meaningful for single words: ordinary phrases rarely occur verbatim
                zero = (not attested_any and (ev["dwds_hits"] or 0) == 0 and len(lookup_form(t["term"]).split()) == 1)
                truncation = c.lower() in t["term"].lower()                 # 'Einlagen' for 'Einlagengeldbestand' drops meaning
                # multi-word phrases are never replaced automatically: in live runs every such replacement was
                # wrong ('Satzung der EZB' → full statute title, 'Rechtlicher Rahmen der EZB-Satzung' → 'Rechtsrahmen')
                multi = len(lookup_form(t["term"]).split()) > 1
                confident = (not multi and lexical_overlap(t["term"], c) and not truncation and
                             (c in reverse or (auth and (same_concept(t["english"], cev) or zero))))
                if best is None or (confident and not best_conf):
                    best, best_conf = (c, cev), confident
                if confident:
                    break
        unattested = (f"“{t['term']}” is not attested in IATE, Wikidata, the TUM catalogue, the DWDS corpus, German "
                      f"Wikipedia or German academic titles")
        if best and best_conf:
            how = ("an official termbase gives it for the same English concept" if best[0] in reverse or same_concept(t["english"], best[1])
                   else "it is an established termbase entry sharing the word stem, and the original is used nowhere")
            item.update(status="incorrect", suggestion=best[0],
                        reason=f"{unattested}; “{best[0]}” is the established term ({how}).",
                        suggestion_evidence=summarise(best[1]), sources=source_links(best[0], best[1]))
        elif parts and len(lookup_form(t["term"]).split()) > 1:
            item.update(status="valid", reason="A phrase of ordinary, well-attested German words."
                        + (f" A related established term is “{best[0]}” (not changed: phrases are never replaced "
                           "automatically)." if best else ""), alternative=best[0] if best else None)
        elif parts:
            item.update(status="unusual",
                        reason=f"Not attested as a whole, but a regular German compound of attested words ({' + '.join(parts)})."
                               + (f" The established term may be “{best[0]}”." if best else ""),
                        suggestion=None, alternative=best[0] if best else None)
        elif best:
            item.update(status="unverified", alternative=best[0],
                        reason=f"{unattested}. Possibly “{best[0]}” is meant — not changed automatically because no "
                               "termbase confirms it is the same concept.", sources=source_links(best[0], best[1]))
        else:
            item.update(status="unverified", reason=f"{unattested}, and no verified alternative was found. Check this term.")
        down = sorted(set(ev.get("unavailable", []) + (best[1].get("unavailable", []) if best else [])))
        if down and item["status"] != "valid":
            item["unavailable"] = down
            item["reason"] += (f" Note: {' and '.join(down)} could not be reached during this check, so the verdict may be "
                               "incomplete; run the check again later.")
        findings.append(item)
    order = {"incorrect": 0, "uncertain_translation": 1, "unverified": 2, "unusual": 3, "valid": 4}
    findings.sort(key=lambda f: order.get(f["status"], 9))
    return findings


def _context(text: str, term: str, width: int = 160) -> str:
    i = text.find(term)
    return text[max(0, i - width): i + len(term) + width] if i >= 0 else ""


def _inflect(base: str, ending: str) -> str:
    if not ending or " " in base:
        return base
    if base.endswith("e") and ending in ("e", "en", "es"):
        ending = {"e": "", "en": "n", "es": "s"}[ending]
    elif base.endswith(("s", "z", "ß", "x")) and ending == "s":
        ending = "es"
    return base + ending


def apply_corrections(obj, findings: list[dict]):
    """Replace only terms judged incorrect *and* backed by a verified alternative."""
    fixes = [(f["term"], f["suggestion"]) for f in findings if f["status"] == "incorrect" and f.get("suggestion")]

    def walk(x):
        if isinstance(x, str):
            for a, b in fixes:
                # also inflected forms (genitive/plural/dative endings), carrying the ending over:
                # 'Hauptleitungszinssatzes' → 'Leitzinses', 'Mindestreservierungen' → 'Mindestreserven'
                x = re.sub(rf"(?<![\wäöüß]){re.escape(a)}(es|en|er|ern|s|n|e)?(?![\wäöüß])",
                           lambda m, b=b: _inflect(b, m.group(1) or ""), x)
            return x
        if isinstance(x, list):
            return [walk(i) for i in x]
        if isinstance(x, dict):
            return {k: walk(v) for k, v in x.items()}
        return x

    return walk(obj), len(fixes)
