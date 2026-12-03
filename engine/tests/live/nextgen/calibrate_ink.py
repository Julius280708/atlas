"""Check the ink guard's limits on development data only (never on the independent test pages).

    PYTHONPATH=. <engine venv>/bin/python tests/live/nextgen/calibrate_ink.py
Genuine text: every block of Chandra's whole-page readings of the 26 development pages (runs/phase3/dev26) — the guard
should reject (almost) none. Invented text: Chandra's cut-out readings from Phase 2 that ran away (long digit and number
runs on tiny regions) — the guard must reject every one. Prints both, and the ratio distribution the limits come from.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]
from PIL import Image  # noqa: E402

import pipeline3 as PL  # noqa: E402

DEV = Path.home() / "ATLAS-Dev"
# Phase-2 runaway readings (page key, region id) — documented in docs/recognition-nextgen-phase1-2.md
RUNAWAY = [("30-09-2026_Mathe_H_p2", 14), ("21-10-2026_Religion_H_p1", 28), ("30-09-2026_Mathe_H_p2", 21),
           ("21-10-2026_VK_H_p1", 2), ("22-09-2026_Mathe_H_p1", 10)]


def main():
    man = {p["key"]: p for p in json.loads((DEV / "hwbench" / "manifest.json").read_text())["pages"]}
    genuine, rejected = [], []
    for key, p in man.items():
        ch = json.loads((DEV / "runs" / "phase3" / "dev26" / key / "chandra.json").read_text())
        img = Image.open(DEV / "hwbench" / p["image"]).convert("RGB")
        ink = PL.Ink(img)
        for b in PL.parse_blocks(ch["text"], img.size):
            PL.ink_check(b, ink)
            if b.status == "figure":
                continue
            ratio = b.ink.get("letters", 0) / max(b.ink["ink_chars"], 0.5)
            genuine.append((round(ratio, 2), b.ink["ink_chars"], key, b.bid, b.label, b.body[:60].replace("\n", " ")))
            if b.status == "rejected":
                rejected.append((key, b.bid, b.label, b.reasons, b.body[:80].replace("\n", " "), b.ink))
    genuine.sort()
    print(f"genuine blocks: {len(genuine)}; rejected by the guard: {len(rejected)}")
    for r in rejected:
        print("  REJECTED", r)
    rs = [g[0] for g in genuine]
    print("letters/ink  max %.2f  p99 %.2f  p95 %.2f  median %.2f" % (rs[-1], rs[int(.99 * len(rs))], rs[int(.95 * len(rs))],
                                                                       rs[len(rs) // 2]))
    print("highest ratios:", *genuine[-5:], sep="\n  ")
    print("lowest ink:", *sorted(genuine, key=lambda g: g[1])[:5], sep="\n  ")

    regions = json.loads((DEV / "hwbench" / "runs" / "chandra_regions_text.json").read_text())
    caught, all_rej = 0, 0
    for key, p in man.items():
        img = Image.open(DEV / "hwbench" / p["image"]).convert("RGB")
        ink = PL.Ink(img)
        outs = {o["id"]: o for o in regions.get(key, [])}
        for reg in p["regions"]:
            o = outs.get(reg["id"])
            if not o:
                continue
            b = PL.Block("r", "Text", tuple(reg["box"]), o["text"], PL.to_body(re.sub(r'data-label="(Image|Figure|Diagram)"',
                                                                                     'data-label="Text"', o["text"])))
            PL.ink_check(b, ink)
            all_rej += b.status == "rejected"
            if (key, reg["id"]) in RUNAWAY:
                caught += b.status == "rejected"
                print(f"runaway {key} r{reg['id']}: {b.status} {b.reasons} letters={b.ink.get('letters')} room={b.ink['room']}")
    print(f"runaway cut-out readings rejected: {caught}/{len(RUNAWAY)}; all cut-out readings rejected: {all_rej}")


if __name__ == "__main__":
    main()
