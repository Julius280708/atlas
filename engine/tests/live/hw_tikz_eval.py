"""TikZ reconstruction on synthetic hand-drawn engineering figures with known content.

    PYTHONPATH=. ATLAS_DATA_DIR=<scratch> .venv/bin/python -u tests/live/hw_tikz_eval.py <drawings dir> [suffix]

(drawings: tests/data/make_hw_drawings.py). Per drawing: status (ok / doubtful / flagged), compiles, expected labels found
in the TikZ code, arrows pointing in the right direction (angle error < 35°), seconds.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

GREEK = {"\\sigma": "σ", "\\varepsilon": "ε", "\\epsilon": "ε", "\\alpha": "α", "\\beta": "β", "\\varphi": "φ", "\\phi": "φ"}


def norm(s: str | None) -> str:
    s = s or ""
    for k, v in GREEK.items():
        s = s.replace(k, v)
    s = re.sub(r"\\(mathrm|text|mathit)\{([^{}]*)\}", r"\2", s)
    return re.sub(r"[\s${}\\_]", "", s)


def _arrows(scene: dict) -> list[dict]:
    flip = isinstance(scene.get("axes"), dict)          # data coordinates: y up
    out = []
    els = [e for e in scene.get("elements") or [] if isinstance(e, dict)]
    labels = [e for e in els if e.get("type") == "label" and e.get("points")]
    for e in els:
        if e.get("type") not in ("arrow", "double_arrow") or len(e.get("points") or []) < 2:
            continue
        (x0, y0), (x1, y1) = e["points"][0][:2], e["points"][-1][:2]
        dx, dy = x1 - x0, (y0 - y1) if flip else (y1 - y0)
        text = e.get("text") or ""
        if not text and labels:                          # nearest label to the arrow head
            lab = min(labels, key=lambda l: math.hypot(l["points"][0][0] - x1, l["points"][0][1] - y1))
            text = lab.get("text") or ""
        out.append({"dir": (dx, dy), "label": norm(text)})
    if flip and isinstance(scene.get("axes"), dict):     # axes are arrows too
        a = scene["axes"]
        out.append({"dir": (1, 0), "label": norm(a.get("x_label"))})
        out.append({"dir": (0, -1), "label": norm(a.get("y_label"))})
    return out


def _angle(a, b) -> float:
    la, lb = math.hypot(*a), math.hypot(*b)
    if not la or not lb:
        return 180.0
    c = max(-1.0, min(1.0, (a[0] * b[0] + a[1] * b[1]) / (la * lb)))
    return math.degrees(math.acos(c))


def score(truth: dict, res: dict) -> dict:
    tikz = res.get("tikz") or ""
    scene = res.get("scene") or {}
    code = norm(tikz)
    labels = [{"label": l, "found": norm(l) in code} for l in truth["labels"]]
    arrows = _arrows(scene)
    checks = []
    for ga in truth["arrows"]:
        if ga["label"]:
            cands = [a for a in arrows if norm(ga["label"]) and a["label"] == norm(ga["label"])]
        else:
            cands = arrows
        best = min((_angle(a["dir"], ga["dir"]) for a in cands), default=None)
        checks.append({"label": ga["label"], "found": best is not None, "angle_error": round(best, 1) if best is not None else None,
                       "ok": best is not None and best < 35})
    return {"status": res.get("status"), "compiled": bool(res.get("tikz")), "score": res.get("score"),
            "similarity": res.get("similarity"), "rounds": res.get("rounds"),
            "labels_found": sum(l["found"] for l in labels), "labels_expected": len(labels), "labels": labels,
            "arrows_ok": sum(c["ok"] for c in checks), "arrows_expected": len(checks), "arrows": checks,
            "problems": [p.get("description") for p in res.get("problems") or []][:6], "kind": res.get("kind")}


async def main(drawings: Path, suffix: str) -> None:
    from PIL import Image
    from atlas_engine.engine import Engine
    from atlas_engine.handwriting import tikz as TZ
    eng = Engine()
    truth = json.loads((drawings / "truth.json").read_text())
    out_path = ROOT / "tests" / "live" / f"hw_tikz_results{suffix}.json"
    results = {"model": eng.llm.role_config("vision").model, "started": time.strftime("%Y-%m-%d %H:%M"), "drawings": {}}
    work = eng.paths.root / "tikz-eval"
    for name, t in truth.items():
        img = Image.open(drawings / f"{name}.png").convert("RGB")
        t0 = time.time()
        res = await TZ.reconstruct(eng.llm, img, work, name, subject="Technische Mechanik", lang="de")
        s = score(t, res)
        s["seconds"] = round(time.time() - t0, 1)
        s["preview"] = res.get("preview")
        results["drawings"][name] = s
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
        print(f"{name}: {s['status']} score={s['score']} sim={s['similarity']} labels {s['labels_found']}/{s['labels_expected']} "
              f"arrows {s['arrows_ok']}/{s['arrows_expected']} {s['seconds']}s", flush=True)
    d = results["drawings"].values()
    results["summary"] = {"n": len(results["drawings"]),
                          "status": {k: sum(1 for x in d if x["status"] == k) for k in ("ok", "doubtful", "flagged")},
                          "compiled": sum(1 for x in d if x["compiled"]),
                          "labels": f"{sum(x['labels_found'] for x in d)}/{sum(x['labels_expected'] for x in d)}",
                          "arrows": f"{sum(x['arrows_ok'] for x in d)}/{sum(x['arrows_expected'] for x in d)}",
                          "seconds_mean": round(sum(x["seconds"] for x in d) / max(1, len(results["drawings"])), 1)}
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(json.dumps(results["summary"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else ""))
