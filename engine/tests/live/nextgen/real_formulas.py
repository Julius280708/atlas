"""Formula engines on the user's real handwritten formulas (isolated benchmark pages, no ATLAS data).

    1. detect:  python real_formulas.py detect          (MLX venv) PP-DocLayoutV3 formula boxes (conf 0.3) → crops
    2. read:    python real_formulas.py read <engine>   every engine reads the same crops ("formula" task)
    3. score:   python real_formulas.py score           (engine venv) per reference formula: best-matching reading
Matching: for each reference formula the closest reading among that page's crops (tex_distance ≤ 0.6, each reading used
once) — identical for all engines. Reported: detection recall (a crop of the formula exists: any engine matched it),
exact, symbol accuracy (1 − distance), per engine. Formula types with no real example are not reported.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "live"), str(Path(__file__).resolve().parent)]
from PIL import Image  # noqa: E402

BENCH = Path.home() / "ATLAS-Dev" / "hwbench"
FD = BENCH / "formula_crops"


def detect():
    from mlx_vlm.utils import load_model
    m = load_model(Path.home() / "ATLAS-Dev" / "models" / "PP-DocLayoutV3")
    man = json.loads((BENCH / "manifest.json").read_text())
    out = {}
    for pg in man["pages"]:
        im = Image.open(BENCH / pg["image"]).convert("RGB")
        W, H = im.size
        t0 = time.time()
        det = [b for b in m.detect(im, conf=0.3) if b["label"] == "formula"]
        items = []
        for i, b in enumerate(det, 1):
            y0, x0, y1, x1 = b["bbox"]
            box = [int(x0 * W / 1000), int(y0 * H / 1000), int(x1 * W / 1000), int(y1 * H / 1000)]
            pad = int(0.15 * (box[3] - box[1])) + 6
            c = im.crop((max(0, box[0] - pad), max(0, box[1] - pad), min(W, box[2] + pad), min(H, box[3] + pad)))
            rel = f"formula_crops/{pg['key']}/{i:03d}.png"
            (BENCH / rel).parent.mkdir(parents=True, exist_ok=True)
            c.save(BENCH / rel)
            items.append({"id": i, "box": box, "score": b["score"], "crop": rel})
        out[pg["key"]] = {"seconds": round(time.time() - t0, 2), "items": items}
        print(pg["key"], len(items), "formula boxes", flush=True)
    (BENCH / "formula_crops.json").write_text(json.dumps(out, indent=1))


def read(key):
    import engines as E
    crops = json.loads((BENCH / "formula_crops.json").read_text())
    eng = E.ENGINES[key]()
    out = BENCH / "real_formula_runs" / f"{key}.json"
    out.parent.mkdir(exist_ok=True)
    res = json.loads(out.read_text()) if out.exists() else {}
    eng.load()
    for k, v in crops.items():
        if k in res:
            continue
        res[k] = []
        for it in v["items"]:
            r = eng.read(Image.open(BENCH / it["crop"]), "formula")
            res[k].append({"id": it["id"], "text": r.text, "seconds": round(r.seconds, 2)})
        out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        print(k, len(res[k]), flush=True)
    eng.unload()


def score():
    from atlas_engine.notebook.recognize import norm_tex, tex_distance
    from formula_bench import strip_delims
    from hw_eval import equiv
    from score_bench import refs
    R = refs()
    table = {}
    runs = {f.stem: json.loads(f.read_text()) for f in sorted((BENCH / "real_formula_runs").glob("*.json"))}
    for name, res in runs.items():
        rows = []
        for k, outs in res.items():
            ref = R[k]
            cands = [strip_delims(o["text"]) for o in outs]
            used = set()
            for r in ref["math"]:
                forms = [r["tex"]] + r.get("alts", [])
                best, bd = None, 9.0
                for j, c in enumerate(cands):
                    if j in used or not c:
                        continue
                    d = min(tex_distance(c, f) for f in forms)
                    if d < bd:
                        best, bd = j, d
                if best is not None and bd <= 0.6:
                    used.add(best)
                    ex = any(norm_tex(equiv(cands[best])) == norm_tex(equiv(f)) for f in forms)
                    rows.append({"page": k, "ref": r["tex"], "read": cands[best], "exact": ex, "sym": 1 - bd})
                else:
                    rows.append({"page": k, "ref": r["tex"], "read": None, "exact": False, "sym": 0.0})
        n = len(rows)
        matched = [x for x in rows if x["read"] is not None]
        secs = [o["seconds"] for outs in res.values() for o in outs]
        table[name] = {"formulas": n, "matched": len(matched), "exact": round(sum(x["exact"] for x in rows) / n, 3),
                       "exact_of_matched": round(sum(x["exact"] for x in matched) / max(1, len(matched)), 3),
                       "symbol": round(sum(x["sym"] for x in rows) / n, 3),
                       "symbol_of_matched": round(sum(x["sym"] for x in matched) / max(1, len(matched)), 3),
                       "s_per_crop": round(sum(secs) / max(1, len(secs)), 2), "rows": rows}
        print(f"{name:14} formulas {n} matched {len(matched)} exact {table[name]['exact']} (of matched "
              f"{table[name]['exact_of_matched']}) symbol {table[name]['symbol']} (of matched {table[name]['symbol_of_matched']}) "
              f"{table[name]['s_per_crop']} s/crop")
    (BENCH / "real_formula_report.json").write_text(json.dumps(table, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    {"detect": lambda: detect(), "read": lambda: read(sys.argv[2]), "score": lambda: score()}[sys.argv[1]]()
