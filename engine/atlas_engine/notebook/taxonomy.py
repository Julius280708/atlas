"""V8: the subject/topic hierarchy — category resolution without duplicates, user operations, snapshots and rollback.

Category reuse (measured, see docs/notebook-v8.md): embedding similarity of category names cannot tell synonyms from
neighbouring topics (Mikroökonomie/Makroökonomie 0.96 vs. Ableitungen/Differentialrechnung 0.90), so it never merges on
its own. A name is mapped to an existing category by
    1. the same key (case, accents, punctuation, English plural),
    2. an alias (earlier synonym decisions, user renames and merges — a merged name is never recreated),
    3. deterministic variants: numbering ("Analysis I", "Lineare Algebra 2"), "-rechnung"/"-lehre"/"-theorie" stems
       ("Integrale" = "Integralrechnung"), German plural endings,
    4. only for a would-be NEW category next to a very similar sibling: one short question to the local model
       ("same subtopic?"); its yes is stored as an alias.
Category IDs are stable: renames change the name, merges move assignments and keep an alias, nothing is renumbered.
Original files are never touched by any of this."""
from __future__ import annotations

import contextvars
from contextlib import contextmanager

import re

import numpy as np

from ..db import Database, jdumps, jloads, now_iso
from ..textutil import concept_key
from . import normalize as NZ

MAX_DEPTH = 3                       # Fach › Gebiet › Thema
SIBLING_ASK = 0.80                  # name-embedding similarity above which the model is asked "same topic?" (measured: synonyms 0.83–1.00)
MERGE_HINT = 0.90                   # preview: sibling pairs at least this similar are shown as possible merges

_ROMAN = re.compile(r"\s+(?:[ivx]{1,4}|\d{1,2})$")
_SUFFIX = re.compile(r"(rechnung|lehre|theorie|grundlagen)$")


def clean_name(name: str) -> str:
    name = re.sub(r"\s+", " ", (name or "").replace("›", " ").replace(">", " ")).strip(" .:-–")
    return name[:1].upper() + name[1:] if name else name


def key(name: str) -> str:
    return concept_key(name) or (name or "").lower().strip()


def variants(name: str) -> set[str]:
    """Deterministic spellings of the same category."""
    k = key(name)
    out = {k}
    base = _ROMAN.sub("", k).strip()
    out.add(base)
    for w in list(out):
        words = w.split()
        if not words:
            continue
        last = words[-1]
        stems = {last}
        for suf in ("en", "n", "e", "s"):                         # Ableitungen → ableitung, Integrale → integral
            if len(last) > 5 and last.endswith(suf):
                stems.add(last[: -len(suf)])
        for st in list(stems):
            m = _SUFFIX.search(st)
            if m and len(st) - len(m.group(1)) >= 4:              # Integralrechnung → integral
                core = st[: -len(m.group(1))]
                stems.add(core)
                if core.endswith("s") and len(core) > 6:           # Wahrscheinlichkeitsrechnung → wahrscheinlichkeit
                    stems.add(core[:-1])
        for st in stems:
            out.add(" ".join(words[:-1] + [st]))
    return {v for v in out if v}


def children(db: Database, parent_id: int | None) -> list[dict]:
    return db.q("SELECT id, name, key FROM subjects WHERE parent_id IS ? ORDER BY id", (parent_id,))


def find(db: Database, name: str, parent_id: int | None) -> int | None:
    """Existing category for this name under this parent (steps 1–3), else None."""
    k = key(name)
    r = db.one("SELECT id FROM subjects WHERE key=? AND parent_id IS ?", (k, parent_id))
    if r:
        return r["id"]
    for v in variants(name):
        a = db.one("SELECT a.subject_id FROM subject_aliases a JOIN subjects s ON s.id=a.subject_id "
                   "WHERE a.key=? AND s.parent_id IS ?", (v, parent_id))
        if a:
            return a["subject_id"]
    mine = variants(name)
    for c in children(db, parent_id):
        if mine & variants(c["name"]):
            return c["id"]
    return None


class FolderNotApproved(PermissionError):
    """An automatic code path tried to create a folder without the user's explicit approval (V8.2 invariant)."""


# V8.2: folders are created only by the user ("user": the assignment sheet, "Neuer Ordner", an individually confirmed
# proposal) or inside an explicit approval ("Ordnung übernehmen" for folders the preview listed). Every other attempt —
# a background analysis, an import, an edit, a reprocessed handwriting document, a suggestion — raises instead of
# silently creating a folder. This is the single place where a folder is created (besides restoring a restore point).
_APPROVED = contextvars.ContextVar("atlas_folder_creation_approved", default=False)


@contextmanager
def approved_creation():
    """The user approved this operation (and the new folders it shows): automatic folder creation is allowed inside."""
    token = _APPROVED.set(True)
    try:
        yield
    finally:
        _APPROVED.reset(token)


def creation_approved() -> bool:
    return _APPROVED.get()


def create(db: Database, name: str, parent_id: int | None, origin: str) -> int:
    if origin != "user" and not _APPROVED.get():
        raise FolderNotApproved(f"Ordner „{clean_name(name)}“ würde ohne deine Bestätigung angelegt – abgebrochen.")
    name = clean_name(name)
    return db.exec("INSERT INTO subjects(name, parent_id, key, origin, created_at) VALUES(?,?,?,?,?)",
                   (name, parent_id, key(name), origin, now_iso()))


def add_alias(db: Database, name: str, sid: int, origin: str) -> None:
    db.exec("INSERT OR REPLACE INTO subject_aliases(key, subject_id, origin, created_at) VALUES(?,?,?,?)",
            (key(name), sid, origin, now_iso()))


SAME_SYSTEM = (
    "Du pflegst eine Ordnerstruktur für Lernnotizen. Entscheide, ob zwei Ordnernamen EXAKT DASSELBE Thema bezeichnen – "
    "also Synonyme, andere Schreibweise, Singular/Plural, Übersetzung oder Nummerierung desselben Themas. Verwandte, "
    "benachbarte, übergeordnete oder untergeordnete Themen sind NICHT gleich (Mikroökonomie ≠ Makroökonomie, Ableitungen ≠ "
    "Integrale, Analysis ≠ Kurvendiskussion, Multiplikation ≠ Division). Im Zweifel: nicht gleich. Erst kurz begründen, "
    "dann entscheiden.")
SAME_SCHEMA = {"type": "object", "properties": {"begruendung": {"type": "string"}, "gleich": {"type": "boolean"}},
               "required": ["begruendung", "gleich"]}


async def ask_same(llm, parent: str, new: str, candidates: list[str]) -> str | None:
    """One strict yes/no question per candidate (most similar first). Measured on 27 pairs (docs/notebook-v8.md):
    0/14 different topics judged the same, 10/13 synonyms recognised — errs towards keeping categories apart."""
    for cand in candidates[:2]:
        try:
            r = await llm.chat_json("document", [
                {"role": "system", "content": SAME_SYSTEM},
                {"role": "user", "content": f"Übergeordneter Ordner: {parent}\nA: {new}\nB: {cand}"}],
                SAME_SCHEMA, options={"temperature": 0.0})
        except Exception:  # noqa: BLE001 - no model: create the category (a merge can be done later)
            return None
        if r.get("gleich") is True:
            return cand
    return None


async def _embed_names(llm, texts: list[str]) -> np.ndarray | None:
    try:
        vecs, _ = await llm.embed(texts)
    except Exception:  # noqa: BLE001
        return None
    m = np.asarray(vecs, dtype=np.float32)
    return m / (np.linalg.norm(m, axis=1, keepdims=True) + 1e-9)


async def resolve_path(db: Database, llm, path: list[str], *, dry: bool = False, origin: str = "auto",
                       plan: dict | None = None) -> tuple[int | None, list[str]]:
    """Category id for a path (created where needed unless dry), and the names that are/would be new.
    `plan` (dry runs) remembers would-be categories so a preview does not count one new category per document."""
    path = [clean_name(p) for p in path if clean_name(p)][:MAX_DEPTH]
    parent: int | None = None
    parent_label = ""
    new: list[str] = []
    virtual = False
    if path and not find(db, path[0], None):
        # V8.1: the same school subject under another name ("Religion" ↔ "Theologie") — fixed table, never similarity
        fam = NZ.subject_family(path[0])
        same = next((r["name"] for r in children(db, None) if fam and NZ.subject_family(r["name"]) == fam), None)
        if same:
            path = [same] + path[1:]
    if path and parent is None and not find(db, path[0], None):
        # "Stochastik › …" given as a subject although Stochastik already exists as an area (Mathematik › Stochastik):
        # continue inside that area instead of creating a second, top-level "Stochastik"
        for r in db.q("SELECT id, name, parent_id FROM subjects WHERE parent_id IN (SELECT id FROM subjects WHERE parent_id IS NULL)"):
            if variants(path[0]) & variants(r["name"]):
                parent, parent_label = r["id"], label(db, r["id"])
                path = path[1:]
                break
    for name in path:
        sid = None if virtual else find(db, name, parent)
        if sid is None and parent is not None or (sid is None and virtual):
            # V8.1: deterministic match against existing siblings and against siblings this preview already plans
            # ("… von Metallen" reuses the general folder, "Metallische Bindung und X/Y" share their core phrase)
            planned = (plan or {}).get("children", {}).get(parent_label, []) if dry else []
            existing = [] if virtual else [c["name"] for c in children(db, parent)]
            hit, why = NZ.sibling_match(name, existing + [x for x in planned if x not in existing])
            if hit:
                if hit in existing:
                    sid = next(c["id"] for c in children(db, parent) if c["name"] == hit)
                    if not dry:
                        add_alias(db, name, sid, "auto")
                else:
                    name = hit                         # planned sibling: count the document there
                if plan is not None:
                    plan.setdefault("matched", []).append({"name": path, "into": hit, "why": why})
        if sid is None and not virtual and parent is not None:
            # subjects (top level) are never merged by the model: "Physik" is not "Mathematik", however similar the
            # names look to an embedding; below that, one strict yes/no question per close sibling
            sibs = children(db, parent)
            if sibs and llm is not None:
                names = [s["name"] for s in sibs]
                m = await _embed_names(llm, [f"{parent_label or 'Fächer'}: {x}" for x in [name] + names])
                if m is not None:
                    sims = m[1:] @ m[0]
                    close = [names[i] for i in np.argsort(-sims) if sims[i] >= SIBLING_ASK
                             and not NZ.contrast(name, names[i])][:4]          # elastisch ≠ plastisch: never asked
                    if close:
                        same = await ask_same(llm, parent_label or "Fächer", name, close)
                        if same:
                            sid = next(s["id"] for s in sibs if s["name"] == same)
                            if not dry:
                                add_alias(db, name, sid, "auto")
        full = (parent_label + " › " if parent_label else "") + name
        if sid is None:
            if dry:
                if plan is not None:
                    kids = plan.setdefault("children", {}).setdefault(parent_label, [])
                    if name not in kids:
                        kids.append(name)
                    plan.setdefault("new", {})
                    if full not in plan["new"]:
                        plan["new"][full] = 0
                    plan["new"][full] += 1
                new.append(full)
                virtual = True
                parent_label = full
                continue
            sid = create(db, name, parent, origin)
            new.append(full)
        parent, parent_label = sid, full
    return (None if virtual else parent), new


def path_of(db: Database, sid: int | None) -> list[str]:
    out = []
    seen = set()
    while sid and sid not in seen:
        seen.add(sid)
        r = db.one("SELECT name, parent_id FROM subjects WHERE id=?", (sid,))
        if not r:
            break
        out.append(r["name"])
        sid = r["parent_id"]
    return out[::-1]


def label(db: Database, sid: int | None) -> str:
    return " › ".join(path_of(db, sid))


def descendants(db: Database, sid: int) -> list[int]:
    return [r["id"] for r in db.q("WITH RECURSIVE d(id) AS (SELECT ? UNION SELECT s.id FROM subjects s JOIN d ON s.parent_id=d.id) "
                                  "SELECT id FROM d", (sid,))]


def tree(db: Database) -> list[dict]:
    """Any depth. `notes`: documents filed directly here; `total`: distinct documents here or below (a document with
    several topics counts once per category, never twice in the same subtree)."""
    rows = db.q("SELECT id, name, parent_id, origin FROM subjects ORDER BY name COLLATE NOCASE")
    assigned: dict[int, set[int]] = {}
    for r in db.q("SELECT note_id, subject_id FROM note_subjects ns JOIN notes n ON n.id=ns.note_id "
                  "WHERE ns.state IN ('auto','user') AND coalesce(n.status,'') NOT IN ('merged','version')"):
        assigned.setdefault(r["subject_id"], set()).add(r["note_id"])
    by_parent: dict[int | None, list[dict]] = {}
    for r in rows:
        by_parent.setdefault(r["parent_id"], []).append(dict(r))

    def build(pid):
        out = []
        for r in by_parent.get(pid, []):
            kids = build(r["id"])
            own = assigned.get(r["id"], set())
            allids = set(own)
            for k in kids:
                allids |= k.pop("_ids")
            r.update(children=[k for k in kids if k["total"] > 0], notes=len(own), total=len(allids), _ids=allids)
            out.append(r)
        return out
    top = build(None)
    for t in top:
        t.pop("_ids", None)
    return [t for t in top if t["total"] > 0]


# ---------------------------------------------------------------------------- snapshots and rollback
NOTE_FIELDS = ["subject", "genre", "class_confidence", "classification", "analysed_hash", "analysed_at", "duplicate_of",
               "status", "hw_doc_id", "doc_type", "source_format", "source_path", "recognition_status"]


def snapshot(db: Database, label_: str, body_notes: list[int] | None = None) -> int:
    data = {
        "subjects": db.q("SELECT id, name, parent_id, key, origin, created_at FROM subjects ORDER BY id"),
        "note_subjects": db.q("SELECT * FROM note_subjects"),
        "aliases": db.q("SELECT * FROM subject_aliases"),
        "links": db.q("SELECT * FROM note_links"),
        "notes": db.q(f"SELECT id, {', '.join(NOTE_FIELDS)} FROM notes"),
        "bodies": db.q(f"SELECT id, body, document FROM notes WHERE id IN ({','.join('?' * len(body_notes))})", body_notes)
                  if body_notes else [],
        "hw_note_ids": db.q("SELECT id, note_id FROM hw_documents"),
        # V8.1 version groups: which readings were folded under a canonical entry
        "doc_groups": db.q("SELECT id, state, canonical_note_id FROM doc_groups"),
        "versions": [r["id"] for r in db.q("SELECT id FROM notes WHERE status='version'")],
        # V8.2: an undone approval must not keep its tags or keep teaching the classifier (learning examples)
        "note_tags": [[r["note_id"], r["tag_id"]] for r in db.q("SELECT note_id, tag_id FROM note_tags")],
        "feedback_max": db.scalar("SELECT coalesce(max(id), 0) FROM org_feedback"),
    }
    return db.exec("INSERT INTO org_snapshots(label, data, created_at) VALUES(?,?,?)", (label_, jdumps(data), now_iso()))


def snapshots(db: Database) -> list[dict]:
    return db.q("SELECT id, label, created_at, length(data) AS size FROM org_snapshots ORDER BY id DESC LIMIT 30")


def rollback(db: Database, snap_id: int) -> dict:
    """Restore the organisation exactly as in the snapshot. Documents are never deleted; documents created after the
    snapshot lose their (later) assignment and are marked for re-analysis."""
    row = db.one("SELECT data, label FROM org_snapshots WHERE id=?", (snap_id,))
    if not row:
        raise LookupError("snapshot not found")
    d = jloads(row["data"], {})
    snapshot(db, f"vor Rückgängig von #{snap_id}")
    known = {n["id"] for n in d["notes"]}
    with db.tx() as c:
        c.execute("PRAGMA defer_foreign_keys = ON")
        c.execute("DELETE FROM note_links")
        c.execute("DELETE FROM note_subjects")
        c.execute("DELETE FROM subject_aliases")
        c.execute("DELETE FROM subjects")
        for s in d["subjects"]:
            c.execute("INSERT INTO subjects(id, name, parent_id, key, origin, created_at) VALUES(?,?,?,?,?,?)",
                      (s["id"], s["name"], s["parent_id"], s["key"], s["origin"], s["created_at"]))
        existing = {r[0] for r in c.execute("SELECT id FROM notes")}
        for r in d["note_subjects"]:
            if r["note_id"] in existing:
                cols = list(r)
                c.execute(f"INSERT OR IGNORE INTO note_subjects({','.join(cols)}) VALUES({','.join('?' * len(cols))})", list(r.values()))
        for r in d["aliases"]:
            c.execute("INSERT OR IGNORE INTO subject_aliases(key, subject_id, origin, created_at) VALUES(?,?,?,?)",
                      (r["key"], r["subject_id"], r["origin"], r["created_at"]))
        for r in d["links"]:
            if r["a"] in existing and r["b"] in existing:
                cols = list(r)
                c.execute(f"INSERT OR IGNORE INTO note_links({','.join(cols)}) VALUES({','.join('?' * len(cols))})", list(r.values()))
        for n in d["notes"]:
            if n["id"] in existing:
                c.execute(f"UPDATE notes SET {', '.join(f + '=?' for f in NOTE_FIELDS)} WHERE id=?",
                          [n[f] for f in NOTE_FIELDS] + [n["id"]])
        for b in d.get("bodies") or []:
            if b["id"] in existing:
                c.execute("UPDATE notes SET body=?, document=? WHERE id=?", (b["body"], b["document"], b["id"]))
        for h in d.get("hw_note_ids") or []:
            c.execute("UPDATE hw_documents SET note_id=? WHERE id=?", (h["note_id"], h["id"]))
        if "versions" in d:                       # restore folded readings exactly (status before folding is kept)
            for g in d.get("doc_groups") or []:
                c.execute("UPDATE doc_groups SET state=?, canonical_note_id=? WHERE id=?", (g["state"], g["canonical_note_id"], g["id"]))
            was = set(d["versions"])
            for (vid,) in c.execute("SELECT id FROM notes WHERE status='version'").fetchall():
                if vid not in was:
                    prior = c.execute("SELECT prior_status FROM doc_group_members WHERE note_id=? AND prior_status IS NOT NULL",
                                      (vid,)).fetchone()
                    c.execute("UPDATE notes SET status=?, duplicate_of=NULL WHERE id=?", (prior[0] if prior else "ready", vid))
            for vid in was:
                c.execute("UPDATE notes SET status='version' WHERE id=? AND coalesce(status,'') != 'version'", (vid,))
        if "note_tags" in d:                      # tags added after the restore point go; earlier ones stay
            had = {tuple(x) for x in d["note_tags"]}
            for nid_, tid in c.execute("SELECT note_id, tag_id FROM note_tags").fetchall():
                if (nid_, tid) not in had and nid_ in known:
                    c.execute("DELETE FROM note_tags WHERE note_id=? AND tag_id=?", (nid_, tid))
        if "feedback_max" in d:                   # decisions after the restore point are undone: no longer examples
            c.execute("DELETE FROM org_feedback WHERE id > ?", (d["feedback_max"],))
        later = [i for i in existing if i not in known]
        for i in later:
            c.execute("UPDATE notes SET analysed_hash=NULL WHERE id=?", (i,))
    db.exec("INSERT INTO org_log(note_id, kind, data, created_at) VALUES(NULL,'category',?,?)",
            (jdumps({"rollback": snap_id, "label": row["label"]}), now_iso()))
    return {"restored": snap_id, "label": row["label"], "documents_after_snapshot": len(later)}


# ---------------------------------------------------------------------------- user operations (with feedback + snapshot)
def _feedback(db: Database, action: str, before, after, note_id: int | None = None) -> None:
    db.exec("INSERT INTO org_feedback(note_id, action, before, after, created_at) VALUES(?,?,?,?,?)",
            (note_id, action, jdumps(before), jdumps(after), now_iso()))


def rename(db: Database, sid: int, new_name: str) -> dict:
    old = db.one("SELECT name, parent_id FROM subjects WHERE id=?", (sid,))
    if not old:
        raise LookupError("category not found")
    new_name = clean_name(new_name)
    if not new_name:
        raise ValueError("Name fehlt")
    clash = find(db, new_name, old["parent_id"])
    if clash and clash != sid:
        raise ValueError(f"„{new_name}“ gibt es hier schon – zusammenführen statt umbenennen.")
    snapshot(db, f"vor Umbenennen: {old['name']} → {new_name}")
    add_alias(db, old["name"], sid, "rename")          # the old name keeps pointing here
    db.exec("UPDATE subjects SET name=?, key=?, origin='user' WHERE id=?", (new_name, key(new_name), sid))
    _feedback(db, "rename", {"id": sid, "name": old["name"]}, {"name": new_name})
    return {"id": sid, "name": new_name}


def merge(db: Database, source: int, target: int) -> dict:
    """Everything filed under `source` (and its subtopics) moves to `target`; the source name becomes an alias of the
    target so it is never created again."""
    if source == target:
        raise ValueError("gleiche Kategorie")
    s = db.one("SELECT id, name, parent_id FROM subjects WHERE id=?", (source,))
    t = db.one("SELECT id, name FROM subjects WHERE id=?", (target,))
    if not s or not t:
        raise LookupError("category not found")
    if target in descendants(db, source):
        raise ValueError("Eine Kategorie kann nicht in ihre eigene Unterkategorie zusammengeführt werden.")
    snap = snapshot(db, f"vor Zusammenführen: {label(db, source)} → {label(db, target)}")
    before = {"source": label(db, source), "target": label(db, target)}
    with db.tx() as c:
        # subtopics of the source: re-parent (or fold into a same-named subtopic of the target)
        for ch in c.execute("SELECT id, name FROM subjects WHERE parent_id=?", (source,)).fetchall():
            twin = c.execute("SELECT id FROM subjects WHERE parent_id=? AND key=?", (target, key(ch[1]))).fetchone()
            if twin:
                _move_assignments(c, ch[0], twin[0])
                c.execute("UPDATE subjects SET parent_id=? WHERE parent_id=?", (twin[0], ch[0]))
                c.execute("UPDATE subject_aliases SET subject_id=? WHERE subject_id=?", (twin[0], ch[0]))
                c.execute("INSERT OR REPLACE INTO subject_aliases(key, subject_id, origin, created_at) VALUES(?,?,?,?)",
                          (key(ch[1]), twin[0], "merge", now_iso()))
                c.execute("DELETE FROM subjects WHERE id=?", (ch[0],))
            else:
                c.execute("UPDATE subjects SET parent_id=? WHERE id=?", (target, ch[0]))
        _move_assignments(c, source, target)
        c.execute("UPDATE subject_aliases SET subject_id=? WHERE subject_id=?", (target, source))
        c.execute("INSERT OR REPLACE INTO subject_aliases(key, subject_id, origin, created_at) VALUES(?,?,?,?)",
                  (key(s["name"]), target, "merge", now_iso()))
        c.execute("DELETE FROM subjects WHERE id=?", (source,))
    _feedback(db, "merge", before, {"target": target})
    return {"merged": source, "into": target, "snapshot": snap}


def _move_assignments(c, src: int, dst: int) -> None:
    for r in c.execute("SELECT note_id, role, confidence, state, reason, created_at, pages, evidence FROM note_subjects "
                       "WHERE subject_id=?", (src,)).fetchall():
        have = c.execute("SELECT role FROM note_subjects WHERE note_id=? AND subject_id=?", (r[0], dst)).fetchone()
        if have:
            if r[1] == "primary" and have[0] != "primary":
                c.execute("UPDATE note_subjects SET role='primary', state=? WHERE note_id=? AND subject_id=?", (r[3], r[0], dst))
        else:
            c.execute("INSERT INTO note_subjects(note_id, subject_id, role, confidence, state, reason, created_at, pages, evidence) "
                      "VALUES(?,?,?,?,?,?,?,?,?)", (r[0], dst, *r[1:]))
    c.execute("DELETE FROM note_subjects WHERE subject_id=?", (src,))


def move(db: Database, sid: int, new_parent: int | None) -> dict:
    s = db.one("SELECT name, parent_id FROM subjects WHERE id=?", (sid,))
    if not s:
        raise LookupError("category not found")
    if new_parent is not None and new_parent in descendants(db, sid):
        raise ValueError("Eine Kategorie kann nicht in sich selbst verschoben werden.")
    if find(db, s["name"], new_parent) not in (None, sid):
        raise ValueError(f"Dort gibt es „{s['name']}“ schon – zusammenführen statt verschieben.")
    snapshot(db, f"vor Verschieben: {label(db, sid)}")
    before = label(db, sid)
    db.exec("UPDATE subjects SET parent_id=? WHERE id=?", (new_parent, sid))
    _feedback(db, "move", {"category": before}, {"category": label(db, sid)})
    return {"id": sid, "path": label(db, sid)}


def delete(db: Database, sid: int) -> dict:
    """Delete a category: its documents are NOT deleted — they move up to the parent (or to 'Zu überprüfen' at the top
    level) and the name is remembered as rejected so it is not recreated automatically."""
    s = db.one("SELECT name, parent_id FROM subjects WHERE id=?", (sid,))
    if not s:
        raise LookupError("category not found")
    snap = snapshot(db, f"vor Löschen: {label(db, sid)}")
    before = label(db, sid)
    ids = descendants(db, sid)
    marks = ",".join("?" * len(ids))
    affected = [r["note_id"] for r in db.q(f"SELECT DISTINCT note_id FROM note_subjects WHERE subject_id IN ({marks})", ids)]
    with db.tx() as c:
        if s["parent_id"]:
            for i in ids:
                _move_assignments(c, i, s["parent_id"])
        c.execute(f"DELETE FROM note_subjects WHERE subject_id IN ({marks})", ids)
        c.execute("DELETE FROM subjects WHERE id=?", (sid,))
    rejected = db.get_setting("org.rejected_categories", []) or []
    rejected.append(before)
    db.set_setting("org.rejected_categories", rejected[-200:])
    _feedback(db, "delete", {"category": before}, {"documents": affected})
    return {"deleted": sid, "documents_moved": len(affected), "snapshot": snap}


def merge_candidates(db: Database, sims: dict[tuple[int, int], float] | None = None) -> list[dict]:
    """Sibling categories that look like the same topic: deterministic variant match, or (if given) name similarity
    ≥ MERGE_HINT. Only proposals — never applied without the user."""
    out = []
    by_parent: dict = {}
    for r in db.q("SELECT id, name, parent_id FROM subjects"):
        by_parent.setdefault(r["parent_id"], []).append(r)
    for sibs in by_parent.values():
        for i, a in enumerate(sibs):
            for b in sibs[i + 1:]:
                why = None
                if NZ.contrast(a["name"], b["name"]):
                    continue                          # different concepts by construction (elastisch / plastisch)
                ka, kb = key(a["name"]), key(b["name"])
                if variants(a["name"]) & variants(b["name"]):
                    why = "gleiche Schreibweise (Variante)"
                elif len(min(ka, kb, key=len)) >= 5 and (re.search(r"\b" + re.escape(ka) + r"\b", kb) or re.search(r"\b" + re.escape(kb) + r"\b", ka)):
                    why = "ein Name ist im anderen enthalten"
                elif sims and sims.get((a["id"], b["id"]), 0) >= MERGE_HINT:
                    why = f"sehr ähnlicher Name ({sims[(a['id'], b['id'])]:.2f})"
                if why:
                    out.append({"a": a["id"], "b": b["id"], "a_label": label(db, a["id"]), "b_label": label(db, b["id"]), "why": why})
    return out
