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
        # course names under which the subject is taught (Geldpolitik → Makroökonomik / macroeconomics): course
        # catalogues list "Volkswirtschaftslehre II / Macroeconomics", not "Geldpolitik"
        "broader_de": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
        "broader_en": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
    },
    # broader_* required: left optional, the model omitted them and economics found no course at all
    "required": ["sub_questions", "keywords_de", "keywords_en", "subjects_de", "historical", "broader_de", "broader_en"],
}

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "treatment": {"type": "string", "enum": ["lehrt", "behandelt", "erwaehnt"]},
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
    "required": ["relevant", "treatment", "findings", "position", "limitations"],
}

ACCESS_LABEL = {
    "read": "Volltext abgerufen und gelesen",
    "read_no_findings": "Volltext gelesen – nichts Relevantes zur Frage",
    "read_mentions_only": "Volltext gelesen – erwähnt das Thema nur am Rande (nicht verwendet)",
    "available_not_read": "Freier Volltext vorhanden – nicht gelesen (Lesebudget dieses Berichts erschöpft)",
    "restricted": "Volltext zugangsbeschränkt (Lizenz / Anmeldung) – nicht abgerufen",
    "catalogue_only": "Nur Katalogeintrag – kein digitaler Volltext",
    "access_failed": "Volltext konnte nicht abgerufen werden",
}

READ_BUDGET = 7          # documents read per report (each takes ~10–25 s of local model time)
ENRICH_BSB = 8           # BSB records whose MARC (links, access flags) is fetched (5 s each: crawl-delay)

ACCESS_LABEL_EN_UNUSED = {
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
class _LitStop(Exception):
    """Literature part ended without usable documents — recorded, but the report continues with the other categories."""
    def __init__(self, code: str, message: str, detail: str = ""):
        super().__init__(message)
        self.code, self.detail = code, detail


async def run(db: Database, llm, report_id: int, progress) -> dict:
    from . import learning_resources as LR
    from ..learning.discover import chat_rows

    rep = db.one("SELECT * FROM research_reports WHERE id=?", (report_id,))
    query = rep["query"]
    meta = _meta(db, report_id)
    meta.update({"scope": "Literatur: nur UB der LMU und Bayerische Staatsbibliothek; Lernressourcen: Hochschulen, "
                          "MIT OpenCourseWare/MITx, OPEN vhb, MOOCs, YouTube, PhET/OpenStax",
                 "started_at": now_iso(), "institutions": {}, "counts": {}, "search_log": [], "version": 2})
    meta.pop("failure", None)
    _set(db, report_id, status="searching", error=None, finished_at=None, meta=meta)
    stage = "planning"
    uniq: list[I.Record] = []
    entries: list[dict] = []
    docs: list[dict] = []
    read_ok: list[dict] = []
    try:
        # ---- 1. plan (German and English terms) -----------------------------------------------------------
        progress(0.02, "Die Recherche wird geplant (deutsche und englische Suchbegriffe)")
        plan = await llm.chat_json("research", [
            {"role": "system", "content": "Du planst eine Recherche. Behalte genau den Umfang der Anfrage bei – grenze das "
             "Thema NICHT auf ein Land, eine Epoche oder eine Schule ein, wenn die Anfrage es nicht tut. Gib an: 2–4 "
             "Teilfragen auf Deutsch, die das Thema breit abdecken; 1–4 deutsche Titelstichwörter (Einzelwörter wie in "
             "Buchtiteln, z. B. 'Geldpolitik', 'Zentralbank'); 1–3 englische Fachbegriffe (z. B. 'monetary policy'); 1–3 "
             "deutsche Schlagwörter, je EIN etabliertes GND-Schlagwort (z. B. 'Geldpolitik', 'Quantenmechanik', "
             "'Künstliche Intelligenz') – nie eine Phrase wie 'Geschichte der Geldpolitik'; 'Geschichte' nur als eigenes "
             "Schlagwort, wenn die Frage historisch ist. historical=true, wenn ältere Quellen (vor 1950) wichtig sind. "
             "broader_de/broader_en: 1–3 übergeordnete Fach- bzw. Lehrveranstaltungsbezeichnungen, unter denen das Thema an "
             "Universitäten gelehrt wird (z. B. Geldpolitik → 'Makroökonomik', 'Geld und Kredit' / 'macroeconomics', "
             "'money and banking'; Wirtschaftsgeschichte → 'Wirtschafts- und Sozialgeschichte' / 'economic history'; "
             "Elektromagnetische Felder → 'Elektrodynamik' / 'electromagnetism')."},
            {"role": "user", "content": f"Anfrage: {query}"},
        ], PLAN_SCHEMA)
        if re.search(r"geschichte|history|historisch|historical", " ".join([query] + plan["subjects_de"]), re.I):
            plan["historical"] = True     # a history topic: older sources are the material (the model once said no)
        subs = plan["sub_questions"]
        kw_de = [k for k in plan["keywords_de"] if k.strip()][:4]
        kw_en = [k for k in plan["keywords_en"] if k.strip()][:3]
        subj = [k for k in plan["subjects_de"] if k.strip()][:3]
        terms = list(dict.fromkeys(w for k in kw_de + kw_en + subj for w in re.findall(r"[\wÄÖÜäöüß]{4,}", k)))
        concepts = [[k] for k in kw_de + kw_en + subj if k.strip()]
        meta["plan"] = plan
        stage = "searching"

        # ---- 2. academic literature: ONLY LMU + BSB --------------------------------------------------------
        async def literature() -> None:
            nonlocal uniq, docs, read_ok
            progress(0.05, "Durchsuche die Kataloge der UB der LMU und der Bayerischen Staatsbibliothek")
            lmu_q = [I.cql(subj[:1], "marcxml.subject")]
            if len(subj) >= 2:
                lmu_q.append(I.cql(subj[:2], "marcxml.subject"))
            # textbooks explicitly: the catalogue's form heading "Lehrbuch" (without it a narrow monograph became
            # the main text for Europäische Geschichte; with it: "Einführung in die Wirtschaftsgeschichte",
            # "Geldtheorie und Geldpolitik: Grundlagen")
            lmu_q.append(I.cql(subj[:1] + ["Lehrbuch"], "marcxml.subject"))
            # also with the topic's own term: the plan's first subject heading can be narrower than the topic
            # ("Wissenschaftstheorie der Ökonomie" for Volkswirtschaftslehre)
            lmu_q.append(I.cql(kw_de[:1] + ["Lehrbuch"], "marcxml.subject"))
            lmu_q.append(I.cql(kw_de[:1]))
            if kw_en:
                lmu_q.append(I.cql(kw_en[:1]))
            lmu_q = list(dict.fromkeys(q for q in lmu_q if q))[:6]
            bsb_q = list(dict.fromkeys([" ".join(kw_de[:3]), " ".join(kw_en[:2])]))
            mdz_q = " ".join(kw_de[:2] or subj[:2])
            meta["search_log"] = [
                {"institution": "lmu", "interface": "B3Kat-SRU (Bestände der LMU, DE-19…)", "queries": lmu_q},
                {"institution": "bsb", "interface": "OPACplus der BSB (eigener Katalog)", "queries": bsb_q},
                {"institution": "bsb", "interface": "OPACplus der BSB (Open-Access-Filter)", "queries": bsb_q[:1]},
                {"institution": "bsb", "interface": "Digitale Sammlungen der BSB (MDZ, Volltext)", "queries": [mdz_q]}]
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
                raise _LitStop("offline" if offline else "both_unavailable",
                               "Keine Internetverbindung – keine der beiden Bibliotheken war erreichbar." if offline else
                               "Weder der LMU-Katalog noch der BSB-Katalog war erreichbar.",
                               "; ".join(e for v in inst.values() for e in v["errors"]))
            uniq = I.merge(records)
            for r in uniq:
                r.score = I.relevance(r, concepts)
                if r.rank is not None:
                    r.score = max(r.score, 0.6 - 0.02 * r.rank)
            uniq = [r for r in uniq if r.score >= 0.2] or sorted(uniq, key=lambda r: -r.score)[:10]
            uniq.sort(key=lambda r: (-r.score, r.medium != "digitised"))
            meta["counts"].update({"found": len(records), "unique": len(uniq),
                                   "lmu": sum(1 for r in uniq if "lmu" in r.institutions),
                                   "bsb": sum(1 for r in uniq if "bsb" in r.institutions)})
            _save_meta(db, report_id, meta)
            if not uniq:
                raise _LitStop("no_results", "In keiner der beiden Bibliotheken wurden relevante Titel gefunden.")
            progress(0.15, f"Prüfe den Zugang zu {min(len(uniq), 60)} Katalogeinträgen")
            top = uniq[:60]
            bsb_need = [r for r in top if "bsb" in r.institutions and r.bv and not r.links and not r.mdz_id][:ENRICH_BSB]
            for i, r in enumerate(bsb_need):
                progress(0.15, "Lese Katalogeinträge der BSB (Zugangsinformationen)", step=i, steps=len(bsb_need))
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
            seen: dict[tuple, I.Record] = {}
            deduped = []
            for r in sorted(top, key=lambda r: -len(r.mdz_pages)):
                k = (r.bv, re.sub(r"\W+", "", r.title.lower())) if r.bv else (r.key(),)
                if k in seen:
                    seen[k].institutions |= r.institutions
                    seen[k].found_via |= r.found_via
                    continue
                seen[k] = r
                deduped.append(r)
            top = sorted(deduped, key=lambda r: (-r.score, r.medium != "digitised"))
            uniq = top
            oa = [r for r in top if r.open_access and not r.mdz_id and not any(l["free"] for l in r.links)][:6]
            for i, r in enumerate(oa):
                progress(0.18, "Ermittle Open-Access-Dokumente über den Linkresolver der BSB", step=i, steps=len(oa))
                link = await I.bsb_open_access_link(r)
                if link:
                    r.links.append(link)
            readable = []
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
            _set(db, report_id, status="reading")
            readable.sort(key=lambda x: -x[0].score)
            attempts = 0
            for r, how in readable:
                if len(docs) >= READ_BUDGET or attempts >= 2 * READ_BUDGET:
                    entries.append(_record_dict(r, "available_not_read", {"document_url": how.get("url") or
                                                (f"https://www.digitale-sammlungen.de/view/{r.mdz_id}" if r.mdz_id else None)}))
                    continue
                attempts += 1
                progress(0.22, f"Volltext {len(docs) + 1} wird abgerufen (Versuch {attempts}): {clip(r.title, 50)}",
                         step=len(docs), steps=min(READ_BUDGET, len(readable)))
                if how["how"] == "mdz":
                    if not r.mdz_pages:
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
                        entries.append(_record_dict(r, "access_failed", {"error": "kein OCR-Text auf den Trefferseiten"}))
                        continue
                    docs.append({"rec": r, "pages": pages, "page_kind": "scan", "url": f"https://www.digitale-sammlungen.de/view/{r.mdz_id}",
                                 "location": "Digitale Sammlungen der BSB (MDZ), digitale-sammlungen.de"})
                else:
                    d = await I.open_document(how["url"], terms, open_hint=True)
                    if not d.get("ok"):
                        entries.append(_record_dict(r, "restricted" if d.get("restricted") else "access_failed",
                                                    {"document_url": how["url"], "error": d.get("error")}))
                        continue
                    host = re.sub(r"^www\.", "", re.sub(r"^https?://([^/]+).*$", r"\1", d["url"]))
                    docs.append({"rec": r, "pages": d["pages"], "page_kind": "page" if d["kind"] == "pdf" else None, "url": d["url"],
                                 "total_pages": d.get("total_pages"), "location": f"{host} (im Katalogeintrag verlinkt)"})
            meta["counts"]["retrieved"] = len(docs)
            _save_meta(db, report_id, meta)
            if not docs:
                raise _LitStop("no_fulltext" if not readable else "fulltext_failed",
                               "Es wurden Titel gefunden, aber keiner ihrer Volltexte ist frei zugänglich." if not readable else
                               "Frei zugängliche Volltexte wurden gefunden, konnten aber nicht abgerufen werden.",
                               f"{len(uniq)} relevante Katalogeinträge; {len(readable)} mit freiem Volltext")
            _set(db, report_id, status="analysing")
            sub_list = "\n".join(f"{i}. {q}" for i, q in enumerate(subs, start=1))
            for i, d in enumerate(docs):
                r = d["rec"]
                progress(0.30, f"Dokument {i + 1} von {len(docs)} wird gelesen: {clip(r.title, 50)}", step=i, steps=len(docs))
                marker = (lambda p: f"[[Scan {p}]]") if d["page_kind"] == "scan" else ((lambda p: f"[[S. {p}]]") if d["page_kind"] else (lambda p: ""))
                text = "\n".join(f"{marker(p)}\n{t}" for p, t in d["pages"])
                try:
                    ex = await llm.chat_json("research", [
                        {"role": "system", "content": "Entnimm EINEM Dokument belegte Aussagen. Jede Aussage braucht ein wörtliches "
                         "Zitat, exakt aus dem Text kopiert (höchstens 40 Wörter, Originalsprache und -schreibweise, auch "
                         "historische Schreibweise). claim auf Deutsch. Ein Dokument ist relevant, wenn es EINE der Teilfragen "
                         "zumindest teilweise behandelt – es muss aber das Thema selbst betreffen und darf nicht nur dasselbe "
                         "Wort in anderer Bedeutung verwenden (die Satzung eines Vereins ist keine Staatsverfassung; ein "
                         "Amtsblatt ist eine Primärquelle – sag das). position: Standpunkt oder Argument des Autors in ein bis "
                         "zwei deutschen Sätzen (leer, wenn keiner). treatment: lehrt = das Dokument stellt das Thema selbst dar "
                         "(Lehrbuch, Monografie, Fachaufsatz zum Thema); behandelt = ein Teilaspekt wird ausführlich und "
                         "fachlich besprochen; erwaehnt = das Thema kommt nur am Rande vor (Roman, Lyrik, Biografie, "
                         "Literatur- oder Kulturgeschichte über das Thema, anderes Fach). Seitenköpfe und OCR-Fehler ignorieren."},
                        {"role": "user", "content": f"Teilfragen:\n{sub_list}\n\nDokument: {r.title} ({', '.join(r.authors[:2])}, "
                         f"{r.year or 'o. J.'})\n\"\"\"\n{clip(text, 9000)}\n\"\"\""},
                    ], EXTRACT_SCHEMA)
                except Exception as err:  # noqa: BLE001
                    from ..llm import OllamaUnavailable
                    if isinstance(err, OllamaUnavailable):
                        raise
                    entries.append(_record_dict(r, "access_failed", {"document_url": d["url"], "error": f"das lokale Modell konnte es nicht lesen ({type(err).__name__})"}))
                    continue
                good = []
                for f in ex.get("findings", []):
                    ok, _ = quote_supported(f["quote"], text)
                    if ok:
                        f["page"] = locate_page(f["quote"], d["pages"])
                        f["page_kind"] = d["page_kind"]
                        good.append(f)
                d["rejected"] = len(ex.get("findings", [])) - len(good)
                # a document that only mentions the subject (a literary study quoting Heisenberg for "Quantenmechanik")
                # is not evidence for an explanation of the subject — unless the question is historical, where such
                # sources are the material
                d["treatment"] = ex.get("treatment")
                mentions_only = ex.get("treatment") == "erwaehnt" and not plan.get("historical")
                if good and ex.get("relevant", True) and not mentions_only:
                    d.update(findings=good, position=ex.get("position") or "", limitations=ex.get("limitations") or "")
                    read_ok.append(d)
                else:
                    entries.append(_record_dict(r, "read_mentions_only" if (good and mentions_only) else "read_no_findings",
                                                {"document_url": d["url"], "pages_read": [p for p, _ in d["pages"]]}))
            meta["counts"].update({"read": len(docs), "used": len(read_ok), "rejected_quotes": sum(d.get("rejected", 0) for d in docs)})
            _save_meta(db, report_id, meta)
            if not read_ok:
                raise _LitStop("no_findings", f"{len(docs)} Dokumente wurden gelesen, enthielten aber keine belegbaren Aussagen zur Frage.")

        try:
            await literature()
            meta["literature"] = {"status": "ok"}
        except _LitStop as ls:
            meta["literature"] = {"status": ls.code, "message": str(ls), "detail": ls.detail}
        _save_meta(db, report_id, meta)

        # ---- 3. learning resources: courses, lectures, online courses, videos, materials ---------------------
        stage = "searching"
        _set(db, report_id, status="searching")
        topic = kw_de[0] if kw_de else query
        found = await LR.gather(db, llm, query, list(dict.fromkeys([topic] + kw_de))[:3], kw_en or [query],
                                lambda m: progress(0.45, m),
                                broader_de=[k for k in plan.get("broader_de") or [] if k.strip()][:2],
                                broader_en=[k for k in plan.get("broader_en") or [] if k.strip()][:2])
        meta["resource_search"] = found.pop("_status", {})
        # academic books = the LMU/BSB catalogue entries themselves (the only permitted source for literature)
        book_items = []
        for r in uniq[:12]:
            readd = next((d for d in read_ok if d["rec"] is r), None)
            book_items.append({"category": "books", "kind": "book", "title": r.title, "institution":
                               " · ".join(I.INSTITUTIONS[x]["short"] for x in sorted(r.institutions)),
                               "description": f"{'; '.join(r.authors[:3])} ({r.year or 'o. J.'}){', ' + r.publisher if r.publisher else ''}. "
                                              f"Schlagwörter: {', '.join(r.subjects[:6])}",
                               "url": (r.catalogue_links() or [{}])[0].get("url"), "access":
                               "open" if (r.mdz_id or any(l["free"] for l in r.links)) else ("library"),
                               "language": None, "source": "lmu_bsb", "_rec": r, "_read": readd is not None,
                               "metadata": {"year": r.year, "bv": r.bv}})
        found["books"] = book_items
        _set(db, report_id, status="analysing")
        all_items = [x for cat in ("books", "lectures", "online_courses", "videos", "extras") for x in found.get(cat, [])]
        progress(0.70, f"{len(all_items)} gefundene Ressourcen werden nach Kriterien bewertet")
        await LR.evaluate(llm, all_items, query, chat_rows,
                          terms=kw_de + kw_en + subj + list(plan.get("broader_de") or []) + list(plan.get("broader_en") or []))
        ranked = LR.rank({k: v for k, v in found.items()})
        meta["counts"]["resources_found"] = len(all_items)
        meta["counts"]["resources_kept"] = sum(len(v) for v in ranked.values())
        _save_meta(db, report_id, meta)
        if not read_ok and not any(ranked.values()):
            lit = meta.get("literature", {})
            if lit.get("status") in ("offline", "both_unavailable") and not all_items:
                raise ResearchFailure(lit["status"], "searching", lit["message"], lit.get("detail", ""))
            raise ResearchFailure("no_results", "searching", "Weder in den Bibliotheken noch bei Hochschulen, Kursen oder "
                                  "Lehrvideos wurde etwas Relevantes gefunden.", json_dumps_short(meta.get("resource_search")))

        # ---- 4. write the German report -------------------------------------------------------------------
        stage = "analysing"
        progress(0.85, "Der Bericht wird geschrieben")
        for n, d in enumerate(read_ok, start=1):
            d["n"] = n
        rid_map: dict[str, dict] = {}
        k = 0
        for cat in ("books", "lectures", "online_courses", "videos", "extras"):
            for r in ranked.get(cat, []):
                k += 1
                r["rid"] = f"R{k}"
                rid_map[r["rid"]] = r
        rec = recommend(ranked, bool(plan.get("historical")))
        body = await _write(llm, query, subs, read_ok, ranked, rec)
        valid = {d["n"] for d in read_ok}
        invalid: set[int] = set()
        body = normalize_sections(fix_resource_citations(fix_citations(body, valid, invalid), set(rid_map)))
        full = _assemble2(query, body, read_ok, ranked, rec, entries, meta, invalid)
        sources = [{"n": d["n"], **_record_dict(d["rec"], "read", {
            "document_url": d["url"], "location": d["location"], "pages_read": [p for p, _ in d["pages"]],
            "page_kind": d["page_kind"], "findings": d["findings"], "position": d["position"],
            "limitations": d["limitations"]})} for d in read_ok]
        meta["resources"] = {cat: [{"rid": r["rid"], **LR.describe(r)} for r in items] for cat, items in ranked.items()}
        meta["recommendation"] = {role: (r["rid"] if r else None) for role, r in rec.items()}
        meta["counts"]["removed_citations"] = len(invalid)
        meta["catalogue"] = entries
        meta["finished_stage"] = "completed"
        _set(db, report_id, status="completed", report=full, sources=sources, meta=meta, finished_at=now_iso(), error=None)
        progress(1.0, "Bericht fertig")
        return {"report_id": report_id, "sources": len(read_ok), "resources": meta["counts"]["resources_kept"]}

    except ResearchFailure as f:
        _fail(db, report_id, meta, f.code, f.stage, str(f), f.detail, locals())
        raise
    except asyncio.CancelledError:
        _fail(db, report_id, meta, "interrupted", stage, "Die Recherche wurde unterbrochen (ATLAS wurde geschlossen oder "
              "die Aufgabe abgebrochen).", "", locals())
        raise
    except Exception as e:  # noqa: BLE001
        from ..llm import LLMError, OllamaUnavailable
        if isinstance(e, OllamaUnavailable):
            code, msg = "model_unavailable", "Das lokale KI-Modell (Ollama) läuft nicht."
        elif isinstance(e, LLMError):
            code, msg = "model_error", f"Fehler des lokalen KI-Modells: {e}"
        else:
            code, msg = "internal", f"Unerwarteter Fehler ({stage}): {type(e).__name__}: {e}"
        _fail(db, report_id, meta, code, stage, msg, repr(e), locals())
        raise ResearchFailure(code, stage, msg, repr(e)) from e


def json_dumps_short(x) -> str:
    import json
    return json.dumps(x, ensure_ascii=False)[:1500]


ROLE_DE = {"primary": "Hauptquelle (Lehrbuch oder wissenschaftlicher Text)", "lecture": "Universitäre Vorlesung oder Kurs",
           "video": "Ergänzende Videoreihe", "practice": "Übungen und praktisches Material"}


def recommend(ranked: dict[str, list[dict]], historical: bool = False) -> dict[str, dict | None]:
    """The 3–5 resources to start with — chosen by rule from the evaluated, actually found resources.
    The ranking decides; open access only breaks ties. For a non-historical subject a book from before 1950 is not
    chosen as the primary text (a digitised 19th-century treatise was once picked because it was readable)."""
    def best(items, pred=lambda r: True):
        return next((r for r in items if pred(r) and (r.get("evaluation") or {}).get("relevance") == "hoch"), None) or \
            next((r for r in items if pred(r)), None)

    from .learning_resources import NOT_PRIMARY

    def modern(r):
        if NOT_PRIMARY.search(r.get("title") or ""):
            return False            # proceedings, journals and conference volumes are not a first text to learn from
        y = str((r.get("metadata") or {}).get("year") or "")
        return historical or not y[:4].isdigit() or int(y[:4]) >= 1950
    from .learning_resources import teaches_evidence
    books = ranked.get("books", [])
    # a title containing the search word is not enough for the main text: prefer books with evidence that they
    # teach the subject (catalogue form heading "Lehrbuch", Einführung/Grundlagen/Introduction/Principles …)
    # an open textbook from the supplementary materials beats an old library book only if it is itself judged highly
    # relevant ("U.S. History" was once chosen for Wirtschaftsgeschichte over eight library books)
    extra_book = next((r for r in ranked.get("extras", []) if r.get("kind") == "book"
                       and (r.get("evaluation") or {}).get("relevance") == "hoch"), None)
    primary = best(books, lambda r: modern(r) and teaches_evidence(r)) or best(books, modern) or extra_book or best(books)
    lecture = best(ranked.get("lectures", []), lambda r: (r.get("evaluation") or {}).get("completeness") == "vollstaendig") \
        or best(ranked.get("lectures", [])) or best(ranked.get("online_courses", []))
    video = best(ranked.get("videos", []), lambda r: r.get("kind") == "playlist") or best(ranked.get("videos", []))
    pool = [r for cat in ("lectures", "online_courses", "extras") for r in ranked.get(cat, []) if r not in (lecture,)]
    practice = best(pool, lambda r: (r.get("evaluation") or {}).get("practical") == "hoch")
    return {"primary": primary, "lecture": lecture, "video": video, "practice": practice}


def _res_line(r: dict) -> str:
    e = r.get("evaluation") or {}
    return (f"[{r['rid']}] ({r['category']}) „{r['title']}“ — {r.get('institution') or ''}; Zugang: "
            f"{(r.get('access') or 'unknown')}; Kriterien: " + ", ".join(f"{k}={v}" for k, v in e.items())
            + f"; {r.get('rationale') or ''}")


async def _write(llm, query: str, subs: list[str], read_ok: list[dict], ranked: dict, rec: dict) -> str:
    evidence = []
    for d in read_ok:
        r = d["rec"]
        fs = "\n".join(f"   - ({_pg(f)}) {f['claim']} — „{f['quote']}“" for f in d["findings"])
        evidence.append(f"[{d['n']}] {', '.join(r.authors[:2]) or 'o. V.'}: {r.title} ({r.year or 'o. J.'})\n   Standpunkt: {d['position'] or '—'}\n{fs}")
    res = "\n".join(_res_line(r) for cat in ("books", "lectures", "online_courses", "videos", "extras") for r in ranked.get(cat, []))
    chosen = "\n".join(f"- {ROLE_DE[k]}: {('[' + v['rid'] + '] „' + v['title'] + '“') if v else 'KEINE passende Ressource gefunden'}"
                       for k, v in rec.items())
    return await llm.chat("research", [
        {"role": "system", "content": "Du schreibst einen deutschen Recherchebericht für jemanden, der ein Thema wirklich "
         "verstehen will. Verwende NUR die gegebenen Belege und Ressourcen. Aussagen aus gelesenen Dokumenten belegst du "
         "mit [n] bzw. [n, S. x] / [n, Scan x]; Ressourcen nennst du mit ihrer Kennung, z. B. [R3]. Erfinde keine "
         "Ressourcen, Titel, Inhalte oder Eigenschaften, die nicht angegeben sind. Originaltitel nicht übersetzen. "
         "Englische Fachbegriffe bei Bedarf in Klammern."},
        {"role": "user", "content": f"Thema/Anfrage: {query}\nTeilfragen: {'; '.join(subs)}\n\nBelege aus gelesenen "
         f"Dokumenten (LMU/BSB):\n" + ("\n\n".join(evidence) or "— keine (kein frei zugänglicher Volltext lieferte Belege)")
         + f"\n\nBewertete Ressourcen:\n{res or '— keine'}\n\nVon ATLAS ausgewählte Einstiegsressourcen:\n{chosen}\n\n"
         "Schreibe genau diese Markdown-Abschnitte:\n## Zusammenfassung des Themas\n(4–6 Sätze: worum es geht und was die "
         "Ressourcen und Belege abdecken; mit Belegen)\n## Vergleich der gefundenen Ressourcen\n(Stärken und Schwächen, "
         "Niveau, Sprache, Zugang – mit Kennungen)\n## Empfohlene Lernreihenfolge\n(nummerierte Schritte mit Kennungen, "
         "von Grundlagen zu Vertiefung)\n## Begründung der Auswahl\n(warum diese Ressourcen besonders geeignet sind)\n"
         "## Wenn ich dieses Thema wirklich verstehen möchte\n(beantworte: Welche drei bis fünf Ressourcen zuerst und "
         "warum? Nutze die ausgewählten Einstiegsressourcen; fehlt eine Kategorie, sage das ausdrücklich.)"},
    ], options={"num_ctx": 16384})


_RCITE = re.compile(r"\[(R\d+(?:\s*,\s*R\d+)*)\]")


def fix_resource_citations(body: str, valid: set[str]) -> str:
    def fix(m):
        ok = [x.strip() for x in m.group(1).split(",") if x.strip() in valid]
        return "[" + ", ".join(ok) + "]" if ok else ""
    return re.sub(r"[ \t]+([.,;:])", r"\1", _RCITE.sub(fix, body))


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


REQUIRED = ["Zusammenfassung des Themas", "Vergleich der gefundenen Ressourcen", "Empfohlene Lernreihenfolge",
            "Begründung der Auswahl", "Wenn ich dieses Thema wirklich verstehen möchte"]


def normalize_sections(body: str) -> str:
    """Exact required headings (the model varies case and repeats '#'), and never silently missing."""
    body = re.sub(r"^(#{2,6})(\s*#+)+\s*", lambda m: m.group(1) + " ", body, flags=re.M)
    for name in REQUIRED:
        body = re.sub(rf"^#{{1,3}}\s*{re.escape(name)}\s*$", f"## {name}", body, flags=re.M | re.I)
    for name in REQUIRED:
        if not re.search(rf"^## {re.escape(name)}$", body, flags=re.M):
            body = body.rstrip() + f"\n\n## {name}\n\n*Diesen Abschnitt hat das lokale Modell für diesen Bericht nicht geschrieben.*\n"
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


def _sections(body: str) -> dict[str, str]:
    out, cur, buf = {}, None, []
    for line in body.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            if cur:
                out[cur] = "\n".join(buf).strip()
            cur, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    if cur:
        out[cur] = "\n".join(buf).strip()
    return out


def _res_md(r: dict) -> str:
    from .learning_resources import ACCESS_DE, CRITERIA_DE, VALUE_DE
    e = r.get("evaluation") or {}
    crit = " · ".join(f"{CRITERIA_DE[k]}: {VALUE_DE.get(v, v)}" for k, v in e.items() if k in ("relevance", "quality", "teaching", "completeness", "difficulty"))
    meta = r.get("metadata") or {}
    extra = " · ".join(str(x) for x in [meta.get("duration"), f"{meta['videos']} Videos" if meta.get("videos") else None,
                                         meta.get("semester"), meta.get("lecturer")] if x)
    lang = {"de": "Deutsch", "en": "Englisch"}.get(r.get("language") or "", "")
    link = f"<{r['url']}>" if r.get("url") else ""
    return (f"- **[{r['rid']}] {r['title']}** — {r.get('institution') or ''}{' · ' + extra if extra else ''}  \n"
            f"  {r.get('rationale') or ''}  \n"
            f"  *{ACCESS_DE.get(r.get('access') or 'unknown', r.get('access'))}{' · ' + lang if lang else ''}{' · ' + crit if crit else ''}* {link}")


def _assemble2(query, body, read_ok, ranked, rec, entries, meta, invalid) -> str:
    sec = _sections(body)
    lit = meta.get("literature", {})
    c = meta.get("counts", {})
    out = [f"# {query}", "",
           f"*Literatur ausschließlich aus der UB der LMU und der Bayerischen Staatsbibliothek ({c.get('unique', 0)} relevante "
           f"Einträge, {c.get('read', 0)} Volltexte gelesen, {len(read_ok)} verwendet) · Lernressourcen aus Hochschulen, "
           f"Online-Kursen und Lehrvideos ({c.get('resources_kept', 0)} von {c.get('resources_found', 0)} nach Bewertung "
           f"aufgenommen) · Rangfolge: Relevanz › Qualität › Lehrqualität › Vollständigkeit › Zugänglichkeit*", ""]
    out += ["## 1. Zusammenfassung des Themas", "", sec.get("Zusammenfassung des Themas", "*—*"), ""]
    out += ["## 2. Die besten wissenschaftlichen Bücher", "", "*Aus den Katalogen der UB der LMU und der BSB.*", ""]
    books = ranked.get("books", [])
    out += [_res_md(r) for r in books] or ["Keine passenden Titel gefunden."]
    if read_ok:
        out += ["", "### Belegte Aussagen aus gelesenen Volltexten", ""]
        for d in read_ok:
            for f in d["findings"][:3]:
                out.append(f"- {f['claim']} [{d['n']}{', ' + _pg(f) if f.get('page') is not None else ''}]  \n  > „{f['quote']}“")
    elif lit.get("status") not in (None, "ok"):
        out += ["", f"*Literatur: {lit.get('message')}*"]
    titles = [("lectures", "## 3. Die besten universitären Vorlesungen"), ("online_courses", "## 4. Die besten vollständigen Online-Kurse"),
              ("videos", "## 5. Die besten Lehrvideos und Videoreihen"), ("extras", "## 6. Ergänzende Lernmaterialien")]
    for cat, h in titles:
        out += ["", h, ""]
        out += [_res_md(r) for r in ranked.get(cat, [])] or ["In dieser Kategorie wurde keine geeignete Ressource gefunden."]
    out += ["", "## 7. Vergleich der gefundenen Ressourcen", "", sec.get("Vergleich der gefundenen Ressourcen", "*—*")]
    out += ["", "## 8. Empfohlene Lernreihenfolge", "", sec.get("Empfohlene Lernreihenfolge", "*—*")]
    out += ["", "## 9. Begründung der Auswahl", "", sec.get("Begründung der Auswahl", "*—*")]
    out += ["", "## 10. Quellenverzeichnis", ""]
    for d in read_ok:
        r = d["rec"]
        pages = [p for p, _ in d["pages"]]
        pr = (f"Scans {pages[0]}–{pages[-1]}" if d["page_kind"] == "scan" else f"S. {', '.join(str(p) for p in pages)}"
              if d["page_kind"] else "Webtext") if pages else ""
        cat = " · ".join(f"[{x['label']}]({x['url']})" for x in r.catalogue_links())
        out.append(f"{d['n']}. {'; '.join(r.authors) or 'o. V.'}: *{r.title}*. {r.publisher + ', ' if r.publisher else ''}"
                   f"{r.year or 'o. J.'}. Bestand: {', '.join(I.INSTITUTIONS[x]['name'] for x in sorted(r.institutions))}"
                   f"{' · BV ' + r.bv if r.bv else ''}. Katalog: {cat}. Dokument: <{d['url']}> ({d['location']}). "
                   f"Volltext gelesen: ja ({pr}){' · Lizenz: ' + r.licence if r.licence else ''}")
    for cat in ("books", "lectures", "online_courses", "videos", "extras"):
        for r in ranked.get(cat, []):
            out.append(f"- [{r['rid']}] {r['title']} — {r.get('institution') or ''}. <{r.get('url') or ''}>")
    groups = [("Katalogeinträge – Volltext zugangsbeschränkt (nicht abgerufen)", "restricted"),
              ("Katalogeinträge – kein digitaler Volltext", "catalogue_only"),
              ("Freier Volltext vorhanden, aber nicht gelesen", "available_not_read"),
              ("Gelesen, aber nichts Relevantes gefunden", "read_no_findings"),
              ("Gelesen, erwähnt das Thema aber nur am Rande", "read_mentions_only"),
              ("Volltext konnte nicht abgerufen werden", "access_failed")]
    for title, key in groups:
        es = [e for e in entries if e["access"] == key]
        if es:
            out += ["", f"### {title}", ""]
            for e in es[:12]:
                cat = " · ".join(f"[{x['label']}]({x['url']})" for x in e["catalogue_links"])
                out.append(f"- {'; '.join(e['authors'][:3]) or 'o. V.'}: *{e['title']}* ({e['year'] or 'o. J.'}). {cat}"
                           f"{' · ' + e['error'] if e.get('error') else ''}")
    out += ["", "## Wenn ich dieses Thema wirklich verstehen möchte", ""]
    out += [f"- **{ROLE_DE[k]}:** " + (f"[{v['rid']}] {v['title']}" if v else "keine geeignete Ressource gefunden") for k, v in rec.items()]
    out += ["", sec.get("Wenn ich dieses Thema wirklich verstehen möchte", "")]
    out += ["", "## Suchprotokoll", ""]
    for s_ in meta.get("search_log", []):
        st = meta.get("institutions", {}).get(s_["institution"], {})
        out.append(f"- {I.INSTITUTIONS[s_['institution']]['short']} — {s_['interface']}: {'; '.join(s_['queries'])} "
                   f"({st.get('status', '?')}{', ' + str(st.get('results')) + ' Treffer' if st.get('results') is not None else ''})")
    for name, st in (meta.get("resource_search") or {}).items():
        out.append(f"- {name}: {st}")
    if invalid:
        out += ["", f"*{len(invalid)} vom Modell erzeugte Verweise auf nicht vorhandene Quellen wurden entfernt.*"]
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
