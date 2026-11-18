"""Fetch a web page or PDF and extract readable text plus basic metadata."""
from __future__ import annotations

import io
import re

from bs4 import BeautifulSoup

from .http import FetchError, fetch


def html_to_text(html: str, limit: int = 20000) -> dict:
    soup = BeautifulSoup(html, "lxml")
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    meta = soup.find("meta", attrs={"name": "description"}) or soup.find("meta", attrs={"property": "og:description"})
    desc = meta.get("content", "").strip() if meta else ""
    lang = (soup.html.get("lang") if soup.html else None) or ""
    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "form", "svg", "aside"]):
        t.decompose()
    main = soup.find("main") or soup.find(attrs={"role": "main"}) or soup.find("article") or soup.body or soup
    text = main.get_text("\n", strip=True)
    text = re.sub(r"\n{3,}", "\n\n", text)
    links = []
    for a in main.find_all("a", href=True)[:300]:
        href = a["href"]
        label = a.get_text(" ", strip=True)
        if label and len(label) < 160:
            links.append({"href": href, "text": label})
    return {"title": title, "description": desc, "text": text[:limit], "lang": lang[:5], "links": links}


async def fetch_page(url: str, limit: int = 20000, ttl: float = 3 * 86400) -> dict:
    """Return {ok, status, url, title, description, text, kind, fetched_at}. Never raises for HTTP errors."""
    try:
        r = await fetch(url, ttl=ttl, browser=True, timeout=30)
    except FetchError as e:
        return {"ok": False, "status": e.status, "url": url, "error": str(e)}
    out = {"ok": r["status"] < 400, "status": r["status"], "url": r["url"], "fetched_at": r["fetched_at"]}
    if not out["ok"]:
        return out
    ctype = r["headers"].get("content-type", "")
    if "pdf" in ctype or url.lower().endswith(".pdf"):
        out.update(await _pdf_text(r["url"], limit))
        return out
    out.update(html_to_text(r["text"], limit))
    out["kind"] = "html"
    return out


async def _pdf_text(url: str, limit: int) -> dict:
    """PDFs need the raw bytes, which the text cache cannot hold: fetch directly."""
    import httpx

    from .http import BROWSER_UA

    try:
        async with httpx.AsyncClient(timeout=40, follow_redirects=True, headers={"User-Agent": BROWSER_UA}) as c:
            r = await c.get(url)
        import pymupdf as fitz

        doc = fitz.open(stream=io.BytesIO(r.content), filetype="pdf")
        meta = doc.metadata or {}
        pages = doc.page_count
        text = "\n".join(doc[i].get_text() for i in range(min(pages, 12)))
        return {"kind": "pdf", "title": meta.get("title") or "", "description": "", "text": text[:limit],
                "pages": pages, "author": meta.get("author") or "", "lang": ""}
    except Exception as e:  # noqa: BLE001
        return {"kind": "pdf", "title": "", "description": "", "text": "", "error": f"pdf: {type(e).__name__}"}
