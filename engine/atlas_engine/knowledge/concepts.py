"""Concept registry and relationships (the substrate of the knowledge graph)."""
from __future__ import annotations

from ..db import Database, now_iso
from ..textutil import concept_key


def upsert(db: Database, name: str, *, subject: str | None = None, description: str | None = None,
           programme_id: int | None = None, module_id: int | None = None) -> int:
    name = name.strip()
    key = concept_key(name)
    if not key:
        raise ValueError("empty concept name")
    row = db.one("SELECT id, description, programme_id, subject FROM concepts WHERE key=?", (key,))
    if row:
        updates, params = [], []
        if description and not row["description"]:
            updates.append("description=?"); params.append(description)
        if programme_id and not row["programme_id"]:
            updates.append("programme_id=?"); params.append(programme_id)
            updates.append("module_id=?"); params.append(module_id)
        if subject and not row["subject"]:
            updates.append("subject=?"); params.append(subject)
        if updates:
            db.exec(f"UPDATE concepts SET {', '.join(updates)} WHERE id=?", (*params, row["id"]))
        return row["id"]
    return db.exec(
        "INSERT INTO concepts(name, key, subject, description, programme_id, module_id, created_at) VALUES(?,?,?,?,?,?,?)",
        (name, key, subject, description, programme_id, module_id, now_iso()),
    )


def link(db: Database, src: int, dst: int, relation: str = "related", weight: float = 1.0) -> None:
    if src == dst:
        return
    db.exec(
        "INSERT INTO concept_edges(src, dst, relation, weight) VALUES(?,?,?,?) "
        "ON CONFLICT(src,dst,relation) DO UPDATE SET weight=max(weight, excluded.weight)",
        (src, dst, relation, weight),
    )


def find(db: Database, name: str) -> dict | None:
    return db.one("SELECT * FROM concepts WHERE key=?", (concept_key(name),))
