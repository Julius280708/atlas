"""Offline hybrid arms from stored region readings (no models): Chandra primary, qwen3-vl as plausibility witness.

    PYTHONPATH=. .venv/bin/python tests/live/nextgen/hybrid.py
Rule (generic, not tuned per page): per region take Chandra's reading (HTML → LaTeX body, picture descriptions dropped)
unless it is looping/empty or its letters exceed max(2 × the witness's letters, witness + 60) — then the witness reading.
Writes runs/hybrid_chandra_qwen_regions_text.json in the run format; score with score_bench.py.
"""
import json
import re
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[3]), str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from score_bench import looping, to_body  # noqa: E402

B = Path.home() / "ATLAS-Dev" / "hwbench" / "runs"


def letters(t):
    return len(re.findall(r"[A-Za-zÄÖÜäöüß0-9]", re.sub(r"\\[A-Za-z]+", "", t)))


def main(primary="chandra", witness="qwen3vl", factor=2.0, slack=60):
    P = json.loads((B / f"{primary}_regions_text.json").read_text())
    W = json.loads((B / f"{witness}_regions_text.json").read_text())
    out, swaps = {"_engine": {"name": f"hybrid {primary}+{witness} witness"}}, 0
    for k, outs in P.items():
        if k.startswith("_"):
            continue
        w = {o["id"]: o for o in W[k]}
        res = []
        for o in outs:
            p = to_body(o["text"])
            wt = w[o["id"]]["text"]
            bad = looping(o["text"]) or not p.strip() or letters(p) > max(factor * letters(wt), letters(wt) + slack)
            if bad and wt.strip():
                swaps += 1
            res.append({"id": o["id"], "text": wt if (bad and wt.strip()) else p,
                        "seconds": o["seconds"] + w[o["id"]]["seconds"], "confidence": None, "meta": {"swapped": bad}})
        out[k] = res
    (B / f"hybrid_{primary}_{witness}_regions_text.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print("regions replaced by the witness:", swaps)


if __name__ == "__main__":
    main()
