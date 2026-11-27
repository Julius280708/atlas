"""V8.1 end-to-end over HTTP on a COPY of the real notebook (local model): import, classification, duplicate detection,
search, confirming versions, undo, and that no original file or recognition result changed.

    python -m tests.live.notebook_v81_e2e <copy-of-data-dir> <test.pdf-from-the-copy> <typed.pdf> <out.json>
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

from atlas_engine.config import Paths
from atlas_engine.engine import Engine
from atlas_engine.server import create_app


def tree_hash(root: Path) -> dict:
    out = {}
    for sub in ("notebook", "handwritten", "handwriting-profile"):
        for p in sorted((root / sub).rglob("*")):
            if p.is_file():
                out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def wait(c, jid, limit=900):
    t0 = time.time()
    while time.time() - t0 < limit:
        j = c.get(f"/jobs/{jid}").json()
        if j["status"] in ("done", "failed", "error", "cancelled"):
            return j
        time.sleep(2)
    return {"status": "timeout"}


def main(data: str, same_pdf: str, typed_pdf: str, out: str) -> None:
    root = Path(data)
    eng = Engine(Paths(root))
    eng.db.migrate()
    before = tree_hash(root)
    hw_before = eng.db.q("SELECT * FROM hw_items ORDER BY id")
    hw_max = max([r["id"] for r in hw_before] or [0])
    res: dict = {"checks": {}}
    ok = res["checks"]
    with TestClient(create_app(eng)) as c:
        # 1. import the very same Test.pdf once more, and a typed PDF
        r1 = c.post("/notes/import", files={"files": ("Test.pdf", Path(same_pdf).read_bytes(), "application/pdf")}).json()
        r2 = c.post("/notes/import", files={"files": (Path(typed_pdf).name, Path(typed_pdf).read_bytes(), "application/pdf")}).json()
        res["imports"] = [r1, r2]
        new_same, new_typed = r1["note_id"], r2["note_id"]
        for r in (r1, r2):
            for d in r.get("documents", []):
                if d.get("job_id"):
                    res.setdefault("jobs", []).append(wait(c, d["job_id"]))
        # handwriting route: recognition of a scan takes minutes; the duplicate check needs only the file
        time.sleep(3)
        dups = c.post("/notebook/duplicates/scan").json()
        grp = next((g for g in dups["groups"] if new_same in [m["id"] for m in g["members"]]), None)
        ok["reimported_test_pdf_joins_the_group"] = bool(grp) and {3, 5, 6} <= {m["id"] for m in grp["members"]}
        res["group_after_import"] = grp
        ok["typed_pdf_not_grouped"] = not any(new_typed in [m["id"] for m in g["members"]] for g in dups["groups"])
        # 2. classification of the typed PDF (continuous organisation after import)
        rel = c.get(f"/notes/{new_typed}/reliability").json()
        res["typed_pdf_reliability"] = {"recognition": rel["recognition"].get("level"), "decision": (rel.get("decision") or {}).get("outcome"),
                                        "path": json.loads(eng.db.scalar("SELECT classification FROM notes WHERE id=?", (new_typed,)) or "{}").get("path")}
        ok["typed_pdf_needs_no_recognition"] = rel["recognition"].get("level") == "nicht_noetig"
        # 3. search
        s = c.get("/notebook/search", params={"q": "Hilbertraum"}).json()
        res["search_hilbertraum"] = [(x["note_id"], x["role"], x.get("page")) for x in s["results"][:3]]
        ok["search_finds_typed_pdf_first"] = bool(s["results"]) and s["results"][0]["note_id"] == new_typed
        s2 = c.get("/notebook/search", params={"q": "Elektronengas"}).json()
        res["search_elektronengas"] = [(x["note_id"], x["role"], x.get("page")) for x in s2["results"][:4]]
        # 4. confirm the version group, check the list, undo with the restore point
        listed0 = {n["id"] for n in c.get("/notes").json()}
        conf = c.post(f"/notebook/duplicates/{grp['id']}/confirm").json()
        listed1 = {n["id"] for n in c.get("/notes").json()}
        versions = c.get(f"/notes/{conf['canonical']}/versions").json()["group"]
        ok["confirm_hides_other_readings"] = conf["canonical"] in listed1 and not (set(conf["versions"]) & listed1)
        ok["versions_listed_on_canonical"] = len(versions["members"]) == len(conf["versions"]) + 1
        rb = c.post(f"/notebook/snapshots/{conf['snapshot']}/rollback").json()
        listed2 = {n["id"] for n in c.get("/notes").json()}
        ok["undo_restores_list"] = listed2 == listed0
        res["confirm"] = conf
        res["rollback"] = rb
        # 5. nothing applied to the organisation by any of this except the explicit confirm (rolled back)
        pv = c.get("/notebook/reorganise/preview").json()
        res["preview_stats"] = pv["stats"]
    after = tree_hash(root)
    changed = [k for k in before if after.get(k) != before[k]]
    ok["no_existing_file_changed"] = not changed
    ok["recognition_items_unchanged"] = eng.db.q("SELECT * FROM hw_items WHERE id <= ? ORDER BY id", (hw_max,)) == hw_before
    res["changed_files"] = changed
    Path(out).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str))
    print(json.dumps(ok, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:5])
