import asyncio, json, sys, time, os, shutil, tempfile
src = sys.argv[1]
d = tempfile.mkdtemp(prefix="atlas-res-"); shutil.copy(src, d + "/atlas.db")
os.environ["ATLAS_DATA_DIR"] = d
sys.path.insert(0, ".")
from atlas_engine.engine import Engine
from atlas_engine.research import resource_engine as RE

async def main(pid, mid):
    eng = Engine()
    t = time.time()
    res = await RE.find_for(eng.db, eng.llm, pid, mid, lambda p, m, **k: print(f"  [{time.time()-t:5.0f}s] {p:.2f} {m}", flush=True))
    print("RESULT", res, f"{time.time()-t:.0f}s")
    for r in RE.list_for(eng.db, pid, mid):
        md = r["metadata"]
        print(f"\n[{r['kind']}] {r['title'][:90]}\n   {r['url']}\n   {r.get('institution') or r.get('authors') or md.get('channel')} | access={r['access']} | diff={r['difficulty']} | score={r['rank_score']}")
        for k in ("lecturer","semester","department","access_reason","peer_reviewed","preprint","free_version","duration","chapters"):
            if md.get(k): print(f"   {k}: {str(md[k])[:150]}")
        print(f"   why: {(r['rationale'] or '')[:200]}")
asyncio.run(main(int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else None))
