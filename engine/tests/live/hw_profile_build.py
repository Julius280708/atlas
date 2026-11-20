"""Build a personal profile from the five BASELINE reference pages only (training side of a train/test split).

    PYTHONPATH=. ATLAS_DATA_DIR=<fresh scratch dir> .venv/bin/python -u tests/live/hw_profile_build.py

Then evaluate on the HELD-OUT pages with the same data dir (profile present) and with a fresh one (no profile):
    HW_REF=reference_holdout.json ATLAS_DATA_DIR=<same dir> ... tests/live/hw_eval.py run _v2_holdout_profile

The learner is SIMULATED: every region of the training pages is read by the V2 primary reader exactly as in the product,
and "confirmed" with the matching span of the reference transcription (written by the development assistant, not by
the user). Formula regions become equation samples (symbol corrections), text regions line samples. Regions without
a clear match are rejected, as a learner would skip them. Nothing from the held-out pages enters the profile.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
REF = ROOT / "tests" / "data" / "handwriting" / "reference.json"
SRC = Path(os.environ.get("ATLAS_HW_SOURCE", Path.home() / "Downloads" / "handwritting"))


def tokens(s: str) -> list[str]:
    return re.findall(r"\$[^$]*\$|\S+", s)


def best_span(machine: str, ref_lines: list[str]) -> tuple[str | None, float]:
    m = tokens(machine)
    if not m:
        return None, 0.0
    best, br = None, 0.0
    for line in ref_lines:
        r = tokens(line)
        for i in range(len(r)):
            for L in range(max(1, len(m) - 2), len(m) + 3):
                win = r[i:i + L]
                if not win:
                    continue
                q = difflib.SequenceMatcher(None, " ".join(m).lower(), " ".join(win).lower()).ratio()
                if q > br:
                    best, br = " ".join(win), q
    return best, br


async def main() -> None:
    from atlas_engine.engine import Engine
    from atlas_engine.handwriting import layout as LY
    from atlas_engine.handwriting import lines as LN
    from atlas_engine.handwriting import pages as P
    from atlas_engine.handwriting import personal as PS
    eng = Engine()
    db, paths, llm = eng.db, eng.paths, eng.llm
    model = llm.handwriting_model()
    ref = json.loads(REF.read_text())
    made = conf = 0
    log = []
    with tempfile.TemporaryDirectory() as td:
        for pg in ref["pages"]:
            imgs = P.import_pages([SRC / pg["file"]], Path(td) / Path(pg["file"]).stem)
            img = P.load(imgs[pg["page"] - 1])
            mask, sc = P.ink_mask(img)
            regs = LY.text_regions(mask, sc, 1)
            for r in regs:
                crop = LN.crop_for(img, r, regs)
                rr = await LN.read_primary(llm, model, crop, profile=None, lang="de", subject=pg["subject"])
                if rr["empty"]:
                    continue
                machine = rr["plain"].strip()
                only_math = machine.startswith("\\[") or re.fullmatch(r"\$[^$]+\$", machine) is not None
                span, q = best_span(re.sub(r"\\\[|\\\]", "$", machine), pg["text"])
                kind = "equation" if only_math else "line"
                if kind == "equation":
                    mm = [m["tex"] for m in pg["math"]]
                    from atlas_engine.notebook.recognize import tex_distance
                    inner = re.sub(r"^\\\[|\\\]$|^\$|\$$", "", machine).strip()
                    cand = min(mm, key=lambda t: tex_distance(t, inner), default=None)
                    if cand is not None and tex_distance(cand, inner) <= 0.5:
                        span, q = cand, 1 - tex_distance(cand, inner)
                    machine = inner
                sid = PS.add_sample(db, paths.hw_profile, kind=kind, image=crop, machine=machine, text=None, status="pending",
                                    origin="training_review", source=f"{pg['file']} {r.rid}", confidence=rr["mean_p"])
                made += 1
                if span and q >= 0.55:
                    PS.confirm_sample(db, sid, span)
                    conf += 1
                else:
                    db.exec("UPDATE hw_samples SET status='rejected' WHERE id=?", (sid,))
                log.append({"rid": f"{pg['file']} {r.rid}", "kind": kind, "machine": machine[:120], "confirmed": span if q >= 0.55 else None,
                            "q": round(q, 2)})
                print(f"{pg['file']} {r.rid} {kind} q={q:.2f} {machine[:50]!r} → {(span or '')[:50]!r}", flush=True)
    await llm.unload(model)
    prof = PS.load(db, paths.hw_profile)
    out = {"note": "SIMULATED learner: training pages = the five baseline pages; confirmations = the assistant's reference",
           "samples": made, "confirmed": conf, "vocabulary": len(prof.vocabulary), "misreadings": len(prof.misreadings),
           "symbol_notes": prof.symbol_notes, "confusions": prof.confusions, "examples": [e["id"] for e in prof.examples],
           "log": log}
    (ROOT / "tests" / "live" / "hw_profile_build_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    print(json.dumps({k: v for k, v in out.items() if k != "log"}, ensure_ascii=False, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
