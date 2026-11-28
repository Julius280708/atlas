"""V8.1: duplicate documents from several independent signals, and version groups.

Signals per document (doc_fingerprints, computed from stored files — originals are only read):
  sha256 of every stored original · original file names · page count · PDF metadata · 64-bit difference hash of every
  page image · the document vector (recognised text) · existing relationships.

Classes for a pair:
  exact_import      same original file (hash) and the same recognised text        → version group (proposed)
  recognition_runs  same original file (hash), different recognised text          → version group (proposed)
  rescan            different files, but every page looks the same (page hashes)  → version group (proposed)
  similar           only the text is similar                                       → shown as related, never grouped

A group has one canonical entry (the reading with the most reliable recognition). Nothing is merged automatically:
groups are proposals until the user confirms them; confirming hides the other readings from lists (status 'version',
kept with all their corrections, review decisions and history) and the canonical entry lists them. Splitting restores
them. Source files are never touched.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from ..db import Database, jdumps, jloads, now_iso

PAGE_HASH_SAME = 40            # of 256 bits (16×16 difference hash): the same page saved/scanned again stays within this
RESCAN_TEXT = 0.80             # and its recognised text must be at least this similar (layout alone is not enough)
TEXT_SIMILAR = 0.85            # document vectors at least this similar: "similar content" (never grouped by itself)
GROUPED = ("exact_import", "recognition_runs", "rescan")
KIND_LABEL = {"exact_import": "identischer Import", "recognition_runs": "mehrere Erkennungen desselben Originals",
              "rescan": "andere Aufnahme derselben Seiten", "similar": "ähnlicher Inhalt"}


# ---------------------------------------------------------------------------- fingerprints
def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _dhash(p: Path) -> str | None:
    try:
        from PIL import Image
        with Image.open(p) as im:
            g = im.convert("L").resize((17, 16))
            px = list(g.getdata())
        bits = 0
        for row in range(16):
            for col in range(16):
                bits = (bits << 1) | (1 if px[row * 17 + col] > px[row * 17 + col + 1] else 0)
        return f"{bits:064x}"
    except Exception:  # noqa: BLE001 - unreadable image: no visual signal
        return None


def _files(db: Database, note_id: int) -> tuple[list[Path], list[Path]]:
    """(original files, page images) stored for a document."""
    paths = db.paths
    n = db.one("SELECT hw_doc_id FROM notes WHERE id=?", (note_id,))
    originals: list[Path] = []
    pages: list[Path] = []
    if n and n["hw_doc_id"]:
        d = db.one("SELECT dir FROM hw_documents WHERE id=?", (n["hw_doc_id"],))
        if d and d["dir"]:
            root = paths.root / d["dir"]
            originals = sorted(p for p in (root / "source").glob("*") if p.is_file())
            pages = sorted(p for p in (root / "pages").glob("page-*") if p.is_file())
    nb = paths.notebook_files / str(note_id)
    originals += sorted(p for p in (nb / "originals").glob("*") if p.is_file())
    if not pages:
        pages = [Path(r["image_path"]) for r in db.q("SELECT image_path FROM note_pages WHERE note_id=? AND image_path IS NOT NULL "
                                                    "ORDER BY page_no", (note_id,))]
    return originals, [p for p in pages if p.exists()]


def fingerprint(db: Database, note_id: int, *, refresh: bool = False) -> dict:
    if not refresh:
        r = db.one("SELECT * FROM doc_fingerprints WHERE note_id=?", (note_id,))
        if r:
            return {**r, "file_hashes": jloads(r["file_hashes"], []), "file_names": jloads(r["file_names"], []),
                    "page_hashes": jloads(r["page_hashes"], []), "pdf_meta": jloads(r["pdf_meta"], {})}
    originals, pages = _files(db, note_id)
    hashes = sorted({_sha(p) for p in originals})
    names = sorted({p.name.lower() for p in originals} |
                   {Path(f).name.lower() for f in (jloads(db.scalar("SELECT source_path FROM notes WHERE id=?", (note_id,)), []) or [])
                    if isinstance(f, str)})
    meta: dict = {}
    count = None
    for p in originals:
        if p.suffix.lower() == ".pdf":
            try:
                import pymupdf as fitz
                with fitz.open(p) as d:
                    count = (count or 0) + d.page_count
                    md = d.metadata or {}
                    meta = {k: md.get(k) for k in ("creationDate", "modDate", "producer", "creator", "title") if md.get(k)}
            except Exception:  # noqa: BLE001
                pass
    if count is None:
        count = len(pages) or None
    ph = [h for h in (_dhash(p) for p in pages) if h]
    db.exec("INSERT OR REPLACE INTO doc_fingerprints(note_id, file_hashes, file_names, page_count, pdf_meta, page_hashes, computed_at) "
            "VALUES(?,?,?,?,?,?,?)", (note_id, jdumps(hashes), jdumps(names), count, jdumps(meta), jdumps(ph), now_iso()))
    return {"note_id": note_id, "file_hashes": hashes, "file_names": names, "page_count": count, "pdf_meta": meta, "page_hashes": ph}


def _ham(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def _pages_same(a: list[str], b: list[str]) -> tuple[bool, int | None]:
    if not a or len(a) != len(b) or any(len(x) != len(y) for x, y in zip(a, b)):
        return False, None
    worst = max(_ham(x, y) for x, y in zip(a, b))
    return worst <= PAGE_HASH_SAME, worst


# ---------------------------------------------------------------------------- pairs
def compare(db: Database, a: int, b: int) -> dict:
    """All signals for one pair and the resulting class."""
    from . import organize as ORG
    fa, fb = fingerprint(db, a), fingerprint(db, b)
    same_file = bool(set(fa["file_hashes"]) & set(fb["file_hashes"]))
    same_name = bool(set(fa["file_names"]) & set(fb["file_names"]))
    same_pages, page_dist = _pages_same(fa["page_hashes"], fb["page_hashes"])
    va, vb = ORG.note_vector(db, a), ORG.note_vector(db, b)
    text_sim = round(float(va @ vb), 3) if va is not None and vb is not None else None
    ha = db.scalar("SELECT content_hash FROM notes WHERE id=?", (a,))
    hb = db.scalar("SELECT content_hash FROM notes WHERE id=?", (b,))
    same_text = bool(ha) and ha == hb
    meta_same = bool(fa["pdf_meta"]) and fa["pdf_meta"] == fb["pdf_meta"]
    linked = bool(db.scalar("SELECT count(*) FROM note_links WHERE (a=? AND b=?) OR (a=? AND b=?)", (a, b, b, a)))
    if same_file:
        kind = "exact_import" if same_text else "recognition_runs"
    elif same_pages and (fa["page_count"] or 0) == (fb["page_count"] or 0) and (text_sim is None or text_sim >= RESCAN_TEXT):
        kind = "rescan"
    elif text_sim is not None and text_sim >= TEXT_SIMILAR:
        kind = "similar"
    else:
        kind = None
    signals = {"same_file_hash": same_file, "same_file_name": same_name, "page_count": [fa["page_count"], fb["page_count"]],
               "page_hash_distance": page_dist, "same_pdf_metadata": meta_same, "text_similarity": text_sim,
               "same_text": same_text, "linked": linked}
    return {"a": a, "b": b, "kind": kind, "signals": signals}


def _live(db: Database) -> list[int]:
    return [r["id"] for r in db.q("SELECT id FROM notes WHERE coalesce(status,'') NOT IN ('merged','processing') ORDER BY id")]


def scan(db: Database, note_ids: list[int] | None = None) -> dict:
    """Retrospective (note_ids=None: every document) or for the given documents against all others. Fingerprints are
    computed once per document (refreshed only for the documents checked); candidates are pre-selected by shared file
    hash, file name, page hashes or text vector, so a check costs one pass over the stored fingerprints.
    Creates/updates proposed groups for the grouped classes; returns every pair found (including 'similar')."""
    import numpy as np

    from . import organize as ORG
    ids = _live(db)
    targets = [i for i in (note_ids or ids) if i in ids]
    for i in targets:
        fingerprint(db, i, refresh=True)
    fps = {i: fingerprint(db, i) for i in ids}
    vecs = {i: v for i in ids if (v := ORG.note_vector(db, i)) is not None}
    vids = list(vecs)
    mat = np.stack([vecs[i] for i in vids]) if vids else None
    pairs, seen = [], set()
    for a in targets:
        fa = fps[a]
        cand = set()
        for b in ids:
            if b == a:
                continue
            fb = fps[b]
            if set(fa["file_hashes"]) & set(fb["file_hashes"]) or set(fa["file_names"]) & set(fb["file_names"]) or \
                    (fa["page_hashes"] and len(fa["page_hashes"]) == len(fb["page_hashes"]) and _pages_same(fa["page_hashes"], fb["page_hashes"])[0]):
                cand.add(b)
        if mat is not None and a in vecs:
            sims = mat @ vecs[a]
            cand |= {vids[k] for k in np.nonzero(sims >= TEXT_SIMILAR)[0] if vids[k] != a}
        for b in cand:
            key = (min(a, b), max(a, b))
            if key in seen:
                continue
            seen.add(key)
            c = compare(db, *key)
            if c["kind"]:
                pairs.append(c)
    groups = _group(db, [p for p in pairs if p["kind"] in GROUPED])
    return {"pairs": pairs, "groups": groups}


def _group(db: Database, pairs: list[dict]) -> list[int]:
    parent: dict[int, int] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    kinds: dict[frozenset, str] = {}
    for p in pairs:
        parent[find(p["a"])] = find(p["b"])
        kinds[frozenset((p["a"], p["b"]))] = p["kind"]
    comps: dict[int, set[int]] = {}
    for x in list(parent):
        comps.setdefault(find(x), set()).add(x)
    out = []
    for members in comps.values():
        if len(members) < 2:
            continue
        ks = {k for pair, k in kinds.items() if pair <= members}
        kind = "recognition_runs" if "recognition_runs" in ks else ("exact_import" if "exact_import" in ks else "rescan")
        existing = db.q("SELECT DISTINCT g.id, g.state FROM doc_groups g JOIN doc_group_members m ON m.group_id=g.id "
                        f"WHERE m.note_id IN ({','.join('?' * len(members))})", sorted(members))
        if any(e["state"] == "dismissed" for e in existing):
            continue                              # the user said these are different documents: never proposed again
        evidence = {"pairs": [p for p in pairs if {p["a"], p["b"]} <= members]}
        if existing:
            gid = existing[0]["id"]
            # V8.2: a scan of ONE member only sees that member's pairs — merge them into the stored evidence instead of
            # replacing it (the #5–#6 pair was lost when #3 was re-checked); an unchanged group is left untouched
            old = jloads(db.scalar("SELECT evidence FROM doc_groups WHERE id=?", (gid,)), {}) or {}
            seen = {(p["a"], p["b"]): p for p in old.get("pairs") or []}
            for p in evidence["pairs"]:
                seen[(p["a"], p["b"])] = p
            evidence = {**old, "pairs": [seen[k] for k in sorted(seen)]}
            if db.one("SELECT 1 FROM doc_groups WHERE id=? AND kind=? AND evidence=?", (gid, kind, jdumps(evidence))) is None:
                db.exec("UPDATE doc_groups SET kind=?, evidence=?, updated_at=? WHERE id=?", (kind, jdumps(evidence), now_iso(), gid))
        else:
            gid = db.exec("INSERT INTO doc_groups(kind, canonical_note_id, state, evidence, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                          (kind, None, "proposed", jdumps(evidence), now_iso(), now_iso()))
        for m in members:
            db.exec("INSERT OR IGNORE INTO doc_group_members(group_id, note_id) VALUES(?,?)", (gid, m))
        if db.scalar("SELECT state FROM doc_groups WHERE id=?", (gid,)) == "proposed":
            canon = choose_canonical(db, sorted(members))
            if db.scalar("SELECT canonical_note_id FROM doc_groups WHERE id=?", (gid,)) != canon:
                db.exec("UPDATE doc_groups SET canonical_note_id=? WHERE id=?", (canon, gid))
        out.append(gid)
    return out


def choose_canonical(db: Database, members: list[int]) -> int:
    """The reading to keep in front: verified > fewest open uncertain items > larger share read > newest."""
    from . import reliability as R
    order = {"verifiziert": 0, "nicht_noetig": 0, "gut": 1, "eingeschraenkt": 2, "schlecht": 3, "ausstehend": 4}

    def score(nid):
        r = R.recognition(db, nid)
        open_ = r.get("uncertain_words", 0) + 3 * r.get("uncertain_math", 0) + 2 * r.get("open_regions", 0) + \
            5 * r.get("pages_to_check", 0)
        return (order.get(r.get("level"), 5), open_, -(r.get("coverage") or 0), -nid)
    return min(members, key=score)


# ---------------------------------------------------------------------------- groups for the app
def group_of(db: Database, note_id: int) -> dict | None:
    g = db.one("SELECT g.* FROM doc_groups g JOIN doc_group_members m ON m.group_id=g.id WHERE m.note_id=? AND g.state != 'dismissed'",
               (note_id,))
    if not g:
        return None
    members = db.q("SELECT n.id, n.title, n.status, n.doc_type, n.hw_doc_id, n.created_at FROM doc_group_members m "
                   "JOIN notes n ON n.id=m.note_id WHERE m.group_id=? ORDER BY n.id", (g["id"],))
    from . import reliability as R
    for m in members:
        r = R.recognition(db, m["id"])
        m["recognition"] = {"level": r.get("level"), "label": R.LEVEL_LABEL.get(r.get("level")), "reasons": r.get("reasons")}
        m["canonical"] = m["id"] == g["canonical_note_id"]
        m["source"] = "Handschrift-Studio" if m["hw_doc_id"] else "Notizbuch-Import"
        m["open_items"] = {"words": r.get("uncertain_words", 0), "formulas": r.get("uncertain_math", 0),
                           "regions": r.get("open_regions", 0), "pages": r.get("pages_to_check", 0)}
        m["coverage"] = r.get("coverage")
        if m["hw_doc_id"]:
            m["recognised_at"] = db.scalar("SELECT created_at FROM hw_documents WHERE id=?", (m["hw_doc_id"],))
    return {"id": g["id"], "kind": g["kind"], "label": KIND_LABEL.get(g["kind"]), "state": g["state"],
            "canonical_note_id": g["canonical_note_id"], "canonical_reason": _canonical_reason(members, g["canonical_note_id"]),
            "members": members, "evidence": jloads(g["evidence"], {})}


def _canonical_reason(members: list[dict], canon: int | None) -> str:
    """Why this reading is shown (the same order as choose_canonical), in one sentence."""
    c = next((m for m in members if m["id"] == canon), None)
    if not c:
        return ""
    order = ["verifiziert", "nicht_noetig", "gut", "eingeschraenkt", "schlecht", "ausstehend"]
    best = [m for m in members if m["id"] != canon]
    lvl = c["recognition"]["level"]
    if all(order.index(m["recognition"]["level"]) > order.index(lvl) for m in best if m["recognition"]["level"] in order):
        return f"Angezeigt wird die Lesung mit der zuverlässigsten Erkennung ({c['recognition']['label']})."
    return ("Angezeigt wird die Lesung mit den wenigsten offenen Stellen bei gleicher Erkennungsstufe; "
            "du kannst jede andere wählen.")


def groups(db: Database, states: tuple[str, ...] = ("proposed", "confirmed")) -> list[dict]:
    return [group_of(db, r["note_id"]) for r in db.q(
        f"SELECT min(m.note_id) AS note_id FROM doc_groups g JOIN doc_group_members m ON m.group_id=g.id "
        f"WHERE g.state IN ({','.join('?' * len(states))}) GROUP BY g.id ORDER BY g.id", states)]


def readings(db: Database, note_ids: list[int] | None = None) -> dict[int, dict]:
    """V8.1.3: how to tell readings of one original apart in lists and search ("Test", "Test" was ambiguous): for every
    document in a proposed or confirmed group — its number, source, date of recognition, the group's canonical
    document and state. Cheap (no reliability computation); documents without a group are absent."""
    rows = db.q("SELECT m.note_id, g.id AS group_id, g.state, g.canonical_note_id, n.hw_doc_id, n.created_at, "
                "h.created_at AS recognised_at, (SELECT count(*) FROM doc_group_members x WHERE x.group_id=g.id) AS size "
                "FROM doc_groups g JOIN doc_group_members m ON m.group_id=g.id JOIN notes n ON n.id=m.note_id "
                "LEFT JOIN hw_documents h ON h.id=n.hw_doc_id WHERE g.state IN ('proposed','confirmed')")
    out = {}
    for r in rows:
        if note_ids is not None and r["note_id"] not in note_ids:
            continue
        out[r["note_id"]] = {"group_id": r["group_id"], "state": r["state"], "canonical_note_id": r["canonical_note_id"],
                             "canonical": r["note_id"] == r["canonical_note_id"], "size": r["size"],
                             "source": "Handschrift-Studio" if r["hw_doc_id"] else "Notizbuch-Import",
                             "date": r["recognised_at"] or r["created_at"]}
    return out


def version_of(db: Database, note_id: int) -> int | None:
    """The canonical document if this one is another reading of it (proposed or confirmed group)."""
    g = db.one("SELECT g.canonical_note_id FROM doc_groups g JOIN doc_group_members m ON m.group_id=g.id "
               "WHERE m.note_id=? AND g.state IN ('proposed','confirmed')", (note_id,))
    c = g["canonical_note_id"] if g else None
    return c if c and c != note_id else None


def confirm(db: Database, gid: int, canonical: int | None = None) -> dict:
    from . import taxonomy as T
    g = db.one("SELECT * FROM doc_groups WHERE id=?", (gid,))
    if not g:
        raise LookupError("group not found")
    members = [r["note_id"] for r in db.q("SELECT note_id FROM doc_group_members WHERE group_id=?", (gid,))]
    canon = canonical if canonical in members else g["canonical_note_id"]
    snap = T.snapshot(db, f"vor Zusammenfassen von {len(members)} Lesungen")
    with db.tx() as c:
        for m in members:
            if m == canon:
                continue
            st = c.execute("SELECT status FROM notes WHERE id=?", (m,)).fetchone()[0]
            c.execute("UPDATE doc_group_members SET prior_status=coalesce(prior_status, ?) WHERE group_id=? AND note_id=?", (st, gid, m))
            c.execute("UPDATE notes SET status='version', duplicate_of=? WHERE id=?", (canon, m))
            c.execute("DELETE FROM note_subjects WHERE note_id=? AND state IN ('auto','suggested')", (m,))
        c.execute("UPDATE doc_groups SET state='confirmed', canonical_note_id=?, updated_at=? WHERE id=?", (canon, now_iso(), gid))
    _log(db, gid, "confirm", {"canonical": canon, "members": members, "snapshot": snap})
    return {"group": gid, "canonical": canon, "versions": [m for m in members if m != canon], "snapshot": snap}


def split(db: Database, gid: int, *, dismiss: bool = True) -> dict:
    """Undo a group: every reading is its own document again (prior status restored). dismiss=True remembers that these
    are not to be proposed together again."""
    with db.tx() as c:
        for r in c.execute("SELECT note_id, prior_status FROM doc_group_members WHERE group_id=?", (gid,)).fetchall():
            c.execute("UPDATE notes SET status=?, duplicate_of=NULL WHERE id=? AND status='version'", (r[1] or "ready", r[0]))
            c.execute("UPDATE doc_group_members SET prior_status=NULL WHERE group_id=? AND note_id=?", (gid, r[0]))
        c.execute("UPDATE doc_groups SET state=?, updated_at=? WHERE id=?", ("dismissed" if dismiss else "proposed", now_iso(), gid))
    _log(db, gid, "split", {"dismissed": dismiss})
    return {"group": gid, "state": "dismissed" if dismiss else "proposed"}


def set_canonical(db: Database, gid: int, note_id: int) -> dict:
    g = db.one("SELECT state FROM doc_groups WHERE id=?", (gid,))
    if not g or not db.one("SELECT 1 FROM doc_group_members WHERE group_id=? AND note_id=?", (gid, note_id)):
        raise LookupError("not a member")
    if g["state"] == "confirmed":
        split(db, gid, dismiss=False)
        return confirm(db, gid, note_id)
    db.exec("UPDATE doc_groups SET canonical_note_id=?, updated_at=? WHERE id=?", (note_id, now_iso(), gid))
    return {"group": gid, "canonical": note_id}


def _log(db: Database, gid: int, action: str, data: dict) -> None:
    db.exec("INSERT INTO org_log(note_id, kind, data, created_at) VALUES(NULL,'category',?,?)",
            (json.dumps({"duplicates": action, "group": gid, **data}), now_iso()))
