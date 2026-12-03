"""Mark-rule variants on stored readings (no models): silent errors vs. marks on correct words/formulas.

    PYTHONPATH=. <engine venv>/bin/python tests/live/nextgen/flag_variants.py [--all]
Development pages only (dev26). Re-combines the stored Chandra / witness / TexTeller readings under each variant.
"""
import json
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import compare3 as C  # noqa: E402
import pipeline3 as PL  # noqa: E402
from score_bench import refs  # noqa: E402

D = Path.home() / "ATLAS-Dev" / "runs" / "phase3" / "dev26"
FIELDS = ("bid", "label", "box", "html", "body", "status", "reasons", "ink", "witness", "formula")


def run(keys, R, deletions, dist):
    PL.MARK_DELETIONS, PL.MATH_CONFIRM_DIST = deletions, dist
    t = dict(silent=0, silent_words=0, silent_formulas=0, marks_correct_words=0, marks_correct_formulas=0)
    for k in keys:
        res = json.loads((D / k / "result.json").read_text())
        bl = []
        for b in res["blocks"]:
            x = PL.Block(**{f: b[f] for f in FIELDS})
            x.box = tuple(x.box)
            x.status = "unchecked" if x.status in ("agrees", "disputed") else x.status
            x.witness = {"text": x.witness["text"]} if x.witness.get("text") is not None else {}
            x.reasons = [r for r in x.reasons if "disagree" not in r]
            bl.append(x)
        PL.combine(bl)
        s = C.score(R[k], "\n\n".join(b.marked for b in bl if b.marked.strip()))
        t["silent"] += s["silent_errors"]
        t["silent_words"] += s["words_wrong"] - s["words_wrong_flagged"]
        t["silent_formulas"] += s["math_wrong"] - s["math_wrong_flagged"]
        t["marks_correct_words"] += s["words_flagged_correct"]
        t["marks_correct_formulas"] += s["math_correct_flagged"]
    return t


if __name__ == "__main__":
    R = refs()
    prod = json.loads((D / "production_bodies.json").read_text())
    keys = [k for k in R if (D / k / "result.json").exists() and ("--all" in sys.argv or k in prod)]
    for dl, dist in ((True, 0.25), (True, 0.1), (True, 0.0), (False, 0.0)):
        print(f"pages {len(keys)} deletions={dl} formula_dist={dist}:", run(keys, R, dl, dist))
