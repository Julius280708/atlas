import asyncio, json, os, sys, tempfile, time
os.environ["ATLAS_DATA_DIR"] = tempfile.mkdtemp(prefix="atlas-nb-")
os.environ["ATLAS_VISION_HELPER"] = os.path.abspath("../app/.build/release/atlas-vision")
sys.path.insert(0, ".")
from pathlib import Path
from atlas_engine.engine import Engine
from atlas_engine.notebook import notes as N
G = Path("tests/data/generated")
async def main(files):
    eng = Engine()
    nid = N.create_import(eng.db, eng.paths, [G / f for f in files], title=None)
    t = time.time()
    res = await N.process(eng.db, eng.llm, nid, lambda p, m, **k: print(f"  [{time.time()-t:4.0f}s] {m}", flush=True))
    n = N.get(eng.db, nid)
    print("RESULT", res, f"{time.time()-t:.0f}s | title:", n["title"], "| status:", n["status"], "| latex:", n["latex_status"])
    for p in n["pages"]:
        print(f"\n--- page {p['page_no']} conf={p['ocr_confidence']} review={p['needs_review']} {p['review_reasons']}")
        print(p["transcription"])
    print("\n=== STRUCTURED BODY ===\n" + n["body"])
    print("validation:", n["validation"])
    print("concepts:", [c["name"] for c in n["concepts"]])
    print("chunks:", eng.db.scalar("select count(*) from chunks where note_id=?", (nid,)), "embedded:", eng.db.scalar("select count(*) from chunks where note_id=? and embedding is not null", (nid,)))
    print("DATA", os.environ["ATLAS_DATA_DIR"], "NOTE", nid)
asyncio.run(main(sys.argv[1:]))
