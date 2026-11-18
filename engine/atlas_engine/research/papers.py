"""Scientific publications via OpenAlex (primary) and arXiv.

Peer review is never guessed from the title. A work counts as peer-reviewed
only if OpenAlex lists it as an article/review published in a journal
(primary location source type = journal). arXiv or other repository-only items
are labelled preprints.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .http import FetchError, fetch, fetch_json


def _abstract(inv: dict | None) -> str:
    if not inv:
        return ""
    pos = []
    for word, idxs in inv.items():
        for i in idxs:
            pos.append((i, word))
    return " ".join(w for _, w in sorted(pos))


def classify(work: dict) -> dict:
    loc = work.get("primary_location") or {}
    src = loc.get("source") or {}
    stype = src.get("type")
    wtype = work.get("type")
    peer = wtype in ("article", "review") and stype == "journal" and not (src.get("display_name") or "").lower().startswith("arxiv")
    preprint = wtype == "preprint" or stype == "repository" or "arxiv" in (src.get("display_name") or "").lower()
    if stype == "conference" and wtype == "article":
        peer = True  # conference proceedings are refereed in most fields; labelled as proceedings
    return {"peer_reviewed": bool(peer and not preprint), "preprint": bool(preprint), "venue": src.get("display_name"),
            "venue_type": stype, "work_type": wtype}


STATUS = {"openalex_limited": False}


def _openalex_key() -> str | None:
    try:
        from ..config import get_paths
        from ..db import Database
        return Database(get_paths()).get_setting("openalex.api_key") or None
    except Exception:  # noqa: BLE001
        return None


async def openalex(query: str, *, kind: str = "any", limit: int = 10, since: int | None = None, language: str | None = None,
                   sort: str | None = None) -> list[dict]:
    """OpenAlex works. Without an API key requests share a free daily budget per IP; when it is used up
    OpenAlex answers 429 — then STATUS['openalex_limited'] is set and callers fall back to Crossref."""
    filters = ["has_abstract:true"]
    if kind == "review":
        filters.append("type:review")
    elif kind == "article":
        filters.append("type:article|review")
    if since:
        filters.append(f"from_publication_date:{since}-01-01")
    if language:
        filters.append(f"language:{language}")
    try:
        params = {
            "search": query, "filter": ",".join(filters), "per-page": limit,
            "select": "id,doi,display_name,publication_year,type,cited_by_count,authorships,primary_location,open_access,"
                      "abstract_inverted_index,language,best_oa_location,relevance_score",
        }
        if sort:
            params["sort"] = sort
        key = _openalex_key()
        if key:
            params["api_key"] = key
        d = await fetch_json("https://api.openalex.org/works", params, ttl=7 * 86400)
    except FetchError as e:
        if e.status == 429:
            STATUS["openalex_limited"] = True
        return []
    out = []
    for w in d.get("results", []):
        cls = classify(w)
        oa = w.get("open_access") or {}
        best = w.get("best_oa_location") or {}
        authors = [a.get("author", {}).get("display_name") for a in w.get("authorships", [])][:6]
        institutions = sorted({i.get("display_name") for a in w.get("authorships", []) for i in a.get("institutions", []) if i.get("display_name")})[:5]
        out.append({
            "kind": "paper",
            "title": w.get("display_name"),
            "authors": ", ".join(a for a in authors if a) + (" et al." if len(w.get("authorships", [])) > 6 else ""),
            "year": w.get("publication_year"),
            "url": w.get("doi") or (w.get("primary_location") or {}).get("landing_page_url") or w.get("id"),
            "publisher": cls["venue"],
            "description": _abstract(w.get("abstract_inverted_index"))[:1200],
            "access": "open" if oa.get("is_oa") else "paid",
            "language": w.get("language"),
            "source": "openalex",
            "metadata": {**cls, "citations": w.get("cited_by_count"), "doi": w.get("doi"), "openalex_id": w.get("id"),
                         "oa_url": best.get("pdf_url") or oa.get("oa_url"), "institutions": institutions,
                         "relevance": w.get("relevance_score")},
            "verification": {"method": "OpenAlex record", "source": "api.openalex.org"},
        })
    return out


_STOP = {"the", "and", "for", "with", "from", "how", "what", "why", "does", "are", "its", "into", "over", "than", "that",
         "this", "which", "their", "between", "about", "versus", "achieve", "role", "using"}


def relevance(query: str, item: dict) -> float:
    """Share of the query's significant words found in title + description (cheap pre-filter before reading)."""
    words = {w.lower()[:6] for w in re.findall(r"[A-Za-z\u00c0-\u017f][\w\-]{2,}", query) if w.lower() not in _STOP}
    if not words:
        return 1.0
    hay = ((item.get("title") or "") + " " + (item.get("description") or "")).lower()
    return sum(1 for w in words if w in hay) / len(words)


async def arxiv(query: str, limit: int = 8) -> list[dict]:
    # A whole sentence as one phrase matches nothing and arXiv then returns an unrelated date listing;
    # use the significant words, all required.
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", query) if w.lower() not in _STOP][:5]
    if not words:
        return []
    q = " AND ".join(f"all:{w}" for w in words)
    try:
        r = await fetch("https://export.arxiv.org/api/query", {"search_query": q, "max_results": limit, "sortBy": "relevance"}, ttl=7 * 86400)
    except FetchError:
        return []
    if r["status"] >= 400:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    try:
        root = ET.fromstring(r["text"])
    except ET.ParseError:
        return []
    out = []
    for e in root.findall("a:entry", ns):
        title = re.sub(r"\s+", " ", e.findtext("a:title", "", ns)).strip()
        if not title or title.lower().startswith("error"):
            continue
        link = e.findtext("a:id", "", ns)
        journal = e.findtext("arxiv:journal_ref", None, ns)
        doi = e.findtext("arxiv:doi", None, ns)
        authors = [a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)]
        out.append({
            "kind": "paper", "title": title, "authors": ", ".join(authors[:6]) + (" et al." if len(authors) > 6 else ""),
            "year": int(e.findtext("a:published", "0000", ns)[:4]), "url": link,
            "publisher": journal or "arXiv",
            "description": re.sub(r"\s+", " ", e.findtext("a:summary", "", ns)).strip()[:1200],
            "access": "open", "source": "arxiv",
            "metadata": {"preprint": journal is None, "peer_reviewed": False, "journal_ref": journal, "doi": doi,
                         "venue": "arXiv", "note": "Published version: " + journal if journal else "arXiv preprint — not peer-reviewed"},
            "verification": {"method": "arXiv API record", "source": "export.arxiv.org"},
        })
    return out


async def crossref(query: str, limit: int = 8) -> list[dict]:
    """Crossref (the DOI registry; no key). Records are journal articles, but Crossref does not record peer
    review, so they are never labelled peer-reviewed."""
    import html as htmllib

    try:
        d = await fetch_json("https://api.crossref.org/works", {
            "query": query, "rows": limit, "filter": "type:journal-article",
            "select": "DOI,title,container-title,published,author,abstract,is-referenced-by-count,type",
        }, ttl=7 * 86400)
    except FetchError:
        return []
    out = []
    for w in d.get("message", {}).get("items", []):
        title = (w.get("title") or [""])[0]
        if not title:
            continue
        authors = [" ".join(x for x in (a.get("given"), a.get("family")) if x) for a in (w.get("author") or [])][:6]
        year = ((w.get("published") or {}).get("date-parts") or [[None]])[0][0]
        abstract = re.sub(r"<[^>]+>", " ", htmllib.unescape(w.get("abstract") or ""))
        out.append({
            "kind": "paper", "title": title, "authors": ", ".join(authors), "year": year,
            "url": f"https://doi.org/{w['DOI']}", "publisher": (w.get("container-title") or [None])[0],
            "description": re.sub(r"\s+", " ", abstract).strip()[:1200], "access": "unknown", "source": "crossref",
            "language": w.get("language"),
            "metadata": {"peer_reviewed": None, "preprint": False, "venue": (w.get("container-title") or [None])[0],
                         "work_type": "journal article", "citations": w.get("is-referenced-by-count"),
                         "doi": w["DOI"], "note": "Journal article (Crossref record; peer-review status not recorded)"},
            "verification": {"method": "Crossref DOI record", "source": "api.crossref.org"},
        })
    return out
