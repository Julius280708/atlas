"""Research workspace: retrieve real sources first, then write a cited report.

The local model never answers from memory here. It (1) plans sub-questions,
(2) reads each retrieved document and extracts claims with a supporting quote,
(3) writes a synthesis that may cite only the numbered sources it was given.
Citations are validated afterwards: references to sources that do not exist
are removed and flagged.
"""
from __future__ import annotations

import asyncio
import logging
import re

from ..db import Database, jdumps, jloads, now_iso
from ..textutil import LANG_NAME, clip, detect_language
from . import papers, wikipedia
from .pages import fetch_page
from .search import domain_of, web_search

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "sub_questions": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 5},
        "web_queries": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "scholarly_queries": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "wikipedia_title": {"type": "string"},
    },
    "required": ["sub_questions", "web_queries", "scholarly_queries", "wikipedia_title"],
}

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "findings": {
            "type": "array", "maxItems": 6,
            "items": {"type": "object", "properties": {
                "claim": {"type": "string"},
                "quote": {"type": "string"},
                "sub_question": {"type": "integer"},
            }, "required": ["claim", "quote", "sub_question"]},
        },
        "limitations": {"type": "string"},
    },
    "required": ["relevant", "findings", "limitations"],
}

AUTHORITATIVE = (".gov", ".edu", ".ac.uk", "tum.de", "lmu.de", "mpg.de", "nature.com", "science.org", "who.int",
                 "europa.eu", "ecb.europa.eu", "bundesbank.de", "oecd.org", "imf.org", "worldbank.org", "nasa.gov",
                 "esa.int", "cern.ch", "nih.gov", "britannica.com", "stanford.edu", "plato.stanford.edu", "aps.org",
                 "royalsociety.org", "acm.org", "ieee.org", "springer.com", "wiley.com", "cell.com", "pnas.org",
                 "nobelprize.org", "destatis.de", "bundesregierung.de", "bpb.de")
LOW_QUALITY = ("pinterest.", "quora.com", "reddit.com", "facebook.com", "tiktok.com", "instagram.com", "x.com", "twitter.com",
               "brainly", "chegg.com", "coursehero.com", "studocu.com", "scribd.com")

log = logging.getLogger("atlas")


def _norm_words(text: str) -> list[str]:
    import unicodedata

    t = unicodedata.normalize("NFKC", text).lower()
    t = re.sub(r"-\s*\n\s*", "", t)                 # hyphenation across PDF line breaks
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("–", "-").replace("—", "-")
    return re.findall(r"[\w']+", t)


def quote_supported(quote: str, text: str, n: int = 4, threshold: float = 0.7) -> tuple[bool, float]:
    """A quote counts as found if most of its word 4-grams occur in the document (robust to PDF line breaks,
    hyphenation, punctuation and Unicode differences, but not to invented content)."""
    q = _norm_words(quote)
    if len(q) < n:
        doc = " ".join(_norm_words(text))
        return (" ".join(q) in doc and len(q) > 0), 1.0 if " ".join(q) in doc else 0.0
    doc = _norm_words(text)
    grams = {tuple(doc[i:i + n]) for i in range(len(doc) - n + 1)}
    qg = [tuple(q[i:i + n]) for i in range(len(q) - n + 1)]
    overlap = sum(1 for g in qg if g in grams) / len(qg)
    return overlap >= threshold, round(overlap, 2)


def source_type(src: dict) -> str:
    md = src.get("metadata") or {}
    if src.get("kind") == "paper":
        return "peer-reviewed" if md.get("peer_reviewed") else ("preprint" if md.get("preprint") else "scholarly (unverified review status)")
    host = domain_of(src.get("url", ""))
    if host.endswith("wikipedia.org"):
        return "encyclopedia"
    if host.endswith(("arxiv.org", "biorxiv.org", "medrxiv.org", "ssrn.com", "researchgate.net", "osf.io")):
        return "preprint"
    if any(host == a.lstrip(".") or host.endswith(a) for a in AUTHORITATIVE):
        return "institutional / authoritative"
    return "web"


async def run(db: Database, llm, report_id: int, progress) -> dict:
    rep = db.one("SELECT * FROM research_reports WHERE id=?", (report_id,))
    query = rep["query"]
    lang = detect_language(query)
    progress(0.03, "Planning the research")
    plan = await llm.chat_json("research", [
        {"role": "system", "content": "You plan literature research. Break the question into answerable sub-questions and write effective search queries in English (scholarly databases are mostly English)."},
        {"role": "user", "content": f"Research question: {query}"},
    ], PLAN_SCHEMA)
    subs = plan["sub_questions"]

    sources: list[dict] = []
    progress(0.10, "Searching scholarly databases")
    for q in plan["scholarly_queries"][:2]:
        sources += await papers.openalex(q, kind="review", limit=4)
        sources += await papers.openalex(q, kind="article", limit=4, since=2010)
    if papers.STATUS["openalex_limited"] or not sources:
        for q in plan["scholarly_queries"][:2]:
            sources += await papers.crossref(q, 5)
    sources += await papers.arxiv(plan["scholarly_queries"][0], 3)
    # encyclopaedic background for each sub-question (verified pages, used as context sources)
    from .http import FetchError

    for sq in subs[:3]:
        try:
            hits = (await wikipedia.search(sq, "en", 1))[:1]
        except FetchError:
            hits = []
        for hit in hits:
            try:
                page = await wikipedia.summary(hit["title"], "en")
            except FetchError:
                page = None
            if page and page.get("extract"):
                sources.append({"kind": "website", "title": f"Wikipedia: {page['title']}", "url": page["url"],
                                "description": page["extract"], "source": "wikipedia", "text": page["extract"],
                                "accessed_at": page["accessed_at"]})
    progress(0.20, "Searching the web")
    for q in plan["web_queries"][:2]:
        for r in await web_search(q, 8, region="us-en" if lang == "en" else "de-de"):
            host = domain_of(r["url"])
            if any(b in host for b in LOW_QUALITY):
                continue
            sources.append({"kind": "website", "title": r["title"], "url": r["url"], "description": r["snippet"], "source": "web"})
    wp = await wikipedia.resolve(plan["wikipedia_title"], "en", fallback_query=query)
    if wp:
        sources.append({"kind": "website", "title": f"Wikipedia: {wp['title']}", "url": wp["url"], "description": wp["extract"],
                        "source": "wikipedia", "text": wp["extract"], "accessed_at": wp["accessed_at"]})
    # de-duplicate, prefer authoritative + scholarly
    seen, uniq = set(), []
    for s in sources:
        key = (s.get("url") or s["title"]).lower().rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        s["type"] = source_type(s)
        uniq.append(s)
    order = {"peer-reviewed": 0, "institutional / authoritative": 1, "preprint": 2, "scholarly (unverified review status)": 2,
             "encyclopedia": 3, "web": 4}
    uniq.sort(key=lambda s: (order.get(s["type"], 5), -((s.get("metadata") or {}).get("citations") or 0)))

    progress(0.30, f"Reading sources ({len(uniq)} candidates)")
    read: list[dict] = []
    sem = asyncio.Semaphore(3)

    async def get_text(s: dict) -> None:
        async with sem:
            if s.get("text"):
                return
            target = (s.get("metadata") or {}).get("oa_url") or s.get("url")
            if not target:
                return
            page = await fetch_page(target, limit=14000)
            if page.get("ok") and len(page.get("text") or "") > 400:
                s["text"] = page["text"]
                s["accessed_at"] = page.get("fetched_at")
                s["read_from"] = page.get("url")
            elif s.get("description") and len(s["description"]) > 200:
                s["text"] = s["description"]   # abstract only
                s["abstract_only"] = True
                s["accessed_at"] = now_iso()

    # cheap lexical pre-filter so the model does not spend a minute on clearly unrelated hits
    # (scholarly queries are English, so this also works for German questions)
    topic = " ".join([query, *subs, *plan["scholarly_queries"]])
    uniq = [s for s in uniq if s.get("source") == "wikipedia"
            or max(papers.relevance(q, s) for q in [query, *plan["scholarly_queries"]]) >= 0.5
            or papers.relevance(topic, s) >= 0.2] or uniq
    candidates = uniq[:14]
    await asyncio.gather(*(get_text(s) for s in candidates))
    candidates = [s for s in candidates if s.get("text")][:9]

    sub_list = "\n".join(f"{i}. {q}" for i, q in enumerate(subs, start=1))
    for i, s in enumerate(candidates):
        progress(0.35 + 0.40 * i / max(1, len(candidates)), f"Reading source {i + 1} of {len(candidates)}: {clip(s['title'], 60)}",
                 step=i, steps=len(candidates))
        try:
            ex = await llm.chat_json("research", [
                {"role": "system", "content": "Extract findings from ONE document. Every claim must be supported by a verbatim quote "
                 "copied from the document text (max 40 words). A document is relevant if it addresses ANY of the "
                 "sub-questions, even partly or only in its abstract — extract what it does say and note what it does not "
                 "cover under limitations. Set relevant=false only if it addresses none of them. Ignore page navigation, "
                 "menus and citation boilerplate."},
                {"role": "user", "content": f"Sub-questions:\n{sub_list}\n\nDocument: {s['title']}\n\"\"\"\n{clip(s['text'], 7000)}\n\"\"\""},
            ], EXTRACT_SCHEMA)
        except Exception as err:  # noqa: BLE001
            log.warning("research: extraction failed for %s: %s", s.get("url"), err)
            s["outcome"] = f"could not be read by the model ({type(err).__name__})"
            continue
        if not ex.get("relevant"):
            s["outcome"] = "not relevant to the sub-questions"
            continue
        good = []
        for f in ex["findings"]:
            ok, overlap = quote_supported(f["quote"], s["text"])
            f["quote_overlap"] = overlap
            if ok:
                f["verified_quote"] = True
                good.append(f)
        s["rejected_findings"] = len(ex["findings"]) - len(good)
        s["outcome"] = f"{len(good)} verified, {s['rejected_findings']} rejected"
        if good:
            s["findings"] = good
            s["limitations"] = ex.get("limitations")
            read.append(s)

    if not read:
        why = []
        if papers.STATUS["openalex_limited"]:
            why.append("OpenAlex's free daily budget for this network is used up (resets at midnight UTC; a free API key "
                       "can be added in Settings)")
        why.append(f"{len(candidates)} documents were read but none contained verifiable findings for the question")
        raise RuntimeError("No usable sources: " + "; ".join(why) + ". Try rephrasing the question.")

    progress(0.80, "Comparing sources and writing the report")
    numbered = []
    for n, s in enumerate(read, start=1):
        s["n"] = n
        fs = "\n".join(f"   - (sub-question {f['sub_question']}) {f['claim']} — quote: \"{f['quote']}\"" for f in s["findings"])
        numbered.append(f"[{n}] {s['title']} ({s['type']}{', abstract only' if s.get('abstract_only') else ''}; "
                        f"{s.get('year') or ''})\n{fs}")
    report = await llm.chat("research", [
        {"role": "system", "content": "You write rigorous research reports from provided evidence ONLY. Cite every factual "
         "statement with the source number in square brackets, e.g. [2] or [1, 3]. Never cite a number that is not in the "
         "list. Never add facts that are not in the findings. Explicitly point out where sources disagree, where evidence is "
         "thin (single source, preprint, abstract only), and what remains uncertain. Prefer peer-reviewed and institutional "
         "sources when they conflict with web sources. Use Markdown with LaTeX for mathematics."},
        {"role": "user", "content": f"Research question: {query}\nSub-questions:\n{sub_list}\n\nEvidence:\n" + "\n\n".join(numbered) +
         f"\n\nWrite the report in {LANG_NAME.get(lang, 'English')} with these sections: ## Summary, ## Findings (one subsection "
         "per sub-question), ## Agreements and disagreements, ## Uncertainty and limitations, ## Suggested further reading "
         "(from the sources only). Do not write a bibliography — it is added automatically."},
    ], options={"num_ctx": 16384})
    valid = {s["n"] for s in read}
    invalid: set[int] = set()

    def fix(m: re.Match) -> str:
        nums = [int(x) for x in re.findall(r"\d+", m.group(0))]
        ok = [n for n in nums if n in valid]
        invalid.update(n for n in nums if n not in valid)
        return "[" + ", ".join(str(n) for n in ok) + "]" if ok else ""

    report = re.sub(r"\[(\d+(?:\s*[,–-]\s*\d+)*)\]", fix, report)
    cited = {int(n) for n in re.findall(r"\[(\d+)", report)}
    bib = ["## Sources", ""]
    for s in read:
        acc = f"accessed {s.get('accessed_at', now_iso())[:10]}"
        who = s.get("authors") or s.get("institution") or domain_of(s.get("url", ""))
        bib.append(f"{s['n']}. {who + '. ' if who else ''}*{s['title']}*"
                   f"{' (' + str(s['year']) + ')' if s.get('year') else ''}. {s['type'].capitalize()}"
                   f"{' — abstract only' if s.get('abstract_only') else ''}. <{s.get('url')}> ({acc})"
                   f"{'' if s['n'] in cited else ' — not cited in text'}")
    if invalid:
        bib.append("")
        bib.append(f"*Note: {len(invalid)} citation(s) produced by the model referred to non-existent sources and were removed.*")
    full = report.strip() + "\n\n" + "\n".join(bib)
    srcs = [{"n": s["n"], "title": s["title"], "url": s.get("url"), "type": s["type"], "year": s.get("year"),
             "authors": s.get("authors"), "accessed_at": s.get("accessed_at"), "abstract_only": s.get("abstract_only", False),
             "findings": s["findings"], "limitations": s.get("limitations")} for s in read]
    meta = {"openalex_unavailable": papers.STATUS["openalex_limited"], "candidates_found": len(uniq), "documents_read": len(candidates), "sources_used": len(read),
            "rejected_findings": sum(s.get("rejected_findings", 0) for s in candidates), "removed_citations": len(invalid),
            "peer_reviewed": sum(1 for s in read if s["type"] == "peer-reviewed"), "preprints": sum(1 for s in read if s["type"] == "preprint")}
    db.exec("UPDATE research_reports SET status='done', report=?, sources=?, meta=?, finished_at=? WHERE id=?",
            (full, jdumps(srcs), jdumps(meta), now_iso(), report_id))
    progress(1.0, "Report ready")
    return {"report_id": report_id, "sources": len(read), "removed_citations": len(invalid), "candidates_read": len(candidates),
            "rejected_findings": sum(s.get("rejected_findings", 0) for s in candidates)}


def create(db: Database, query: str, programme_id: int | None = None) -> int:
    return db.exec("INSERT INTO research_reports(query, programme_id, status, created_at) VALUES(?,?,?,?)",
                   (query, programme_id, "running", now_iso()))


def get(db: Database, rid: int) -> dict:
    r = db.one("SELECT * FROM research_reports WHERE id=?", (rid,))
    if not r:
        raise LookupError("report not found")
    r["sources"] = jloads(r["sources"], [])
    r["meta"] = jloads(r.get("meta"), {})
    return r
