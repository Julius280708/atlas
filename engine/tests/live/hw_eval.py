"""Accuracy of the handwritten-notes pipeline on the user's own pages (reference: tests/data/handwriting/reference.json).

    PYTHONPATH=. ATLAS_DATA_DIR=<scratch> .venv/bin/python -u tests/live/hw_eval.py run [suffix]
    PYTHONPATH=. .venv/bin/python tests/live/hw_eval.py score <results.json>

Each reference page is imported as a single page into a scratch data directory and processed by the real pipeline
(local qwen3.5 vision model, TexTeller, pdflatex). Scores:
  text   CER / WER of the ordinary text (maths removed) against the reference
  maths  per reference expression: exact match after normalisation, symbol accuracy (1 - normalised edit distance),
         and whether a wrong expression was flagged for review (\\unsicher / \\pruefen) or silently wrong
  flags  how many of the misread words carry an uncertainty marker
  figures detection count, reconstruction status, expected labels found in the TikZ code, compile result
The originals in ~/Downloads/handwritting are only read.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
REF = ROOT / "tests" / "data" / "handwriting" / os.environ.get("HW_REF", "reference.json")   # reference_holdout.json: held-out pages
SRC = Path(os.environ.get("ATLAS_HW_SOURCE", Path.home() / "Downloads" / "handwritting"))


def page_body(tex: str, page: int = 1) -> str:
    parts = re.split(r"% ===== Originalseite (\d+) =====", tex)
    for i in range(1, len(parts), 2):
        if int(parts[i]) == page:
            body = parts[i + 1]
            return body.split("\\listofunsicher")[0]
    return tex


def math_segments(tex: str) -> list[dict]:
    out = []
    tex = re.sub(r"\\begin\{(tikzpicture|figure)\}.*?\\end\{\1\}", " ", tex, flags=re.S)
    # a review note's content (e.g. "possible formula, second reader only: $…$") is not part of the document body;
    # the empty note stays so the formula right after it still counts as flagged
    from atlas_engine.handwriting.pipeline import strip_command
    tex = strip_command(tex.replace("\\pruefen{", "\\PRUEFENKEEP\\pruefen{"), "pruefen").replace("\\PRUEFENKEEP", "\\pruefen{}")
    for m in re.finditer(r"(\\pruefen\{[^{}]*\})?\s*(\\unsicher(?:\[[^\]]*\])?\{)?((?<!\\)\$((?:[^$\\]|\\.)+?)(?<!\\)\$|(?<!\\)\\\[(.+?)(?<!\\)\\\]|"
                         r"\\begin\{(align|gather)\*?\}(.+?)\\end\{\6\*?\})", tex, re.S):
        flagged = bool(m.group(1) or m.group(2))
        body = m.group(4) or m.group(5) or m.group(7) or ""
        rows = re.split(r"\\\\", body) if (m.group(7) or "\\\\" in body) else [body]
        for r in rows:
            r = re.sub(r"\\begin\{aligned\}|\\end\{aligned\}|\\left\.|\\right\\\}|\\right\.|\\tag\{[^}]*\}|\\quad|&", " ", r)
            if r.strip():
                out.append({"tex": r.strip(), "flagged": flagged})
    return out


def equiv(t: str) -> str:
    """Notation variants that denote the same expression: f'_k ≡ f_k', \\cdot ≡ ·, \\left/\\right sizes."""
    t = re.sub(r"(\\?[A-Za-z]+)('+)_(\{[^{}]*\}|\w)", r"\1_\3\2", t)
    return t


def score_page(ref: dict, tex: str) -> dict:
    from atlas_engine.handwriting.pipeline import detex
    from atlas_engine.handwriting.training import cer, norm_text, wer
    from atlas_engine.notebook.recognize import norm_tex, tex_distance
    body = page_body(tex)
    plain = detex("\\begin{document}" + body + "\\end{document}")
    ref_text = "\n".join(ref["text"])
    res = {"cer": round(cer(plain, ref_text), 4), "wer": round(wer(plain, ref_text), 4)}
    # misread words: are they marked?
    unsure = {w for m in re.finditer(r"\\unsicher(?:\[[^\]]*\])?\{([^{}]*)\}", body) for w in norm_text(m.group(1)).split()}
    p_words, r_words = norm_text(plain).split(), norm_text(ref_text).split()
    sm = difflib.SequenceMatcher(None, p_words, r_words, autojunk=False)
    wrong = [w for op, i1, i2, _, _ in sm.get_opcodes() if op in ("replace", "delete") for w in p_words[i1:i2]]
    res["words_ref"] = len(r_words)
    res["words_wrong"] = len(wrong)
    res["words_wrong_flagged"] = sum(1 for w in wrong if w in unsure)
    res["words_flagged_total"] = len(unsure)
    # flags on words that were read correctly (cost of the review: how much of it is unnecessary)
    right = {w for op, i1, i2, _, _ in sm.get_opcodes() if op == "equal" for w in p_words[i1:i2]}
    res["words_flagged_correct"] = sum(1 for w in unsure if w in right and w not in wrong)
    # maths
    segs = math_segments(body)
    used = set()
    mres = []
    for r in ref["math"]:
        cands = [r["tex"]] + r.get("alts", [])
        best, bd = None, 9.0
        for j, s in enumerate(segs):
            if j in used:
                continue
            d = min(tex_distance(s["tex"], c) for c in cands)
            if d < bd:
                best, bd = j, d
        if best is not None and bd <= 0.6:
            used.add(best)
            exact = any(norm_tex(segs[best]["tex"]) == norm_tex(c) for c in cands)
            same = exact or any(norm_tex(equiv(segs[best]["tex"])) == norm_tex(equiv(c)) for c in cands)
            mres.append({"ref": r["tex"], "read": segs[best]["tex"], "exact": exact, "equivalent": same,
                         "symbol_acc": round(1 - bd, 3),
                         "flagged": segs[best]["flagged"]})
        else:
            # not matched as its own formula: is it inside a longer output formula (several written on one line)?
            import difflib as _dl
            inside = None
            for c in cands:
                nr = norm_tex(c)
                for s_ in segs:
                    ns = norm_tex(s_["tex"])
                    m = _dl.SequenceMatcher(None, nr, ns, autojunk=False)
                    cover = sum(b.size for b in m.get_matching_blocks())
                    if nr and cover >= 0.8 * len(nr):
                        inside = s_["tex"]
                        break
                if inside:
                    break
            mres.append({"ref": r["tex"], "read": None, "exact": False, "symbol_acc": 0.0, "flagged": False,
                         "inside_other": inside})
    res["math"] = mres
    n = len(mres)
    if n:
        res["math_exact"] = round(sum(m["exact"] for m in mres) / n, 3)
        res["math_equivalent"] = round(sum(m.get("equivalent", m["exact"]) for m in mres) / n, 3)
        res["math_symbol_acc"] = round(sum(m["symbol_acc"] for m in mres) / n, 3)
        wrong_m = [m for m in mres if not m["exact"]]
        res["math_wrong"] = len(wrong_m)
        res["math_wrong_flagged"] = sum(1 for m in wrong_m if m["flagged"])
        res["math_missing"] = sum(1 for m in mres if m["read"] is None)
        res["math_omitted"] = sum(1 for m in mres if m["read"] is None and not m.get("inside_other"))
    return res


LABEL_FORMS = {"N": ["\\mathbb{N}", "N"], "Z": ["\\mathbb{Z}", "Z"], "Q": ["\\mathbb{Q}", "Q"], "R": ["\\mathbb{R}", "R"],
               "C": ["\\mathbb{C}", "C"], "√2": ["\\sqrt{2}", "\\sqrt2"], "√3": ["\\sqrt{3}", "\\sqrt3"], "π": ["\\pi"],
               "1/2": ["\\frac{1}{2}", "1/2", "\\tfrac{1}{2}", "\\dfrac{1}{2}"], "+": ["+"], "-": ["-", "−", "^-", "e^-"]}


def score_figures(ref: dict, rec: dict, tex: str) -> dict:
    figs = rec.get("figures") or []
    tikz_blocks = re.findall(r"\\begin\{tikzpicture\}.*?\\end\{tikzpicture\}", tex, re.S)
    alltikz = "\n".join(tikz_blocks)
    labels = []
    for f in ref["figures"]:
        for lab in f["labels"]:
            forms = LABEL_FORMS.get(lab, [lab, f"${lab}$", f"{{{lab}}}"])
            labels.append({"label": lab, "found": any(x in alltikz for x in forms)})
    return {"expected": len(ref["figures"]), "detected": len(figs),
            "status": [f.get("status") for f in figs], "scores": [f.get("score") for f in figs],
            "similarity": [f.get("similarity") for f in figs], "labels": labels,
            "labels_found": sum(l["found"] for l in labels), "labels_expected": len(labels),
            "tikz_in_document": len(tikz_blocks)}


async def run(suffix: str = "") -> None:
    from atlas_engine.engine import Engine
    from atlas_engine.handwriting import pages as P
    from atlas_engine.handwriting import pipeline as PL
    from atlas_engine.handwriting import store as S
    ref = json.loads(REF.read_text())
    eng = Engine()
    if os.environ.get("HW_FORMULA_PASS"):              # hybrid arm: formula pass on isolated formula regions
        eng.db.set_setting("hw.formula_pass", os.environ["HW_FORMULA_PASS"] == "1")
    if os.environ.get("HW_RECOGNITION"):               # adaptive (V4) | blocks (V3)
        eng.db.set_setting("hw.recognition", os.environ["HW_RECOGNITION"])
    if os.environ.get("HW_SEGMENTATION"):              # v2 = previous segmentation
        eng.db.set_setting("hw.segmentation", os.environ["HW_SEGMENTATION"])
    if os.environ.get("HW_PROFILE_MODE"):              # benchmark arm: text / text_math / text_math_img / legacy
        eng.db.set_setting("hw.profile_mode", os.environ["HW_PROFILE_MODE"])
    out_path = ROOT / "tests" / "live" / f"hw_eval_results{suffix}.json"
    results = {"model": eng.llm.role_config("vision").model, "started": time.strftime("%Y-%m-%d %H:%M"), "pages": []}
    only = os.environ.get("HW_ONLY")
    for pg in ref["pages"]:
        if only and only not in pg["file"]:
            continue
        with tempfile.TemporaryDirectory() as td:
            imgs = P.import_pages([SRC / pg["file"]], Path(td))
            img = imgs[pg["page"] - 1]
            title = f"{Path(pg['file']).stem} S{pg['page']}"
            did = S.create(eng.db, eng.paths, [img], title=title, subject=pg["subject"])
        reuse = os.environ.get("HW_REUSE_CACHE_FROM")
        if reuse:
            # same pages, same segmentation and prompts → the readings of an earlier run are identical (temperature 0);
            # its reading cache is copied so that only what differs (e.g. the formula pass) costs model time
            prev = next((p for p in json.loads(Path(reuse).read_text())["pages"]
                         if p["file"] == pg["file"] and p["page"] == pg["page"]), None)
            if prev and (Path(prev["dir"]) / "cache" / "regions.json").exists():
                import shutil
                dst = S.doc_dir(eng.paths, S.get(eng.db, did)) / "cache"
                dst.mkdir(parents=True, exist_ok=True)
                shutil.copy(Path(prev["dir"]) / "cache" / "regions.json", dst / "regions.json")
        t0 = time.time()
        log = []

        def pr(p, msg, step=None, steps=None):
            log.append((round(time.time() - t0, 1), msg, step, steps))
        r = await PL.process(eng.db, eng.llm, eng.paths, did, pr)
        doc = S.get(eng.db, did)
        tex = S.read_source(eng.paths, doc)
        rec = S.load_recognition(eng.paths, doc)
        entry = {"file": pg["file"], "page": pg["page"], "doc_id": did, "seconds": round(time.time() - t0, 1),
                 "compile_ok": r["compile_ok"], "review_open": r["review_open"], "dir": str(S.doc_dir(eng.paths, doc)),
                 "text": score_page(pg, tex), "figures": score_figures(pg, rec, tex),
                 "repaired_bands": rec.get("repaired_bands"), "failed_bands": rec.get("failed_bands"),
                 "reading": rec.get("reading"), "readers": rec.get("readers"), "completeness": rec.get("completeness"),
                 "consensus": rec.get("consensus"), "review_items": r["review_open"],
                 "verification": {k: v for k, v in (rec.get("verification") or {}).items() if k != "formula_ledger"}}
        results["pages"].append(entry)
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
        t = entry["text"]
        print(f"{pg['file']}: {entry['seconds']}s compile={r['compile_ok']} CER={t['cer']} WER={t['wer']} "
              f"math_exact={t.get('math_exact')} sym={t.get('math_symbol_acc')} wrong_math_flagged="
              f"{t.get('math_wrong_flagged')}/{t.get('math_wrong')} words_wrong_flagged={t['words_wrong_flagged']}/{t['words_wrong']} "
              f"figs {entry['figures']['detected']}/{entry['figures']['expected']} {entry['figures']['status']} "
              f"labels {entry['figures']['labels_found']}/{entry['figures']['labels_expected']}", flush=True)
    results["summary"] = summarise(results)
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(json.dumps(results["summary"], indent=1), flush=True)


def summarise(results: dict) -> dict:
    ps = results["pages"]
    tw = sum(p["text"]["words_ref"] for p in ps) or 1
    allm = [m for p in ps for m in p["text"].get("math", [])]
    wrong = [m for m in allm if not m.get("equivalent", m["exact"])]
    figs = [p["figures"] for p in ps]
    return {"pages": len(ps),
            "cer_mean": round(sum(p["text"]["cer"] for p in ps) / max(1, len(ps)), 4),
            "wer_weighted": round(sum(p["text"]["wer"] * p["text"]["words_ref"] for p in ps) / tw, 4),
            "words_wrong": sum(p["text"]["words_wrong"] for p in ps),
            "words_wrong_flagged": sum(p["text"]["words_wrong_flagged"] for p in ps),
            "math_n": len(allm), "math_exact": round(sum(m["exact"] for m in allm) / max(1, len(allm)), 3),
            "math_equivalent": round(sum(m.get("equivalent", m["exact"]) for m in allm) / max(1, len(allm)), 3),
            "math_symbol_acc": round(sum(m["symbol_acc"] for m in allm) / max(1, len(allm)), 3),
            "math_wrong": len(wrong), "math_wrong_flagged": sum(m["flagged"] for m in wrong),
            "math_silent_errors": sum(1 for m in wrong if not m["flagged"]),
            "math_correct_flagged": sum(1 for m in allm if m.get("equivalent", m["exact"]) and m["flagged"]),
            "math_not_own_segment": sum(1 for m in allm if m["read"] is None),
            "math_omitted": sum(1 for m in allm if m["read"] is None and not m.get("inside_other")),
            "figures_expected": sum(f["expected"] for f in figs), "figures_detected": sum(f["detected"] for f in figs),
            "figure_status": [s for f in figs for s in f["status"]],
            "labels_found": sum(f["labels_found"] for f in figs), "labels_expected": sum(f["labels_expected"] for f in figs),
            "compile_ok": sum(1 for p in ps if p["compile_ok"]), "seconds_total": round(sum(p["seconds"] for p in ps), 1),
            "words_flagged_correct": sum(p["text"].get("words_flagged_correct", 0) for p in ps),
            "review_items": sum(p.get("review_items") or 0 for p in ps),
            "regions_unread": sum((p.get("completeness") or {}).get("unread", 0) for p in ps),
            "regions_second_only": sum((p.get("completeness") or {}).get("second_only", 0) for p in ps)}


if __name__ == "__main__":
    if sys.argv[1] == "run":
        asyncio.run(run(sys.argv[2] if len(sys.argv) > 2 else ""))
    elif sys.argv[1] == "score":
        print(json.dumps(summarise(json.loads(Path(sys.argv[2]).read_text())), indent=1))
