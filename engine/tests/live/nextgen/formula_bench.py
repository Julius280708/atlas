"""Formula engines on isolated expression crops (no ATLAS data): composed set (68, uncontaminated for TexTeller) and the
MathWriting excerpt (200; TexTeller trained on it → contaminated; Uni-MuMER's training data include MathWriting → treat
as contaminated too). Same metric as bench_texteller (bench_math.score: exact, symbol accuracy, structure).

    python tests/live/nextgen/formula_bench.py <engine> [composed|mathwriting|all]
Output ~/ATLAS-Dev/hwbench/formula_runs/<engine>.json; TexTeller / qwen3.5 / Pix2Text predictions are taken from the
stored bench_texteller_results.json (same images, same metric).
"""
from __future__ import annotations

import json
import resource
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "live"), str(Path(__file__).resolve().parent)]

from PIL import Image  # noqa: E402

GEN = ROOT / "tests" / "data" / "generated"
OUT = Path.home() / "ATLAS-Dev" / "hwbench" / "formula_runs"
STORED = ROOT / "tests" / "live" / "bench_texteller_results.json"


def items(which: str) -> list[tuple[str, str, str, Path]]:
    gt = json.loads(STORED.read_text())["ground_truth"]
    out = []
    if which in ("composed", "all"):
        out += [("composed", k, v, GEN / "composed_math" / f"{k}.png") for k, v in gt["composed"].items()]
    if which in ("mathwriting", "all"):
        out += [("mathwriting", k, v, GEN / "bench_expressions" / f"{k}.png") for k, v in gt["mathwriting"].items()]
    return out


def main():
    import engines as E
    key = sys.argv[1]
    which = sys.argv[2] if len(sys.argv) > 2 else "all"
    eng = E.ENGINES[key]()
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{key}.json"
    res = json.loads(out.read_text()) if out.exists() else {}
    eng.load()
    for s, k, gt, p in items(which):
        if f"{s}/{k}" in res:
            continue
        r = eng.read(Image.open(p), "formula")
        res[f"{s}/{k}"] = {"pred": r.text, "seconds": round(r.seconds, 2)}
        res["_resources"] = {"peak_rss_gb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**30, 2),
                             "engine": eng.name}
        if len(res) % 20 == 0:
            out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    eng.unload()


def strip_delims(t: str) -> str:
    import re
    t = re.sub(r"\\(begin|end)\s+\{", r"\\\1{", t.strip())
    for a, b in (("$$", "$$"), ("\\[", "\\]"), ("\\(", "\\)"), ("$", "$")):
        if t.startswith(a) and t.endswith(b) and len(t) > len(a) + len(b):
            return t[len(a):-len(b)].strip()
    return t


def report():
    import bench_math as B
    from bench_math import CATS
    stored = json.loads(STORED.read_text())
    gt = stored["ground_truth"]
    runs = {n: {f"{s}/{k}": {"pred": v["pred"], "seconds": v.get("seconds")} for s in ("composed", "mathwriting")
                for k, v in stored["per_expression"][s][n].items()} for n in ("texteller", "qwen3.5:9b", "pix2text")}
    for f in sorted(OUT.glob("*.json")):
        runs[f.stem] = {k: v for k, v in json.loads(f.read_text()).items() if not k.startswith("_")}
    table = {}
    for name, preds in runs.items():
        for s in ("composed", "mathwriting"):
            rows = []
            for k, g in gt[s].items():
                v = preds.get(f"{s}/{k}")
                if v is None:
                    continue
                sc = B.score(strip_delims(v["pred"] or ""), g)
                comp = k.split("_")[0] if s == "composed" else None
                rows.append({**sc, "cat": comp, "gt": g, "secs": v.get("seconds") or 0})
            if not rows:
                continue
            n = len(rows)
            e = {"n": n, "exact": round(sum(r["exact"] for r in rows) / n, 3), "symbol": round(sum(r["symbol"] for r in rows) / n, 3),
                 "structure": round(sum(r["structure"] for r in rows) / n, 3), "s_per_expr": round(sum(r["secs"] for r in rows) / n, 2)}
            cats = {}
            if s == "composed":
                for c in sorted({r["cat"] for r in rows}):
                    rs = [r for r in rows if r["cat"] == c]
                    cats[c] = {"n": len(rs), "exact": round(sum(r["exact"] for r in rs) / len(rs), 3),
                               "symbol": round(sum(r["symbol"] for r in rs) / len(rs), 3)}
            else:
                for c, f in CATS.items():
                    rs = [r for r in rows if f(r["gt"])]
                    if rs:
                        cats[c] = {"n": len(rs), "exact": round(sum(r["exact"] for r in rs) / len(rs), 3),
                                   "symbol": round(sum(r["symbol"] for r in rs) / len(rs), 3)}
            e["categories"] = cats
            table.setdefault(name, {})[s] = e
            print(f"{name:28} {s:12} n={n} exact {e['exact']} symbol {e['symbol']} structure {e['structure']} {e['s_per_expr']} s")
            print("      " + "  ".join(f"{c}:{v['exact']}/{v['symbol']}(n{v['n']})" for c, v in cats.items()))
    (OUT.parent / "formula_report.json").write_text(json.dumps(table, indent=1))


if __name__ == "__main__":
    report() if sys.argv[1] == "report" else main()
