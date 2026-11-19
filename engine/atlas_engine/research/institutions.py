"""Library Research sources — ONLY the LMU University Library and the Bayerische Staatsbibliothek.

Discovery paths (one independent path per institution, so one outage never blocks the other):

  LMU  UB der LMU München — the B3Kat union catalogue of the Bavarian Library Network (BVB), into which
       UB LMU catalogues, queried through its open SRU interface and filtered to records held by LMU
       (holding codes DE-19 and its branch libraries DE-19-…, MARC field 049).
       The LMU OPAC itself (opac.ub.lmu.de, VuFind) refuses API access and disallows automated
       access to /Search/Results in robots.txt; ATLAS respects that and links to it for the user only.
  BSB  Bayerische Staatsbibliothek — its own catalogue OPACplus (Primo), local scope "MyInstitution"
       (robots.txt allows search, crawl-delay 5 s), and the Münchener DigitalisierungsZentrum (MDZ,
       digitale-sammlungen.de), the BSB's digital library, whose search covers the OCR full text of
       digitised BSB holdings.

Full text is read only where it is genuinely open: MDZ page OCR (hOCR), or catalogue links marked
"kostenfrei" (free) in the institution's MARC record. Licensed e-resources are reported as
restricted and never accessed. robots.txt is checked before any document is fetched.

Request discipline: ≥3 s between requests to B3Kat (the server temporarily refuses clients that
ask too fast — observed), 5 s for OPACplus (its crawl-delay), 1 s for MDZ; results cached 7 days.
"""
from __future__ import annotations

import asyncio
import html as htmllib
import re
import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import quote, urlparse

from .http import MIN_INTERVAL, FetchError, fetch, fetch_json

B3KAT_SRU = "http://bvbr.bib-bvb.de:5661/bvb01sru"
PRIMO = "https://opacplus.bsb-muenchen.de/primaws/rest/pub/pnxs"
PRIMO_VID = "49BVB_BSB:NDE"
MDZ_SEARCH = "https://www.digitale-sammlungen.de/api/search"
MDZ_OCR = "https://api.digitale-sammlungen.de/ocr/{id}/{page}"
MDZ_MANIFEST = "https://api.digitale-sammlungen.de/iiif/presentation/v2/{id}/manifest"
TTL = 7 * 86400

MIN_INTERVAL.update({"bvbr.bib-bvb.de:5661": 3.0, "opacplus.bsb-muenchen.de": 5.0,
                     "www.digitale-sammlungen.de": 1.0, "api.digitale-sammlungen.de": 1.0})

INSTITUTIONS = {
    "lmu": {"name": "Universitätsbibliothek der LMU München", "short": "UB der LMU",
            "holding": re.compile(r"^DE-19(-|$)"), "catalogue": "https://opac.ub.lmu.de/"},
    "bsb": {"name": "Bayerische Staatsbibliothek", "short": "Bayerische Staatsbibliothek",
            "holding": re.compile(r"^DE-12(-|$)"), "catalogue": "https://opacplus.bsb-muenchen.de/"},
}


class InstitutionUnavailable(RuntimeError):
    def __init__(self, inst: str, what: str, detail: str):
        super().__init__(f"{INSTITUTIONS[inst]['short']}: {what} ({detail})")
        self.inst, self.what, self.detail = inst, what, detail


@dataclass
class Record:
    """One catalogue entry, possibly held by both institutions (merged by BV number)."""
    title: str
    authors: list[str] = field(default_factory=list)
    year: str | None = None
    publisher: str | None = None
    bv: str | None = None
    institutions: set[str] = field(default_factory=set)
    found_via: set[str] = field(default_factory=set)          # "B3Kat (LMU holdings)", "BSB OPACplus", "MDZ"
    subjects: list[str] = field(default_factory=list)
    medium: str | None = None                                  # book / e-book / journal / digitised / …
    links: list[dict] = field(default_factory=list)            # {"url", "free": bool, "kind": "fulltext|toc|publisher|digitised"}
    mdz_id: str | None = None                                  # bsb12345678 when digitised by the MDZ
    mdz_pages: list[int] = field(default_factory=list)         # pages where the MDZ full-text search matched
    licence: str | None = None
    score: float = 0.0
    primo_id: str | None = None                                # BSB OPACplus (Alma) record id
    open_access: bool = False                                   # flagged open access by the institution's catalogue
    rank: int | None = None                                     # position in the institution's own relevance ranking

    def catalogue_links(self) -> list[dict]:
        out = []
        if self.bv and "bsb" in self.institutions:
            out.append({"institution": "bsb", "label": "BSB-Katalog (OPACplus)",
                        "url": f"https://opacplus.bsb-muenchen.de/title/{self.bv}"})
        if self.bv and "lmu" in self.institutions:
            out.append({"institution": "lmu", "label": "LMU-Katalog (Suche nach BV-Nummer)",
                        "url": f"https://opac.ub.lmu.de/Search/Results?lookfor={self.bv}&type=AllFields"})
        if self.bv:
            out.append({"institution": "bvb", "label": "Gateway Bayern (Bestände)",
                        "url": f"https://gateway-bayern.de/{self.bv}"})
        if self.mdz_id:
            out.append({"institution": "bsb", "label": "Digitale Sammlungen der BSB (MDZ)",
                        "url": f"https://www.digitale-sammlungen.de/view/{self.mdz_id}"})
        return out

    def key(self) -> str:
        return self.bv or self.mdz_id or re.sub(r"\W+", "", self.title.lower())[:80]


# --------------------------------------------------------------------------------------- robots.txt
_robots: dict[str, tuple[float, urllib.robotparser.RobotFileParser | None]] = {}
UA_NAME = "ATLAS"


async def allowed(url: str) -> bool:
    """Respect robots.txt of document hosts (cached for a day). Unreachable robots.txt → allowed."""
    host = urlparse(url).scheme + "://" + urlparse(url).netloc
    now = time.time()
    if host not in _robots or now - _robots[host][0] > 86400:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = await fetch(host + "/robots.txt", ttl=86400, timeout=10)
            rp.parse(r["text"].splitlines() if r["status"] < 400 else [])
        except FetchError:
            rp = None
        _robots[host] = (now, rp)
    rp = _robots[host][1]
    return True if rp is None else rp.can_fetch(UA_NAME, url)


# --------------------------------------------------------------------------------------- MARC helpers
def _sub(field_xml: str, code: str) -> list[str]:
    return [htmllib.unescape(x).strip() for x in re.findall(rf'<(?:marc:)?subfield\b[^>]*\bcode="{code}"[^>]*>(.*?)</(?:marc:)?subfield>', field_xml, re.S)]


def _fields(rec: str, tag: str) -> list[str]:
    # attribute order differs between servers (B3Kat: tag first; OPACplus: ind1/ind2 first)
    return re.findall(rf'<(?:marc:)?datafield\b[^>]*\btag="{tag}"[^>]*>(.*?)</(?:marc:)?datafield>', rec, re.S)


def _clean_title(t: str) -> str:
    t = htmllib.unescape(re.sub(r"<[^>]+>", "", t))             # search-hit highlighting (<em>)
    t = re.sub(r"[\x98\u02dc](.*?)[\x9c\u0153]", r"\1", t)     # MARC non-sorting markers (˜Dieœ → Die)
    t = re.sub(r"[\x98\x9c]", "", t)
    return re.sub(r"\s*[/:;,.]\s*$", "", re.sub(r"\s+", " ", t)).strip()


def parse_marc(rec: str) -> Record | None:
    f245 = _fields(rec, "245")
    if not f245:
        return None
    title = _clean_title(" : ".join(x for x in (_sub(f245[0], "a") + _sub(f245[0], "b")) if x))
    authors = [re.sub(r"<<([^>]*)>>", r"\1", a) for f in _fields(rec, "100") + _fields(rec, "700") for a in _sub(f, "a")][:6]
    year = None
    for f in _fields(rec, "264") + _fields(rec, "260"):
        m = re.search(r"(1[4-9]\d\d|20\d\d)", " ".join(_sub(f, "c")))
        if m:
            year = m.group(1)
            break
    pub = next((p for f in _fields(rec, "264") for p in _sub(f, "b")), None)
    bv = None
    m = re.search(r'<(?:marc:)?controlfield\b[^>]*tag="001"[^>]*>(BV\d+)<', rec)
    if m:
        bv = m.group(1)
    else:
        m = re.search(r"\(DE-604\)(BV\d+)", rec)
        bv = m.group(1) if m else None
    holders = [h for f in _fields(rec, "049") for h in _sub(f, "a")]
    insts = {k for k, v in INSTITUTIONS.items() if any(v["holding"].match(h) for h in holders)}
    links = []
    for f in _fields(rec, "856"):
        for u in _sub(f, "u"):
            notes = " ".join(_sub(f, "z") + _sub(f, "x") + _sub(f, "3") + _sub(f, "y")).lower()
            kind = ("toc" if "inhaltsverzeichnis" in notes or "inhaltstext" in notes or "klappentext" in notes
                    else "digitised" if "digitale-sammlungen" in u or "mdz-nbn-resolving" in u
                    else "fulltext" if "volltext" in notes or "kostenfrei" in notes or "digitalisierung" in notes
                    else "publisher" if "verlag" in notes else "link")
            links.append({"url": htmllib.unescape(u), "free": "kostenfrei" in notes or "digitale-sammlungen" in u
                          or "mdz-nbn-resolving" in u, "kind": kind, "note": notes[:80]})
    subjects = list(dict.fromkeys(a for t in ("650", "651", "689") for f in _fields(rec, t) for a in _sub(f, "a")))[:10]
    online = any(l["kind"] in ("fulltext", "digitised") for l in links) or "online resource" in rec.lower()
    mdz = next((re.search(r"(bsb\d{8})", l["url"]).group(1) for l in links if re.search(r"bsb\d{8}", l["url"])), None)
    return Record(title=title, authors=authors, year=year, publisher=pub, bv=bv, institutions=insts, subjects=subjects,
                  medium="digitised" if mdz else ("online" if online else "print"), links=links, mdz_id=mdz)


# --------------------------------------------------------------------------------------- LMU via B3Kat
def cql(terms: list[str], index: str = "marcxml.title") -> str:
    return " and ".join(f'{index}="{t.replace(chr(34), "")}"' for t in terms if t.strip())


async def lmu_search(queries: list[str], per_query: int = 50) -> list[Record]:
    """B3Kat SRU, filtered to records held by UB LMU (DE-19…). Raises InstitutionUnavailable."""
    out: list[Record] = []
    failures = 0
    for q in queries:
        try:
            r = await fetch(B3KAT_SRU, {"version": "1.1", "operation": "searchRetrieve", "query": q,
                                        "maximumRecords": per_query, "recordSchema": "marcxml"}, ttl=TTL, timeout=40)
        except FetchError as e:
            failures += 1
            last = str(e)
            continue
        if r["status"] >= 400:
            failures += 1
            last = f"HTTP {r['status']}"
            continue
        for rec in r["text"].split("<record ")[1:]:
            p = parse_marc(rec)
            if p and "lmu" in p.institutions:
                p.institutions = {"lmu"} | ({"bsb"} if "bsb" in p.institutions else set())
                p.found_via.add("B3Kat-SRU (Bestände der LMU)")
                out.append(p)
    if queries and failures == len(queries):
        raise InstitutionUnavailable("lmu", "Katalog nicht erreichbar", f"B3Kat SRU: {last}")
    return out


# --------------------------------------------------------------------------------------- BSB OPACplus
def _clean(v) -> str:
    s = v[0] if isinstance(v, list) and v else (v or "")
    s = re.sub(r"\$\$Q.*$", "", htmllib.unescape(str(s)))
    s = re.sub(r"<<([^>]*)>>", r"\1", s)                      # MARC non-sorting brackets: "Hek, Arie <<van der>>"
    return re.sub(r"\s*\|\s*Verfasser.*$", "", s).strip()


async def bsb_search(queries: list[str], per_query: int = 20, open_access: bool = False) -> list[Record]:
    """BSB OPACplus, local catalogue. open_access=True applies the catalogue's own 'Open Access' filter."""
    out: list[Record] = []
    failures = 0
    last = ""
    for q in queries:
        params = {"q": f"any,contains,{q}", "vid": PRIMO_VID, "tab": "LibraryCatalog", "scope": "MyInstitution",
                  "limit": per_query, "offset": 0, "lang": "de", "inst": "49BVB_BSB", "pcAvailability": "false",
                  "getMore": 0, "conVoc": "true", "skipDelivery": "Y", "sort": "rank"}
        if open_access:
            params["qInclude"] = "facet_tlevel,exact,open_access"
        try:
            d = await fetch_json(PRIMO, params, ttl=TTL, timeout=40)
        except FetchError as e:
            failures += 1
            last = str(e)
            continue
        for rank, doc in enumerate(d.get("docs", [])):
            p = doc.get("pnx", {})
            disp = p.get("display", {})
            title = _clean(disp.get("title"))
            if not title:
                continue
            bv = (disp.get("lds15") or [None])[0]
            fmt = " ".join(disp.get("format") or []).lower()
            typ = (disp.get("type") or [""])[0]
            out.append(Record(
                title=_clean_title(title), authors=[_clean(a) for a in (disp.get("creator") or [])][:6] or
                ([_clean(disp.get("lds04"))] if disp.get("lds04") else []),
                year=re.search(r"\d{4}", _clean(disp.get("creationdate")) or "") and
                re.search(r"\d{4}", _clean(disp.get("creationdate"))).group(0),
                publisher=_clean(disp.get("publisher")) or None, bv=bv, institutions={"bsb"}, found_via={"BSB-Katalog (OPACplus)"},
                subjects=[_clean(s) for s in (disp.get("lds33") or disp.get("subject") or [])][:10],
                medium="online" if "online" in fmt or typ in ("journal", "article") and "online" in fmt else typ or "print",
                primo_id=(p.get("control", {}).get("recordid") or [None])[0], open_access=open_access, rank=rank))
            if open_access:
                out[-1].found_via = {"BSB-Katalog (Open-Access-Filter)"}
    if queries and failures == len(queries):
        raise InstitutionUnavailable("bsb", "Katalog nicht erreichbar", f"OPACplus: {last}")
    return out


async def bsb_marc(bv: str) -> Record | None:
    """The authoritative MARC record from OPACplus (gives 856 links with 'kostenfrei' flags)."""
    try:
        r = await fetch(f"https://opacplus.bsb-muenchen.de/title/{bv}", {"format": "marc"}, ttl=TTL, timeout=40)
    except FetchError:
        return None
    if r["status"] >= 400 or "<datafield" not in r["text"]:
        return None
    return parse_marc(r["text"])


async def bsb_open_access_link(rec: Record) -> dict | None:
    """Where an open-access title in the BSB catalogue actually lives: the catalogue's electronic delivery
    service names the package; BSB's own link resolver redirects to the document location."""
    if not rec.primo_id:
        return None
    try:
        d = await fetch_json(f"https://opacplus.bsb-muenchen.de/primaws/rest/pub/edelivery/{rec.primo_id}",
                             {"vid": PRIMO_VID, "lang": "de"}, ttl=TTL, timeout=40)
    except FetchError:
        return None
    for svc in d.get("electronicServices") or []:
        if str(svc.get("licenceExist")).lower() == "true":
            continue                       # licensed (not open) — never accessed
        url = svc.get("serviceUrl") or ""
        if url.startswith("/"):
            url = "https://opacplus.bsb-muenchen.de" + url
        target = await resolve_redirect(url)
        if target:
            return {"url": target, "free": True, "kind": "fulltext", "note": f"Open Access über den Linkresolver der BSB ({svc.get('packageName') or 'Paket'})",
                    "resolver": url}
    return None


async def resolve_redirect(url: str) -> str | None:
    """Follow redirects without downloading the document body."""
    import httpx
    from .http import _throttle, blocked
    if blocked(urlparse(url).netloc):
        return None
    try:
        await _throttle(urlparse(url).netloc)
        async with httpx.AsyncClient(timeout=40, follow_redirects=True, headers={"User-Agent": "ATLAS/1.0 (personal study app)"}) as c:
            async def go():
                async with c.stream("GET", url) as r:
                    return str(r.url)
            return await asyncio.wait_for(go(), timeout=60)
    except (httpx.TransportError, httpx.TimeoutException, asyncio.TimeoutError):
        return None


# --------------------------------------------------------------------------------------- BSB digital collections (MDZ)
async def mdz_search(query: str, n: int = 10) -> list[Record]:
    try:
        d = await fetch_json(MDZ_SEARCH, {"query": query, "handler": "simple-all", "ocrContext": 1, "pageSize": n}, ttl=TTL, timeout=40)
    except FetchError as e:
        raise InstitutionUnavailable("bsb", "Digitale Sammlungen nicht erreichbar", str(e)) from e
    out = []
    for doc in d.get("docs", []):
        prov = doc.get("provenance") or ""
        if "Bayerische Staatsbibliothek" not in prov:
            continue      # MDZ also hosts other institutions' material — not in scope
        pages = []
        for sn in doc.get("ocrSnippets") or []:
            for pg in sn.get("pages") or []:
                m = re.search(r"_(\d{5})$", pg.get("id", ""))
                if m:
                    pages.append(int(m.group(1)))
        title = doc.get("title") or doc.get("label") or (doc.get("titles") or [""])[0] if isinstance(doc.get("titles"), list) else doc.get("title")
        out.append(Record(
            title=_clean_title(str(title or doc.get("id"))), authors=(doc.get("authors") or [])[:6],
            year=(re.search(r"\d{4}", str(doc.get("publicationDate") or "")) or [None])[0] if doc.get("publicationDate") else None,
            publisher=", ".join(doc.get("publishers") or []) or None, institutions={"bsb"}, found_via={"Volltextsuche der Digitalen Sammlungen (MDZ)"},
            medium="digitised", mdz_id=doc.get("id"), mdz_pages=list(dict.fromkeys(pages))[:12]))
    return out


async def mdz_details(rec: Record) -> None:
    """Title, BV number and licence from the IIIF manifest of a digitised BSB item."""
    try:
        m = await fetch_json(MDZ_MANIFEST.format(id=rec.mdz_id), ttl=TTL, timeout=40)
    except FetchError:
        return
    rec.licence = m.get("license")
    for sa in m.get("seeAlso") or []:
        mm = re.search(r"/title/(BV\d+)", sa.get("@id", ""))
        if mm:
            rec.bv = mm.group(1)
    label = m.get("label")
    if isinstance(label, str) and (not rec.title or rec.title == rec.mdz_id):
        rec.title = label


def hocr_text(h: str) -> str:
    lines = re.findall(r"<span class=['\"]ocr_line['\"][^>]*>(.*?)</span>\s*(?=<span class=['\"]ocr_line|</p>|</div>)", h, re.S)
    if not lines:
        lines = [h]
    out = []
    for l in lines:
        t = htmllib.unescape(re.sub(r"<[^>]+>", " ", l))
        out.append(re.sub(r"\s+", " ", t).strip())
    text = "\n".join(x for x in out if x)
    return re.sub(r"(\w)\s*-\s*\n(\w)", r"\1\2", text)     # join hyphenated line breaks


async def mdz_page(mdz_id: str, page: int) -> str | None:
    try:
        r = await fetch(MDZ_OCR.format(id=mdz_id, page=page), ttl=TTL, timeout=40)
    except FetchError:
        return None
    if r["status"] >= 400:
        return None
    return hocr_text(r["text"])


# --------------------------------------------------------------------------------------- open documents (PDF / HTML)
async def open_document(url: str, terms: list[str], max_pages: int = 8, limit: int = 9000, open_hint: bool = False,
                        _depth: int = 0) -> dict:
    """Fetch a free full text and return the most relevant pages with page numbers.
    {"ok", "pages": [(page_no, text)], "total_pages", "url", "error"}"""
    from .http import blocked
    if blocked(urlparse(url).netloc):
        return {"ok": False, "error": "Netzwerkfehler (simulierter Ausfall)"}
    if not await allowed(url):
        return {"ok": False, "error": "robots.txt des Servers erlaubt keinen automatisierten Zugriff"}
    import io

    import httpx
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True,
                                     headers={"User-Agent": "ATLAS/1.0 (personal study app; local)"}) as c:
            r = await asyncio.wait_for(c.get(url), timeout=150)      # total deadline (httpx limits each read only)
    except (httpx.TransportError, httpx.TimeoutException, asyncio.TimeoutError) as e:
        return {"ok": False, "error": f"Netzwerkfehler ({type(e).__name__})"}
    if r.status_code in (401, 403):
        if open_hint:
            return {"ok": False, "error": f"Open Access, aber {urlparse(str(r.url)).netloc} verweigert automatisierten Zugriff (HTTP {r.status_code}) – Link selbst öffnen"}
        return {"ok": False, "restricted": True, "error": f"Zugang beschränkt (HTTP {r.status_code})"}
    if r.status_code >= 400:
        return {"ok": False, "error": f"HTTP {r.status_code}"}
    ctype = r.headers.get("content-type", "").lower()
    pages: list[tuple[int, str]] = []
    if "pdf" in ctype or r.content[:5] == b"%PDF-":
        try:
            import pymupdf as fitz
            doc = fitz.open(stream=io.BytesIO(r.content), filetype="pdf")
            total = doc.page_count
            pages = [(i + 1, doc[i].get_text()) for i in range(total)]
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"PDF-Textextraktion fehlgeschlagen ({type(e).__name__})"}
    elif "html" in ctype or "text" in ctype:
        # a landing page that declares its PDF (Highwire/Google Scholar meta tags, used by DSpace, OJS, publishers)
        m = re.search(r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)', r.text) or \
            re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']citation_pdf_url', r.text)
        if m and _depth == 0:
            from urllib.parse import urljoin
            pdf = urljoin(str(r.url), htmllib.unescape(m.group(1)))
            d = await open_document(pdf, terms, max_pages, limit, open_hint, _depth=1)
            if d.get("ok"):
                d["landing_page"] = str(r.url)
                return d
        from .pages import html_to_text
        t = html_to_text(r.text, 60000).get("text") or ""
        if re.search(r"(log ?in|anmelden|sign in|shibboleth|access denied|purchase|kaufen)", t[:3000], re.I) and len(t) < 4000:
            return {"ok": False, "restricted": True, "error": "die Seite verlangt eine Anmeldung oder einen Kauf"}
        chunk = 3000
        pages = [(None, t[i:i + chunk]) for i in range(0, len(t), chunk)]
        total = None
    else:
        return {"ok": False, "error": f"nicht unterstützter Dokumenttyp ({ctype or 'unbekannt'})"}
    if sum(len(p[1]) for p in pages) < 400:
        return {"ok": False, "error": "das PDF hat keine Textebene (Scans ohne OCR)" if total else
                "die Seite enthält keinen lesbaren Text (Startseite oder JavaScript nötig)"}
    stems = [t.lower()[:7] for t in terms if len(t) > 3]

    def rel(p):
        low = p[1].lower()
        return sum(low.count(s) for s in stems)

    ranked = sorted(pages, key=rel, reverse=True)[:max_pages]
    ranked.sort(key=lambda p: (p[0] or 0))
    keep, used = [], 0
    for p in ranked:
        if used > limit:
            break
        keep.append((p[0], p[1][: max(800, limit - used)]))
        used += len(keep[-1][1])
    return {"ok": True, "pages": keep, "total_pages": total, "url": str(r.url), "kind": "pdf" if total else "html"}


# --------------------------------------------------------------------------------------- relevance
def relevance(rec: Record, terms: list[str] | list[list[str]]) -> float:
    """Best match against any one search concept: the share of that concept's words (5-letter stems, so
    'Steuern' matches 'Steuer', 'Steuerrecht') found in title + subject headings. Matching against the union of
    all keywords punished every record that matched only one concept."""
    hay = (rec.title + " " + " ".join(rec.subjects)).lower()
    groups = [g if isinstance(g, list) else [g] for g in terms]
    best = 0.0
    for g in groups:
        words = [w.lower()[:5] for k in g for w in re.findall(r"[\wÄÖÜäöüß]{4,}", k)]
        if words:
            best = max(best, sum(1 for w in words if w in hay) / len(words))
    return best


async def mdz_hit_pages(mdz_id: str, terms: list[str], n: int = 4) -> list[int]:
    """Pages of a digitised BSB item where the terms occur most (IIIF content search of the MDZ)."""
    from collections import Counter
    counts: Counter = Counter()
    for t in terms[:2]:
        try:
            d = await fetch_json(f"https://api.digitale-sammlungen.de/iiif/services/search/v1/{mdz_id}", {"q": t}, ttl=TTL, timeout=40)
        except FetchError:
            continue
        for res in d.get("resources") or []:
            m = re.search(r"/canvas/(\d+)", res.get("on", ""))
            if m and int(m.group(1)) > 4:          # skip title pages
                counts[int(m.group(1))] += 1
    return [p for p, _ in counts.most_common(n)]


def merge(records: list[Record]) -> list[Record]:
    """De-duplicate by BV number (else MDZ id / normalised title); keep every institution and path."""
    by: dict[str, Record] = {}
    for r in records:
        k = r.key()
        if k in by:
            o = by[k]
            o.institutions |= r.institutions
            o.found_via |= r.found_via
            o.links += [l for l in r.links if l["url"] not in {x["url"] for x in o.links}]
            o.mdz_id = o.mdz_id or r.mdz_id
            o.mdz_pages = list(dict.fromkeys(o.mdz_pages + r.mdz_pages))
            o.subjects = list(dict.fromkeys(o.subjects + r.subjects))[:12]
            o.year = o.year or r.year
            o.authors = o.authors or r.authors
            if r.medium == "digitised":
                o.medium = "digitised"
        else:
            by[k] = r
    return list(by.values())


async def gather_independent(**coros):
    """Run each institution's searches concurrently; collect failures per institution instead of failing."""
    names = list(coros)
    res = await asyncio.gather(*coros.values(), return_exceptions=True)
    return dict(zip(names, res))


def bsb_catalogue_url(bv: str) -> str:
    return f"https://opacplus.bsb-muenchen.de/title/{quote(bv)}"
