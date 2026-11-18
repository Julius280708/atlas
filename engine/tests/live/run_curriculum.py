import asyncio, json, sys, time, tempfile, os
os.environ["ATLAS_DATA_DIR"] = tempfile.mkdtemp(prefix="atlas-live-")
sys.path.insert(0, ".")
from atlas_engine.engine import Engine
from atlas_engine.learning import curriculum

async def main(text):
    eng = Engine()
    t = time.time()
    it = await curriculum.interpret(eng.llm, text)
    print(f"intent ({time.time()-t:.1f}s):", it)
    pid = curriculum.create_programme_row(eng.db, text, it["subject"], it["depth"], it["language"], it.get("category"))
    t = time.time()
    await curriculum.generate(eng.db, eng.llm, pid, lambda p, m, **k: print(f"  [{time.time()-t:5.1f}s] {p:.2f} {m}", flush=True))
    v = curriculum.programme_view(eng.db, pid)
    print(f"\nTOTAL {time.time()-t:.0f}s\n{v['title']} — {v['summary']}")
    for m in v["modules"]:
        print(f"\n{m['position']}. {m['title']} [{m['depth']}, {m['estimated_hours']}h]")
        print("  objectives:", m["objectives"][:2])
        print("  concepts:", [c["name"] for c in m["concepts"]])
        print("  exercise:", m["exercises"][0]["prompt"][:200])
    print(os.environ["ATLAS_DATA_DIR"])
asyncio.run(main(sys.argv[1]))
