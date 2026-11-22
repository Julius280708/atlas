"""V3 evaluation report: one method for baseline and V3 outputs (reads a finished hw_eval run, no models).

    PYTHONPATH=. .venv/bin/python tests/live/hw_v3_report.py <results.json> <reference file> [--json out.json]

Per page and per category:
  text        CER / WER of the document text (hw_eval.score_page, unchanged metric)
  formulas    exact / symbol accuracy / omitted (no output formula at all) / merged (inside a longer output formula)
  coverage    formula ledger recomputed from the stored readings: every formula a reader found in a region, located in
              the final source (verify.locate on the page body) → reconstructed / uncertain / unresolved / missing
              (same routine for baseline and V3, so the numbers compare)
  segment.    reference lines whose best matching region contains no other reference line (region texts are the
              readers' outputs, cut to 400 characters for both versions); lines no region matches are reported apart
  pdf         share of reference words (≥ 3 letters) and of reference formula signatures found in the compiled PDF's
              text (PyMuPDF) — content check of the actual PDF, independent of the pipeline's own verification
              verified conversion = PDF word recall ≥ 0.90 and formula signature recall ≥ 0.80
  drawings    expected (reference) / detected / genuine TikZ (status ok|doubtful) / original image / labels found
"""
from __future__ import annotations

import difflib
import glob
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "live")]


def words(t: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", re.sub(r"\\[A-Za-z]+", " ", t or ""))]


def contained(ref_line: str, region_text: str) -> float:
    rw, gw = words(ref_line), words(region_text)
    if not rw:
        from atlas_engine.handwriting.verify import signature
        a, b = signature(ref_line), signature(region_text)
        if len(a) < 2:
            return 0.0
        sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
        return sum(x.size for x in sm.get_matching_blocks()) / len(a)
    sm = difflib.SequenceMatcher(None, rw, gw, autojunk=False)
    return sum(x.size for x in sm.get_matching_blocks()) / len(rw)


def segmentation_assign(ref: dict, rec: dict) -> list:
    """Region index (in reading order) assigned to each reference line, or None."""
    return _assign(ref, rec)[0]


def segmentation(ref: dict, rec: dict) -> dict:
    assign, regs = _assign(ref, rec)
    matched = [a for a in assign if a is not None]
    n = len(ref["text"])
    shared = {a for a in matched if matched.count(a) > 1}
    alone = sum(1 for a in matched if a not in shared)
    return {"ref_lines": n, "matched": len(matched), "alone": alone, "merged_lines": len(matched) - alone,
            "unmatched": n - len(matched), "accuracy": round(alone / len(matched), 3) if matched else None,
            "regions": len(regs), "multi_line_regions": sum(1 for r in regs if (r.get("lines") or 1) >= 3)}


def _assign(ref: dict, rec: dict):
    """Reference lines aligned to regions in reading order (monotone alignment maximising containment; a line is
    assigned only with containment ≥ 0.5). A reference line is correctly segmented when no other reference line is
    assigned to its region. Region text = main reading (second reading when the main one is empty), ≤ 400 chars."""
    regs = [r for pg in rec.get("pages", []) for r in pg.get("regions", [])
            if r.get("status") in ("read", "second_only", "unread")]
    texts = [((r.get("primary") or r.get("second") or "")[:400]) for r in regs]
    n, m = len(ref["text"]), len(texts)
    sc = [[contained(ref["text"][i], texts[j]) for j in range(m)] for i in range(n)]
    NEG = -1e9
    # best[i][j]: best total for lines < i with line i-1 assigned to region ≤ j (monotone)
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    choice = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        run, arg = NEG, None
        for j in range(0, m + 1):
            # skip line i-1 (unassigned)
            cand_skip = best[i - 1][j]
            if j >= 1 and sc[i - 1][j - 1] >= 0.5:
                v = best[i - 1][j] + sc[i - 1][j - 1]          # line i-1 → region j-1 (same or later than previous)
                if v > run:
                    run, arg = v, j - 1
            if run >= cand_skip and arg is not None:
                best[i][j], choice[i][j] = run, arg
            else:
                best[i][j], choice[i][j] = cand_skip, None
    assign = [None] * n
    j = m
    for i in range(n, 0, -1):
        a = choice[i][j]
        assign[i - 1] = a
        if a is not None:
            j = a + 1
    return assign, regs


def offline_ledger(rec: dict, tex: str) -> dict:
    from atlas_engine.handwriting import verify as V
    body = tex.split("\\begin{document}")[-1].split("\\listofunsicher")[0]
    entries = []
    for pg in rec.get("pages", []):
        for r in pg.get("regions", []):
            if r.get("status") not in ("read", "second_only", "unread"):
                continue
            cands = V.formula_candidates(r.get("primary") or "", r.get("second") or "")
            for c in cands:
                st, _ = V.locate(c, body)
                entries.append({"status": st, "sources": c["sources"]})
    n = len(entries)
    by = {s: sum(1 for e in entries if e["status"] == s) for s in ("reconstructed", "uncertain", "unresolved", "missing")}
    return {"detected": n, **by, "coverage": round((by["reconstructed"] + by["uncertain"]) / n, 3) if n else None,
            "preserved": round((n - by["missing"]) / n, 3) if n else None}


def pdf_check(ref: dict, pdf: Path | None) -> dict:
    if not pdf or not pdf.exists():
        return {"pdf": False, "word_recall": 0.0, "formula_recall": 0.0 if ref["math"] else None, "verified": False}
    import fitz
    from atlas_engine.handwriting import template as T
    from atlas_engine.handwriting.verify import signature
    stop = T.LABELS["de"]["review"]
    text = ""
    with fitz.open(pdf) as d:
        for p in d:
            t = p.get_text()
            if stop in t:
                text += t.split(stop)[0]
                break
            text += t
    have = {}
    for w in words(text):
        have[w] = have.get(w, 0) + 1
    ref_words = words("\n".join(re.sub(r"\$[^$]*\$", " ", l) for l in ref["text"]))
    hit = 0
    for w in ref_words:
        if have.get(w, 0) > 0:
            have[w] -= 1
            hit += 1
    wr = hit / len(ref_words) if ref_words else 1.0
    fr = None
    if ref["math"]:
        sig_pdf = signature(text)
        ok = 0
        for m in ref["math"]:
            s = signature(m["tex"])
            if not s:
                ok += 1
                continue
            sm = difflib.SequenceMatcher(None, s, sig_pdf, autojunk=False)
            blocks = sum(b.size for b in sm.get_matching_blocks())
            ok += blocks / len(s) >= 0.8
        fr = ok / len(ref["math"])
    return {"pdf": True, "word_recall": round(wr, 3), "formula_recall": round(fr, 3) if fr is not None else None,
            "verified": wr >= 0.9 and (fr is None or fr >= 0.8)}


def drawings(ref: dict, rec: dict, tex: str) -> dict:
    figs = rec.get("figures") or []
    tikz = sum(1 for f in figs if f.get("status") in ("ok", "doubtful"))
    blocks = re.findall(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", tex, re.S)
    live_tikz = "\n".join(b for b in blocks)
    labels = [l for f in ref.get("figures", []) for l in f.get("labels", [])]
    found = sum(1 for l in labels if l in live_tikz or f"${l}$" in live_tikz or f"{{{l}}}" in live_tikz)
    return {"expected": len(ref.get("figures", [])), "detected": len(figs), "tikz": tikz, "original_image": len(figs) - tikz,
            "labels": len(labels), "labels_in_tikz": found}


def main(res_path: str, ref_name: str, out_json: str | None) -> None:
    os.environ["HW_REF"] = ref_name
    import hw_eval
    ref = {(p["file"], p["page"]): p for p in json.loads(Path(hw_eval.REF).read_text())["pages"]}
    res = json.loads(Path(res_path).read_text())
    rows = []
    for pg in res["pages"]:
        rp = ref[(pg["file"], pg["page"])]
        d = Path(pg["dir"])
        texf = next(iter(d.glob("*.tex")), None)
        tex = texf.read_text(errors="replace") if texf else ""
        pdf = texf.with_suffix(".pdf") if texf else None
        recf = d / "recognition.json"
        rec = json.loads(recf.read_text()) if recf.exists() else {}
        t = hw_eval.score_page(rp, tex)
        from atlas_engine.handwriting.pipeline import detex as _detex
        from hw_line_analysis import reading_order as _ro
        order = _ro(rp["text"], _detex("\\begin{document}" + hw_eval.page_body(tex, pg["page"]) + "\\end{document}"))
        m = t.get("math") or []
        row = {"file": pg["file"], "page": pg["page"], "category": rp.get("category") or [rp.get("subject", "")],
               "seconds": pg.get("seconds"), "compile_ok": bool(pg.get("compile_ok")),
               "cer": t["cer"], "wer": t["wer"], "formulas": len(m), "reading_order": order,
               "formula_exact": sum(1 for x in m if x["exact"]), "formula_symbol_acc": t.get("math_symbol_acc"),
               "formula_omitted": t.get("math_omitted", 0) or 0,
               "formula_merged": sum(1 for x in m if x["read"] is None and x.get("inside_other")),
               "formula_wrong_unflagged": sum(1 for x in m if not x["exact"] and x["read"] is not None and not x["flagged"]),
               "coverage": offline_ledger(rec, tex), "segmentation": segmentation(rp, rec),
               "pdf": pdf_check(rp, pdf if pdf and pdf.exists() else None), "drawings": drawings(rp, rec, tex),
               "verification": (rec.get("verification") or {}).get("overall")}
        rows.append(row)
    def agg(rs):
        nf = sum(r["formulas"] for r in rs)
        cov = [r["coverage"] for r in rs]
        det = sum(c["detected"] for c in cov)
        seg_m = sum(r["segmentation"]["matched"] for r in rs)
        op = sum(r["reading_order"]["pairs"] for r in rs)
        return {"pages": len(rs), "cer_mean": round(sum(r["cer"] for r in rs) / len(rs), 4) if rs else None,
                "reading_order_accuracy": round(sum(r["reading_order"]["in_order"] for r in rs) / op, 3) if op else None,
                "wer_mean": round(sum(r["wer"] for r in rs) / len(rs), 4) if rs else None,
                "formulas": nf, "formula_exact": round(sum(r["formula_exact"] for r in rs) / nf, 3) if nf else None,
                "formula_symbol_acc": round(sum((r["formula_symbol_acc"] or 0) * r["formulas"] for r in rs) / nf, 3) if nf else None,
                "formula_omission_rate": round(sum(r["formula_omitted"] for r in rs) / nf, 3) if nf else None,
                "formula_merged": sum(r["formula_merged"] for r in rs),
                "formula_wrong_unflagged": sum(r["formula_wrong_unflagged"] for r in rs),
                "ledger_detected": det,
                "formula_coverage": round(sum(c["reconstructed"] + c["uncertain"] for c in cov) / det, 3) if det else None,
                "formula_preserved": round(sum(c["detected"] - c["missing"] for c in cov) / det, 3) if det else None,
                "formula_missing": sum(c["missing"] for c in cov),
                "segmentation_accuracy": round(sum(r["segmentation"]["alone"] for r in rs) / seg_m, 3) if seg_m else None,
                "lines_unmatched": sum(r["segmentation"]["unmatched"] for r in rs),
                "compile_ok": sum(r["compile_ok"] for r in rs),
                "pdf_word_recall": round(sum(r["pdf"]["word_recall"] for r in rs) / len(rs), 3) if rs else None,
                "verified_conversion": sum(1 for r in rs if r["pdf"]["verified"]),
                "drawings_expected": sum(r["drawings"]["expected"] for r in rs),
                "drawings_detected": sum(r["drawings"]["detected"] for r in rs),
                "drawings_tikz": sum(r["drawings"]["tikz"] for r in rs),
                "drawing_labels": f"{sum(r['drawings']['labels_in_tikz'] for r in rs)}/{sum(r['drawings']['labels'] for r in rs)}",
                "seconds_mean": round(sum(r["seconds"] or 0 for r in rs) / len(rs), 1) if rs else None}
    cats = sorted({c for r in rows for c in r["category"]})
    out = {"run": Path(res_path).name, "reference": ref_name, "pages": rows, "summary": agg(rows),
           "by_category": {c: agg([r for r in rows if c in r["category"]]) for c in cats}}
    for r in rows:
        print(f"{r['file'][:24]:24} p{r['page']} CER {r['cer']:.3f} WER {r['wer']:.3f} F {r['formula_exact']}/{r['formulas']} "
              f"omit {r['formula_omitted']} merged {r['formula_merged']} cov {r['coverage']['coverage']} miss {r['coverage']['missing']} "
              f"seg {r['segmentation']['accuracy']} pdfW {r['pdf']['word_recall']} pdfF {r['pdf']['formula_recall']} "
              f"verified {r['pdf']['verified']} draw {r['drawings']['tikz']}/{r['drawings']['detected']}/{r['drawings']['expected']} "
              f"{r['verification'] or ''}")
    print(json.dumps(out["summary"], ensure_ascii=False))
    if out_json:
        Path(out_json).write_text(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    a = sys.argv[1:]
    oj = a[a.index("--json") + 1] if "--json" in a else None
    main(a[0], a[1], oj)
