"""Example-text leakage of a held-out run: phrases of the TRAINING pages (the source of every profile sample) that appear
in a held-out output although they are not on that held-out page.

    PYTHONPATH=. .venv/bin/python tests/live/hw_leak.py tests/live/hw_eval_results<suffix>.json

A phrase = 4 consecutive written words (lines.ngrams). Counted per page against the held-out reference of that page;
the reference is only used to exclude phrases that really are written there. Also prints the in-pipeline detector
counts (completeness: leak_example / leak_neighbour / unlocated / leak_replaced).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
DATA = ROOT / "tests" / "data" / "handwriting"


def page_text(pg: dict) -> str:
    return "\n".join(list(pg.get("text") or []) + [m["tex"] for m in pg.get("math") or []])


def body(tex: str) -> str:
    tex = tex.split("\\begin{document}", 1)[-1]
    tex = re.sub(r"\\pruefen\{(?:[^{}]|\{[^{}]*\})*\}", " ", tex)         # review notes are not reading output
    return re.sub(r"(?m)^%.*$", " ", tex)


def main(res_path: Path) -> None:
    from atlas_engine.handwriting import lines as LN
    train = json.loads((DATA / "reference.json").read_text())
    hold = json.loads((DATA / "reference_holdout.json").read_text())
    src = set().union(*(LN.ngrams(page_text(p)) for p in train["pages"]))
    res = json.loads(res_path.read_text())
    total, out = 0, {}
    for p in res["pages"]:
        ref = next(h for h in hold["pages"] if h["file"] == p["file"] and h["page"] == p["page"])
        tex = "".join(f.read_text(errors="replace") for f in Path(p["dir"]).glob("*.tex"))
        own = LN.ngrams(body(tex)) - LN.ngrams(page_text(ref))
        leaked = sorted(" ".join(g) for g in own & src)
        comp = p.get("completeness") or {}
        out[p["file"]] = {"leaked_phrases": len(leaked), "examples": leaked[:8],
                          "detector": {k: comp.get(k) for k in ("leak_example", "leak_neighbour", "unlocated", "leak_replaced")}}
        total += len(leaked)
    print(json.dumps({"run": res_path.name, "leaked_phrases_total": total, "pages": out}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
