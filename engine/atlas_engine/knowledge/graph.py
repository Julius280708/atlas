"""Knowledge graph: subjects, programmes, concepts, notes and resources, and how they connect.

Edges come from real structure (a programme contains concepts, a note covers
concepts, a resource teaches a concept, curricula state prerequisites) plus
interdisciplinary bridges found by the local model between programmes — those
are labelled as model-suggested links.
"""
from __future__ import annotations

from ..db import Database, jloads, now_iso
from ..textutil import clip
from . import concepts as C
from . import mastery as M

BRIDGE_SCHEMA = {
    "type": "object",
    "properties": {"links": {"type": "array", "maxItems": 8, "items": {"type": "object", "properties": {
        "a": {"type": "string"}, "b": {"type": "string"}, "relation": {"type": "string"}},
        "required": ["a", "b", "relation"]}}},
    "required": ["links"],
}


def build(db: Database, include: set[str] | None = None) -> dict:
    include = include or {"subject", "programme", "concept", "note", "resource"}
    nodes: dict[str, dict] = {}
    edges: list[dict] = []

    def node(nid: str, **kw):
        if nid not in nodes:
            nodes[nid] = {"id": nid, **kw}
        return nodes[nid]

    programmes = db.q("SELECT id, title, subject, category, status FROM programmes WHERE status != 'archived'")
    for p in programmes:
        if "programme" in include:
            node(f"p{p['id']}", type="programme", label=p["title"], ref=p["id"], category=p["category"])
        if "subject" in include and p["category"]:
            node(f"s:{p['category']}", type="subject", label=p["category"])
            edges.append({"source": f"s:{p['category']}", "target": f"p{p['id']}", "type": "contains"})
    concepts = db.q("SELECT id, name, subject, programme_id, description FROM concepts")
    cids = [c["id"] for c in concepts]
    mast = M.all_mastery(db, cids)
    note_links = db.q("SELECT note_id, concept_id, evidence FROM note_concepts")
    res_links = db.q("SELECT resource_id, concept_id FROM resource_concepts")
    linked_concepts = {c for _, c in [(x["note_id"], x["concept_id"]) for x in note_links]} | {x["concept_id"] for x in res_links}
    if "concept" in include:
        for c in concepts:
            if not c["programme_id"] and c["id"] not in linked_concepts and c["id"] not in mast:
                continue      # orphan concepts add noise
            m = mast.get(c["id"], {"level": "unassessed"})
            node(f"c{c['id']}", type="concept", label=c["name"], ref=c["id"], level=m["level"], score=m.get("score"),
                 description=clip(c["description"] or "", 200))
            if c["programme_id"] and "programme" in include:
                edges.append({"source": f"p{c['programme_id']}", "target": f"c{c['id']}", "type": "contains"})
        for e in db.q("SELECT src, dst, relation, weight FROM concept_edges"):
            if f"c{e['src']}" in nodes and f"c{e['dst']}" in nodes:
                edges.append({"source": f"c{e['src']}", "target": f"c{e['dst']}", "type": e["relation"], "weight": e["weight"]})
    if "note" in include:
        for n in db.q("SELECT id, title FROM notes"):
            node(f"n{n['id']}", type="note", label=n["title"], ref=n["id"])
        for x in note_links:
            if f"c{x['concept_id']}" in nodes:
                edges.append({"source": f"n{x['note_id']}", "target": f"c{x['concept_id']}", "type": "covers",
                              "explanation": (f"Die Notiz behandelt den Begriff: „{x['evidence']}“" if x.get("evidence") else None)})
        for n in db.q("SELECT id, programme_id FROM notes WHERE programme_id IS NOT NULL"):
            if f"p{n['programme_id']}" in nodes:
                edges.append({"source": f"p{n['programme_id']}", "target": f"n{n['id']}", "type": "notes"})
    if "resource" in include:
        rids = {x["resource_id"] for x in res_links}
        if rids:
            marks = ",".join("?" * len(rids))
            for r in db.q(f"SELECT id, kind, title FROM resources WHERE id IN ({marks})", list(rids)):
                node(f"r{r['id']}", type=r["kind"] if r["kind"] in ("book", "paper", "course") else ("lecture" if r["kind"] in ("video", "playlist", "lecture") else "resource"),
                     label=r["title"], ref=r["id"])
            for x in res_links:
                if f"c{x['concept_id']}" in nodes:
                    edges.append({"source": f"r{x['resource_id']}", "target": f"c{x['concept_id']}", "type": "teaches"})
    # degree for sizing
    deg: dict[str, int] = {}
    for e in edges:
        deg[e["source"]] = deg.get(e["source"], 0) + 1
        deg[e["target"]] = deg.get(e["target"], 0) + 1
    for n in nodes.values():
        n["degree"] = deg.get(n["id"], 0)
    bridges = [e for e in edges if e["type"] not in ("contains", "covers", "teaches", "notes", "related", "prerequisite")]
    return {"nodes": list(nodes.values()), "edges": edges,
            "stats": {"concepts": sum(1 for n in nodes.values() if n["type"] == "concept"),
                      "programmes": len(programmes), "bridges": len(bridges)}}


async def find_bridges(db: Database, llm, progress=None) -> dict:
    """Ask the model for concept-level connections between different programmes (e.g. linear algebra ↔ quantum mechanics)."""
    progs = db.q("SELECT id, title FROM programmes WHERE status != 'archived'")
    added = 0
    pairs = [(a, b) for i, a in enumerate(progs) for b in progs[i + 1:]]
    for k, (a, b) in enumerate(pairs[:10]):
        if progress:
            progress(k / max(1, len(pairs)), f"Verbinde {a['title']} und {b['title']}")
        ca = [r["name"] for r in db.q("SELECT name FROM concepts WHERE programme_id=? LIMIT 40", (a["id"],))]
        cb = [r["name"] for r in db.q("SELECT name FROM concepts WHERE programme_id=? LIMIT 40", (b["id"],))]
        if not ca or not cb:
            continue
        out = await llm.chat_json("tutor", [
            {"role": "system", "content": "Identify genuine, substantive intellectual connections between concepts of two "
             "subjects (shared mathematics, one is applied in the other, historical influence, same principle). Use the "
             "exact concept names given. relation: a short verb phrase (e.g. 'provides the mathematics for'). Return no "
             "links rather than weak ones."},
            {"role": "user", "content": f"Subject A: {a['title']}\nConcepts A: {', '.join(ca)}\n\n"
             f"Subject B: {b['title']}\nConcepts B: {', '.join(cb)}"},
        ], BRIDGE_SCHEMA, priority="low")
        for l in out.get("links", []):
            x, y = C.find(db, l["a"]), C.find(db, l["b"])
            if x and y and x["id"] != y["id"]:
                C.link(db, x["id"], y["id"], (l["relation"] or "related")[:60], 0.8)
                added += 1
    db.set_setting("graph.bridges_at", now_iso())
    return {"links": added}
