"""Hybrid retrieval over the learner's notes: FTS5 (BM25) + local embeddings, fused with RRF."""
from __future__ import annotations

import re

import numpy as np

from ..db import Database

_TOKEN = re.compile(r"[\wäöüß]{2,}", re.UNICODE)


def fts_query(text: str) -> str:
    words = _TOKEN.findall(text.lower())
    stop = {"the", "and", "what", "how", "why", "is", "are", "der", "die", "das", "und", "ist", "wie", "was", "ein", "eine",
            "of", "to", "in", "a", "an", "for", "me", "mir", "explain", "erkläre", "this", "that"}
    words = [w for w in words if w not in stop][:12]
    return " OR ".join(f'"{w}"' for w in words)


def vec_to_blob(v) -> bytes:
    return np.asarray(v, dtype=np.float32).tobytes()


def blob_to_vec(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.float32)


async def search(db: Database, llm, query: str, k: int = 6, note_id: int | None = None, programme_id: int | None = None,
                 use_embeddings: bool = True) -> list[dict]:
    where, params = ["c.note_id IS NOT NULL"], []
    if note_id:
        where.append("c.note_id=?"); params.append(note_id)
    if programme_id:
        where.append("n.programme_id=?"); params.append(programme_id)
    w = " AND ".join(where)
    ranks: dict[int, float] = {}
    q = fts_query(query)
    if q:
        rows = db.q(
            f"SELECT c.id FROM chunks_fts f JOIN chunks c ON c.id=f.rowid JOIN notes n ON n.id=c.note_id "
            f"WHERE chunks_fts MATCH ? AND {w} ORDER BY bm25(chunks_fts) LIMIT 30", (q, *params))
        for i, r in enumerate(rows):
            ranks[r["id"]] = ranks.get(r["id"], 0) + 1 / (60 + i)
    if use_embeddings:
        rows = db.q(f"SELECT c.id, c.embedding, c.embedding_model FROM chunks c JOIN notes n ON n.id=c.note_id "
                    f"WHERE c.embedding IS NOT NULL AND {w}", params)
        if rows:
            try:
                vecs, model = await llm.embed([query])
                qv = np.asarray(vecs[0], dtype=np.float32)
                rows = [r for r in rows if r["embedding_model"] == model]
                if rows:
                    mat = np.stack([blob_to_vec(r["embedding"]) for r in rows])
                    sims = mat @ qv / (np.linalg.norm(mat, axis=1) * np.linalg.norm(qv) + 1e-9)
                    order = np.argsort(-sims)[:30]
                    for i, idx in enumerate(order):
                        if sims[idx] < 0.25:
                            break
                        cid = rows[int(idx)]["id"]
                        ranks[cid] = ranks.get(cid, 0) + 1 / (60 + i)
            except Exception:
                pass  # embeddings unavailable (model missing / Ollama down): FTS only
    if not ranks:
        return []
    top = sorted(ranks.items(), key=lambda x: -x[1])[:k]
    ids = [cid for cid, _ in top]
    marks = ",".join("?" * len(ids))
    rows = {r["id"]: r for r in db.q(
        f"SELECT c.id, c.note_id, c.page_no, c.section, c.text, c.kind, n.title AS note_title "
        f"FROM chunks c JOIN notes n ON n.id=c.note_id WHERE c.id IN ({marks})", ids)}
    return [dict(rows[cid], score=round(s, 5)) for cid, s in top if cid in rows]
