"""Books: discover candidates, verify every title against bibliographic catalogues.

Candidates come from two places: (1) the local model's suggestions of standard
works (introductory → advanced), and (2) Open Library subject search. A book is
only kept if Open Library or Google Books returns a record whose title and
author match. Edition data, publishers and years come from the catalogue, never
from the model. Free versions are only reported when a legitimate source
provides them (Internet Archive public-domain scans, OpenStax, Project Gutenberg).
"""
from __future__ import annotations

import asyncio
import re
from difflib import SequenceMatcher

from ..textutil import concept_key
from .http import FetchError, fetch_json

CANDIDATE_SCHEMA = {
    "type": "object",
    "properties": {
        "books": {
            "type": "array",
            "minItems": 6,
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "author": {"type": "string"},
                    "level": {"type": "string", "enum": ["introductory", "intermediate", "advanced", "reference"]},
                    "why": {"type": "string"},
                    "relevant_chapters": {"type": "string"},
                },
                "required": ["title", "author", "level", "why", "relevant_chapters"],
            },
        }
    },
    "required": ["books"],
}

LEVEL_TO_DIFFICULTY = {"introductory": "foundation", "intermediate": "intermediate", "advanced": "advanced", "reference": "advanced"}


def _norm(s: str) -> str:
    s = re.sub(r"[:;(].*$", "", s or "")  # drop subtitles
    return concept_key(s)


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def _author_match(wanted: str, authors: list[str]) -> bool:
    w = {p for p in concept_key(wanted).split() if len(p) > 2}
    for a in authors or []:
        if w & {p for p in concept_key(a).split() if len(p) > 2}:
            return True
    return False


async def model_candidates(llm, subject: str, focus: str, language: str) -> list[dict]:
    out = await llm.chat_json("research", [
        {"role": "system", "content": "You are an academic librarian. Recommend only books you are confident exist, "
         "with the exact title and the principal author's surname. Prefer widely used university textbooks and classic "
         "references. Do not invent editions, years or URLs."},
        {"role": "user", "content": f"Subject: {subject}\nFocus: {focus}\n"
         f"List the best books from introductory to advanced level, including standard university textbooks"
         f"{' and important German-language textbooks (Lehrbücher)' if language == 'de' else ''}. "
         "For each: why it is recommended (one sentence) and which chapters/parts matter for the focus "
         "(say 'whole book' if unsure)."},
    ], CANDIDATE_SCHEMA, priority="low")
    return out.get("books", [])


async def openlibrary_lookup(title: str, author: str) -> dict | None:
    try:
        d = await fetch_json("https://openlibrary.org/search.json", {
            "title": title, "author": author, "limit": 5,
            "fields": "key,title,subtitle,author_name,first_publish_year,edition_count,publisher,isbn,ia,ebook_access,"
                      "number_of_pages_median,language,cover_i,public_scan_b,subject",
        }, ttl=30 * 86400)
    except FetchError:
        return None
    best, score = None, 0.0
    for doc in d.get("docs", []):
        s = _similar(title, doc.get("title", ""))
        if s > score and _author_match(author, doc.get("author_name", [])):
            best, score = doc, s
    return best if best and score >= 0.72 else None


async def googlebooks_lookup(title: str, author: str) -> dict | None:
    try:
        d = await fetch_json("https://www.googleapis.com/books/v1/volumes", {
            "q": f'intitle:"{title}" inauthor:{author.split()[-1] if author else ""}', "maxResults": 5, "printType": "books",
        }, ttl=30 * 86400)
    except FetchError:
        return None
    for it in d.get("items", []):
        v = it.get("volumeInfo", {})
        if _similar(title, v.get("title", "")) >= 0.72 and _author_match(author, v.get("authors", [])):
            return {"title": v.get("title"), "subtitle": v.get("subtitle"), "authors": v.get("authors", []),
                    "publisher": v.get("publisher"), "published": v.get("publishedDate"), "description": v.get("description"),
                    "pages": v.get("pageCount"), "language": v.get("language"), "link": v.get("infoLink"),
                    "isbn": [i["identifier"] for i in v.get("industryIdentifiers", []) if i.get("type", "").startswith("ISBN")]}
    return None


async def openstax_catalog() -> list[dict]:
    try:
        d = await fetch_json("https://openstax.org/apps/cms/api/v2/pages/", {
            "type": "books.Book", "fields": "title,book_state,webview_rex_link,high_resolution_pdf_url,slug", "limit": 250,
        }, ttl=14 * 86400)
        return [b for b in d.get("items", []) if b.get("book_state") in ("live", "new_edition_available")]
    except FetchError:
        return []


async def openlibrary_subject(subject: str, limit: int = 12) -> list[dict]:
    try:
        d = await fetch_json("https://openlibrary.org/search.json", {
            "q": f'subject:"{subject}"', "sort": "editions", "limit": limit,
            "fields": "key,title,author_name,first_publish_year,edition_count,publisher,ia,ebook_access,public_scan_b",
        }, ttl=14 * 86400)
        return d.get("docs", [])
    except FetchError:
        return []


async def find_books(llm, subject: str, focus: str, language: str = "en") -> list[dict]:
    candidates = await model_candidates(llm, subject, focus, language)
    stax = await openstax_catalog()

    async def verify(c: dict) -> dict | None:
        ol = await openlibrary_lookup(c["title"], c["author"])
        gb = None if ol else await googlebooks_lookup(c["title"], c["author"])
        if not ol and not gb:
            return None
        rec: dict = {
            "kind": "book",
            "difficulty": LEVEL_TO_DIFFICULTY.get(c["level"], "intermediate"),
            "rationale_hint": c["why"],
            "metadata": {"chapters": c.get("relevant_chapters"), "level": c["level"]},
            "verification": {"method": "catalogue match", "source": "Open Library" if ol else "Google Books",
                             "matched_title": (ol or gb)["title"]},
            "source": "openlibrary" if ol else "googlebooks",
        }
        if ol:
            clean_title = re.sub(r"\s+by\s+[^:]+$", "", ol["title"]) if _author_match(c["author"], [ol["title"].rsplit(" by ", 1)[-1]]) else ol["title"]
            rec.update({
                "title": clean_title + (f": {ol['subtitle']}" if ol.get("subtitle") else ""),
                "authors": ", ".join(ol.get("author_name", [])[:4]),
                "year": ol.get("first_publish_year"),
                "publisher": (ol.get("publisher") or [None])[0],
                "url": f"https://openlibrary.org{ol['key']}",
            })
            rec["metadata"].update({
                "editions": ol.get("edition_count"), "first_published": ol.get("first_publish_year"),
                "isbn": (ol.get("isbn") or [None])[0], "pages": ol.get("number_of_pages_median"),
                "ebook_access": ol.get("ebook_access"),
            })
            if ol.get("ebook_access") == "public" and ol.get("ia"):
                rec["metadata"]["free_version"] = "Public-domain scan on the Internet Archive"
                rec["metadata"]["free_url"] = f"https://archive.org/details/{ol['ia'][0]}"
                rec["access"] = "free_online"
            elif ol.get("ebook_access") == "borrowable":
                rec["metadata"]["free_version"] = "Borrowable from the Internet Archive lending library (free account)"
                rec["access"] = "registration"
            else:
                rec["access"] = "paid"
        else:
            rec.update({
                "title": gb["title"] + (f": {gb['subtitle']}" if gb.get("subtitle") else ""),
                "authors": ", ".join(gb.get("authors", [])[:4]),
                "year": int(gb["published"][:4]) if gb.get("published", "")[:4].isdigit() else None,
                "publisher": gb.get("publisher"), "url": gb.get("link"), "description": (gb.get("description") or "")[:600],
                "access": "paid",
            })
            rec["metadata"].update({"isbn": (gb.get("isbn") or [None])[0], "pages": gb.get("pages")})
        for b in stax:
            if _similar(rec["title"], b["title"]) > 0.85:
                rec["access"] = "open"
                rec["metadata"]["free_version"] = "OpenStax (openly licensed, free)"
                rec["metadata"]["free_url"] = b.get("webview_rex_link") or f"https://openstax.org/details/books/{b['slug']}"
        return rec

    results = await asyncio.gather(*(verify(c) for c in candidates))
    books = [r for r in results if r]
    # OpenStax books on the subject that the model did not mention
    words = {w for w in concept_key(subject).split() if len(w) > 3}
    for b in stax:
        if words and words & set(concept_key(b["title"]).split()) and not any(_similar(b["title"], x["title"]) > 0.85 for x in books):
            books.append({
                "kind": "book", "title": b["title"], "authors": "OpenStax", "publisher": "OpenStax (Rice University)",
                "url": b.get("webview_rex_link") or f"https://openstax.org/details/books/{b['slug']}",
                "access": "open", "difficulty": "foundation", "source": "openstax",
                "metadata": {"free_version": "OpenStax (openly licensed, free)", "free_url": b.get("webview_rex_link")},
                "verification": {"method": "OpenStax catalogue", "source": "openstax.org"},
                "rationale_hint": "Free, openly licensed university-level textbook.",
            })
    # de-duplicate by normalised title
    seen, uniq = set(), []
    for b in books:
        k = _norm(b["title"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(b)
    return uniq
