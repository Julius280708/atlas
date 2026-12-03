"""Phase 3 batch runner — resumable, one model in memory at a time (development only).

    cd ~/ATLAS-Dev/atlas-phase3/engine
    PYTHONPATH=. <engine venv>/bin/python tests/live/nextgen/run3.py <set> [chandra|texteller|witness|combine|all]

Sets: dev26        the 26 development pages (~/ATLAS-Dev/hwbench)
      independent  the writer's new pages (~/ATLAS-Dev/verified-set/work) — recognition only, never used for tuning
Output: ~/ATLAS-Dev/runs/phase3/<set>/<page>/{chandra,texteller,witness,result}.json + overlay.png, the model manager's
RAM log (ram.jsonl, events.jsonl), and run files for scoring: runs/phase3/<set>/run_{hybrid,chandra_only}.json.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE)]

from PIL import Image  # noqa: E402

import models as M  # noqa: E402
import pipeline3 as PL  # noqa: E402

DEV = Path.home() / "ATLAS-Dev"
OUT = DEV / "runs" / "phase3"
TEXTELLER_DIR = DEV / "models" / "texteller-3.0"            # copy; the production model folder is never touched
WITNESS_MODEL = "qwen3-vl:8b-instruct"


def pages(set_name: str) -> list[dict]:
    if set_name == "dev26":
        man = json.loads((DEV / "hwbench" / "manifest.json").read_text())
        return [{"key": p["key"], "image": DEV / "hwbench" / p["image"], "subject": p["subject"]} for p in man["pages"]]
    if set_name == "independent":
        work = DEV / "verified-set" / "work"
        out = []
        for png in sorted(work.glob("*.png")):
            head = {}
            for ln in (png.with_suffix(".txt")).read_text().splitlines():
                if ln.startswith("# ") and ":" in ln:
                    k, v = ln[2:].split(":", 1)
                    head[k.strip()] = v.strip()
            out.append({"key": png.stem, "image": png, "subject": head.get("subject", "")})
        return out
    raise SystemExit(f"unknown set {set_name}")


def jload(p: Path):
    return json.loads(p.read_text()) if p.exists() else None


def jsave(p: Path, obj) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1))
    tmp.replace(p)


# ---- phase 1: Chandra, whole pages ----------------------------------------------------------------------------------

def phase_chandra(set_name: str, todo: list[dict]) -> None:
    root = OUT / set_name
    with M.ModelManager(root) as mm:
        for pg in todo:
            f = root / pg["key"] / "chandra.json"
            if f.exists():
                continue
            for attempt in range(6):
                try:
                    r = mm.chandra_read(pg["image"])
                    break
                except M.Yielded as e:                    # production needed the memory: wait, then try again
                    print(f"{pg['key']}: Chandra yielded ({e}); waiting", flush=True)
                    t0 = time.time()
                    while (M.ollama_loaded() or M.memory()["pressure"] >= 2) and time.time() - t0 < 900:
                        time.sleep(15)
                except M.MemoryUnavailable as e:
                    r = {"ok": False, "error": f"memory: {e}"}
                    break
            else:
                r = {"ok": False, "error": "yielded six times"}
            r["image_size"] = list(Image.open(pg["image"]).size)
            jsave(f, r)
            print(f"{pg['key']}: chandra {'ok' if r.get('ok') else r.get('error')} {r.get('seconds')} s "
                  f"peak {r.get('peak_gb')} GB", flush=True)
        jsave(root / "chandra_peak.json", mm.mon.peak)


def blocks_for(pg: dict, root: Path) -> tuple[list[PL.Block], dict | None, Image.Image]:
    img = Image.open(pg["image"]).convert("RGB")
    ch = jload(root / pg["key"] / "chandra.json")
    if not ch or not ch.get("ok") or PL.looping(ch.get("text", "")):
        return [], None, img
    return PL.parse_blocks(ch["text"], img.size), ch, img


# ---- phase 2: TexTeller on equation blocks --------------------------------------------------------------------------

def phase_texteller(set_name: str, todo: list[dict]) -> None:
    from atlas_engine.handwriting import layout as L
    from atlas_engine.notebook import texteller as T
    T.model_dir = lambda: TEXTELLER_DIR                     # development copy of the model
    root = OUT / set_name
    tt = None
    for pg in todo:
        f = root / pg["key"] / "texteller.json"
        if f.exists():
            continue
        blocks, ch, img = blocks_for(pg, root)
        res = {}
        for b in blocks:
            if b.label in PL.EQUATION_LABELS:
                tt = tt or T.TexTeller.get()
                r = tt.recognize(L.region_crop(img, b.box, pad=0.15))
                res[b.bid] = {"latex": r.get("latex") or "", "confidence": r.get("confidence")}
        jsave(f, res)
    T.TexTeller.unload()


# ---- phase 3: qwen3-vl witness on block crops ----------------------------------------------------------------------

def phase_witness(set_name: str, todo: list[dict]) -> None:
    import engines as E
    from atlas_engine.handwriting import layout as L
    from atlas_engine.handwriting.lines import FORMULA_PROMPT, PRIMARY_PROMPT
    root = OUT / set_name
    with M.ModelManager(root) as mm, mm.ollama_model(WITNESS_MODEL):
        for pg in todo:
            f = root / pg["key"] / "witness.json"
            if f.exists():
                continue
            blocks, ch, img = blocks_for(pg, root)
            ink = PL.Ink(img) if blocks else None
            subj = (pg["subject"] + " ") if pg["subject"] else ""
            eng = E.Ollama("qwen3-vl witness", WITNESS_MODEL,
                           {"text": PRIMARY_PROMPT.format(subject=subj, language="German", profile=""),
                            "formula": FORMULA_PROMPT})
            res, t0 = {}, time.time()
            for b in blocks:
                PL.ink_check(b, ink)
                if b.status in ("rejected", "figure", "crossed_out"):
                    continue
                r = eng.read(L.region_crop(img, b.box, pad=0.15), "formula" if b.label in PL.EQUATION_LABELS else "text")
                text = r.text
                if b.label in PL.EQUATION_LABELS and text and "$" not in text:
                    text = f"${text.strip()}$"
                res[b.bid] = {"text": text, "seconds": round(r.seconds, 2)}
            jsave(f, res)
            print(f"{pg['key']}: witness {len(res)} blocks {time.time() - t0:.0f} s", flush=True)


# ---- phase 4: combine ----------------------------------------------------------------------------------------------

def phase_combine(set_name: str, todo: list[dict], production: dict | None = None) -> None:
    root = OUT / set_name
    run_h = {"_engine": {"name": "Phase 3 hybrid (Chandra whole page + ink check + qwen3-vl/TexTeller witnesses)"}}
    run_c = {"_engine": {"name": "Chandra whole page, unguarded (own conversion)"}}
    run_g = {"_engine": {"name": "Chandra whole page + ink guard, no witness"}}
    for pg in todo:
        blocks, ch, img = blocks_for(pg, root)
        ink = PL.Ink(img)
        wit = jload(root / pg["key"] / "witness.json") or {}
        tt = jload(root / pg["key"] / "texteller.json") or {}
        for b in blocks:
            PL.ink_check(b, ink)
            if b.bid in wit:
                b.witness = {"text": wit[b.bid]["text"], "seconds": wit[b.bid]["seconds"]}
            if b.bid in tt:
                b.formula = {"texteller": tt[b.bid]["latex"], "texteller_confidence": tt[b.bid]["confidence"]}
        PL.combine(blocks)
        res = PL.page_result(pg["key"], img, ch, ink, blocks, (production or {}).get(pg["key"]))
        jsave(root / pg["key"] / "result.json", res)
        PL.overlay(img, res, root / pg["key"] / "overlay.png")
        secs = (ch or {}).get("seconds", 0) + sum(w["seconds"] for w in wit.values())
        run_h[pg["key"]] = [{"id": 0, "text": res["body"], "seconds": round(secs, 1), "meta": {"mode": res["mode"]}}]
        run_c[pg["key"]] = [{"id": 0, "text": (jload(root / pg["key"] / "chandra.json") or {}).get("text", ""),
                             "seconds": (ch or {}).get("seconds", 0)}]
        run_g[pg["key"]] = [{"id": 0, "text": "\n\n".join(b.body for b in blocks if b.status not in ("rejected", "figure", "crossed_out")),
                             "seconds": (ch or {}).get("seconds", 0)}]
        print(f"{pg['key']}: {res['mode']} {res['counts']}", flush=True)
    jsave(root / "run_hybrid.json", run_h)
    jsave(root / "run_chandra_only.json", run_c)
    jsave(root / "run_chandra_guard.json", run_g)


if __name__ == "__main__":
    set_name = sys.argv[1]
    phase = sys.argv[2] if len(sys.argv) > 2 else "all"
    todo = pages(set_name)
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]
        todo = [p for p in todo if only in p["key"]]
    prod = jload(OUT / set_name / "production_bodies.json")
    for ph in (["chandra", "texteller", "witness", "combine"] if phase == "all" else [phase]):
        print(f"== phase {ph} ({len(todo)} pages)", flush=True)
        {"chandra": phase_chandra, "texteller": phase_texteller, "witness": phase_witness}.get(
            ph, lambda s, t: phase_combine(s, t, prod))(set_name, todo)
