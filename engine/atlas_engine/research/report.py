"""Library → Research: literature research restricted to two institutions.

Only the LMU University Library and the Bayerische Staatsbibliothek are searched (see
institutions.py for the exact interfaces). No OpenAlex, Crossref, arXiv, web search or
Wikipedia here — those remain available to other ATLAS features, not to this one.

Pipeline and stored status (research_reports.status):
  queued → searching (both institutions, independently) → reading (open full texts only)
  → analysing (local model writes from verified findings) → completed | failed | interrupted

Honesty rules
  * A document counts as "read" only if its text was actually retrieved and given to the model.
  * Every claim needs a verbatim quote that is found again in the retrieved text; its page is
    located by ATLAS, not taken from the model.
  * Catalogue entries without accessible full text are listed separately and never cited.
  * Failures keep everything found so far and a diagnosis (stage, institution, cause); they can be retried.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from ..db import Database, jdumps, jloads, now_iso
from ..textutil import LANG_NAME, clip, detect_language
from . import institutions as I

log = logging.getLogger("atlas")

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "sub_questions": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 4},
        "keywords_de": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 4},
        "keywords_en": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "subjects_de": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "historical": {"type": "boolean"},
    },
    "required": ["sub_questions", "keywords_de", "keywords_en", "subjects_de", "historical"],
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
        "position": {"type": "string"},
        "limitations": {"type": "string"},
    },
    "required": ["relevant", "findings", "position", "limitations"],
}

READ_BUDGET = 7          # documents read per report (each takes ~10–25 s of local model time)
ENRICH_BSB = 8           # BSB records whose MARC (links, access flags) is fetched (5 s each: crawl-delay)

ACCESS_LABEL = {
    "read": "Full text accessed and read",
    "read_no_findings": "Full text read — nothing relevant to the question",
    "available_not_read": "Open full text available — not read (outside this report's reading budget)",
    "restricted": "Full text restricted (licensed / login) — not accessed",
    "catalogue_only": "Catalogue entry only — no digital full text",
    "access_failed": "Full text could not be retrieved",
}


# ---------------------------------------------------------------------------- quote verification
def _norm_words(text: str) -> list[str]:
    import unicodedata

    t = unicodedata.normalize("NFKC", text).lower()
    t = re.sub(r"-\s*\n\s*", "", t)                 # hyphenation across line breaks
    t = t.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace("„", '"')
    t = t.replace("–", "-").replace("—", "-").replace("ſ", "s")
    return re.findall(r"[\w']+", t)


def quote_supported(quote: str, text: str, n: int = 4, threshold: float = 0.7) -> tuple[bool, float]:
    """A quote counts as found if most of its word 4-grams occur in the document (robust to line breaks,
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


def locate_page(quote: str, pages: list[tuple]) -> object:
    best, best_ov = None, 0.0
    for pno, text in pages:
        ok, ov = quote_supported(quote, text)
        if ok and ov > best_ov:
            best, best_ov = pno, ov
    return best


# ---------------------------------------------------------------------------- persistence helpers
def _set(db: Database, rid: int, **kw) -> None:
    cols = ", ".join(f"{k}=?" for k in kw)
    db.exec(f"UPDATE research_reports SET {cols} WHERE id=?", (*[jdumps(v) if isinstance(v, (dict, list)) else v for v in kw.values()], rid))


def _meta(db: Database, rid: int) -> dict:
    return jloads(db.scalar("SELECT meta FROM research_reports WHERE id=?", (rid,)), {}) or {}


def _save_meta(db: Database, rid: int, meta: dict) -> None:
    db.exec("UPDATE research_reports SET meta=? WHERE id=?", (jdumps(meta), rid))


class ResearchFailure(RuntimeError):
    def __init__(self, code: str, stage: str, message: str, detail: str = ""):
        super().__init__(message)
        self.code, self.stage, self.detail = code, stage, detail


def _record_dict(r: I.Record, access: str, extra: dict | None = None) -> dict:
    d = {"title": r.title, "authors": r.authors, "year": r.year, "publisher": r.publisher, "bv": r.bv,
         "institutions": sorted(r.institutions), "found_via": sorted(r.found_via), "medium": r.medium,
         "catalogue_links": r.catalogue_links(), "access": access, "access_label": ACCESS_LABEL[access],
         "document_url": None, "licence": r.licence, "relevance": round(r.score, 2)}
    if extra:
        d.update(extra)
    return d


# ---------------------------------------------------------------------------- pipeline
async def run(db: Database, llm, report_id: int, progress) -> dict:
    rep = db.one("SELECT * FROM research_reports WHERE id=?", (report_id,))
    query = rep["query"]
    lang = detect_language(query)
    meta = _meta(db, report_id)
    meta.update({"scope": "LMU University Library + Bayerische Staatsbibliothek only", "started_at": now_iso(),
                 "institutions": {}, "counts": {}, "search_log": []})
    meta.pop("failure", None)
    _set(db, report_id, status="searching", error=None, finished_at=None, meta=meta)
    stage = "planning"
    try:
        # ---- 1. plan --------------------------------------------------------------------------------
        progress(0.02, "Planning the search")
        plan = await llm.chat_json("research", [
            {"role": "system", "content": "You plan a search in two German academic library catalogues (LMU University "
             "Library, Bayerische Staatsbibliothek). Keep exactly the user's scope: do NOT narrow the topic to a country, "
             "period or school unless the user did. Catalogue titles and subject headings are mostly German. Give: 2–4 "
             "sub-questions covering the topic broadly; 1–4 German title keywords (single words, e.g. 'Geldpolitik', "
             "'Zentralbank'); 1–3 English title keywords; 1–3 German subject headings, each a SINGLE established GND "
             "Schlagwort (e.g. 'Geldpolitik', 'Steuer', 'Quantenmechanik', 'Künstliche Intelligenz') — never a phrase like "
             "'Geschichte der Geldpolitik'; add 'Geschichte' as a separate heading only if the question is historical. "
             "historical=true if older (pre-1950) sources are relevant."},
            {"role": "user", "content": f"Research question: {query}"},
        ], PLAN_SCHEMA)
        subs = plan["sub_questions"]
        kw_de = [k for k in plan["keywords_de"] if k.strip()][:4]
        kw_en = [k for k in plan["keywords_en"] if k.strip()][:3]
        subj = [k for k in plan["subjects_de"] if k.strip()][:3]
        terms = list(dict.fromkeys(w for k in kw_de + kw_en + subj for w in re.findall(r"[\wÄÖÜäöüß]{4,}", k)))
        concepts = [[k] for k in kw_de + kw_en + subj if k.strip()]        # relevance = best single-concept match
        meta["plan"] = plan

        # ---- 2. search both institutions independently ------------------------------------------------
        stage = "searching"
        progress(0.08, "Searching the LMU and BSB catalogues")
        # broad first (one established subject heading), then narrower combinations and title words
        lmu_q = [I.cql(subj[:1], "marcxml.subject")]
        if len(subj) >= 2:
            lmu_q.append(I.cql(subj[:2], "marcxml.subject"))
        lmu_q.append(I.cql(kw_de[:1]))
        if kw_en:
            lmu_q.append(I.cql(kw_en[:1]))
        lmu_q = list(dict.fromkeys(q for q in lmu_q if q))[:4]
        bsb_q = list(dict.fromkeys([" ".join(kw_de[:3]), " ".join(kw_en[:2])]))
        mdz_q = " ".join(kw_de[:2] or subj[:2])
        meta["search_log"] = [{"institution": "lmu", "interface": "B3Kat SRU (LMU holdings DE-19…)", "queries": lmu_q},
                              {"institution": "bsb", "interface": "BSB OPACplus (local catalogue)", "queries": bsb_q},
                              {"institution": "bsb", "interface": "BSB digital collections (MDZ full text)", "queries": [mdz_q]}]
        meta["search_log"].insert(2, {"institution": "bsb", "interface": "BSB OPACplus (open-access filter)", "queries": bsb_q[:1]})
        res = await I.gather_independent(lmu=I.lmu_search(lmu_q, 40), bsb=I.bsb_search(bsb_q, 20),
                                         bsb_oa=I.bsb_search(bsb_q[:1], 10, open_access=True), mdz=I.mdz_search(mdz_q, 10))
        records: list[I.Record] = []
        inst = {"lmu": {"status": "ok", "results": 0, "errors": []}, "bsb": {"status": "ok", "results": 0, "errors": []}}
        for name, r in res.items():
            target = "lmu" if name == "lmu" else "bsb"
            if isinstance(r, Exception):
                inst[target]["errors"].append(str(r))
                continue
            inst[target]["results"] += len(r)
            records += r
        for k in inst:
            paths = 1 if k == "lmu" else 3
            if len(inst[k]["errors"]) >= paths:
                inst[k]["status"] = "unavailable"
            elif inst[k]["errors"]:
                inst[k]["status"] = "partial"
            elif inst[k]["results"] == 0:
                inst[k]["status"] = "no_results"
        meta["institutions"] = inst
        _save_meta(db, report_id, meta)
        if all(v["status"] == "unavailable" for v in inst.values()):
            offline = not await _internet_reachable()
            raise ResearchFailure("offline" if offline else "both_unavailable", "searching",
                                  "No internet connection — neither library could be reached." if offline else
                                  "Neither the LMU catalogue nor the BSB catalogue could be reached.",
                                  "; ".join(e for v in inst.values() for e in v["errors"]))
        uniq = I.merge(records)
        for r in uniq:
            r.score = I.relevance(r, concepts)
            if r.rank is not None:      # the BSB catalogue ranks by relevance itself — keep its top results
                r.score = max(r.score, 0.6 - 0.02 * r.rank)
        uniq = [r for r in uniq if r.score >= 0.2] or sorted(uniq, key=lambda r: -r.score)[:10]
        uniq.sort(key=lambda r: (-r.score, r.medium != "digitised"))
        meta["counts"] = {"found": len(records), "unique": len(uniq),
                          "lmu": sum(1 for r in uniq if "lmu" in r.institutions),
                          "bsb": sum(1 for r in uniq if "bsb" in r.institutions)}
        _save_meta(db, report_id, meta)
        if not uniq:
            raise ResearchFailure("no_results", "searching", "No relevant results were found in either library.",
                                  f"queries: {meta['search_log']}")

        # ---- 3. access: which full texts are genuinely open? ------------------------------------------
        progress(0.25, f"Checking access to {min(len(uniq), 60)} catalogue records")
        top = uniq[:60]          # access is known from the record for LMU/MDZ hits; BSB records need one MARC request each
        bsb_need = [r for r in top if "bsb" in r.institutions and r.bv and not r.links and not r.mdz_id][:ENRICH_BSB]
        for i, r in enumerate(bsb_need):
            progress(0.25 + 0.08 * i / max(1, len(bsb_need)), "Reading BSB catalogue records (access information)",
                     step=i, steps=len(bsb_need))
            m = await I.bsb_marc(r.bv)
            if m:
                r.links = m.links
                r.mdz_id = r.mdz_id or m.mdz_id
                r.subjects = r.subjects or m.subjects
                if m.mdz_id:
                    r.medium = "digitised"
        for r in top:
            if r.mdz_id and not r.licence:
                await I.mdz_details(r)
        # MDZ items learn their BV number only now; the same volume can also be digitised twice (e.g. two scans of
        # one 1930 volume) — merge again so it is listed and read once
        seen: dict[tuple, I.Record] = {}
        deduped = []
        for r in sorted(top, key=lambda r: -len(r.mdz_pages)):
            k = (r.bv, re.sub(r"\W+", "", r.title.lower())) if r.bv else (r.key(),)
            if k in seen:
                o = seen[k]
                o.institutions |= r.institutions
                o.found_via |= r.found_via
                continue
            seen[k] = r
            deduped.append(r)
        top = sorted(deduped, key=lambda r: (-r.score, r.medium != "digitised"))
        oa = [r for r in top if r.open_access and not r.mdz_id and not any(l["free"] for l in r.links)][:6]
        for i, r in enumerate(oa):
            progress(0.33, "Locating open-access documents through the BSB link resolver", step=i, steps=len(oa))
            link = await I.bsb_open_access_link(r)
            if link:
                r.links.append(link)
        # classify
        readable, entries = [], []
        for r in top:
            free = [l for l in r.links if l["free"] and l["kind"] in ("fulltext", "digitised", "link")]
            if r.mdz_id:
                readable.append((r, {"how": "mdz"}))
            elif free:
                readable.append((r, {"how": "url", "url": free[0]["url"]}))
            elif any(l["kind"] in ("fulltext", "publisher", "link") for l in r.links) or r.medium == "online":
                entries.append(_record_dict(r, "restricted", {"document_url": next((l["url"] for l in r.links if l["kind"] != "toc"), None)}))
            else:
                entries.append(_record_dict(r, "catalogue_only"))
        meta["counts"].update({"accessible": len(readable), "restricted": sum(1 for e in entries if e["access"] == "restricted"),
                               "catalogue_only": sum(1 for e in entries if e["access"] == "catalogue_only")})
        _save_meta(db, report_id, meta)

        # ---- 4. read ----------------------------------------------------------------------------------
        stage = "reading"
        _set(db, report_id, status="reading")
        docs = []
        readable.sort(key=lambda x: -x[0].score)
        # READ_BUDGET counts documents actually retrieved; failed attempts move on to the next candidate
        attempts = 0
        for i, (r, how) in enumerate(readable):
            if len(docs) >= READ_BUDGET or attempts >= 2 * READ_BUDGET:
                entries.append(_record_dict(r, "available_not_read", {"document_url": how.get("url") or
                                                                      (f"https://www.digitale-sammlungen.de/en/view/{r.mdz_id}" if r.mdz_id else None)}))
                continue
            attempts += 1
            progress(0.35 + 0.15 * len(docs) / READ_BUDGET, f"Retrieving full text {len(docs) + 1} (attempt {attempts}): {clip(r.title, 50)}",
                     step=len(docs), steps=min(READ_BUDGET, len(readable)))
            if how["how"] == "mdz":
                if not r.mdz_pages:          # matched on metadata only: ask the document where the topic is discussed
                    r.mdz_pages = await I.mdz_hit_pages(r.mdz_id, kw_de[:1] + kw_en[:1])
                want = []
                for p in (r.mdz_pages or [])[:4]:
                    want += [p - 1, p, p + 1]
                want = [p for p in dict.fromkeys(want) if p >= 1][:8]
                pages = []
                for p in want:
                    t = await I.mdz_page(r.mdz_id, p)
                    if t and len(t) > 80:
                        pages.append((p, t))
                if not pages:
                    entries.append(_record_dict(r, "access_failed", {"error": "no OCR text on the matching pages"}))
                    continue
                docs.append({"rec": r, "pages": pages, "page_kind": "scan", "url": f"https://www.digitale-sammlungen.de/en/view/{r.mdz_id}",
                             "location": "BSB digital collections (MDZ), digitale-sammlungen.de"})
            else:
                d = await I.open_document(how["url"], terms, open_hint=True)
                if not d.get("ok"):
                    entries.append(_record_dict(r, "restricted" if d.get("restricted") else "access_failed",
                                                {"document_url": how["url"], "error": d.get("error")}))
                    continue
                host = re.sub(r"^www\.", "", re.sub(r"^https?://([^/]+).*$", r"\1", d["url"]))
                docs.append({"rec": r, "pages": d["pages"], "page_kind": "page" if d["kind"] == "pdf" else None, "url": d["url"],
                             "total_pages": d.get("total_pages"), "location": f"{host} (linked from the catalogue record)"})
        meta["counts"]["retrieved"] = len(docs)
        _save_meta(db, report_id, meta)
        if not docs:
            reason = ("Documents were found, but none of their full texts is openly accessible."
                      if not readable else "Documents with open full text were found, but none could be retrieved.")
            raise ResearchFailure("no_fulltext" if not readable else "fulltext_failed", "reading", reason,
                                  f"{len(uniq)} relevant catalogue entries; {len(readable)} with open full text")

        # ---- 5. extract verified findings ------------------------------------------------------------------
        stage = "analysing"
        _set(db, report_id, status="analysing")
        sub_list = "\n".join(f"{i}. {q}" for i, q in enumerate(subs, start=1))
        read_ok = []
        for i, d in enumerate(docs):
            r = d["rec"]
            progress(0.50 + 0.30 * i / max(1, len(docs)), f"Reading document {i + 1} of {len(docs)}: {clip(r.title, 50)}",
                     step=i, steps=len(docs))
            marker = (lambda p: f"[[Scan {p}]]") if d["page_kind"] == "scan" else ((lambda p: f"[[p. {p}]]") if d["page_kind"] else (lambda p: ""))
            text = "\n".join(f"{marker(p)}\n{t}" for p, t in d["pages"])
            try:
                ex = await llm.chat_json("research", [
                    {"role": "system", "content": "Extract findings from ONE document. Every claim must be supported by a "
                     "verbatim quote copied exactly from the document text (max 40 words, original language and spelling, "
                     "including historical spelling). A document is relevant if it addresses ANY sub-question, even partly — but "
                     "it must be about the research topic itself, not merely use the same word in another sense (e.g. the "
                     "statutes of a society are not a national constitution; a customs gazette is a primary source, say so). "
                     "'position' = the author's stance or argument in one or two sentences (empty if none). Ignore page "
                     "headers, navigation and OCR noise."},
                    {"role": "user", "content": f"Sub-questions:\n{sub_list}\n\nDocument: {r.title} ({', '.join(r.authors[:2])}, "
                     f"{r.year or 'n.d.'})\n\"\"\"\n{clip(text, 9000)}\n\"\"\""},
                ], EXTRACT_SCHEMA)
            except Exception as err:  # noqa: BLE001
                from ..llm import OllamaUnavailable
                if isinstance(err, OllamaUnavailable):
                    raise
                log.warning("research: extraction failed for %s: %s", d["url"], err)
                entries.append(_record_dict(r, "access_failed", {"document_url": d["url"], "error": f"the local model could not read it ({type(err).__name__})"}))
                continue
            good = []
            for f in ex.get("findings", []):
                page = locate_page(f["quote"], d["pages"])
                ok, ov = quote_supported(f["quote"], text)
                if ok:
                    f["page"] = page
                    f["page_kind"] = d["page_kind"]
                    good.append(f)
            d["rejected"] = len(ex.get("findings", [])) - len(good)
            if good and ex.get("relevant", True):
                d.update(findings=good, position=ex.get("position") or "", limitations=ex.get("limitations") or "")
                read_ok.append(d)
            else:
                entries.append(_record_dict(r, "read_no_findings", {"document_url": d["url"],
                                                                    "pages_read": [p for p, _ in d["pages"]]}))
        meta["counts"].update({"read": len(docs), "used": len(read_ok), "rejected_quotes": sum(d.get("rejected", 0) for d in docs)})
        _save_meta(db, report_id, meta)
        if not read_ok:
            raise ResearchFailure("no_findings", "analysing", f"{len(docs)} documents were read, but none contained verifiable "
                                  "statements on the question.", "")

        # ---- 6. write -------------------------------------------------------------------------------------
        progress(0.82, "Writing the report from the verified findings")
        for n, d in enumerate(read_ok, start=1):
            d["n"] = n
        evidence = []
        for d in read_ok:
            r = d["rec"]
            fs = "\n".join(f"   - (sub-question {f['sub_question']}; {_pg(f)}) {f['claim']} — \"{f['quote']}\"" for f in d["findings"])
            evidence.append(f"[{d['n']}] {', '.join(r.authors[:2]) or 'Anon.'}: {r.title} ({r.year or 'n.d.'}); "
                            f"held by {', '.join(I.INSTITUTIONS[x]['short'] for x in sorted(r.institutions))}\n"
                            f"   Position: {d['position'] or '—'}\n{fs}")
        body = await llm.chat("research", [
            {"role": "system", "content": "You write rigorous academic research reports from the provided evidence ONLY. "
             "Cite every statement with the source number in square brackets, e.g. [2] or [1, 3]; add the page when the "
             "evidence gives one, e.g. [2, p. 14] or [3, Scan 20]. Never cite a number not in the list, never add facts "
             "from memory. Point out disagreements, thin evidence and what the sources do not cover. Note the age of "
             "historical sources where it matters."},
            {"role": "user", "content": f"Research question: {query}\nSub-questions:\n{sub_list}\n\nEvidence from documents "
             "that were actually read:\n" + "\n\n".join(evidence) +
             f"\n\nWrite in {LANG_NAME.get(lang, 'English')} with exactly these Markdown sections: ## Executive summary "
             "(3–5 sentences), ## Main findings (bullets), ## Thematic analysis (one ### subsection per theme), "
             "## Comparison of academic positions, ## Limitations and research gaps. Do NOT write a quotations section or "
             "bibliography — both are added automatically from the verified evidence."},
        ], options={"num_ctx": 16384})
        valid = {d["n"] for d in read_ok}
        invalid: set[int] = set()

        body = normalize_sections(fix_citations(body, valid, invalid))
        full = _assemble(query, body, read_ok, entries, meta, invalid)
        sources = [{"n": d["n"], **_record_dict(d["rec"], "read", {
            "document_url": d["url"], "location": d["location"], "pages_read": [p for p, _ in d["pages"]],
            "page_kind": d["page_kind"], "findings": d["findings"], "position": d["position"],
            "limitations": d["limitations"]})} for d in read_ok]
        meta["counts"]["removed_citations"] = len(invalid)
        meta["catalogue"] = entries
        meta["finished_stage"] = "completed"
        _set(db, report_id, status="completed", report=full, sources=sources, meta=meta, finished_at=now_iso(), error=None)
        progress(1.0, "Report ready")
        return {"report_id": report_id, "sources": len(read_ok), "read": len(docs), "catalogue_entries": len(entries)}

    except ResearchFailure as f:
        _fail(db, report_id, meta, f.code, f.stage, str(f), f.detail, locals())
        raise
    except asyncio.CancelledError:
        _fail(db, report_id, meta, "interrupted", stage, "The research was interrupted (ATLAS was closed or the task was "
              "cancelled).", "", locals())
        raise
    except Exception as e:  # noqa: BLE001
        from ..llm import LLMError, OllamaUnavailable
        if isinstance(e, OllamaUnavailable):
            code, msg = "model_unavailable", "The local AI model (Ollama) is not running."
        elif isinstance(e, LLMError):
            code, msg = "model_error", f"The local AI model failed: {e}"
        else:
            code, msg = "internal", f"Unexpected error during {stage}: {type(e).__name__}: {e}"
        _fail(db, report_id, meta, code, stage, msg, repr(e), locals())
        raise ResearchFailure(code, stage, msg, repr(e)) from e


_CITE = re.compile(r"\[(\d+(?:\s*,\s*(?:\d+|(?:p\.|S\.|Scan)\s*\d+(?:\s*[–-]\s*\d+)?))*)\]")


def fix_citations(body: str, valid: set[int], invalid: set[int]) -> str:
    """Keep citations to sources that exist; a page reference stays attached to the valid source before it."""
    def fix(m: re.Match) -> str:
        out: list[str] = []
        keep_page = False
        for part in (p.strip() for p in m.group(1).split(",")):
            if part.isdigit():
                n = int(part)
                keep_page = n in valid
                if keep_page:
                    out.append(part)
                else:
                    invalid.add(n)
            elif keep_page:
                out.append(part)
        return "[" + ", ".join(out) + "]" if out else ""
    out = _CITE.sub(fix, body)
    return re.sub(r"[ \t]+([.,;:])", r"\1", out)          # a removed citation must not leave "word ."


REQUIRED = ["Executive summary", "Main findings", "Thematic analysis", "Comparison of academic positions",
            "Limitations and research gaps"]


def normalize_sections(body: str) -> str:
    """Exact required headings (the model varies case and repeats '#'), and never silently missing."""
    body = re.sub(r"^(#{2,6})(\s*#+)+\s*", lambda m: m.group(1) + " ", body, flags=re.M)
    for name in REQUIRED:
        body = re.sub(rf"^#{{1,3}}\s*{re.escape(name)}\s*$", f"## {name}", body, flags=re.M | re.I)
    for name in REQUIRED:
        if not re.search(rf"^## {re.escape(name)}$", body, flags=re.M):
            body = body.rstrip() + f"\n\n## {name}\n\n*The local model did not write this section for this report.*\n"
    return body


async def _internet_reachable() -> bool:
    """Is the internet reachable at all (to tell 'offline' from 'both libraries down')? Uses the endpoint macOS
    itself uses for connectivity checks — not a discovery source."""
    import httpx

    from .http import blocked
    if blocked("captive.apple.com"):
        return False
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get("http://captive.apple.com/hotspot-detect.html")
        return r.status_code < 500
    except Exception:  # noqa: BLE001
        return False


def _pg(f: dict) -> str:
    if f.get("page") is None:
        return "page not identified"
    return f"Scan {f['page']}" if f.get("page_kind") == "scan" else f"p. {f['page']}"


def _fail(db, rid, meta, code, stage, message, detail, scope) -> None:
    """Keep everything found so far, plus a diagnosis, so the report can be inspected and retried."""
    entries = list(scope.get("entries") or [])
    for r in (scope.get("uniq") or [])[:30]:
        if not any(e.get("bv") == r.bv and e.get("title") == r.title for e in entries):
            entries.append(_record_dict(r, "catalogue_only" if not (r.links or r.mdz_id) else "available_not_read"))
    meta["failure"] = {"code": code, "stage": stage, "message": message, "detail": str(detail)[:2000], "at": now_iso()}
    meta.setdefault("attempts", []).append({"at": now_iso(), "code": code, "stage": stage})
    meta["catalogue"] = entries
    _set(db, rid, status="failed", error=message, meta=meta, finished_at=now_iso())


def _assemble(query, body, read_ok, entries, meta, invalid) -> str:
    out = [f"# {query}", "", f"*Sources: LMU University Library and Bayerische Staatsbibliothek only · "
           f"{meta['counts'].get('unique', 0)} relevant catalogue entries · {meta['counts'].get('read', 0)} full texts read · "
           f"{len(read_ok)} used*", "", "## Research question", "", query, "", body.strip(), "", "## Important quotations", ""]
    for d in read_ok:
        for f in d["findings"][:2]:
            out.append(f"> „{f['quote']}“ — [{d['n']}{', ' + _pg(f) if f.get('page') is not None else ''}]")
            out.append("")
    out += ["## Bibliography", "", "### Documents accessed and read", ""]
    for d in read_ok:
        r = d["rec"]
        pages = [p for p, _ in d["pages"]]
        pr = (f"scans {pages[0]}–{pages[-1]}" if d["page_kind"] == "scan" else f"pp. {', '.join(str(p) for p in pages)}"
              if d["page_kind"] else "web text") if pages else ""
        cat = " · ".join(f"[{c['label']}]({c['url']})" for c in r.catalogue_links())
        out.append(f"{d['n']}. {'; '.join(r.authors) or 'Anon.'}: *{r.title}*. {r.publisher + ', ' if r.publisher else ''}"
                   f"{r.year or 'n.d.'}.  \n   Held by: {', '.join(I.INSTITUTIONS[x]['name'] for x in sorted(r.institutions))}"
                   f"{' · BV ' + r.bv if r.bv else ''}  \n   Catalogue: {cat}  \n   Document: <{d['url']}> — {d['location']}  \n"
                   f"   Full text accessed: yes ({pr}){' · licence: ' + r.licence if r.licence else ''}")
    groups = [("Catalogue entries — full text restricted (not accessed)", "restricted"),
              ("Catalogue entries — no digital full text", "catalogue_only"),
              ("Open full text available but not read", "available_not_read"),
              ("Read, but nothing relevant found", "read_no_findings"),
              ("Full text could not be retrieved", "access_failed")]
    for title, key in groups:
        es = [e for e in entries if e["access"] == key]
        if not es:
            continue
        out += ["", f"### {title}", ""]
        for e in es[:15]:
            cat = " · ".join(f"[{c['label']}]({c['url']})" for c in e["catalogue_links"])
            out.append(f"- {'; '.join(e['authors'][:3]) or 'Anon.'}: *{e['title']}* ({e['year'] or 'n.d.'}). "
                       f"{', '.join(I.INSTITUTIONS[x]['short'] for x in e['institutions'])}. {cat}"
                       f"{' · ' + e['error'] if e.get('error') else ''}")
    out += ["", "## Search log", ""]
    for s in meta["search_log"]:
        st = meta["institutions"].get(s["institution"], {})
        out.append(f"- {I.INSTITUTIONS[s['institution']]['short']} — {s['interface']}: {'; '.join(s['queries'])} "
                   f"({st.get('status', '?')}{', ' + str(st.get('results')) + ' results' if st.get('results') is not None else ''})")
    if invalid:
        out += ["", f"*{len(invalid)} citation(s) produced by the model referred to non-existent sources and were removed.*"]
    return "\n".join(out)


# ---------------------------------------------------------------------------- storage
def create(db: Database, query: str, programme_id: int | None = None) -> int:
    return db.exec("INSERT INTO research_reports(query, programme_id, status, created_at, meta) VALUES(?,?,?,?,?)",
                   (query, programme_id, "queued", now_iso(), jdumps({"scope": "LMU University Library + Bayerische Staatsbibliothek only"})))


def reset_for_retry(db: Database, rid: int) -> None:
    meta = _meta(db, rid)
    _set(db, rid, status="queued", error=None, finished_at=None, meta=meta)


def get(db: Database, rid: int) -> dict:
    r = db.one("SELECT * FROM research_reports WHERE id=?", (rid,))
    if not r:
        raise LookupError("report not found")
    r["sources"] = jloads(r["sources"], [])
    r["meta"] = jloads(r.get("meta"), {})
    if r["status"] == "done":          # reports from before the institutional restriction
        r["status"] = "completed"
    if r["status"] == "running":
        r["status"] = "searching"
    return r
