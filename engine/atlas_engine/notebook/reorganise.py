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
    return [r["id"] for r in db.q("SELECT id FROM notes WHERE coalesce(status,'') NOT IN ('merged','version','processing') ORDER BY id")]


async def analyse_all(db: Database, llm, progress=None) -> dict:
    pr = progress or (lambda *a, **k: None)
    db.set_setting(CANCEL_KEY, False)
    from . import duplicates as DUP
    try:                              # retrospective duplicate check of the whole notebook (file hash, pages, names …)
        DUP.scan(db)
    except Exception as e:  # noqa: BLE001
        db.exec("INSERT INTO org_log(note_id, kind, data, created_at) VALUES(NULL,'skipped',?,?)",
                (jdumps({"duplicates": f"{type(e).__name__}: {e}"}), now_iso()))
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
        elif out.get("status") == "failed":       # the model gave no usable answer: counted, retried on the next run
            failed += 1
        else:
            done += 1
            times.append(time.time() - t0)
    try:
        DUP.scan(db)                  # again with the document vectors computed during the run (text similarity)
    except Exception:  # noqa: BLE001
        pass
    return {"cancelled": False, "analysed": done, "skipped": skipped, "failed": failed, "total": len(ids),
            "seconds_per_document": round(sum(times) / len(times), 1) if times else None}


async def preview(db: Database, llm) -> dict:
    """What applying would do. Category names are resolved like a real apply (aliases, deterministic normalisation,
    the strict synonym check) but nothing is written. Per document: the recognition and the classification measurement
    separately, the decision with its reasons, duplicate groups, and which folders exist already / would be new."""
    from . import duplicates as DUP
    from . import reliability as R
    plan: dict = {"new": {}}
    docs = []
    stats = {"analysed": 0, "confident": 0, "suggested": 0, "review": 0, "multi_topic": 0, "user_kept": 0,
             "recognition_incomplete": 0, "pending": 0, "versions": 0, "waiting": 0,
             "recognition": {}, "classification": {}}
    for r in db.q("SELECT id, title, classification, doc_type, recognition_status FROM notes "
                  "WHERE coalesce(status,'') NOT IN ('merged','version') ORDER BY id"):
        c = jloads(r["classification"], {}) or {}
        if not c:
            continue
        if c.get("version") != ORG.VERSION and c.get("pending"):
            stats["stale"] = stats.get("stale", 0) + 1         # analysed by an older version: not a decision
            docs.append({"note_id": r["id"], "title": r["title"], "doc_type": r["doc_type"], "outcome": "stale",
                         "outcome_label": "neu analysieren", "path": c.get("path"), "pending": False,
                         "decision_reasons": [{"cause": "Einordnung", "kind": "conflict",
                                               "text": "mit einer älteren ATLAS-Version analysiert – vor dem Übernehmen neu analysieren"}],
                         "user_assigned": False, "recognition_label": None, "new_categories": []})
            continue
        stats["analysed"] += 1
        pending = bool(c.get("pending"))
        stats["pending"] += 1 if pending else 0
        user = db.scalar("SELECT count(*) FROM note_subjects WHERE note_id=? AND state='user'", (r["id"],))
        canon = DUP.version_of(db, r["id"])
        dec = c.get("decision") or {}
        outcome = "version" if canon else (dec.get("outcome") or {"hoch": "auto", "mittel": "suggest"}.get(c.get("confidence"), "review"))
        if c.get("status") != "ok" and not canon:
            outcome = "review"
        conf = R.OUTCOME_CONF.get(outcome, "gering")
        if user:
            stats["user_kept"] += 1
        elif outcome == "auto":
            stats["confident"] += 1
        elif outcome == "suggest":
            stats["suggested"] += 1
        elif outcome == "version":
            stats["versions"] += 1
        elif outcome == "wait":
            stats["waiting"] += 1
        else:
            stats["review"] += 1
        if len(c.get("topics") or []) >= 1 or len(c.get("secondary") or []) >= 1:
            stats["multi_topic"] += 1
        rec = R.recognition(db, r["id"])
        rl = rec.get("level")
        stats["recognition"][rl] = stats["recognition"].get(rl, 0) + 1
        cl = (c.get("classification_evidence") or {}).get("level")
        if cl:
            stats["classification"][cl] = stats["classification"].get(cl, 0) + 1
        if rl in ("eingeschraenkt", "schlecht", "ausstehend"):
            stats["recognition_incomplete"] += 1
        would = {}
        if pending and not user and not canon:
            would = await ORG.apply_result(db, llm, r["id"], c, dry=True, plan=plan)
        reasons = [x for x in (dec.get("reasons") or [])]
        if canon:
            reasons = [{"cause": "Dublette", "text": f"weitere Erkennung desselben Originals wie „{db.scalar('SELECT title FROM notes WHERE id=?', (canon,))}“ (#{canon}) – wird nicht getrennt eingeordnet", "kind": "conflict"}]
        g = DUP.group_of(db, r["id"])
        path = c.get("path") or []
        new_here = would.get("new_categories", [])
        # V8.2: existing vs proposed filing, per document — what approving would change, and why it differs
        cur = ORG.current_filing(db, r["id"])
        proposed = await ORG.proposed_filing(db, llm, c) if pending and not user and not canon else []
        # an analysis that agrees with the existing filing (same folders, roles and state) confirms it — not a change
        confirms = bool(pending and not user and not canon and cur["filed"] and ORG._same(cur, proposed))
        change = pending and not user and not canon and cur["filed"] and not confirms
        if confirms:
            stats["confirmations"] = stats.get("confirmations", 0) + 1
        elif change:
            stats["changes"] = stats.get("changes", 0) + 1
        elif pending and not user and not canon and not cur["filed"]:
            stats["new_proposals"] = stats.get("new_proposals", 0) + 1
        if c.get("rejected"):
            stats["rejected"] = stats.get("rejected", 0) + 1
        docs.append({"note_id": r["id"], "title": r["title"], "doc_type": r["doc_type"], "status": c.get("status"),
                     "path": path, "confidence": conf, "genre": c.get("genre"), "outcome": outcome,
                     "outcome_label": R.OUTCOME_LABEL.get(outcome, outcome),
                     "topics": [" › ".join(t["path"]) for t in c.get("topics") or []], "secondary": c.get("secondary") or [],
                     "reason": c.get("reason"), "notes": c.get("notes") or [], "recognition": r["recognition_status"],
                     "recognition_level": rl, "recognition_label": R.LEVEL_LABEL.get(rl, rl),
                     "recognition_reasons": rec.get("reasons", []),
                     "open_items": {"words": rec.get("uncertain_words", 0), "formulas": rec.get("uncertain_math", 0),
                                    "regions": rec.get("open_regions", 0), "pages": rec.get("pages_to_check", 0)},
                     "classification_level": cl, "decision_reasons": reasons, "normalised": c.get("normalised") or [],
                     "model_path": c.get("model_path"), "tags": c.get("tags") or [],
                     "subject_open": None if canon else dec.get("subject_open"),
                     "version_of": canon, "group": ({"id": g["id"], "label": g["label"], "state": g["state"],
                                                    "canonical": g["canonical_note_id"], "members": [m["id"] for m in g["members"]]}
                                                   if g else None),
                     "existing_path": bool(path) and not any(x.endswith(" › ".join(path)) or x == " › ".join(path) for x in new_here),
                     "user_assigned": bool(user), "pending": pending, "new_categories": new_here,
                     "current": [{"label": i["label"], "role": i["role"], "state": i["state"]} for i in cur["items"]],
                     "proposed": proposed, "proposal": c.get("proposal"), "rejected": bool(c.get("rejected")),
                     "approval": None if not pending or user or canon or confirms else ("individual" if change else "bulk"),
                     "confirms": confirms,
                     "removes_filing": bool(change and not proposed),
                     "explanation": _explain(c, cur["items"], proposed) if change else []})
    sims = await _sibling_similarities(db, llm)
    review = [d for d in docs if not d["user_assigned"] and d["outcome"] in ("review", "wait", "stale")]
    # V8.2: which new folders "Ordnung übernehmen" would actually create (confident new documents only) and which only
    # appear when you confirm a single document — the bulk confirmation must not promise or hide a folder
    on_bulk = {x for d in docs if d.get("approval") == "bulk" and d.get("outcome") == "auto" for x in d.get("new_categories") or []}
    by_cat: dict[str, list[int]] = {}
    for d in docs:                                # (stale pre-V8.2 entries carry no approval field)
        for x in d.get("new_categories") or []:
            by_cat.setdefault(x, []).append(d["note_id"])
    return {"stats": stats, "auto_file": ORG.auto_file_enabled(db),
            "new_categories": [{"path": k, "documents": v, "on_bulk": k in on_bulk, "note_ids": by_cat.get(k, [])}
                               for k, v in sorted(plan["new"].items())],
            "merge_candidates": T.merge_candidates(db, sims), "review": review, "documents": docs,
            "new_category_overlaps": await _new_category_overlaps(db, llm, plan["new"]),
            "matched_existing": plan.get("matched", []),
            "duplicate_groups": [g for g in DUP.groups(db) if g],
            "existing_categories": db.scalar("SELECT count(*) FROM subjects")}


def _explain(c: dict, current: list[dict], proposed: list[dict]) -> list[str]:
    """Why a new analysis differs from the existing filing — in plain words, for the preview (V8.2)."""
    from . import reliability as R
    out: list[str] = []
    prev = c.get("previous") or {}
    lab = lambda lv: R.LEVEL_LABEL.get(lv, lv)              # noqa: E731
    if prev.get("recognition_level") and c.get("recognition_level") and prev["recognition_level"] != c["recognition_level"]:
        out.append(f"Erkennung vorher {lab(prev['recognition_level'])}, jetzt {lab(c['recognition_level'])}")
    if prev.get("path") and c.get("path") and prev["path"] != c["path"]:
        out.append("Vorige Analyse: " + " › ".join(prev["path"]) + " – neue Analyse: " + " › ".join(c["path"]))
    role = {"primary": "Hauptordner", "topic": "weiteres Thema", "secondary": "weiteres Fach"}
    cur_p = next((i["label"] for i in current if i["role"] == "primary"), None)
    new_p = next((i["label"] for i in proposed if i["role"] == "primary"), None)
    if cur_p and new_p and cur_p != new_p:
        out.append(f"Hauptordner: {cur_p} → {new_p}" + (" (neuer Ordner)" if any(i.get("new") for i in proposed if i["role"] == "primary") else ""))
    if cur_p and not new_p:
        dec = c.get("decision") or {}
        why = "Fach offen: " + " oder ".join(dec["subject_open"]) if dec.get("subject_open") else "Einordnung unsicher"
        out.append(f"Die Einordnung unter {cur_p} würde entfernt ({why}) – das Dokument käme nach „Zu überprüfen“")
    cur_o = {(i["label"], i["role"]) for i in current if i["role"] != "primary"}
    new_o = {(i["label"], i["role"]) for i in proposed if i["role"] != "primary"}
    for label, r in sorted(cur_o - new_o):
        out.append(f"{role.get(r, r)} {label} entfiele")
    for label, r in sorted(new_o - cur_o):
        out.append(f"{role.get(r, r)} {label} käme hinzu")
    if any(i["state"] == "auto" for i in current) and proposed and all(i["state"] == "suggested" for i in proposed):
        out.append("Bisher automatisch eingeordnet – jetzt nur noch ein Vorschlag")
    for x in (c.get("classification_evidence") or {}).get("conflict") or []:
        out.append(x)
    return out


async def _new_category_overlaps(db: Database, llm, new: dict) -> list[dict]:
    """Categories the apply would create that look like the same topic as a sibling (another new one or an existing
    one) — by the same rules as merge_candidates, which only sees categories that already exist. Only shown."""
    import re

    import numpy as np
    sep = " › "
    by_parent: dict[str, list[tuple[str, bool]]] = {}
    for r in db.q("SELECT id FROM subjects"):
        parts = T.label(db, r["id"]).split(sep)
        by_parent.setdefault(sep.join(parts[:-1]), []).append((parts[-1], False))
    for path in new:
        parts = path.split(sep)
        sib = by_parent.setdefault(sep.join(parts[:-1]), [])
        if not any(n == parts[-1] for n, _ in sib):
            sib.append((parts[-1], True))
    pairs = [(p, a, b) for p, sibs in by_parent.items() for i, a in enumerate(sibs) for b in sibs[i + 1:] if a[1] or b[1]]
    vec: dict[str, np.ndarray] = {}
    texts = sorted({f"{p or 'Fächer'}: {n[0]}" for p, a, b in pairs for n in (a, b)})
    if texts:
        try:
            vs, _ = await llm.embed(texts)
            for t, v in zip(texts, vs):
                v = np.asarray(v, dtype=np.float32)
                vec[t] = v / (np.linalg.norm(v) + 1e-9)
        except Exception:  # noqa: BLE001 - the deterministic rules still apply
            pass
    out = []
    from . import normalize as NZ
    for p, (a, a_new), (b, b_new) in pairs:
        if NZ.contrast(a, b):
            continue                                  # different concepts by construction (elastisch / plastisch)
        ka, kb = T.key(a), T.key(b)
        why = None
        if (m := NZ.sibling_match(b, [a])[1]) and (a_new or b_new):
            out.append({"a_label": f"{p} › {a}" if p else a, "b_label": f"{p} › {b}" if p else b, "a_new": a_new,
                        "b_new": b_new, "why": m})
            continue
        if T.variants(a) & T.variants(b):
            why = "gleiche Schreibweise (Variante)"
        elif len(min(ka, kb, key=len)) >= 5 and (re.search(r"\b" + re.escape(ka) + r"\b", kb) or re.search(r"\b" + re.escape(kb) + r"\b", ka)):
            why = "ein Name ist im anderen enthalten"
        else:
            ta, tb = f"{p or 'Fächer'}: {a}", f"{p or 'Fächer'}: {b}"
            if ta in vec and tb in vec and (s := float(vec[ta] @ vec[tb])) >= T.MERGE_HINT:
                why = f"sehr ähnlicher Name ({s:.2f})"
        if why:
            lab = (lambda n: f"{p}{sep}{n}" if p else n)
            out.append({"a_label": lab(a), "b_label": lab(b), "a_new": a_new, "b_new": b_new, "why": why})
    return out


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


async def apply_all(db: Database, llm, progress=None, ids: list[int] | None = None) -> dict:
    """"Ordnung übernehmen" — the explicit approval of the preview (V8.2), behind one restore point:
      * only documents that are NOT filed yet (new documents) — a proposal that would change or remove an existing
        filing is never applied in bulk; it needs its own "Übernehmen" (ORG.approve);
      * confident results are filed (state 'auto'); the new folders the preview listed for them are created here;
      * suggestions are filed as suggestions only into folders that exist — a suggestion never creates a folder;
      * rejected proposals and analyses of older versions are skipped; your own assignments are never touched.
    `ids` limits the approval to the documents the user selected."""
    from . import duplicates as DUP
    from . import links as LK
    pr = progress or (lambda *a, **k: None)
    rows = [(r["id"], jloads(r["classification"], {}) or {}) for r in
            db.q("SELECT id, classification FROM notes WHERE coalesce(status,'') NOT IN ('merged','version')")]
    if ids is not None:
        rows = [(nid, c) for nid, c in rows if nid in set(ids)]
    # an analysis made by an older version (e.g. V8 before the reliability check) is never applied: analyse again first
    stale = [nid for nid, c in rows if c.get("pending") and c.get("version") != ORG.VERSION]
    pend = [nid for nid, c in rows if c.get("pending") and c.get("version") == ORG.VERSION]
    filed = [nid for nid in pend if ORG.current_filing(db, nid)["filed"] and not ORG.current_filing(db, nid)["user"]]
    todo = [nid for nid in pend if nid not in filed]
    # a pending analysis that agrees exactly with the existing filing only confirms it: cleared, nothing is changed
    confirmed = []
    for nid in filed:
        c = dict(rows)[nid]
        if not DUP.version_of(db, nid) and ORG._same(ORG.current_filing(db, nid), await ORG.proposed_filing(db, llm, c)):
            confirmed.append(nid)
    filed = [nid for nid in filed if nid not in confirmed]
    snap = T.snapshot(db, f"vor Neuordnung ({len(todo)} Dokumente)")
    for nid in confirmed:
        ORG._mark_applied(db, nid, dict(rows)[nid])
    applied = {"auto": 0, "suggested": 0, "not_filed": 0, "user_kept": 0, "stale_skipped": len(stale),
               "changes_need_individual_approval": len(filed), "waiting_for_folder": 0, "confirmed": len(confirmed)}
    new_categories: set[str] = set()
    done: list[int] = []
    with T.approved_creation():
        for i, nid in enumerate(todo):
            pr(i / max(1, len(todo)) * 0.8, f"Wird eingeordnet: {i + 1} von {len(todo)}", step=i, steps=len(todo))
            c = jloads(db.scalar("SELECT classification FROM notes WHERE id=?", (nid,)), {}) or {}
            if DUP.version_of(db, nid):
                applied["not_filed"] += 1
                continue
            out = await ORG.apply_result(db, llm, nid, c)
            if out.get("applied"):
                applied[out["state"]] += 1
                new_categories |= set(out.get("new_categories") or [])
                done.append(nid)
                ORG.link_programme(db, nid, c)
            elif out.get("reason") == "von dir zugeordnet":
                applied["user_kept"] += 1
                c["pending"] = False
                db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(c), nid))
            elif out.get("needs_folders"):
                applied["waiting_for_folder"] += 1          # a suggestion whose folder is missing: stays a proposal
                c["proposal"] = {"kind": "new_folder", "reason": out["reason"], "at": now_iso()}
                db.exec("UPDATE notes SET classification=? WHERE id=?", (jdumps(c), nid))
            else:
                applied["not_filed"] += 1
    pr(0.85, "Zusammenhänge werden ermittelt")
    links = 0
    for nid in done:
        links += len(LK.compute(db, nid))
    return {"snapshot": snap, "documents": len(todo), "applied": applied, "new_categories": sorted(new_categories),
            "links": links, "skipped_changes": filed}
