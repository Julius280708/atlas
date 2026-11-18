"""Live handwriting benchmark: full pages + single expressions (MathWriting ground truth)."""
import asyncio, json, os, re, sys, tempfile, time
os.environ["ATLAS_DATA_DIR"] = tempfile.mkdtemp(prefix="atlas-hw-")
os.environ["ATLAS_VISION_HELPER"] = os.path.abspath("../app/.build/release/atlas-vision")
sys.path.insert(0, ".")
from pathlib import Path
from atlas_engine.engine import Engine
from atlas_engine.notebook import recognize as R

G = Path("tests/data/generated")
truth = json.loads((G / "truth.json").read_text())

def norm(s):
    s = s.strip().strip("$").strip()
    s = re.sub(r"\\(left|right|displaystyle|,|;|!|quad)", "", s)
    s = s.replace("\\cdot", "*").replace("\\times", "*").replace("\\operatorname", "").replace("\\mathrm", "")
    s = re.sub(r"\\(text|mathit)\{([^}]*)\}", r"\2", s)
    s = re.sub(r"[{}\s]", "", s)
    return s

def cer(a, b):
    import difflib
    if not b: return 1.0
    sm = difflib.SequenceMatcher(None, a, b)
    edits = sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in sm.get_opcodes() if op != "equal")
    return min(1.0, edits / len(b))

async def main(mode):
    eng = Engine()
    if mode in ("pages", "all"):
        for name in ["notes_de_p1.jpg", "notes_en_p1.jpg"]:
            t = time.time()
            res = await R.recognize_image(eng.llm, G / name)
            print(f"\n=== {name} ({time.time()-t:.0f}s) conf={res['confidence']} review={res['needs_review']} agree={res['agreement']} {res['reasons']}")
            print(res["transcription"])
            print("--- truth latex:", truth[name]["latex"])
    if mode in ("expr", "all"):
        items = [(k, v["latex"]) for k, v in truth.items() if k.startswith("expressions/")][: int(os.environ.get("N", "30"))]
        cers, exact = [], 0
        t = time.time()
        for k, gt in items:
            out = await R.vlm_transcribe(eng.llm, G / k)
            pred = re.sub(r"^\$\$?|\$\$?$", "", out.strip()).strip()
            c = cer(norm(pred), norm(gt))
            cers.append(c); exact += norm(pred) == norm(gt)
            print(f"{c:.2f}  GT: {gt:35s}  PRED: {pred[:60]}")
        print(f"\nEXPRESSIONS n={len(items)} exact={exact} ({exact/len(items):.0%})  mean CER={sum(cers)/len(cers):.3f}  median CER={sorted(cers)[len(cers)//2]:.3f}  {time.time()-t:.0f}s")

asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "all"))
