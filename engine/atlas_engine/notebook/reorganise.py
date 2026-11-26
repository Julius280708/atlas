"""V8: reorganising the existing notebook — analyse everything (nothing applied), preview, apply after a snapshot.

* analyse_all: every document whose content was not analysed in its current form; already analysed documents are
  skipped, so an interrupted or cancelled run continues where it stopped. Nothing is filed: results are 'pending'.
* preview: counts, confident / to review, multi-topic documents, categories that would be created (counted once, with
  the number of documents), possible category merges, documents with incomplete recognition, per-document proposals.
* apply_all: snapshot, then the policy (hoch → filed, mittel → suggested, gering → Zu überprüfen); user decisions are
  never touched; relationships are computed afterwards. Rollback: taxonomy.rollback(snapshot).
"""
from __future__ import annotations

import time

from ..db import Database, jdumps, jloads, now_iso
from . import organize as ORG
from . import taxonomy as T

CANCEL_KEY = "org.bulk_cancel"


def cancel(db: Database) -> None:
    db.set_setting(CANCEL_KEY, True)


def _cancelled(db: Database) -> bool:
    return bool(db.get_setting(CANCEL_KEY, False))


def candidates(db: Database) -> list[int]:
    return [r["id"] for r in db.q("SELECT id FROM notes WHERE coalesce(status,'') NOT IN ('merged','processing') ORDER BY id")]


async def analyse_all(db: Database, llm, progress=None) -> dict:
    pr = progress or (lambda *a, **k: None)
    db.set_setting(CANCEL_KEY, False)
    ids = candidates(db)
    done = skipped = failed = 0
    times = []
    for i, nid in enumerate(ids):
        if _cancelled(db):
            db.set_setting(CANCEL_KEY, False)
            return {"cancelled": True, "analysed": done, "skipped": skipped, "failed": failed, "total": len(ids),
                    "seconds_per_document": round(sum(times) / len(times), 1) if times else None}
        title = db.scalar("SELECT title FROM notes WHERE id=?", (nid,)) or ""
        pr(i / max(1, len(ids)), f"{i + 1} von {len(ids)}: {title[:50]}", step=i, steps=len(ids))
        t0 = time.time()
        try:
            out = await ORG.organise(db, llm, nid, apply_now=False)
        except Exception as e:  # noqa: BLE001 - one broken document never stops the run
            failed += 1
            db.exec("INSERT INTO org_log(note_id, kind, data, created_at) VALUES(?,?,?,?)",
                    (nid, "analysed", jdumps({"status": "error", "error": f"{type(e).__name__}: {e}"}), now_iso()))
            continue
        if out.get("skipped"):
            skipped += 1
        else:
            done += 1
            times.append(time.time() - t0)
    return {"cancelled": False, "analysed": done, "skipped": skipped, "failed": failed, "total": len(ids),
            "seconds_per_document": round(sum(times) / len(times), 1) if times else None}


async def preview(db: Database, llm) -> dict:
    """What applying would do. Category names are resolved like a real apply (aliases, variants, the model's synonym
    check) but nothing is written."""
    plan: dict = {"new": {}}
    docs = []
    stats = {"analysed": 0, "confident": 0, "suggested": 0, "review": 0, "multi_topic": 0, "user_kept": 0,
             "recognition_incomplete": 0, "pending": 0}
    for r in db.q("SELECT id, title, classification, doc_type, recognition_status FROM notes WHERE coalesce(status,'') != 'merged' ORDER BY id"):
        c = jloads(r["classification"], {}) or {}
        if not c:
            continue
        stats["analysed"] += 1
        pending = bool(c.get("pending"))
        stats["pending"] += 1 if pending else 0
        user = db.scalar("SELECT count(*) FROM note_subjects WHERE note_id=? AND state='user'", (r["id"],))
        conf = c.get("confidence") if c.get("status") == "ok" else "gering"
        if user:
            stats["user_kept"] += 1
        elif conf == "hoch":
            stats["confident"] += 1
        elif conf == "mittel":
            stats["suggested"] += 1
        else:
            stats["review"] += 1
        if len(c.get("topics") or []) >= 1 or len(c.get("secondary") or []) >= 1:
            stats["multi_topic"] += 1
        if r["recognition_status"] in ("processing", "failed", "partial"):
            stats["recognition_incomplete"] += 1
        would = {}
        if pending and not user:
            would = await ORG.apply_result(db, llm, r["id"], c, dry=True, plan=plan)
        docs.append({"note_id": r["id"], "title": r["title"], "doc_type": r["doc_type"], "status": c.get("status"),
                     "path": c.get("path"), "confidence": conf, "genre": c.get("genre"),
                     "topics": [" › ".join(t["path"]) for t in c.get("topics") or []], "secondary": c.get("secondary") or [],
                     "reason": c.get("reason"), "notes": c.get("notes") or [], "recognition": r["recognition_status"],
                     "user_assigned": bool(user), "pending": pending, "new_categories": would.get("new_categories", [])})
    sims = await _sibling_similarities(db, llm)
    review = [d for d in docs if not d["user_assigned"] and d["confidence"] != "hoch"]
    return {"stats": stats, "new_categories": [{"path": k, "documents": v} for k, v in sorted(plan["new"].items())],
            "merge_candidates": T.merge_candidates(db, sims), "review": review, "documents": docs,
            "existing_categories": db.scalar("SELECT count(*) FROM subjects")}


async def _sibling_similarities(db: Database, llm) -> dict:
    import numpy as np
    out = {}
    by_parent: dict = {}
    for r in db.q("SELECT id, name, parent_id FROM subjects"):
        by_parent.setdefault(r["parent_id"], []).append(r)
    for pid, sibs in by_parent.items():
        if len(sibs) < 2:
            continue
        parent = T.label(db, pid) if pid else "Fächer"
        try:
            vecs, _ = await llm.embed([f"{parent}: {s['name']}" for s in sibs])
        except Exception:  # noqa: BLE001
            return out
        m = np.asarray(vecs, dtype=np.float32)
        m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
        sim = m @ m.T
        for i in range(len(sibs)):
            for j in range(i + 1, len(sibs)):
                out[(sibs[i]["id"], sibs[j]["id"])] = float(sim[i, j])
    return out


async def apply_all(db: Database, llm, progress=None) -> dict:
    from . import links as LK
    pr = progress or (lambda *a, **k: None)
    ids = [r["id"] for r in db.q("SELECT id, classification FROM notes WHERE coalesce(status,'') != 'merged'")
           if (jloads(r["classification"], {}) or {}).get("pending")]
    snap = T.snapshot(db, f"vor Neuordnung ({len(ids)} Dokumente)")
    applied = {"auto": 0, "suggested": 0, "not_filed": 0, "user_kept": 0}
    new_categories: set[str] = set()
    for i, nid in enumerate(ids):
        pr(i / max(1, len(ids)) * 0.8, f"Wird eingeordnet: {i + 1} von {len(ids)}", step=i, steps=len(ids))
        c = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (nid,)), {}) or {}
        out = await ORG.apply_result(db, llm, nid, c)
        if out.get("applied"):
            applied[out["state"]] += 1
            new_categories |= set(out.get("new_categories") or [])
        elif out.get("reason") == "von dir zugeordnet":
            applied["user_kept"] += 1
            c["pending"] = False
            db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(c), nid))
        else:
            applied["not_filed"] += 1
        ORG.link_programme(db, nid, c)
    pr(0.85, "Zusammenhänge werden ermittelt")
    links = 0
    for nid in ids:
        links += len(LK.compute(db, nid))
    return {"snapshot": snap, "documents": len(ids), "applied": applied, "new_categories": sorted(new_categories), "links": links}
