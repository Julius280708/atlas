"""Run the grounded review (incl. German terminology validation) on a German programme and print findings."""
import asyncio, json, os, sys, time
sys.path.insert(0, ".")
from atlas_engine.engine import Engine
from atlas_engine.learning.review import review_module

async def main():
    eng = Engine()
    mods = eng.db.q("SELECT id, position, title FROM modules ORDER BY position")
    total = {}
    t0 = time.time()
    for m in mods:
        t = time.time()
        rec = await review_module(eng.db, eng.llm, m["id"], priority="normal")
        print(f"\n=== Module {m['position']}: {m['title']} ({time.time()-t:.0f}s)")
        for f in rec.get("terminology", []):
            total[f["status"]] = total.get(f["status"], 0) + 1
            extra = f" → {f['suggestion']}" if f.get("suggestion") else ""
            print(f"  [{f['status']:22s}] {f['term']}{extra}  ({f.get('english','')})")
        for c in rec.get("corrections", []):
            print(f"  [content correction] {c['original'][:60]} → {c['corrected'][:60]}")
    print("\nTOTAL", total, f"{time.time()-t0:.0f}s")
asyncio.run(main())
