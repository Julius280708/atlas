"""Benchmark: old handwriting-maths pipeline vs TexTeller 3.0 (writes bench_texteller_results.json).

Sets
  composed   68 NEW expressions (tests/data/make_composed_math.py): matrices, fractions, complex fractions,
             Greek, scripts, multi-line, mixed text, long. Not in TexTeller's training labels (checked).
  mathwriting 200 MathWriting test/valid expressions (EXISTING data). 160 of them were found in TexTeller's
             training labels after scanning 39 % → reported, but marked CONTAMINATED for TexTeller.

Readers
  qwen3.5:9b  enlarged-crop reading through Ollama (the old pipeline's primary reading)
  pix2text    Pix2Text MFR 1.5 (old pipeline's independent reader)
  texteller   TexTeller 3.0 ONNX
Each local ONNX reader runs in its own subprocess so its peak memory (max RSS) is measured cleanly.

Metrics: exact expression, symbol accuracy (1 − token edit distance / length), structure (sequence of
structural tokens), LaTeX compile success (pdflatex, amsmath), seconds per expression, peak memory.

    .venv/bin/python -u tests/live/bench_texteller.py              # all
    .venv/bin/python -u tests/live/bench_texteller.py --reuse-old  # reuse stored qwen/pix2text MathWriting predictions
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "live"))
sys.path.insert(0, str(ROOT / "tests" / "data"))

import bench_math as B  # noqa: E402

GEN = ROOT / "tests" / "data" / "generated"
OUT = ROOT / "tests" / "live" / "bench_texteller_results.json"
OLD = ROOT / "tests" / "live" / "bench_math_results.json"


# ---------------------------------------------------------------------------- normalisation for scoring
def normalize(tex: str) -> str:
    """Notational equivalences only — never anything that would turn a wrong reading into a right one."""
    t = tex.strip()
    t = re.sub(r"^\\\[|\\\]$", "", t).strip()
    t = re.sub(r"^\$+|\$+$", "", t).strip()
    t = re.sub(r"\\(mathrm|textrm|mbox|textit|mathit)\{", r"\\text{", t)
    t = re.sub(r"\\text\{\s*([^{}]*?)\s*\}", lambda m: r"\text{" + re.sub(r"\s+", "", m.group(1)) + "}", t)
    # delimited arrays → named matrices
    for l, r, env in ((r"\(", r"\)", "pmatrix"), (r"\[", r"\]", "bmatrix"), (r"\|", r"\|", "vmatrix"), (r"\\\{", r"\\\}", "Bmatrix")):
        t = re.sub(rf"\\left\s*{l}\s*\\begin\{{(?:array|matrix)\}}(?:\{{[lcr|]*\}})?(.*?)\\end\{{(?:array|matrix)\}}\s*\\right\s*{r}",
                   lambda m, env=env: rf"\begin{{{env}}}{m.group(1)}\end{{{env}}}", t, flags=re.S)
    # multi-line wrappers: aligned / gathered / array without delimiters / split → plain lines
    t = re.sub(r"\\begin\{(aligned|gathered|split|align\*?|gather\*?)\}|\\end\{(aligned|gathered|split|align\*?|gather\*?)\}", "", t)
    t = re.sub(r"\\begin\{array\}\{[lcr|]*\}|\\end\{array\}", "", t)
    if not re.search(r"\\begin\{[pbvBV]?matrix\}", t):
        t = t.replace("&", "")
    t = re.sub(r"(\\\\\s*)+(\\end\{[pbvBV]?matrix\}|$)", r"\2", t)        # trailing row break
    return t


def score(pred: str, gt: str) -> dict:
    return B.score(normalize(pred), normalize(gt))


# ---------------------------------------------------------------------------- LaTeX compile check
def compiles(tex: str) -> bool:
    doc = ("\\documentclass{article}\\usepackage{amsmath,amssymb}\\begin{document}\n\\[\n" + tex + "\n\\]\n\\end{document}\n")
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "x.tex").write_text(doc)
        try:
            r = subprocess.run(["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "x.tex"], cwd=d,
                               capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            return False
        return r.returncode == 0 and (Path(d) / "x.pdf").exists()


# ---------------------------------------------------------------------------- sets
def load_sets() -> dict[str, list[dict]]:
    comp = json.loads((GEN / "composed_math" / "labels.json").read_text())
    for c in comp:
        c["image"] = str(GEN / "composed_math" / f"{c['id']}.png")
        c["set"] = "composed"
    mw = []
    for k, label, p in B.load_expressions(200):
        mw.append({"id": k, "label": label, "image": str(p), "category": "mathwriting", "set": "mathwriting"})
    return {"composed": comp, "mathwriting": mw}


# ---------------------------------------------------------------------------- reader subprocess (ONNX)
def child(reader: str, items_path: str, out_path: str) -> None:
    items = json.loads(Path(items_path).read_text())
    t0 = time.time()
    if reader == "texteller":
        from atlas_engine.notebook.texteller import TexTeller
        m = TexTeller.get()
    else:
        from atlas_engine.notebook.formula_ocr import FormulaRecognizer
        m = FormulaRecognizer.get()
    load_s = time.time() - t0
    rss_loaded = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20
    preds = {}
    for it in items:
        t = time.time()
        r = m.recognize(Path(it["image"]))
        preds[it["id"]] = {"pred": r["latex"], "confidence": r.get("confidence"), "seconds": round(time.time() - t, 3)}
    Path(out_path).write_text(json.dumps({"preds": preds, "load_s": round(load_s, 2), "rss_after_load_mb": round(rss_loaded),
                                          "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20)}))


def run_child(reader: str, items: list[dict]) -> dict:
    with tempfile.TemporaryDirectory() as d:
        ip, op = Path(d) / "items.json", Path(d) / "out.json"
        ip.write_text(json.dumps(items))
        subprocess.run([sys.executable, __file__, "--child", reader, str(ip), str(op)], check=True)
        return json.loads(op.read_text())


async def run_qwen(items: list[dict]) -> dict:
    import httpx

    from atlas_engine.engine import Engine
    from atlas_engine.notebook import recognize as R
    eng = Engine()
    preds = {}
    for i, it in enumerate(items):
        t = time.time()
        preds[it["id"]] = {"pred": await R.read_expression(eng.llm, Path(it["image"])), "seconds": round(time.time() - t, 2)}
        if i % 20 == 19:
            print(f"  qwen {i + 1}/{len(items)}", flush=True)
    ps = httpx.get("http://127.0.0.1:11434/api/ps").json().get("models", [])
    mem = [{"name": m["name"], "gpu_memory_gb": round(m.get("size_vram", 0) / 2**30, 2)} for m in ps]
    return {"preds": preds, "ollama_memory": mem}


# ---------------------------------------------------------------------------- metrics
def summarise(items, preds, compile_check=True) -> dict:
    sc = {it["id"]: score(preds[it["id"]]["pred"], it["label"]) for it in items}
    comp = {it["id"]: compiles(preds[it["id"]]["pred"]) for it in items} if compile_check else {}
    for k in sc:
        preds[k].update(sc[k])
        if comp:
            preds[k]["compiles"] = comp[k]

    def agg(ids):
        n = max(1, len(ids))
        out = {"n": len(ids), "exact": round(sum(sc[i]["exact"] for i in ids) / n, 3),
               "symbol": round(sum(sc[i]["symbol"] for i in ids) / n, 3),
               "structure": round(sum(sc[i]["structure"] for i in ids) / n, 3)}
        if comp:
            out["compiles"] = round(sum(comp[i] for i in ids) / n, 3)
        return out

    res = {"all": agg([it["id"] for it in items]), "categories": {}}
    cats = sorted({it["category"] for it in items})
    if cats != ["mathwriting"]:
        for c in cats:
            res["categories"][c] = agg([it["id"] for it in items if it["category"] == c])
    for c, f in B.CATS.items():
        ids = [it["id"] for it in items if f(it["label"])]
        if ids:
            res["categories"]["has:" + c] = agg(ids)
    secs = [p.get("seconds") for p in preds.values() if p.get("seconds") is not None]
    if secs:
        res["seconds_per_expr"] = round(sum(secs) / len(secs), 2)
    return res


def agreement(items, a: dict, b: dict) -> dict:
    agree = [it["id"] for it in items
             if B.edit(B.tokens(normalize(a[it["id"]]["pred"])), B.tokens(normalize(b[it["id"]]["pred"]))) /
             max(1, len(B.tokens(normalize(a[it["id"]]["pred"])))) <= 0.05]
    correct = [i for i in agree if a[i]["exact"]]
    return {"agree": len(agree), "agree_rate": round(len(agree) / max(1, len(items)), 3), "agree_and_correct": len(correct),
            "precision_when_agree": round(len(correct) / len(agree), 3) if agree else None}


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reuse-old", action="store_true", help="reuse stored qwen/pix2text predictions on MathWriting")
    ap.add_argument("--skip-qwen", action="store_true")
    args = ap.parse_args()
    sets = load_sets()
    report = {"sets": {k: len(v) for k, v in sets.items()},
              "notes": {"composed": "newly created; not in TexTeller training labels (0/68 in the 39 % scanned)",
                        "mathwriting": "existing data; 160/200 labels found in TexTeller training labels → TexTeller "
                                       "scores on this set are NOT a fair measure"},
              "readers": {}, "agreement": {}, "per_expression": {}}
    old = json.loads(OLD.read_text()) if OLD.exists() else {}
    for set_name, items in sets.items():
        readers = {}
        for r in ("texteller", "pix2text"):
            if r == "pix2text" and set_name == "mathwriting" and args.reuse_old and old:
                readers[r] = {"preds": {k: {"pred": v["pred"]} for k, v in old["per_expression"]["pix2text-mfr-1.5"].items()},
                              "reused": True}
                continue
            print(f"[{set_name}] {r} …", flush=True)
            readers[r] = run_child(r, items)
        if not args.skip_qwen:
            if set_name == "mathwriting" and args.reuse_old and old:
                readers["qwen3.5:9b"] = {"preds": {k: {"pred": v["pred"]} for k, v in old["per_expression"]["qwen3.5:9b"].items()},
                                         "reused": True}
            else:
                print(f"[{set_name}] qwen3.5:9b …", flush=True)
                readers["qwen3.5:9b"] = await run_qwen(items)
        report["readers"][set_name] = {}
        for name, r in readers.items():
            s = summarise(items, r["preds"])
            s.update({k: v for k, v in r.items() if k != "preds"})
            report["readers"][set_name][name] = s
            print(f"  {name:12} {json.dumps(s['all'])} {s.get('seconds_per_expr', '')}s", flush=True)
        names = list(readers)
        report["agreement"][set_name] = {}
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                report["agreement"][set_name][f"{a} + {b}"] = agreement(items, readers[a]["preds"], readers[b]["preds"])
        report["per_expression"][set_name] = {n: r["preds"] for n, r in readers.items()}
        report.setdefault("ground_truth", {})[set_name] = {it["id"]: it["label"] for it in items}
    OUT.write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print(json.dumps({k: report[k] for k in ("sets", "agreement")}, indent=1))
    print("WROTE", OUT)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        child(*sys.argv[2:5])
    else:
        asyncio.run(main())
