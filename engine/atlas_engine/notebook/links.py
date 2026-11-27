"""V8: relationships between documents — only with evidence that is stored with the link and shown to the user.

A broad shared subject is never enough. Kinds and their evidence:
  same_concept      both documents treat the same concept, each with a quoted passage (knowledge-graph evidence)
  theory_exercises  same specific topic (Gebiet or Thema), one explains/defines (explanation, theory, summary, formula
                    sheet), the other practises it (exercises, solution)
  summary_of        a summary and a longer document of the same specific topic with clearly similar content
  continuation      same topic and a title sequence (VL 3 → VL 4, Teil 1 → Teil 2, Blatt 5 → 6), or the next dated
                    handwritten note of the same Thema
  shared_formula    the same non-trivial formula occurs in both
  prerequisite      a concept of one is a curriculum prerequisite of a concept of the other (both quoted in their documents)
  similar_content   very similar content overall (embedding ≥ 0.85) without being a duplicate
"""
from __future__ import annotations

import re
from datetime import date

from ..db import Database, jdumps, jloads, now_iso
from . import content as C
from . import taxonomy as T

THEORY = {"explanation", "theory", "summary", "formulas"}
PRACTICE = {"exercises", "solution"}
SIMILAR = 0.85
SUMMARY_SIM = 0.70
LABEL = {"same_concept": "Gleiches Konzept", "theory_exercises": "Theorie / Übungen", "summary_of": "Zusammenfassung",
         "continuation": "Fortsetzung", "shared_formula": "Gemeinsame Formel", "prerequisite": "Voraussetzung",
         "similar_content": "Ähnlicher Inhalt"}

_SEQ = re.compile(r"^(.*?)(?:\b(vl|vorlesung|lecture|teil|part|kapitel|chapter|blatt|übung|uebung|sheet|woche|week|lektion|einheit)\b\.?\s*)(\d{1,3})\b",
                  re.I)
_DATE = re.compile(r"(\d{1,2})[-._](\d{1,2})[-._](\d{2,4})")


def _norm_formula(f: str) -> str:
    f = re.sub(r"\\(left|right|,|;|!|quad|qquad)", "", f)
    f = re.sub(r"\\(mathrm|text|operatorname)\{([^{}]*)\}", r"\2", f)
    return re.sub(r"\s+", "", f)


def _good_formula(f: str) -> bool:
    return len(f) >= 8 and bool(re.search(r"[=<>]|\\(int|sum|frac|lim)", f)) and bool(re.search(r"[A-Za-z]", f))


def _seq(title: str) -> tuple[str, int] | None:
    m = _SEQ.search(title or "")
    if not m:
        return None
    return (re.sub(r"\W+", " ", (m.group(1) + " " + m.group(2)).lower()).strip(), int(m.group(3)))


def _date(title: str) -> date | None:
    m = _DATE.search(title or "")
    if not m:
        return None
    d, mo, y = (int(x) for x in m.groups())
    y = y + 2000 if y < 100 else y
    try:
        return date(y, mo, d)
    except ValueError:
        return None


_CACHE: dict[tuple, dict] = {}


def _profile(db: Database, nid: int) -> dict:
    """Cached per (content analysis, genre, assignments, concept links): unchanged documents are not re-read."""
    k = db.one("SELECT analysed_hash, genre, title, (SELECT group_concat(subject_id || role || state) FROM note_subjects WHERE note_id=?) AS s, "
               "(SELECT count(*) || '-' || coalesce(max(concept_id),0) FROM note_concepts WHERE note_id=?) AS c, "
               "(SELECT count(*) FROM chunks WHERE note_id=?) AS ch FROM notes WHERE id=?", (nid, nid, nid, nid))
    key = (db.path, nid, *(k.values() if k else ()))
    if key in _CACHE:
        return _CACHE[key]
    if len(_CACHE) > 20000:
        _CACHE.clear()
    p = _build_profile(db, nid)
    _CACHE[key] = p
    return p


def _build_profile(db: Database, nid: int) -> dict:
    from .organize import note_vector
    n = db.one("SELECT id, title, genre, doc_type, created_at FROM notes WHERE id=?", (nid,))
    subs = db.q("SELECT subject_id, role FROM note_subjects WHERE note_id=? AND state IN ('auto','user') AND role IN ('primary','topic')", (nid,))
    specific = {s["subject_id"] for s in subs if len(T.path_of(db, s["subject_id"])) >= 2}
    tops = set()
    for s in subs:
        p = T.path_of(db, s["subject_id"])
        if p:
            tops.add(T.find(db, p[0], None))
    themas = {s["subject_id"] for s in subs if len(T.path_of(db, s["subject_id"])) >= 3}
    concepts = {r["concept_id"]: (r["name"], r["evidence"]) for r in db.q(
        "SELECT nc.concept_id, c.name, nc.evidence FROM note_concepts nc JOIN concepts c ON c.id=nc.concept_id "
        "WHERE nc.note_id=? AND nc.evidence IS NOT NULL", (nid,))}
    forms = {}
    for f in C.formulas(C.full_text(C.segments(db, nid))):
        nf = _norm_formula(f)
        if _good_formula(nf):
            forms.setdefault(nf, f)
    return {**n, "specific": specific, "themas": themas, "subjects": tops - {None}, "concepts": concepts, "formulas": forms,
            "vector": note_vector(db, nid), "seq": _seq(n["title"]), "date": _date(n["title"])}


def _pairs(db: Database, a: dict, b: dict) -> list[tuple[int, int, str, dict, float]]:
    out = []
    shared = sorted(set(a["concepts"]) & set(b["concepts"]))
    if shared:
        ev = [{"concept": a["concepts"][c][0], "a": a["concepts"][c][1], "b": b["concepts"][c][1]} for c in shared[:4]]
        out.append((a["id"], b["id"], "same_concept", {"concepts": ev}, float(len(shared))))
    topics = a["specific"] & b["specific"]
    if topics:
        tl = [T.label(db, t) for t in topics][:2]
        ga, gb = a["genre"], b["genre"]
        if ga in THEORY and gb in PRACTICE:
            out.append((a["id"], b["id"], "theory_exercises", {"topic": tl, "genres": [ga, gb]}, 1.0))
        elif gb in THEORY and ga in PRACTICE:
            out.append((b["id"], a["id"], "theory_exercises", {"topic": tl, "genres": [gb, ga]}, 1.0))
        sim = float(a["vector"] @ b["vector"]) if a["vector"] is not None and b["vector"] is not None else None
        for x, y in ((a, b), (b, a)):
            if x["genre"] == "summary" and y["genre"] != "summary" and (
                    (sim is not None and sim >= SUMMARY_SIM) or len(shared) >= 2):
                out.append((x["id"], y["id"], "summary_of", {"topic": tl, "similarity": round(sim, 3) if sim is not None else None,
                                                             "shared_concepts": len(shared)}, sim or 0.0))

    # a numbered sequence in the titles (VL 3 → VL 4, Teil 1 → Teil 2) within the same subject continues the topic
    if a["seq"] and b["seq"] and a["seq"][0] == b["seq"][0] and abs(a["seq"][1] - b["seq"][1]) == 1 and a["subjects"] & b["subjects"]:
        first, second = (a, b) if a["seq"][1] < b["seq"][1] else (b, a)
        out.append((first["id"], second["id"], "continuation",
                    {"topic": [T.label(db, t) for t in (a["subjects"] & b["subjects"])][:1], "sequence": [first["title"], second["title"]]}, 1.0))
    forms = sorted(set(a["formulas"]) & set(b["formulas"]))
    if forms:
        out.append((a["id"], b["id"], "shared_formula", {"formulas": [a["formulas"][f] for f in forms[:3]]}, float(len(forms))))
    if a["concepts"] and b["concepts"]:
        ca, cb = list(a["concepts"]), list(b["concepts"])
        for src, dst, x, y in ((ca, cb, a, b), (cb, ca, b, a)):
            marks1, marks2 = ",".join("?" * len(src)), ",".join("?" * len(dst))
            e = db.one(f"SELECT src, dst FROM concept_edges WHERE relation='prerequisite' AND src IN ({marks1}) AND dst IN ({marks2}) LIMIT 1",
                       (*src, *dst))
            if e:
                out.append((x["id"], y["id"], "prerequisite", {"concept": x["concepts"][e["src"]][0], "for": y["concepts"][e["dst"]][0],
                                                               "a": x["concepts"][e["src"]][1], "b": y["concepts"][e["dst"]][1]}, 1.0))
    if a["vector"] is not None and b["vector"] is not None:
        s = float(a["vector"] @ b["vector"])
        if SIMILAR <= s < 0.97:
            out.append((a["id"], b["id"], "similar_content", {"similarity": round(s, 3)}, s))
    return out


def _dated_continuations(db: Database, profiles: list[dict]) -> list[tuple[int, int, str, dict, float]]:
    """Handwritten notes with a date in the title: the next dated note of the same Thema continues it."""
    out = []
    by_thema: dict[int, list[dict]] = {}
    for p in profiles:
        if p["date"] and p["doc_type"] == "handwritten":
            for t in p["themas"]:
                by_thema.setdefault(t, []).append(p)
    for t, ps in by_thema.items():
        ps = sorted(ps, key=lambda p: p["date"])
        for x, y in zip(ps, ps[1:]):
            if 0 < (y["date"] - x["date"]).days <= 21:
                out.append((x["id"], y["id"], "continuation", {"topic": [T.label(db, t)], "dates": [str(x["date"]), str(y["date"])]}, 1.0))
    return out


def compute(db: Database, note_id: int) -> list[dict]:
    """Recompute the automatic links of one document against all others (user links are kept)."""
    if not db.one("SELECT id FROM notes WHERE id=?", (note_id,)):
        return []
    me = _profile(db, note_id)
    others = [r["id"] for r in db.q("SELECT id FROM notes WHERE id != ? AND coalesce(status,'') NOT IN ('merged','version') "
                                     "AND (duplicate_of IS NULL OR duplicate_of != ?)", (note_id, note_id))]
    found = []
    profiles = [me]
    for oid in others:
        o = _profile(db, oid)
        profiles.append(o)
        if db.scalar("SELECT duplicate_of FROM notes WHERE id=?", (note_id,)) == oid:
            continue
        found += _pairs(db, me, o)
    found += [x for x in _dated_continuations(db, profiles) if note_id in (x[0], x[1])]
    with db.tx() as c:
        c.execute("DELETE FROM note_links WHERE origin='auto' AND (a=? OR b=?)", (note_id, note_id))
        for a, b, kind, ev, score in found:
            c.execute("INSERT OR REPLACE INTO note_links(a, b, kind, evidence, score, origin, created_at) VALUES(?,?,?,?,?,?,?)",
                      (a, b, kind, jdumps(ev), score, "auto", now_iso()))
    return [{"a": a, "b": b, "kind": k} for a, b, k, _, _ in found]


def for_note(db: Database, note_id: int) -> list[dict]:
    rows = db.q("SELECT l.a, l.b, l.kind, l.evidence, l.score, n.title, n.genre, n.doc_type FROM note_links l "
                "JOIN notes n ON n.id = CASE WHEN l.a=? THEN l.b ELSE l.a END WHERE (l.a=? OR l.b=?) "
                "AND coalesce(n.status,'') NOT IN ('merged','version')", (note_id, note_id, note_id))
    out: dict[int, dict] = {}
    order = list(LABEL)
    for r in rows:
        other = r["b"] if r["a"] == note_id else r["a"]
        ev = jloads(r["evidence"], {}) or {}
        e = out.setdefault(other, {"note_id": other, "title": r["title"], "genre": r["genre"], "doc_type": r["doc_type"],
                                   "links": [], "reasons": []})
        e["links"].append({"kind": r["kind"], "label": _directed_label(r["kind"], r["a"] == note_id), "evidence": ev})
        e["reasons"].append(_reason(r["kind"], r["a"] == note_id, ev))
    res = list(out.values())
    for e in res:
        e["links"].sort(key=lambda x: order.index(x["kind"]))
    res.sort(key=lambda e: (order.index(e["links"][0]["kind"]), -len(e["links"])))
    return res


def _directed_label(kind: str, me_first: bool) -> str:
    if kind == "theory_exercises":
        return "Übungen dazu" if me_first else "Theorie dazu"
    if kind == "summary_of":
        return "Ausführliche Fassung" if me_first else "Zusammenfassung davon"
    if kind == "continuation":
        return "Fortsetzung" if me_first else "Vorheriger Teil"
    if kind == "prerequisite":
        return "Baut darauf auf" if me_first else "Voraussetzung"
    return LABEL.get(kind, kind)


def _reason(kind: str, me_first: bool, ev: dict) -> str:
    if kind == "same_concept":
        return "gleiches Konzept: " + ", ".join(c["concept"] for c in ev.get("concepts", []))
    if kind == "theory_exercises":
        return ("Übungen" if me_first else "Theorie") + " zu " + ", ".join(ev.get("topic", []))
    if kind == "summary_of":
        return ("ausführlichere Fassung" if me_first else "Zusammenfassung") + " zu " + ", ".join(ev.get("topic", []))
    if kind == "continuation":
        return ("Fortsetzung" if me_first else "vorheriger Teil") + (": " + " → ".join(ev["sequence"]) if ev.get("sequence") else
                                                                     (": " + " → ".join(ev["dates"]) if ev.get("dates") else ""))
    if kind == "shared_formula":
        return "gemeinsame Formel: $" + ev.get("formulas", [""])[0] + "$"
    if kind == "prerequisite":
        return f"{ev.get('concept')} ist Voraussetzung für {ev.get('for')}"
    if kind == "similar_content":
        return f"sehr ähnlicher Inhalt ({ev.get('similarity', 0):.2f})".replace(".", ",")
    return kind
