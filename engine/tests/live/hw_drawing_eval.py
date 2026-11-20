"""Drawing reconstruction V2 — evaluation on drawings with known content.

    PYTHONPATH=. ATLAS_DATA_DIR=<scratch> .venv/bin/python -u tests/live/hw_drawing_eval.py <drawings dir> [suffix]

drawings dir: tests/data/make_hw_drawings.py output (synthetic engineering sketches with truth.json) and/or crops of the
user's own drawings with a truth.json in the same format. Measured from the generated TikZ code itself (method
independent), per drawing:
  compiled        the TikZ compiles
  status          ok / doubtful / flagged (flagged = original kept, marked "manuell rekonstruieren")
  geometry        precision / recall / F1 of rendered strokes vs the original ink (drawing.geometric_agreement)
  labels          expected labels present as TikZ nodes
  arrows          every expected arrow exists with the right direction (< 35°) — labelled arrows: the arrow whose head
                  or shaft is nearest to its label
  axes            axis arrows point right / up where the drawing has axes
  orientation     curve orientation where the truth states it (parabola opens up, stress-strain rises then falls)
  semantic_ok     labels complete AND all arrows right AND axes right AND orientation right — a drawing with correct
                  labels but wrong physical relationships is NOT semantically correct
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
    return re.sub(r"[\s${}\\_]", "", s).lower()


PT = r"\((-?[\d.]+),(-?[\d.]+)\)"


def parse_tikz(tikz: str) -> dict:
    """Arrows (tail, head), labels (text, pos), curves (points) from TikZ produced by drawing.from_trace / tikz.generate."""
    arrows, labels, curves = [], [], []
    for ln in tikz.split("\n"):
        m = re.search(r"\\draw\[([^\]]*)\]\s*" + PT + r"\s*--\s*" + PT, ln)
        if m:
            opts = m.group(1)
            a = (float(m.group(2)), float(m.group(3)))
            b = (float(m.group(4)), float(m.group(5)))
            if "<->" in opts:
                arrows += [(a, b), (b, a)]
            elif "->" in opts:
                arrows.append((a, b))
            elif "<-" in opts:
                arrows.append((b, a))
        m = re.search(r"\\node\[[^\]]*\] at " + PT + r" \{(.*)\};", ln)
        if m:
            labels.append({"text": m.group(3), "pos": (float(m.group(1)), float(m.group(2)))})
        m = re.search(r"plot\[smooth[^\]]*\] coordinates \{(.*)\}", ln)
        if m:
            curves.append([(float(x), float(y)) for x, y in re.findall(PT, m.group(1))])
    return {"arrows": arrows, "labels": labels, "curves": curves}


def _angle(a, b) -> float:
    la, lb = math.hypot(*a), math.hypot(*b)
    if not la or not lb:
        return 180.0
    c = max(-1.0, min(1.0, (a[0] * b[0] + a[1] * b[1]) / (la * lb)))
    return math.degrees(math.acos(c))


def _seg_dist(p, a, b) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0 if not L2 else max(0, min(1, ((p[0] - ax) * dx + (p[1] - ay) * dy) / L2))
    return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))


def score(truth: dict, res: dict) -> dict:
    tikz = res.get("tikz") or ""
    P = parse_tikz(tikz)
    code = norm(tikz)
    labs = [{"label": l, "found": any(norm(l) == norm(x["text"]) for x in P["labels"]) or norm(l) in code} for l in truth["labels"]]
    checks = []
    for ga in truth["arrows"]:
        # truth directions are in image coordinates (y down) → TikZ (y up)
        want = (ga["dir"][0], -ga["dir"][1])
        cands = P["arrows"]
        if ga.get("label"):
            pos = [x["pos"] for x in P["labels"] if norm(x["text"]) == norm(ga["label"])]
            if pos:
                cands = sorted(P["arrows"], key=lambda ab: min(_seg_dist(p, ab[0], ab[1]) for p in pos))[:1]
            else:
                cands = []
        best = min((_angle((b[0] - a[0], b[1] - a[1]), want) for a, b in cands), default=None)
        checks.append({"label": ga.get("label"), "found": best is not None,
                       "angle_error": round(best, 1) if best is not None else None, "ok": best is not None and best < 35})
    orient = None
    if truth.get("function") == "x^2-1" or truth.get("kind") == "stress_strain":
        # a curve crossing the axes is traced in pieces: use all curve points together
        big = [p for c in P["curves"] for p in c] or None
        if big:
            ys = [p[1] for p in sorted(big, key=lambda p: p[0])]
            if truth.get("function") == "x^2-1":          # opens upwards: ends above the middle
                orient = ys[0] > min(ys) + 0.2 and ys[-1] > min(ys) + 0.2
            else:                                           # rises to a maximum, then falls
                k = ys.index(max(ys))
                orient = 0 < k < len(ys) - 1 and ys[0] < max(ys) and ys[-1] < max(ys)
        else:
            orient = False
    labels_ok = all(l["found"] for l in labs)
    arrows_ok = all(c["ok"] for c in checks)
    return {"status": res.get("status"), "method": res.get("method"), "compiled": bool(tikz),
            "geometry": res.get("geometry"), "labels_found": sum(l["found"] for l in labs), "labels_expected": len(labs),
            "labels": labs, "arrows_ok": sum(c["ok"] for c in checks), "arrows_expected": len(checks), "arrows": checks,
            "orientation_ok": orient, "semantic_ok": bool(tikz) and labels_ok and arrows_ok and orient is not False,
            "read_labels": [l.get("text") for l in res.get("labels") or []],
            "problems": [p.get("description") for p in res.get("problems") or []][:6], "kind": res.get("kind")}


async def main(drawings: Path, suffix: str) -> None:
    from PIL import Image
    from atlas_engine.engine import Engine
    from atlas_engine.handwriting import drawing as DR
    eng = Engine()
    truth = json.loads((drawings / "truth.json").read_text())
    out_path = ROOT / "tests" / "live" / f"hw_drawing_results{suffix}.json"
    results = {"model": eng.llm.role_config("vision").model, "started": time.strftime("%Y-%m-%d %H:%M"), "drawings": {}}
    work = eng.paths.root / "drawing-eval"
    for name, t in truth.items():
        f = next((drawings / f"{name}{ext}" for ext in (".png", ".jpg") if (drawings / f"{name}{ext}").exists()), None)
        if f is None:
            continue
        img = Image.open(f).convert("RGB")
        t0 = time.time()
        res = await DR.reconstruct(eng.llm, img, work, name, subject=t.get("subject", "Technische Mechanik"), lang="de")
        s = score(t, res)
        s["seconds"] = round(time.time() - t0, 1)
        s["preview"] = res.get("preview")
        s["tikz"] = res.get("tikz")
        results["drawings"][name] = s
        out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
        print(f"{name}: {s['status']} {s['method']} geo={s['geometry']} labels {s['labels_found']}/{s['labels_expected']} "
              f"arrows {s['arrows_ok']}/{s['arrows_expected']} orient={s['orientation_ok']} semantic={s['semantic_ok']} "
              f"read={s['read_labels']} {s['seconds']}s", flush=True)
    d = list(results["drawings"].values())
    results["summary"] = {"n": len(d),
                          "status": {k: sum(1 for x in d if x["status"] == k) for k in ("ok", "doubtful", "flagged")},
                          "compiled": sum(1 for x in d if x["compiled"]),
                          "semantic_ok": sum(1 for x in d if x["semantic_ok"]),
                          "labels": f"{sum(x['labels_found'] for x in d)}/{sum(x['labels_expected'] for x in d)}",
                          "arrows": f"{sum(x['arrows_ok'] for x in d)}/{sum(x['arrows_expected'] for x in d)}",
                          "f1_mean": round(sum((x["geometry"] or {}).get("f1", 0) for x in d) / max(1, len(d)), 3),
                          "seconds_mean": round(sum(x["seconds"] for x in d) / max(1, len(d)), 1)}
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(json.dumps(results["summary"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else ""))
