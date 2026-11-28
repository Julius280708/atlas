"""Formula preservation and conversion verification (Handwriting V3).

Two different questions, answered separately:
  * compilation  — the LaTeX produced a PDF;
  * conversion   — the PDF contains what was written: every region's text, every formula a reader found, every drawing.

Formula ledger. Every formula that a reader found in a region gets a persistent id "<rid>-f<k>" (rid = page region id,
k in reading order; the same page image gives the same ids) and a status:
  reconstructed   typeset in the document and not flagged
  uncertain       typeset, but marked for review (readers disagree, profile confusion, TexTeller differs, ...)
  unresolved      not typeset as LaTeX, but preserved: the original crop of the region is in the PDF (compile failure,
                  unreadable line) or a review note names it (only the second reader saw it)
  missing         recognised by a reader but neither typeset nor preserved — a reconstruction failure; must not occur:
                  ensure_formulas() inserts such formulas (marked) before compiling
and a failure stage: recognition (readers disagree or not sure) or reconstruction (lost after recognition: sanitising,
duplicate removal, compile repair). Detection failures — a formula that no reader saw — cannot be known without a
reference transcription; the evaluation scripts measure them (math_omitted).

Verification compares the recognition record with the final source and the compiled PDF (PyMuPDF text and rendering)
and gives a verdict that is never derived from compilation alone.
"""
from __future__ import annotations

import difflib
import re
from pathlib import Path

from . import latexfix as LF
from . import lines as LN
from ..textutil import de_count

AGREE_OK = 0.8      # region confirmed when the second reading agrees at least this much (calibrated on dev, §5)
AGREE_LOW = 0.5     # below: the readers read different things
LOW_SHARE = 0.3     # more than this share of regions with low agreement → page UNRELIABLE
TRIVIAL = re.compile(r"^[A-Za-z]$|^\\[A-Za-z]+$|^\d$|^\\(?:mathbb|mathcal|mathrm|bar|vec|overline)\{[A-Za-z0-9]\}$")


def spelled_text(inner: str) -> bool:
    """A 'formula' of the second reader that is really a written word in maths markup: letters spaced one by one
    (`m o g l i c h e`), or \\text/\\mathrm/\\mbox with a word of ≥ 4 letters (`\\text{Salz } S:`). Seen in the
    first V3 run as 'possible formula' notes that were text the main reader had already read."""
    t = inner or ""
    if re.search(r"(?:(?<![A-Za-z\\])[A-Za-zäöüß]\s+){4,}[A-Za-zäöüß](?![A-Za-z])", t):
        return True
    words = re.findall(r"\\(?:text|mathrm|mbox|textrm)\s*\{([^{}]*)\}", t)
    rest = re.sub(r"\\(?:text|mathrm|mbox|textrm)\s*\{[^{}]*\}", " ", t)
    if any(re.search(r"[A-Za-zäöüß]{4,}", w.replace("~", "").replace(" ", "")) for w in words):
        # only a word with at most two symbols beside it and no operator (`\\text{Salz } S:`); `x \\text{ und } y` stays
        if not re.search(r"[=+\-^_<>]|\\[A-Za-z]", rest) and len(re.findall(r"[A-Za-z0-9]", rest)) <= 2:
            return True
    return False


def _norm(t: str) -> str:
    from ..notebook.recognize import norm_tex
    return norm_tex(t)


def _dist(a: str, b: str) -> float:
    from ..notebook.recognize import tex_distance
    return tex_distance(a, b)


def signature(tex: str) -> str:
    """Letters and digits of an expression in order, command names removed: 'F(x) = 3x^3' → 'Fx3x3'."""
    t = re.sub(r"\\[A-Za-z]+", " ", tex or "")
    return "".join(re.findall(r"[A-Za-z0-9ÄÖÜäöüß]", t))


def formula_candidates(primary_tex: str, second_tex: str) -> list[dict]:
    """Formulas found in one region by the main reader and by the second reader, paired: a second-reader formula that
    matches a main-reader formula (normalised edit distance ≤ 0.5, or contained in it) is the same formula."""
    out: list[dict] = []
    for _, _, inner, display in LN.math_list(LF.strip_sentinels(primary_tex or "")):
        if inner and not TRIVIAL.match(inner.strip()):
            out.append({"tex": inner, "display": display, "sources": ["primary"], "second": None})
    for _, _, inner, display in LN.math_list(second_tex or ""):
        if not inner or TRIVIAL.match(inner.strip()):
            continue
        best = None
        for c in out:
            if "second" in c["sources"]:
                continue
            d = _dist(c["tex"], inner)
            if d <= 0.5 or (_norm(inner) and _norm(inner) in _norm(c["tex"])):
                if best is None or d < best[0]:
                    best = (d, c)
        if best:
            best[1]["sources"].append("second")
            best[1]["second"] = inner
        else:
            c = {"tex": inner, "display": display, "sources": ["second"], "second": inner}
            if spelled_text(inner):
                c["as_text"] = True               # recorded, not noted in the document, not counted as a formula
            out.append(c)
    return out


def _flagged_spans(tex: str) -> list[tuple[int, int]]:
    spans = [(m.start(), m.end()) for m in re.finditer(r"\\unsicher(\[[^\]]*\])?\{(?:[^{}]|\{[^{}]*\})*\}", tex)]
    for m in re.finditer(r"\\pruefen\{(?:[^{}]|\{[^{}]*\})*\}", tex):
        # a review note applies to the expression right after it (up to the end of the line)
        end = tex.find("\n", m.end())
        spans.append((m.start(), len(tex) if end < 0 else end))
    return spans


def live(tex: str) -> str:
    """Source without comment lines / trailing comments (what LaTeX typesets)."""
    out = []
    for ln in (tex or "").split("\n"):
        out.append(re.sub(r"(?<!\\)%.*$", "", ln))
    return "\n".join(out)


def locate(cand: dict, band_tex: str) -> tuple[str, str | None]:
    """Status of one candidate in the final source of its region → (status, how)."""
    tex = live(band_tex)
    flagged = _flagged_spans(tex)
    # maths quoted inside a review note is not typeset content (blank it, keeping offsets)
    typeset = re.sub(r"\\pruefen\{(?:[^{}]|\{[^{}]*\})*\}", lambda m: " " * len(m.group(0)), tex)
    best = None
    for a, b, inner, _ in LN.math_list(typeset):
        for ref in [cand["tex"]] + ([cand["second"]] if cand.get("second") else []):
            d = _dist(inner, ref)
            nr, ni = _norm(ref), _norm(inner)
            inside = bool(nr) and len(nr) >= 3 and nr in ni
            if d <= 0.5 or inside:
                if best is None or d < best[0]:
                    best = (d, a, b)
    if best is not None:
        _, a, b = best
        if any(s <= a < e or s < b <= e for s, e in flagged):
            return "uncertain", "math"
        return "reconstructed", "math"
    sig = signature(cand["tex"])
    plain_sig = signature(LF._MATH_SEG.sub(" ", typeset))
    if len(sig) >= 3 and sig in plain_sig:
        return "uncertain", "as_text"                   # written into the text, not typeset as a formula
    if "\\originalzeile" in tex:
        return "unresolved", "original_crop"
    notes = " ".join(m.group(1) for m in re.finditer(r"\\pruefen\{((?:[^{}]|\{[^{}]*\})*)\}", tex))
    if len(sig) >= 2 and sig in signature(notes):
        return "unresolved", "review_note"
    return "missing", None


def ensure_formulas(band: dict, cands: list[dict], lang: str = "de") -> int:
    """Before compiling: a formula the MAIN reader recognised in this region but that is no longer in the region's source
    (lost in sanitising, duplicate removal, TexTeller exchange) is put back, marked. A formula only the second reader
    saw and that the consensus did not insert is named in a review note (never typeset unverified). Returns the number
    of formulas restored or noted."""
    n = 0
    for c in cands:
        if c.get("as_text"):
            continue
        status, _ = locate(c, band["tex"])
        if status != "missing":
            continue
        if "primary" in c["sources"]:
            note = ("Formel erkannt, fehlte in der Ausgabe – wieder eingesetzt" if lang == "de"
                    else "Formula recognised but missing from the output – restored")
            body = LF.sanitize("\\[ " + LF.strip_sentinels(c["tex"]) + " \\]")
            band["tex"] = band["tex"].rstrip() + "\n\\pruefen{" + note + "}" + body
            c["restored"] = True
        else:
            note = ("Mögliche Formel (nur zweiter Leser): " if lang == "de" else "Possible formula (second reader only): ")
            band["tex"] = band["tex"].rstrip() + "\n\\pruefen{" + note + "$" + c["tex"].replace("\n", " ") + "$}"
            c["noted"] = True
        n += 1
    return n


def ledger(regions: list[dict], bands_by_rid: dict[str, str]) -> list[dict]:
    """Final status of every formula of every region (regions: recognition records with 'formulas' candidates)."""
    out = []
    for r in regions:
        tex = bands_by_rid.get(r["rid"], "")
        for k, c in enumerate(r.get("formulas") or [], 1):
            status, how = locate(c, tex) if tex else ("missing", None)
            if c.get("as_text") and status == "missing":
                status, how = "text", "second reader wrote a word as maths"
            stage = None
            if status == "uncertain":
                stage = "recognition"
            elif status in ("unresolved", "missing"):
                stage = "reconstruction" if "primary" in c["sources"] else "recognition"
            out.append({"fid": f"{r['rid']}-f{k}", "rid": r["rid"], "page": r.get("page"), "box": r.get("box"),
                        "tex": c["tex"], "sources": c["sources"], "status": status, "how": how, "stage": stage,
                        "restored": bool(c.get("restored")), "noted": bool(c.get("noted"))})
    return out


def coverage(entries: list[dict]) -> dict:
    as_text = sum(1 for e in entries if e["status"] == "text")
    entries = [e for e in entries if e["status"] != "text"]
    n = len(entries)
    by = {s: sum(1 for e in entries if e["status"] == s) for s in ("reconstructed", "uncertain", "unresolved", "missing")}
    return {"detected": n, **by, "second_as_text": as_text,
            "coverage": round((by["reconstructed"] + by["uncertain"]) / n, 3) if n else None,
            "preserved": round((n - by["missing"]) / n, 3) if n else None,
            "failures": {"recognition": sum(1 for e in entries if e["stage"] == "recognition"),
                         "reconstruction": sum(1 for e in entries if e["stage"] == "reconstruction")}}


# ---- PDF ---------------------------------------------------------------------------------------------------------------

def _pdf_pages(pdf: Path, stop_title: str | None) -> tuple[list[str], list[float], int]:
    """Text per page (up to the review list), ink share per page (rendered), number of embedded images."""
    import fitz
    texts, inks, images = [], [], 0
    with fitz.open(pdf) as d:
        for p in d:
            t = p.get_text()
            if stop_title and stop_title in t:
                t = t.split(stop_title)[0]
                texts.append(t)
                break
            texts.append(t)
            images += len(p.get_images())
            pix = p.get_pixmap(dpi=30, colorspace=fitz.csGRAY)
            buf = pix.samples
            dark = sum(1 for v in buf if v < 200)
            inks.append(dark / max(1, len(buf)))
    return texts, inks, images


def _words(t: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", t)]


PRINTED = re.compile(r"\b[\w-]+\.(?:de|com|org|net|eu)\b|\b(?:BRUNNEN|OXFORD|LEITZ|HERLITZ|STAEDTLER|LANDR[ÉE]|"
                     r"MatheGrafix)\b", re.I)
MIN_WORDS = 4          # V5: fewer words than this are never confirmed (two readers agreeing on "Man kann ab" were wrong,
MIN_LETTERS = 20       # V4 final evaluation); formulas are judged by the ledger, not here


def letters_per_width(text: str, box) -> float:
    """Letters/digits of a reading per unit of written width (box width / box height × lines is not known for V2
    regions, so width / height of the box: a region of k lines has k-times the height, so this is per line-height²)."""
    w, h = max(1, box[2] - box[0]), max(1, box[3] - box[1])
    n = len(re.findall(r"[A-Za-zÄÖÜäöüß0-9]", re.sub(r"\\[A-Za-z]+", " ", LF._MATH_SEG.sub(" ", text or ""))))
    return n / (w * h) * 1e4


def strict_reasons(final: str, box, page_density: float | None) -> list[str]:
    """V5 conditions on top of the V4 region rule (Phase 6). Returned as reasons; empty = no objection.
      * short text: < 4 words or < 20 letters outside maths — two readers often share a misreading of a short line;
      * printed text (paper brand, web address): not handwriting, never confirmed."""
    plain = re.sub(r"\\[A-Za-z]+\*?", " ", LF._MATH_SEG.sub(" ", _clean_marks(final or "")))
    words = re.findall(r"[A-Za-zÄÖÜäöüß]{2,}", plain)
    letters = len(re.findall(r"[A-Za-zÄÖÜäöüß0-9]", plain))
    out = []
    has_math = bool(LF._MATH_SEG.search(final or ""))
    if PRINTED.search(plain):
        out.append("gedruckter Text")
    if not has_math and (len(words) < MIN_WORDS or letters < MIN_LETTERS):
        out.append("zu kurz für eine Bestätigung")
    # measured and not used: "amount of text does not fit the image" (letters per written area outside 0.5–2× the page
    # median) rejected 5 correct and 1 wrong confirmation on 26 pages — no benefit (docs/handwriting-v5.md §6)
    return out


def region_in_pdf(band_tex: str, pdf_text: str, pdf_sig: str) -> tuple[bool, float]:
    """Is the content of one region in the PDF? Words (≥ 3 letters) of its text part must be found (≥ 70 %); a region of
    pure maths is compared by its letter/digit sequence (≥ 75 % in order)."""
    from .pipeline import detex
    t = live(band_tex)
    t = re.sub(r"\\pruefen\{(?:[^{}]|\{[^{}]*\})*\}", " ", t)
    if "\\originalzeile" in t:
        return True, 1.0                                 # preserved as the original image of the line
    plain = detex("\\begin{document}" + t + "\\end{document}")
    words = _words(LF._MATH_SEG.sub(" ", plain))
    if len(words) >= 2:
        have = _words(pdf_text)
        pool = {}
        for w in have:
            pool[w] = pool.get(w, 0) + 1
        hit = 0
        for w in words:
            if pool.get(w, 0) > 0:
                pool[w] -= 1
                hit += 1
        r = hit / len(words)
        return r >= 0.7, round(r, 3)
    sig = signature(t)
    if len(sig) < 2:
        return True, 1.0
    sm = difflib.SequenceMatcher(None, sig, pdf_sig, autojunk=False)
    r = sum(b.size for b in sm.get_matching_blocks()) / len(sig)
    if r >= 0.75:
        return True, round(r, 3)
    # typeset maths is extracted from the PDF in another order (exponents, fractions, overlines): V3 counted such
    # regions as missing (07-10 VK p1: "75 % text coverage" while 97.7 % of the reference words were in the PDF).
    # Second test without order: the region's letters/digits as a multiset within the text extracted from the PDF.
    if len(sig) >= 4:
        pool: dict[str, int] = {}
        for ch in pdf_sig:
            pool[ch] = pool.get(ch, 0) + 1
        hit = 0
        for ch in sig:
            if pool.get(ch, 0) > 0:
                pool[ch] -= 1
                hit += 1
        r2 = hit / len(sig)
        return r2 >= 0.95 and r >= 0.5, round(max(r, r2 * 0.75), 3)
    return False, round(r, 3)


def _clean_marks(tex: str) -> str:
    """Final region text without review notes; uncertain passages keep the main reading."""
    from .pipeline import strip_command
    t = strip_command(tex or "", "pruefen")
    return re.sub(r"\\unsicher(?:\[(?:[^\[\]]|\[[^\]]*\])*\])?\{((?:[^{}]|\{[^{}]*\})*)\}", r"\1", t)


def verify(rec: dict, pages_out: list[dict], figures: dict, tex: str, compile_res: dict, pdf: Path | None,
           review_title: str | None, open_items: int) -> dict:
    """Document-level conversion report (stored in recognition.json → 'verification')."""
    regions = [dict(r, page=pg["page"]) for pg in rec.get("pages", []) for r in pg.get("regions", [])]
    bands_by_rid: dict[str, str] = {}
    for pg in pages_out:
        for b in pg["bands"]:
            if b.get("rid") and not str(b["rid"]).startswith("fig-"):
                bands_by_rid[b["rid"]] = bands_by_rid.get(b["rid"], "") + "\n" + b["tex"]
    ledg = ledger(regions, bands_by_rid)
    fcov = coverage(ledg)
    rep: dict = {"compilation": "PASS" if compile_res.get("ok") else "FAIL", "formulas": fcov, "formula_ledger": ledg}
    # text coverage in the PDF
    content_regions = [r for r in regions if r.get("status") in ("read", "second_only", "unread")]
    missing_regions = [r["rid"] for r in content_regions if r["rid"] not in bands_by_rid]
    rin, rout = [], []
    pdf_info = {"pages": 0, "empty_pages": [], "images": 0}
    if pdf is not None and Path(pdf).exists() and compile_res.get("ok"):
        texts, inks, images = _pdf_pages(Path(pdf), review_title)
        all_text = "\n".join(texts)
        sig = signature(all_text)
        for rid, btex in bands_by_rid.items():
            ok, ratio = region_in_pdf(btex, all_text, sig)
            (rin if ok else rout).append({"rid": rid, "ratio": ratio})
        pdf_info = {"pages": len(texts), "images": images,
                    "empty_pages": [i + 1 for i, v in enumerate(inks) if v < 0.002 and i < len(inks) - 1]}
    n_c = len(bands_by_rid) + len(missing_regions)
    rep["text"] = {"regions": n_c, "in_pdf": len(rin), "not_in_pdf": [x["rid"] for x in rout],
                   "not_in_source": missing_regions,
                   "coverage": round(len(rin) / n_c, 3) if (n_c and pdf_info["pages"]) else None}
    rep["pdf"] = pdf_info
    # drawings
    figs = []
    for n, f in (figures or {}).items():
        res = f["result"]
        in_src = (f.get("label") or "") in tex or (f.get("original_rel") or "") in tex
        kind = "tikz" if (res.get("tikz") and res.get("status") in ("ok", "doubtful")) else "original_image"
        figs.append({"n": n, "status": res.get("status"), "rendered_as": kind, "method": res.get("method"),
                     "in_source": in_src})
    rep["diagrams"] = {"total": len(figs), "tikz": sum(1 for f in figs if f["rendered_as"] == "tikz"),
                       "original_image": sum(1 for f in figs if f["rendered_as"] == "original_image"),
                       "lost": sum(1 for f in figs if not f["in_source"]), "items": figs,
                       "preservation": round(sum(1 for f in figs if f["in_source"]) / len(figs), 3) if figs else None}
    # segmentation / reading order
    multi = [r["rid"] for r in regions if r.get("lines", 1) >= 3 and r.get("status") == "read"]
    leaks = (rec.get("completeness") or {}).get("leak_neighbour", 0) + (rec.get("completeness") or {}).get("unlocated", 0)
    inversions = 0
    for pg in pages_out:
        ys = [b["y"][0] for b in pg["bands"] if not str(b.get("rid", "")).startswith("fig-")]
        inversions += sum(1 for a, b in zip(ys, ys[1:]) if b < a - 5)
    uncovered = sum(len(pg.get("uncovered") or []) for pg in rec.get("pages", []))
    rep["segmentation"] = {"status": "WARNING" if (multi or leaks or inversions or uncovered) else "OK",
                           "multi_line_regions": multi, "line_mix_signals": leaks, "reading_order_inversions": inversions,
                           "uncovered_ink": uncovered}
    roles: dict[str, int] = {}
    for r in regions:
        if r.get("role"):
            roles[r["role"]] = roles.get(r["role"], 0) + 1
    rep["structure"] = {"roles": roles, "tables": "nicht erkannt (nicht unterstützt)"}
    warns = compile_res.get("warnings") or []
    rep["latex"] = {"errors": len(compile_res.get("errors") or []), "warnings": warns[:20],
                    "repaired_or_preserved_lines": sum(b.get("line_failed", 0) for pg in pages_out for b in pg["bands"]),
                    "failed_regions": sum(1 for pg in pages_out for b in pg["bands"] if b.get("failed"))}
    # region level (V4): a region is confirmed when it is in the PDF, has no open review item, all its formulas are typeset
    # without a mark and the independent second reading agrees with the final text (agreement ≥ AGREE_OK; calibrated
    # on the development pages, docs/handwriting-v4.md §5)
    from .arbitrate import similarity as _sim
    led_by: dict[str, list] = {}
    for e in ledg:
        led_by.setdefault(e["rid"], []).append(e)
    not_pdf = set(rep["text"]["not_in_pdf"]) | set(missing_regions)
    dens_by_page: dict = {}
    for r in content_regions:
        f_ = bands_by_rid.get(r["rid"], "")
        if r.get("status") == "read" and f_ and r.get("box") and not LF._MATH_SEG.search(f_):
            dens_by_page.setdefault(r.get("page"), []).append(letters_per_width(f_, r["box"]))
    page_density = {p: sorted(v)[len(v) // 2] for p, v in dens_by_page.items() if len(v) >= 3}
    rchecks = []
    for r in content_regions:
        rid = r["rid"]
        final = bands_by_rid.get(rid, "")
        sec = r.get("second") or ""
        why = []
        if r.get("status") != "read":
            why.append({"second_only": "nur zweiter Leser", "unread": "nicht gelesen"}.get(r.get("status"), r.get("status")))
        if rid in not_pdf:
            why.append("nicht im PDF")
        if r.get("items"):
            why.append(de_count(f"{r['items']} offene Stelle(n)"))
        bad_f = [e for e in led_by.get(rid, []) if e["status"] not in ("reconstructed", "text")]
        if bad_f:
            why.append(de_count(f"{len(bad_f)} Formel(n) unsicher/fehlend"))
        agr = round(_sim(_clean_marks(final), LF.sanitize(sec)), 3) if sec.strip() else None
        if agr is None:
            why.append("keine unabhängige Lesung")
        elif agr < AGREE_OK:
            why.append(f"Leser stimmen zu {agr:.0%} überein")
        why += strict_reasons(final, r.get("box"), page_density.get(r.get("page")))
        rchecks.append({"rid": rid, "page": r.get("page"), "verified": not why, "agreement": agr, "reasons": why,
                        "source": (r.get("arbitration") or {}).get("source"), "class": (r.get("arbitration") or {}).get("class")})
    n_r = len(rchecks)
    n_ok = sum(1 for c in rchecks if c["verified"])
    low = sum(1 for c in rchecks if c["agreement"] is not None and c["agreement"] < AGREE_LOW)
    rep["regions"] = {"total": n_r, "verified": n_ok, "share": round(n_ok / n_r, 3) if n_r else None,
                      "low_agreement": low, "items": rchecks,
                      "rule": f"bestätigt = im PDF, keine offene Stelle, Formeln gesetzt, Übereinstimmung ≥ {AGREE_OK:.0%}, "
                              f"≥ {MIN_WORDS} Wörter, handschriftlich"}
    # verdict
    tc = rep["text"]["coverage"]
    fpres = fcov["preserved"] if fcov["preserved"] is not None else 1.0
    reasons = []
    if rep["compilation"] == "FAIL":
        overall = "FAILED"
        reasons.append("LaTeX nicht übersetzt")
    else:
        if tc is not None and tc < 0.9:
            reasons.append(f"Textabdeckung {tc:.0%}")
        if fcov["missing"]:
            reasons.append(de_count(f"{fcov['missing']} Formel(n)") + (" fehlt" if fcov["missing"] == 1 else " fehlen"))
        if fpres < 0.95:
            reasons.append(f"Formeln erhalten {fpres:.0%}")
        if rep["diagrams"]["lost"]:
            reasons.append("Zeichnung fehlt")
        if pdf_info["empty_pages"]:
            reasons.append("leere Seite im PDF")
        if n_r and low > LOW_SHARE * n_r:
            reasons.append(f"Leser uneinig in {low} von {n_r} Bereichen")
        overall = "UNRELIABLE" if reasons else "VERIFIED"
        if overall == "VERIFIED":
            soft = []
            if open_items:
                soft.append(f"{open_items} Stellen zu prüfen")
            if fcov["unresolved"]:
                soft.append(de_count(f"{fcov['unresolved']} Formel(n) nur als Original"))
            if rep["segmentation"]["status"] == "WARNING":
                soft.append("Segmentierung prüfen")
            if rep["diagrams"]["original_image"]:
                soft.append(de_count(f"{rep['diagrams']['original_image']} Zeichnung(en) nur als Original"))
            if n_r and n_ok < n_r:
                soft.append(f"{n_r - n_ok} von {n_r} Bereichen nicht bestätigt")
            if soft:
                overall, reasons = "NEEDS REVIEW", soft
    # score: what share of the written content is in the PDF as converted, trustworthy LaTeX
    f_part = None
    if fcov["detected"]:
        f_part = (fcov["reconstructed"] + 0.5 * fcov["uncertain"] + 0.25 * fcov["unresolved"]) / fcov["detected"]
    d_items = rep["diagrams"]["items"]
    d_part = (sum(1.0 if f["status"] == "ok" else 0.7 if f["rendered_as"] == "tikz" else 0.4 if f["in_source"] else 0.0
                  for f in d_items) / len(d_items)) if d_items else None
    parts = [(0.45, tc), (0.35, f_part), (0.20, d_part)]
    parts = [(w, v) for w, v in parts if v is not None]
    score = round(100 * sum(w * v for w, v in parts) / sum(w for w, _ in parts)) if (parts and rep["compilation"] == "PASS") else 0
    rep["overall"] = overall
    rep["reasons"] = reasons
    rep["score"] = score
    rep["score_note"] = ("0.45·Textabdeckung im PDF + 0.35·Formeln (gesetzt 1, unsicher 0.5, nur Original 0.25) + "
                         "0.20·Zeichnungen (TikZ ok 1, TikZ prüfen 0.7, Original 0.4); 0 ohne PDF")
    return rep
