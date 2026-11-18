import asyncio, sys
sys.path.insert(0, ".")
from atlas_engine.engine import Engine
from atlas_engine.learning.review import review_module
async def main(positions):
    eng = Engine()
    for pos in positions:
        m = eng.db.one("SELECT id, title FROM modules WHERE position=?", (pos,))
        rec = await review_module(eng.db, eng.llm, m["id"], priority="normal")
        print(f"\n=== Module {pos}: {m['title']}")
        for f in rec.get("terminology", []):
            if f["status"] != "valid":
                print(f"  [{f['status']:22s}] {f['term']}" + (f" → {f['suggestion']}" if f.get("suggestion") else "") + (f"  (alt: {f['alternative']})" if f.get("alternative") else ""))
        print("  valid:", sum(f["status"] == "valid" for f in rec.get("terminology", [])), "| content corrections applied:", len(rec.get("corrections", [])), "| suggested only:", len(rec.get("suggestions", [])))
asyncio.run(main([int(x) for x in sys.argv[1:]]))
