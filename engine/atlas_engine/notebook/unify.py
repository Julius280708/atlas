"""V8: one Notizbuch — every document is a note; a handwritten document is the handwriting representation of its note.

* A note exists from the moment a handwritten document is imported (status processing), not only after recognition.
* The note's text is the handwriting studio's LaTeX with page markers (search results and topics carry page numbers).
* Deleting either deletes the document as a whole (with the user's confirmation in the app); nothing else deletes.
* migrate(): links every existing handwritten document to exactly one note, fills the new metadata, and resolves the
  duplicate created by the old "from notebook note" path (the extra index entry is marked 'merged', not deleted).
  Idempotent, reported, snapshotted (taxonomy.rollback restores it).
"""
from __future__ import annotations

from pathlib import Path

from ..db import Database, jdumps, jloads, now_iso
from . import content as C

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp", ".heic", ".heif"}
TEXT_EXT = {".md", ".markdown", ".txt", ".text"}


def recognition_status(doc: dict, tex: str | None = None) -> str:
    st = doc.get("status")
    if st in ("processing", "imported"):
        return "processing" if st == "processing" else "none"
    if st == "failed":
        return "partial" if tex and tex.strip() else "failed"
    if st == "interrupted":
        return "partial" if tex and tex.strip() else "failed"
    return "partial" if (doc.get("review_open") or 0) > 0 else "complete"


def _source_format(files: list[str]) -> str:
    exts = {Path(f).suffix.lower() for f in files}
    if exts & {".pdf"}:
        return "pdf"
    if exts & IMAGE_EXT:
        return "image"
    if exts & {".md", ".markdown"}:
        return "markdown"
    if exts & {".txt", ".text"}:
        return "text"
    return "typed"


def attach_hw(db: Database, paths, did: int, note_id: int | None = None) -> int:
    """The note of a handwritten document (created if needed). Returns its id."""
    from ..handwriting import store as S
    doc = S.get(db, did)
    nid = None
    if doc.get("note_id") and db.one("SELECT id FROM notes WHERE id=?", (doc["note_id"],)):
        nid = doc["note_id"]
    elif note_id and db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        nid = note_id
    else:                 # a note already represents it (e.g. after the unification was rolled back): never a second one
        nid = db.scalar("SELECT id FROM notes WHERE hw_doc_id=? AND coalesce(status,'') != 'merged' ORDER BY id LIMIT 1", (did,))
    if nid is None:
        ts = doc.get("created_at") or now_iso()
        nid = db.exec("INSERT INTO notes(title, subject, origin, status, body, created_at, updated_at, doc_type) "
                      "VALUES(?,?,'typed','processing','',?,?,'handwritten')", (doc["title"], doc.get("subject"), ts, ts))
    tex = S.read_source(paths, doc) if doc.get("dir") else ""
    db.exec("UPDATE notes SET hw_doc_id=?, doc_type='handwritten', source_format=coalesce(source_format, ?), "
            "source_path=coalesce(source_path, ?), recognition_status=? WHERE id=?",
            (did, _source_format(doc.get("source_files") or []), jdumps(doc.get("source_files") or []),
             recognition_status(doc, tex), nid))
    if doc.get("note_id") != nid:
        S.set_status(db, did, note_id=nid)
    return nid


def sync_hw(db: Database, paths, did: int) -> int | None:
    """After recognition or an edit in the handwriting studio: the note gets the current text (with page markers)."""
    from ..handwriting import store as S
    from . import notes as N
    doc = S.get(db, did)
    if not doc:
        return None
    nid = attach_hw(db, paths, did)
    tex = S.read_source(paths, doc)
    if tex and tex.strip():
        body = C.hw_body(tex)
        cur = db.one("SELECT body, title FROM notes WHERE id=?", (nid,))
        if cur and (cur["body"] != body or cur["title"] != doc["title"]):
            N.update(db, nid, {"body": body, "title": doc["title"]})
    rs = recognition_status(doc, tex)
    status = {"processing": "processing", "failed": "failed", "partial": "needs_review"}.get(rs, "ready")
    db.exec("UPDATE notes SET recognition_status=?, status=? WHERE id=?", (rs, status, nid))
    return nid


def delete_document(db: Database, paths, note_id: int) -> dict:
    """Delete a notebook document as a whole: the note, its files, and its handwriting representation."""
    import shutil
    from ..handwriting import store as S
    n = db.one("SELECT id, hw_doc_id FROM notes WHERE id=?", (note_id,))
    if not n:
        raise LookupError("note not found")
    hw = n["hw_doc_id"] or db.scalar("SELECT id FROM hw_documents WHERE note_id=?", (note_id,))
    # V8.1: other readings folded under this document become documents of their own again (never orphaned)
    from . import duplicates as DUP
    for g in db.q("SELECT group_id FROM doc_group_members WHERE note_id=?", (note_id,)):
        DUP.split(db, g["group_id"], dismiss=False)
    if hw:
        S.delete(db, paths, hw)
    db.exec("DELETE FROM notes WHERE id=?", (note_id,))
    shutil.rmtree(paths.notebook_files / str(note_id), ignore_errors=True)
    # index entries merged into this document go with it
    for m in db.q("SELECT id FROM notes WHERE status='merged' AND duplicate_of=?", (note_id,)):
        db.exec("DELETE FROM notes WHERE id=?", (m["id"],))
    return {"deleted": note_id, "handwriting": hw}


# ---------------------------------------------------------------------------- inventory and migration of existing documents
def inventory(db: Database, paths) -> dict:
    notes = db.q("SELECT id, title, origin, status, doc_type, hw_doc_id, source_format, recognition_status, "
                 "length(body) AS body_len, (SELECT count(*) FROM note_pages p WHERE p.note_id=n.id) AS pages FROM notes n")
    hws = db.q("SELECT id, title, status, note_id, source_files, review_open FROM hw_documents")
    note_ids = {n["id"] for n in notes}
    hw_without_note = [h["id"] for h in hws if not h["note_id"] or h["note_id"] not in note_ids]
    by_title = {}
    for n in notes:
        by_title.setdefault((n["title"] or "").strip().lower(), []).append(n)
    from_note_dups = []
    for h in hws:
        if not h["note_id"]:
            continue
        for n in by_title.get((h["title"] or "").strip().lower(), []):
            if n["id"] != h["note_id"] and n["pages"] and n["status"] != "merged" and _same_pages(db, paths, h, n["id"]):
                from_note_dups.append({"hw": h["id"], "index_note": h["note_id"], "original_note": n["id"]})
    counts: dict[str, int] = {}
    for n in notes:
        if n["status"] == "merged":
            continue
        t = "handwritten" if n["hw_doc_id"] or n["doc_type"] == "handwritten" or any(h["note_id"] == n["id"] for h in hws) else \
            (n["doc_type"] or ("typed" if n["origin"] == "typed" else "import"))
        counts[t] = counts.get(t, 0) + 1
    return {"notes": len([n for n in notes if n["status"] != "merged"]), "handwritten_documents": len(hws),
            "by_type": counts, "hw_without_note": hw_without_note, "from_note_duplicates": from_note_dups,
            "without_metadata": sum(1 for n in notes if not n["source_format"]),
            "never_analysed": db.scalar("SELECT count(*) FROM notes WHERE analysed_hash IS NULL AND coalesce(status,'') NOT IN ('merged','version')")}


def _same_pages(db: Database, paths, hw: dict, note_id: int) -> bool:
    """The hw document was made from this note's page images (the old 'from notebook note' path copied them)."""
    names = {Path(r["image_path"]).name for r in db.q("SELECT image_path FROM note_pages WHERE note_id=? AND image_path IS NOT NULL", (note_id,))}
    src = set(jloads(hw["source_files"], []) or [])
    return bool(names) and names == src


def migrate(db: Database, paths) -> dict:
    """Bring every existing document into the unified model. Safe to run more than once."""
    from . import taxonomy as T
    inv = inventory(db, paths)
    bodies = [d["index_note"] for d in inv["from_note_duplicates"]] + [d["original_note"] for d in inv["from_note_duplicates"]]
    hw_notes = [r["note_id"] for r in db.q("SELECT note_id FROM hw_documents WHERE note_id IS NOT NULL")]
    snap = T.snapshot(db, "vor Vereinheitlichung (V8)", body_notes=list(dict.fromkeys(bodies + hw_notes)))
    report = {"snapshot": snap, "before": inv, "linked_hw": 0, "created_notes": 0, "merged_index_notes": 0,
              "metadata_filled": 0, "page_markers_added": 0}
    from ..handwriting import store as S
    # 1. duplicates from "from-note": the original note becomes THE document; the index entry is merged into it
    for d in inv["from_note_duplicates"]:
        db.exec("UPDATE notes SET status='merged', duplicate_of=? WHERE id=?", (d["original_note"], d["index_note"]))
        db.exec("UPDATE note_subjects SET note_id=? WHERE note_id=? AND state='user' AND NOT EXISTS "
                "(SELECT 1 FROM note_subjects x WHERE x.note_id=? AND x.subject_id=note_subjects.subject_id)",
                (d["original_note"], d["index_note"], d["original_note"]))
        S.set_status(db, d["hw"], note_id=d["original_note"])
        report["merged_index_notes"] += 1
    # 2. every handwritten document has its note, with page-tagged text
    for h in db.q("SELECT id, note_id FROM hw_documents"):
        had = bool(h["note_id"] and db.one("SELECT id FROM notes WHERE id=?", (h["note_id"],)))
        before = db.scalar("SELECT body FROM notes WHERE id=?", (h["note_id"],)) if had else None
        max_before = db.scalar("SELECT coalesce(max(id), 0) FROM notes")
        nid = sync_hw(db, paths, h["id"])
        report["linked_hw"] += 1
        report["created_notes"] += 1 if nid and nid > max_before else 0
        after = db.scalar("SELECT body FROM notes WHERE id=?", (nid,))
        if before is not None and after != before and "<!-- page" in (after or ""):
            report["page_markers_added"] += 1
    # 3. metadata for all other documents (from what is stored; files are not re-read)
    for n in db.q("SELECT id, origin, source_format, recognition_status, status FROM notes WHERE hw_doc_id IS NULL "
                  "AND coalesce(status,'') NOT IN ('merged','version')"):
        files = [r["source_file"] for r in db.q("SELECT DISTINCT source_file FROM note_pages WHERE note_id=? AND source_file IS NOT NULL", (n["id"],))]
        fmt = n["source_format"] or (_source_format(files) if files else "typed")
        rs = n["recognition_status"] or ("none" if n["origin"] == "typed" or fmt in ("markdown", "text", "typed") else
                                         {"processing": "processing", "needs_review": "partial", "failed": "failed"}.get(n["status"], "complete"))
        db.exec("UPDATE notes SET source_format=?, source_path=coalesce(source_path, ?), recognition_status=? WHERE id=?",
                (fmt, jdumps(files) if files else None, rs, n["id"]))
        report["metadata_filled"] += 1
    report["after"] = inventory(db, paths)
    db.set_setting("notebook.unified_at", now_iso())
    db.exec("INSERT INTO org_log(note_id, kind, data, created_at) VALUES(NULL,'category',?,?)",
            (jdumps({"migration": {k: v for k, v in report.items() if k not in ("before", "after")}}), now_iso()))
    return report


def import_route(files: list[Path]) -> str:
    """'handwriting' for scans/photos without a text layer (→ handwriting pipeline), 'notebook' otherwise."""
    import pymupdf as fitz
    for f in files:
        ext = f.suffix.lower()
        if ext in TEXT_EXT:
            return "notebook"
        if ext == ".pdf":
            try:
                with fitz.open(f) as doc:
                    pages = list(doc)[:12]
                    text_pages = sum(1 for p in pages if len(p.get_text().strip()) > 200)
            except Exception:  # noqa: BLE001 - unreadable PDF: the notebook importer refuses it with a clear message
                return "notebook"
            if text_pages >= max(1, len(pages) // 2):
                return "notebook"
    return "handwriting"

