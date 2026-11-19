"""Does the personal profile improve recognition of the user's handwriting? (simulated confirmations)

    PYTHONPATH=. ATLAS_DATA_DIR=<fresh scratch dir> .venv/bin/python -u tests/live/hw_profile_eval.py [max_lines]

1. Lines are cut from the five reference pages exactly like "Zeilen zur Bestätigung vorbereiten" does (Apple Vision line
   boxes, read by the vision model) and stored as pending samples.
2. SIMULATED learner: each pending line is "confirmed" with the matching span of the reference transcription
   (tests/data/handwriting/reference.json — written by the development assistant, not by the user). Lines without a
   clear match are rejected, as a learner would skip them.
3. Held-out comparison (2 folds): every confirmed line is read without the profile and with a profile built only from
   the other fold. Text CER/WER and maths symbol accuracy against the confirmed text.
Everything happens in the scratch data directory; nothing is written to the real profile.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import sys
import tempfile
import time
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


def maths(s: str) -> list[str]:
    return [x.strip("$") for x in re.findall(r"\$[^$]+\$", s or "")]


async def main(max_lines: int) -> None:
    from PIL import Image
    from atlas_engine.engine import Engine
    from atlas_engine.handwriting import pages as P
    from atlas_engine.handwriting import personal as PS
    from atlas_engine.handwriting import training as TR
    from atlas_engine.notebook.recognize import tex_distance
    eng = Engine()
    db, paths, llm = eng.db, eng.paths, eng.llm
    ref = json.loads(REF.read_text())
    out_path = ROOT / "tests" / "live" / "hw_profile_results.json"
    res = {"started": time.strftime("%Y-%m-%d %H:%M"), "note": "simulated confirmations from the assistant's reference transcriptions"}
    # 1. prepare lines (as the product does) from the reference pages only
    with tempfile.TemporaryDirectory() as td:
        made = 0
        for pg in ref["pages"]:
            imgs = P.import_pages([SRC / pg["file"]], Path(td) / Path(pg["file"]).stem)
            img_path = imgs[pg["page"] - 1]
            boxes = TR._line_boxes(img_path)
            img = P.load(img_path)
            W, H = img.size
            for b in boxes[: max_lines // len(ref["pages"]) + 4]:
                x, y, w, h = b["box"]
                crop = img.crop((max(0, int((x - 0.01) * W)), max(0, int((y - h * 0.35) * H)),
                                 min(W, int((x + w + 0.01) * W)), min(H, int((y + h * 1.35) * H))))
                r = await TR.read_line(llm, crop)
                if not r["text"]:
                    continue
                sid = PS.add_sample(db, paths.hw_profile, kind="line", image=crop, machine=r["text"], text=None, status="pending",
                                    origin="training_review", source=f"{pg['file']} S{pg['page']}", confidence=r["mean_p"])
                # 2. simulated learner
                span, q = best_span(r["text"], pg["text"])
                if span and q >= 0.55:
                    PS.confirm_sample(db, sid, span)
                else:
                    db.exec("UPDATE hw_samples SET status='rejected' WHERE id=?", (sid,))
                made += 1
                print(f"line {made}: q={q:.2f} machine={r['text'][:50]!r} → {span[:50] if span else None!r}", flush=True)
    rows = db.q("SELECT id, image, machine, text FROM hw_samples WHERE status='confirmed' ORDER BY id")
    res["lines_prepared"] = made
    res["lines_confirmed"] = len(rows)
    # 3. held-out comparison
    per = []
    for i, r in enumerate(rows):
        others = {x["id"] for j, x in enumerate(rows) if j % 2 != i % 2}
        prof = PS.load(db, paths.hw_profile, limit_ids=others)
        img = Image.open(paths.hw_profile / r["image"]).convert("RGB")
        base = (await TR.read_line(llm, img))["text"]
        msgs = prof.example_messages(lambda p: P.to_b64(Image.open(p), max_side=900))
        msgs.append({"role": "user", "content": TR.LINE_PROMPT + ("\n" + prof.prompt_block() if not prof.empty else ""),
                     "images": [P.to_b64(img, max_side=1400)]})
        out = await llm.chat_detailed("vision", msgs, options={"temperature": 0.0, "num_ctx": 8192, "num_predict": 300})
        withp = TR.strip_reply(out["text"])
        ref_m = maths(r["text"])

        def msym(pred):
            pm = maths(pred)
            if not ref_m:
                return None
            return sum(1 - min((tex_distance(a, b) for b in pm), default=1.0) for a in ref_m) / len(ref_m)
        e = {"id": r["id"], "ref": r["text"], "base": base, "profile": withp,
             "cer_base": TR.cer(base, r["text"]), "cer_profile": TR.cer(withp, r["text"]),
             "wer_base": TR.wer(base, r["text"]), "wer_profile": TR.wer(withp, r["text"]),
             "math_base": msym(base), "math_profile": msym(withp)}
        per.append(e)
        print(f"eval {i + 1}/{len(rows)} CER {e['cer_base']:.3f} → {e['cer_profile']:.3f}", flush=True)
        res["lines"] = per
        out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    import statistics as st
    mb = [e["math_base"] for e in per if e["math_base"] is not None]
    mp = [e["math_profile"] for e in per if e["math_profile"] is not None]
    res["summary"] = {"n": len(per), "cer_without": round(st.mean(e["cer_base"] for e in per), 4),
                      "cer_with": round(st.mean(e["cer_profile"] for e in per), 4),
                      "wer_without": round(st.mean(e["wer_base"] for e in per), 4),
                      "wer_with": round(st.mean(e["wer_profile"] for e in per), 4),
                      "math_lines": len(mb), "math_sym_without": round(st.mean(mb), 3) if mb else None,
                      "math_sym_with": round(st.mean(mp), 3) if mp else None,
                      "better": sum(1 for e in per if e["cer_profile"] < e["cer_base"] - 1e-9),
                      "worse": sum(1 for e in per if e["cer_profile"] > e["cer_base"] + 1e-9)}
    out_path.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    print(json.dumps(res["summary"], indent=1), flush=True)


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 60))
