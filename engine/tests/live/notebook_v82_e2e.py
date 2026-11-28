"""V8.2 end-to-end on a COPY of the real notebook, local model (never the live data).

    python -m tests.live.notebook_v82_e2e <copy-of-data-dir> <out.json>

1. re-analysis of the four filed documents (what an edit / "Neu verarbeiten" triggers) — in V8.1.3 this removed #3's
   filing and turned #1 into a suggestion; now every filing must stay and differing analyses become proposals;
2. a Markdown import with the setting OFF and ON (no folder may appear; ON files only into an existing folder);
3. per-document approval (creates the folder, restore point) and rejection (changes nothing);
4. "Ordnung übernehmen" never touches the four filed documents;
5. a restart (new engine on the same data) keeps every pending proposal;
6. originals byte-identical; recognition data unchanged.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path

from atlas_engine.config import Paths
from atlas_engine.db import jloads
from atlas_engine.engine import Engine
from atlas_engine.notebook import notes as N
from atlas_engine.notebook import organize as ORG
from atlas_engine.notebook import reorganise as RO
from atlas_engine.notebook import taxonomy as T

KETTE = ("# Kettenregel\n\nDie Kettenregel gilt für verkettete Funktionen: Ist $f(x) = u(v(x))$, so gilt "
         "$f'(x) = u'(v(x)) \\cdot v'(x)$. Beispiel: $f(x) = (3x^2+1)^4$ ergibt $f'(x) = 4(3x^2+1)^3 \\cdot 6x$. "
         "Die Ableitung der äußeren Funktion wird mit der inneren Ableitung multipliziert.\n")
CHECKS: list[dict] = []


def check(name, ok, detail=""):
    CHECKS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + (f" — {detail}" if detail else ""), flush=True)


def originals(root: Path) -> dict:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for d in ("notebook", "handwritten", "handwriting-profile") for p in sorted((root / d).rglob("*")) if p.is_file()}


def filing(db, nid):
    return sorted((T.label(db, r["subject_id"]), r["role"], r["state"]) for r in
                  db.q("SELECT subject_id, role, state FROM note_subjects WHERE note_id=?", (nid,)))


def table(db, t):
    return db.q(f"SELECT * FROM {t} ORDER BY 1")


async def main(root: Path, out: Path):
    eng = Engine(Paths(root))
    db, llm = eng.db, eng.llm
    orig0 = originals(root)
    filed = [r["note_id"] for r in db.q("SELECT DISTINCT note_id FROM note_subjects ORDER BY note_id")]
    before = {n: filing(db, n) for n in filed}
    folders0 = {T.label(db, r["id"]) for r in db.q("SELECT id FROM subjects")}
    keep = {t: table(db, t) for t in ("hw_items", "hw_documents", "note_pages", "doc_groups", "doc_group_members", "note_links")}
    check("setting defaults to off", ORG.auto_file_enabled(db) is False)

    # 1 — re-analysis of every filed document (the V8.1.3 risk)
    res1 = {}
    for nid in filed:
        o = await ORG.organise(db, llm, nid, force=True)
        c = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (nid,)), {}) or {}
        res1[nid] = {"outcome": ORG.outcome_of(c), "path": c.get("path"), "pending": c.get("pending"),
                     "proposal": (c.get("proposal") or {}).get("kind"), "applied": o.get("applied")}
        check(f"#{nid} filing unchanged after re-analysis", filing(db, nid) == before[nid],
              f"outcome {res1[nid]['outcome']}, pending {res1[nid]['pending']}")
    check("no folder created by re-analysis", {T.label(db, r["id"]) for r in db.q("SELECT id FROM subjects")} == folders0)
    check("relationship links unchanged", table(db, "note_links") == keep["note_links"])

    # 2 — imports, setting OFF then ON
    src = root.parent / "v82_kettenregel.md"
    src.write_text(KETTE)
    a = N.import_text(db, eng.paths, src)
    await ORG.organise(db, llm, a)
    ca = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (a,)), {}) or {}
    check("import OFF: not filed, proposal pending", filing(db, a) == [] and ca.get("pending"),
          f"proposal {' › '.join(ca.get('path') or [])}")
    check("import OFF: no folder", {T.label(db, r["id"]) for r in db.q("SELECT id FROM subjects")} == folders0)
    ORG.set_auto_file(db, True)
    src2 = src.with_name("v82_produktregel.md")
    src2.write_text(KETTE.replace("Kettenregel", "Produktregel").replace("verkettete Funktionen", "Produkte zweier Funktionen")
                    .replace("u(v(x))", "u(x) \\cdot v(x)").replace("u'(v(x)) \\cdot v'(x)", "u'(x) v(x) + u(x) v'(x)"))
    b = N.import_text(db, eng.paths, src2)
    await ORG.organise(db, llm, b)
    cb = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (b,)), {}) or {}
    folders_now = {T.label(db, r["id"]) for r in db.q("SELECT id FROM subjects")}
    check("import ON: no new folder", folders_now == folders0, f"filed {filing(db, b)}, proposal {cb.get('proposal')}")
    if filing(db, b):
        check("import ON: filed only into an existing folder", all(f[0] in folders0 for f in filing(db, b)))
    ORG.set_auto_file(db, False)

    # 3 — preview, per-document approval and rejection
    pv = await RO.preview(db, llm)
    docs = {d["note_id"]: d for d in pv["documents"]}
    changes = [n for n, d in docs.items() if d.get("approval") == "individual"]
    check("preview lists differing analyses of filed documents as individual changes",
          all(n in filed for n in changes), f"changes {changes}")
    for n in changes:
        d = docs[n]
        check(f"#{n} change shows current, proposed and an explanation", bool(d["current"]) and bool(d["explanation"]),
              "; ".join(d["explanation"][:3]))
    # per-document approval first (the OFF import a is still a pending proposal), then bulk, then rejections
    approved = None
    if (jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (a,)), {}) or {}).get("pending"):
        approved = await ORG.approve(db, llm, a)
        check("per-document approval files the document as yours", bool(filing(db, a)) and
              all(f[2] == "user" for f in filing(db, a)), f"{filing(db, a)}, new folders {approved['new_categories']}")
        check("approval took a restore point", bool(approved.get("snapshot")))
        T.rollback(db, approved["snapshot"])
        check("the restore point undoes the approval exactly", filing(db, a) == [] and
              {T.label(db, r["id"]) for r in db.q("SELECT id FROM subjects")} <= folders0 | set(),
              f"folders after undo: {len(list(db.q('SELECT id FROM subjects')))}")
    res_ap = await RO.apply_all(db, llm)
    check("Ordnung übernehmen does not touch the filed documents", all(filing(db, n) == before[n] for n in filed),
          f"skipped changes {res_ap['skipped_changes']}, applied {res_ap['applied']}, new folders {res_ap['new_categories']}")
    for n in changes:
        ORG.reject(db, n)
    check("rejecting keeps every filing", all(filing(db, n) == before[n] for n in filed))

    # 5 — restart
    pend_before = {r["id"] for r in db.q("SELECT id, classification FROM notes") if (jloads(r["classification"], {}) or {}).get("pending")}
    eng2 = Engine(Paths(root))
    pend_after = {r["id"] for r in eng2.db.q("SELECT id, classification FROM notes") if (jloads(r["classification"], {}) or {}).get("pending")}
    check("restart keeps pending proposals and filings", pend_before == pend_after and
          all(filing(eng2.db, n) == before[n] for n in filed), f"pending {sorted(pend_after)}")

    # 6 — originals and recognition data
    now = originals(root)
    check("209 originals byte-identical", all(now.get(k) == v for k, v in orig0.items()),
          f"{len(orig0)} files compared; new files = the test imports: {sorted(set(now) - set(orig0))}")
    for t in ("hw_items", "hw_documents", "note_pages"):
        check(f"{t} unchanged", table(eng2.db, t) == keep[t])
    for t in ("doc_groups", "doc_group_members"):          # the test imports may form their own group; the existing stays
        rows = table(eng2.db, t)
        check(f"existing {t} unchanged", all(r in rows for r in keep[t]), f"{len(rows) - len(keep[t])} new row(s)")
    out.write_text(json.dumps({"reanalysis": res1, "checks": CHECKS, "approved": approved and {k: approved[k] for k in ("state", "new_categories", "snapshot")},
                               "bulk": res_ap["applied"]}, ensure_ascii=False, indent=1, default=str))
    print(f"\n{sum(c['ok'] for c in CHECKS)}/{len(CHECKS)} checks passed")


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), Path(sys.argv[2])))
