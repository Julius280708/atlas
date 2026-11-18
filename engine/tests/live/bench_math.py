"""Handwritten mathematics and handwriting benchmark.

Readers: qwen3.5:9b (vision, crop prompt), Pix2Text MFR 1.5 (ONNX), optionally other Ollama vision
models (--extra gemma3:4b). Data: the 100 human-written test expressions of Google's MathWriting
(CC BY-NC-SA 4.0; evaluation only) plus the generated German/English notebook pages.

Metrics
  exact       normalised LaTeX identical
  symbol      1 − token edit distance / ground-truth tokens (clamped at 0)
  structure   identical sequence of structural tokens (\\frac ^ _ \\sqrt \\int \\sum \\prod \\lim matrices {})
  categories  exact/symbol accuracy on expressions containing fractions, scripts, Greek, integrals, sums,
              matrices, derivatives, and confusable symbols
  agreement   when two readers agree (token distance ≤ 0.05): how many such cases are correct
Run:  .venv/bin/python -u tests/live/bench_math.py [--n 100] [--extra gemma3:4b]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("ATLAS_DATA_DIR", tempfile.mkdtemp(prefix="atlas-bench-"))
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "data"))

from PIL import Image  # noqa: E402

from atlas_engine.engine import Engine  # noqa: E402
from atlas_engine.notebook.formula_ocr import FormulaRecognizer  # noqa: E402
from atlas_engine.notebook import recognize as R  # noqa: E402

GEN = ROOT / "tests" / "data" / "generated"
OUT = ROOT / "tests" / "live" / "bench_math_results.json"

FUNCS = ("ln", "log", "sin", "cos", "tan", "exp", "lim", "max", "min", "det", "arg", "mod", "sqrt")
EQUIV = {r"\varepsilon": r"\epsilon", r"\varphi": r"\phi", r"\vartheta": r"\theta", r"\dfrac": r"\frac", r"\tfrac": r"\frac",
         r"\rightarrow": r"\to", r"\longrightarrow": r"\to", r"\leq": r"\le", r"\geq": r"\ge", r"\neq": r"\ne",
         r"\cdot": "*", r"\times": "*", r"\ast": "*", r"\lbrace": r"\{", r"\rbrace": r"\}", r"\vert": "|", r"\mid": "|",
         r"\lvert": "|", r"\rvert": "|", r"\prime": "'", r"\widehat": r"\hat", r"\overrightarrow": r"\vec", r"\ldots": "...",
         r"\cdots": "...", r"\dots": "..."}
DROP = {r"\left", r"\right", r"\displaystyle", r"\,", r"\;", r"\!", r"\quad", r"\qquad", r"\big", r"\Big", r"\bigg", r"\Bigg",
        r"\mathrm", r"\operatorname", r"\mathit", r"\text", r"\textrm", r"\limits", r"\nolimits", "$"}
STRUCT = {r"\frac", "^", "_", r"\sqrt", "sqrt", r"\int", r"\iint", r"\oint", r"\sum", r"\prod", r"\lim", "lim", "{", "}",
          r"\begin", r"\end", "&", r"\\"}


def tokens(tex: str) -> list[str]:
    t = tex.strip().strip("$")
    t = re.sub(r"\\(begin|end)\{([a-z*]+)\}", r"\\\1", t)
    raw = re.findall(r"\\[a-zA-Z]+|\\.|[a-zA-Z]+|\d|\S", t)
    out = []
    for tok in raw:
        tok = EQUIV.get(tok, tok)
        if tok in DROP:
            continue
        if tok.startswith("\\") and tok[1:] in FUNCS:
            tok = tok[1:]
        if re.fullmatch(r"[a-zA-Z]+", tok):
            out.extend([tok] if tok in FUNCS else list(tok))
        else:
            out.append(tok)
    # braces around a single token are not meaningful: a^{2} == a^2
    s = " ".join(out)
    s = re.sub(r"\{ (\S+) \}", r"\1", s)
    return s.split()


def edit(a: list[str], b: list[str]) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def score(pred: str, gt: str) -> dict:
    p, g = tokens(pred), tokens(gt)
    d = edit(p, g)
    sp, sg = [t for t in p if t in STRUCT], [t for t in g if t in STRUCT]
    return {"exact": p == g, "symbol": max(0.0, 1 - d / max(1, len(g))), "structure": sp == sg, "dist": d / max(1, len(g), len(p))}


CATS = {
    "fraction": lambda g: r"\frac" in g or "/" in g,
    "superscript": lambda g: "^" in g,
    "subscript": lambda g: "_" in g,
    "greek": lambda g: bool(re.search(r"\\(alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|lambda|mu|nu|xi|pi|rho|sigma|tau|phi|varphi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Pi|Sigma|Phi|Psi|Omega)", g)),
    "integral": lambda g: r"\int" in g,
    "sum/product": lambda g: r"\sum" in g or r"\prod" in g,
    "matrix": lambda g: "matrix" in g or r"\\" in g,
    "derivative": lambda g: bool(re.search(r"\\partial|\\nabla|\bd[a-z]\b|'|\\prime|\\frac\{d", g)),
    "confusable": lambda g: bool(re.search(r"[0OoIl1zZ2sS5xX×uvUV]|\\times|\\epsilon|\\in", g)),
}


def load_expressions(n: int) -> list[tuple[str, str, Path]]:
    from make_testdocs import INK, load_ink, render_ink
    d = GEN / "bench_expressions"
    d.mkdir(parents=True, exist_ok=True)
    out = []
    files = sorted(INK.glob("*.inkml")) + sorted((INK.parent / "valid").glob("*.inkml"))
    for f in files[:n]:
        traces, label = load_ink(f)
        p = d / f"{f.stem}.png"
        if not p.exists():
            ink = render_ink(traces, height=110)
            bg = Image.new("RGB", (ink.width + 80, ink.height + 80), (252, 251, 247))
            bg.paste(ink, (40, 40), ink)
            bg.save(p)
        out.append((f.stem, label, p))
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--extra", nargs="*", default=[])
    ap.add_argument("--skip-qwen", action="store_true")
    args = ap.parse_args()
    eng = Engine()
    exprs = load_expressions(args.n)
    readers: dict[str, dict[str, dict]] = {}
    # Pix2Text MFR
    mfr = FormulaRecognizer.get()
    if mfr:
        t = time.time()
        readers["pix2text-mfr-1.5"] = {k: {"pred": mfr.recognize(p)["latex"]} for k, _, p in exprs}
        print(f"mfr: {(time.time() - t) / len(exprs):.2f}s/expr", flush=True)
    # Vision-language models through Ollama
    vlms = ([] if args.skip_qwen else ["qwen3.5:9b"]) + args.extra
    for m in vlms:
        eng.llm.set_role_config("vision", model=m)
        t = time.time()
        res = {}
        for i, (k, _, p) in enumerate(exprs):
            res[k] = {"pred": await R.read_expression(eng.llm, p)}
            if i % 20 == 19:
                print(f"  {m}: {i + 1}/{len(exprs)}", flush=True)
        readers[m] = res
        print(f"{m}: {(time.time() - t) / len(exprs):.2f}s/expr", flush=True)
        await eng.llm.unload(m)
    eng.llm.set_role_config("vision", model="qwen3.5:9b")
    # metrics
    report: dict = {"n": len(exprs), "readers": {}, "agreement": {}, "categories": {c: sum(1 for _, g, _ in exprs if f(g)) for c, f in CATS.items()}}
    for name, res in readers.items():
        sc = {k: score(res[k]["pred"], g) for k, g, _ in exprs}
        for k in sc:
            res[k].update(sc[k])
        cat = {}
        for c, f in CATS.items():
            ks = [k for k, g, _ in exprs if f(g)]
            if ks:
                cat[c] = {"n": len(ks), "exact": round(sum(sc[k]["exact"] for k in ks) / len(ks), 3),
                          "symbol": round(sum(sc[k]["symbol"] for k in ks) / len(ks), 3)}
        report["readers"][name] = {
            "exact": round(sum(s["exact"] for s in sc.values()) / len(sc), 3),
            "symbol": round(sum(s["symbol"] for s in sc.values()) / len(sc), 3),
            "structure": round(sum(s["structure"] for s in sc.values()) / len(sc), 3),
            "categories": cat,
        }
    names = list(readers)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            agree = [k for k, g, _ in exprs if edit(tokens(readers[a][k]["pred"]), tokens(readers[b][k]["pred"])) / max(1, len(tokens(readers[a][k]["pred"]))) <= 0.05]
            correct = [k for k in agree if readers[a][k]["exact"]]
            report["agreement"][f"{a} + {b}"] = {
                "agree": len(agree), "agree_rate": round(len(agree) / len(exprs), 3),
                "agree_and_correct": len(correct),
                "precision_when_agree": round(len(correct) / len(agree), 3) if agree else None,
                "symbol_when_agree": round(sum(readers[a][k]["symbol"] for k in agree) / len(agree), 3) if agree else None,
                "symbol_when_disagree": round(sum(readers[a][k]["symbol"] for k, _, _ in exprs if k not in agree) / max(1, len(exprs) - len(agree)), 3),
            }
    # handwriting text (generated pages: handwriting fonts + real handwritten maths)
    truth = json.loads((GEN / "truth.json").read_text())
    text = {}
    for page in ("notes_de_p1.jpg", "notes_de_p2.jpg", "notes_en_p1.jpg", "notes_en_p2.jpg"):
        gt_words = re.findall(r"[A-Za-zÄÖÜäöüß]{2,}", " ".join(truth[page]["text"]).lower())
        ocr = R.vision_ocr(GEN / page)
        v_words = re.findall(r"[A-Za-zÄÖÜäöüß]{2,}", R.vision_stats(ocr)["text"].lower())
        m = await R.vlm_transcribe(eng.llm, GEN / page, R.vision_stats(ocr)["text"])
        m_words = re.findall(r"[A-Za-zÄÖÜäöüß]{2,}", re.sub(r"\$[^$]*\$", " ", m).lower())
        def acc(words):
            return round(1 - edit(words, gt_words) / max(1, len(gt_words)), 3)
        text[page] = {"lang": "de" if "_de_" in page else "en", "apple_vision": acc(v_words), "qwen3.5": acc(m_words)}
    report["handwriting_text"] = text
    report["per_expression"] = {name: res for name, res in readers.items()}
    report["ground_truth"] = {k: g for k, g, _ in exprs}
    OUT.write_text(json.dumps(report, indent=1, ensure_ascii=False))
    print(json.dumps({k: v for k, v in report.items() if k not in ("per_expression", "ground_truth")}, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
