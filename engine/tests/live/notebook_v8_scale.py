"""V8 scale check (no models): 3000 documents with 1024-d chunk vectors — list, tree, search, duplicate and
relationship checks for one changed document, bulk preview. Synthetic data; timings on this Mac."""
from __future__ import annotations

import asyncio
import json
import random
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from atlas_engine.config import Paths  # noqa: E402
from atlas_engine.db import Database, now_iso  # noqa: E402
from atlas_engine.knowledge.retrieval import vec_to_blob  # noqa: E402
from atlas_engine.notebook import links as LK  # noqa: E402
from atlas_engine.notebook import notes as N  # noqa: E402
from atlas_engine.notebook import organize as ORG  # noqa: E402
from atlas_engine.notebook import search as SR  # noqa: E402
from atlas_engine.notebook import taxonomy as T  # noqa: E402

DIM, DOCS, CHUNKS = 1024, 3000, 8
WORDS = ("Ableitung Integral Matrix Vektor Grenzwert Kraft Energie Impuls Angebot Nachfrage Inflation Zins Zelle Mitose "
         "Bayes Wahrscheinlichkeit Reaktion Säure Base Moral Ethik Drama Gedicht Revolution Reich Algorithmus Graph").split()


class Emb:
    async def embed(self, texts, batch=16):
        rng = np.random.default_rng(abs(hash(texts[0])) % 2**32)
        return [rng.standard_normal(DIM).tolist() for _ in texts], "fake-embed"


def main():
    paths = Paths(Path(tempfile.mkdtemp()) / "d").ensure()
    db = Database(paths)
    db.migrate()
    rng = random.Random(1)
    nrng = np.random.default_rng(1)
    t = time.time()
    leaves = [ORG.resolve_sync(db, [f, g, th]) for f in ("Mathematik", "Physik", "Wirtschaft", "Biologie", "Chemie")
              for g in ("A", "B", "C") for th in ("X", "Y", "Z", "W")]
    with db.tx() as c:
        for i in range(DOCS):
            body = " ".join(rng.choice(WORDS) for _ in range(300))
            nid = c.execute("INSERT INTO notes(title, origin, status, body, created_at, updated_at, doc_type, genre, analysed_hash) "
                            "VALUES(?,?,?,?,?,?,?,?,?)", (f"Dokument {i}", "typed", "ready", body, now_iso(), now_iso(),
                                                          "typed", rng.choice(["explanation", "exercises", "summary"]), "x")).lastrowid
            vecs = nrng.standard_normal((CHUNKS, DIM)).astype(np.float32)
            for k in range(CHUNKS):
                c.execute("INSERT INTO chunks(note_id, page_no, position, text, embedding, embedding_model) VALUES(?,?,?,?,?,?)",
                          (nid, k + 1, k, body[k * 200:(k + 1) * 200], vec_to_blob(vecs[k]), "fake-embed"))
            m = vecs.mean(0)
            c.execute("UPDATE notes SET vector=? WHERE id=?", (vec_to_blob(m / np.linalg.norm(m)), nid))
            c.execute("INSERT INTO note_subjects(note_id, subject_id, role, state, created_at) VALUES(?,?,?,?,?)",
                      (nid, rng.choice(leaves), "primary", "auto", now_iso()))
    res = {"documents": DOCS, "chunks": DOCS * CHUNKS, "build_seconds": round(time.time() - t, 1)}

    def timed(name, fn, n=3):
        ts = []
        for _ in range(n):
            t0 = time.time()
            fn()
            ts.append(time.time() - t0)
        res[name + "_ms"] = round(1000 * sorted(ts)[len(ts) // 2])

    timed("list_all", lambda: N.list_notes(db))
    timed("list_subject", lambda: N.list_notes(db, subject_id=T.find(db, "Mathematik", None)))
    timed("tree", lambda: T.tree(db))
    timed("search", lambda: asyncio.run(SR.search(db, Emb(), "Wo habe ich über Bayes Wahrscheinlichkeit geschrieben?")))
    timed("duplicates_one_document", lambda: ORG.duplicates(db, 17))
    LK._CACHE.clear()
    timed("links_one_document_cold", lambda: (LK._CACHE.clear(), LK.compute(db, 17)), n=1)
    timed("links_one_document_warm", lambda: LK.compute(db, 18))
    print(json.dumps(res, indent=1))
    (Path(__file__).parent / "notebook_v8_scale_results.json").write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
