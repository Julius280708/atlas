"""Score engine runs of the isolated benchmark with the unchanged ATLAS scorer (hw_eval.score_page) — no models.

    PYTHONPATH=. .venv/bin/python tests/live/nextgen/score_bench.py [run.json ...]   (default: all runs)

Per run and page: text CER / WER (maths removed), word recall (reference words ≥ 3 letters present in the output —
"missing content"), formulas exactly right, formula symbol accuracy, formulas omitted, seconds per page.
Baseline "ATLAS V5 pipeline" = the stored, rescored v5d runs (same pages, same scorer; production segmentation with the
vision model's drawing boxes, two readers, consensus, TexTeller check, formula ledger).
Text and formula results are always reported separately; there is no combined score.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "live")]

import hw_eval  # noqa: E402
from atlas_engine.handwriting.pipeline import detex  # noqa: E402
from atlas_engine.handwriting.training import norm_text  # noqa: E402

BENCH = Path.home() / "ATLAS-Dev" / "hwbench"
REFS = ["reference.json", "reference_holdout.json", "reference_v3.json", "reference_v4.json"]
SETS = {"reference.json": "dev", "reference_holdout.json": "holdout", "reference_v3.json": "v3", "reference_v4.json": "v4"}


def refs() -> dict:
    out = {}
    for f in REFS:
        for p in json.loads((ROOT / "tests" / "data" / "handwriting" / f).read_text())["pages"]:
            out[f"{Path(p['file']).stem.replace(' ', '_')}_p{p['page']}"] = {**p, "_set": SETS[f]}
    return out


def to_body(text: str) -> str:
    """Engine output → LaTeX body the scorer understands. Markdown display maths ($$…$$) → \\[…\\]; nothing else is
    changed (no correction of the reading)."""
    t = text
    if re.search(r"<(div|p|math|br|h\d|li|table)\b", t):       # HTML output (Chandra): structure → plain LaTeX body
        import html
        # blocks the model labels as pictures hold its own generated description of the drawing, not transcription
        t = re.sub(r"<div[^>]*data-label=\"(Image|Figure|Diagram)\"[^>]*>.*?</div>", "\n", t, flags=re.S)
        t = re.sub(r"<math[^>]*display=\"block\"[^>]*>(.*?)</math>", lambda m: "\n\\[" + m.group(1) + "\\]\n", t, flags=re.S)
        t = re.sub(r"<math[^>]*>(.*?)</math>", lambda m: "$" + m.group(1) + "$", t, flags=re.S)
        t = re.sub(r"<del>.*?</del>", " ", t, flags=re.S)          # struck-out text (the references omit it)
        t = re.sub(r"<br\s*/?>", "\n", t)
        t = re.sub(r"</(p|div|h\d|li|tr|table|ul)>", "\n", t)
        t = re.sub(r"</td>", " ", t)
        t = re.sub(r"<[^>]+>", "", t)
        t = html.unescape(t)
    t = re.sub(r"\$\$(.+?)\$\$", r"\\[\1\\]", t, flags=re.S)
    t = re.sub(r"\\\((.+?)\\\)", lambda m: "$" + m.group(1) + "$", t, flags=re.S)     # \( … \) inline maths → $ … $
    return t


def looping(text: str) -> bool:
    """Output caught in a generation loop — the production reader's own filter (lines.degenerate) plus a repeated-run
    check (the same 1–6 token unit ≥ 8 times in a row). Applied identically to every engine (production discards such
    readings too)."""
    from atlas_engine.handwriting.lines import degenerate
    if degenerate(text):
        return True
    toks = text.split()
    for n in range(1, 7):
        run = 1
        for i in range(n, len(toks) - n + 1, n):
            run = run + 1 if toks[i:i + n] == toks[i - n:i] else 1
            if run >= 8:
                return True
    return bool(re.search(r"(.{1,12})\1{11,}", text))


def word_recall(ref_text: str, out_plain: str) -> float:
    rw = [w for w in norm_text(ref_text).split() if len(w) >= 3 and w.isalpha()]
    ow = set(norm_text(out_plain).split())
    return round(sum(1 for w in rw if w in ow) / len(rw), 3) if rw else 1.0


def score_run(path: Path, R: dict) -> dict:
    run = json.loads(path.read_text())
    rows = []
    for k, outs in run.items():
        if k.startswith("_") or k not in R:
            continue
        ref = R[k]
        kept = [o for o in outs if o["text"].strip() and not looping(o["text"])]
        body = "\n\n".join(to_body(o["text"]) for o in kept)
        s = hw_eval.score_page(ref, body)
        plain = detex("\\begin{document}" + body + "\\end{document}")
        rows.append({"key": k, "set": ref["_set"], "subject": ref["subject"], "cer": s["cer"], "wer": s["wer"],
                     "word_recall": word_recall("\n".join(ref["text"]), plain),
                     "formulas": len(s.get("math") or []), "formula_exact": sum(1 for m in s.get("math") or [] if m["exact"]),
                     "formula_symbol_acc": s.get("math_symbol_acc"), "formula_omitted": s.get("math_omitted", 0) or 0,
                     "seconds": round(sum(o["seconds"] for o in outs), 1), "looping_dropped": len(outs) - len(kept) - sum(1 for o in outs if not o["text"].strip())})
    return {"run": path.name, "engine": run.get("_engine"), "resources": run.get("_resources"), "pages": rows}


def baseline(R: dict) -> dict:
    rows = []
    for s in ("dev", "holdout", "v3", "v4"):
        for p in json.loads((ROOT / "tests" / "live" / "rescored" / f"v5d_{s}.json").read_text())["pages"]:
            k = f"{Path(p['file']).stem.replace(' ', '_')}_p{p['page']}"
            rows.append({"key": k, "set": R[k]["_set"], "subject": R[k]["subject"], "cer": p["cer"], "wer": p["wer"],
                         "word_recall": p["pdf"]["word_recall"], "formulas": p["formulas"],
                         "formula_exact": p["formula_exact"], "formula_symbol_acc": p["formula_symbol_acc"],
                         "formula_omitted": p["formula_omitted"], "seconds": p["seconds"]})
    return {"run": "rescored/v5d_*.json", "engine": {"name": "ATLAS V5 pipeline (production design)"}, "pages": rows}


def agg(rows: list[dict]) -> dict:
    if not rows:
        return {}
    nf = sum(r["formulas"] for r in rows)
    return {"pages": len(rows), "cer": round(sum(r["cer"] for r in rows) / len(rows), 3),
            "wer": round(sum(r["wer"] for r in rows) / len(rows), 3),
            "word_recall": round(sum(r["word_recall"] for r in rows) / len(rows), 3),
            "formulas": nf, "formula_exact": round(sum(r["formula_exact"] for r in rows) / nf, 3) if nf else None,
            "formula_symbol_acc": round(sum((r["formula_symbol_acc"] or 0) * r["formulas"] for r in rows) / nf, 3) if nf else None,
            "formula_omitted": round(sum(r["formula_omitted"] for r in rows) / nf, 3) if nf else None,
            "cer_median": sorted(r["cer"] for r in rows)[len(rows) // 2],
            "looping_dropped": sum(r.get("looping_dropped", 0) for r in rows),
            "s_per_page": round(sum(r["seconds"] or 0 for r in rows) / len(rows), 1)}


GROUPS = {"Religion (prose)": lambda r: "Religion" in r["key"],
          "Mathematik": lambda r: "Mathe_H" in r["key"],
          "Vorkurs": lambda r: "_VK_" in r["key"],
          "Chemie/Test": lambda r: r["key"].startswith("Test")}


def main(paths: list[str]) -> None:
    R = refs()
    runs = [baseline(R)] + [score_run(Path(p), R) for p in (paths or sorted(map(str, (BENCH / "runs").glob("*.json"))))]
    report = []
    for r in runs:
        rows = r["pages"]
        e = {"run": r["run"], "engine": (r.get("engine") or {}).get("name"), "resources": r.get("resources"),
             "all": agg(rows), "groups": {g: agg([x for x in rows if f(x)]) for g, f in GROUPS.items()}, "pages": rows}
        report.append(e)
        a = e["all"]
        print(f"{e['engine'][:40]:40} n={a.get('pages')} CER {a.get('cer')} WER {a.get('wer')} recall {a.get('word_recall')} "
              f"F exact {a.get('formula_exact')} sym {a.get('formula_symbol_acc')} omit {a.get('formula_omitted')} "
              f"median CER {a.get('cer_median')} loops dropped {a.get('looping_dropped')} {a.get('s_per_page')} s/page  {r.get('resources') or ''}")
        for g, v in e["groups"].items():
            if v:
                print(f"    {g:18} n={v['pages']} CER {v['cer']} WER {v['wer']} recall {v['word_recall']} "
                      f"F {v['formula_exact']} sym {v['formula_symbol_acc']}")
    (BENCH / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
