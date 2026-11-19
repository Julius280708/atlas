"""Curriculum engine: natural-language request → structured, adaptive programme.

Generation is progressive: the outline (programme + module titles) is written
first so the app can show it within ~30 s; each module's detail is generated
afterwards and appears as it completes. Resources are NOT invented here — the
model only describes what to read about; verified books, lectures and courses
are attached by the resource engine.
"""
from __future__ import annotations

import re

from datetime import datetime, timedelta, timezone

from ..db import Database, jdumps, jloads, now_iso
from ..knowledge import concepts as C
from ..textutil import LANG_NAME, detect_language

CATEGORIES = [
    "Physics", "Mathematics", "Computer Science", "Artificial Intelligence", "Economics", "Politics",
    "History", "Philosophy", "Psychology", "Biology", "Chemistry", "Engineering", "Geography",
    "Astronomy", "Law", "Technology", "Literature",
]
DEPTHS = ["foundation", "intermediate", "advanced"]

INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {"type": "string", "enum": ["learn_subject", "discover", "question"]},
        "subject": {"type": "string"},
        "category": {"type": "string", "enum": CATEGORIES},
        "depth": {"type": "string", "enum": DEPTHS},
        "focus": {"type": "string"},
    },
    "required": ["intent", "subject", "category", "depth"],
}

OUTLINE_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "subject": {"type": "string"},
        "category": {"type": "string", "enum": CATEGORIES},
        "summary": {"type": "string"},
        "modules": {
            "type": "array",
            "minItems": 4,
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "depth": {"type": "string", "enum": DEPTHS},
                    "estimated_hours": {"type": "number"},
                },
                "required": ["title", "summary", "depth", "estimated_hours"],
            },
        },
    },
    "required": ["title", "subject", "category", "summary", "modules"],
}

MODULE_SCHEMA = {
    "type": "object",
    "properties": {
        "objectives": {"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 5},
        "prerequisites": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        "concepts": {
            "type": "array", "minItems": 3, "maxItems": 6,
            "items": {"type": "object", "properties": {"name": {"type": "string"}, "description": {"type": "string"}},
                      "required": ["name", "description"]},
        },
        "reading": {
            "type": "array", "minItems": 2, "maxItems": 3,
            "items": {"type": "object", "properties": {"topic": {"type": "string"}, "focus": {"type": "string"}},
                      "required": ["topic", "focus"]},
        },
        "exercises": {
            "type": "array", "minItems": 3, "maxItems": 4,
            "items": {"type": "object", "properties": {
                "prompt": {"type": "string"},
                "kind": {"type": "string", "enum": ["conceptual", "calculation", "derivation", "application", "essay", "research"]},
                "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]}},
                "required": ["prompt", "kind", "difficulty"]},
        },
        "applications": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 3},
        "check_questions": {"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 4},
        "estimated_hours": {"type": "number"},
    },
    "required": ["objectives", "prerequisites", "concepts", "reading", "exercises", "applications", "check_questions", "estimated_hours"],
}

DEPTH_GUIDE = {
    "foundation": "Foundation: build intuition and core vocabulary for someone new to the field; 5–7 modules; "
                  "light mathematics introduced gently, but do not water down the ideas.",
    "intermediate": "Intermediate: comparable to a solid first university course; 7–9 modules, progressing from "
                    "foundations to the standard undergraduate toolkit, with real formalism where the field uses it.",
    "advanced": "Advanced: comparable to upper-undergraduate / early graduate study; 8–11 modules, progressing from a "
                "brisk review of foundations to advanced theory and current research directions.",
}

SYSTEM = (
    "You are the curriculum designer of ATLAS, a rigorous personal university. You design programmes "
    "the way an excellent university department would: logically sequenced, prerequisite-aware, aimed at "
    "genuine understanding rather than superficial familiarity. Never invent specific book titles, URLs, "
    "course numbers or lecturer names — resources are researched and verified separately."
)


async def interpret(llm, text: str, db=None) -> dict:
    from ..textutil import content_language
    lang = content_language(db)          # German by default, whatever language the request was typed in
    out = await llm.chat_json("tutor", [
        {"role": "system", "content": "Classify a learner's request for a learning application. "
         "intent=learn_subject when they want to learn/understand a subject or topic; intent=discover when they "
         "want suggestions of what to learn; intent=question when it is a specific factual or conceptual question "
         "best answered directly. subject: the subject as its standard German name, concise (e.g. 'Quantenmechanik'). "
         "depth: foundation unless they signal prior knowledge or ask for advanced/university level. category: the "
         "academic field the subject belongs to (e.g. Quantenmechanik → Physics, Geldpolitik → Economics, Lineare "
         "Algebra → Mathematics, Reformation → History, Neuronale Netze → Artificial Intelligence)."},
        {"role": "user", "content": text},
    ], INTENT_SCHEMA)
    out["language"] = lang
    return out


def create_programme_row(db: Database, goal: str, subject: str, depth: str, language: str, category: str | None = None) -> int:
    ts = now_iso()
    return db.exec(
        "INSERT INTO programmes(title, subject, category, depth, goal, status, language, created_at, updated_at, last_opened_at) "
        "VALUES(?,?,?,?,?,'generating',?,?,?,?)",
        (subject, subject, category, depth, goal, language, ts, ts, ts),
    )


async def generate(db: Database, llm, programme_id: int, progress, outline_hint: str = "", after_outline=None) -> dict:
    """outline_hint: extra instructions for the module design (e.g. resources found by research);
    after_outline(outline, module_rows) -> {module_id: extra text for that module} (async)."""
    p = db.one("SELECT * FROM programmes WHERE id=?", (programme_id,))
    lang_name = LANG_NAME.get(p["language"], "German")
    known = _learner_background(db, exclude=programme_id)
    progress(0.03, "Die Gliederung des Lernprogramms wird entworfen")
    outline = await llm.chat_json("tutor", [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content":
            f"Learner's request: \"{p['goal']}\"\nSubject: {p['subject']}\nTarget depth: {DEPTH_GUIDE[p['depth']]}\n"
            f"{known}\n"
            f"Design the module sequence. The title is the programme's name only (do not include the word ATLAS). Keep module summaries to one sentence. Each module title should be specific (not 'Introduction' alone). "
            f"Mark each module's depth. Give realistic study hours per module (reading, lectures, exercises). "
            f"The summary (2–3 sentences) states what the learner will be able to do at the end. "
            f"Write all text in {lang_name}." + (f"\n\n{outline_hint}" if outline_hint else "")},
    ], OUTLINE_SCHEMA)
    mods = outline["modules"]
    for m in mods:
        m["title"] = _strip_prefix(m["title"])
    with db.tx() as c:
        c.execute("UPDATE programmes SET title=?, subject=?, category=?, summary=?, updated_at=? WHERE id=?",
                  (outline["title"], outline["subject"], p["category"] or outline.get("category"), outline["summary"], now_iso(), programme_id))
        for i, m in enumerate(mods):
            c.execute(
                "INSERT INTO modules(programme_id, position, title, summary, depth, estimated_hours, status) VALUES(?,?,?,?,?,?,?)",
                (programme_id, i + 1, m["title"], m["summary"], m["depth"], m.get("estimated_hours"), "pending"),
            )
    module_rows = db.q("SELECT * FROM modules WHERE programme_id=? ORDER BY position", (programme_id,))
    db.exec("UPDATE programmes SET current_module_id=? WHERE id=?", (module_rows[0]["id"], programme_id))
    module_extra: dict[int, str] = (await after_outline(outline, module_rows)) if after_outline else {}
    covered: list[str] = []
    for i, m in enumerate(module_rows):
        progress(0.1 + 0.8 * i / len(module_rows), f"Modul {i + 1} von {len(module_rows)} wird geschrieben: {m['title']}",
                 step=i, steps=len(module_rows))
        # The first two modules are what the learner starts with; the rest yields to interactive work.
        await generate_module(db, llm, p, outline, m, covered, extra=module_extra.get(m["id"], ""),
                              priority="normal" if i < 2 else "low")
        covered += [c["name"] for c in jloads(db.scalar("SELECT concepts FROM modules WHERE id=?", (m["id"],)), [])]
        if i == 0:
            db.exec("UPDATE programmes SET status='active', updated_at=? WHERE id=?", (now_iso(), programme_id))
    db.exec("UPDATE programmes SET status='active', updated_at=? WHERE id=?", (now_iso(), programme_id))
    await review_all(db, llm, programme_id, progress)
    if db.scalar("SELECT count(*) FROM programmes WHERE status != 'archived'") > 1:
        from ..knowledge.graph import find_bridges

        try:
            await find_bridges(db, llm)
        except Exception:  # noqa: BLE001 - bridges are optional enrichment
            pass
    return {"programme_id": programme_id, "modules": len(module_rows)}


async def review_all(db: Database, llm, programme_id: int, progress) -> None:
    """Check every module against reference sources (background priority; failures are non-fatal)."""
    from .review import review_module

    mods = db.q("SELECT id, position, title FROM modules WHERE programme_id=? AND review IS NULL AND status != 'pending' ORDER BY position", (programme_id,))
    for i, m in enumerate(mods):
        progress(0.9 + 0.1 * i / max(1, len(mods)), f"Modul {m['position']} wird mit Referenzquellen abgeglichen",
                 step=i, steps=len(mods))
        try:
            await review_module(db, llm, m["id"])
        except Exception as e:  # noqa: BLE001
            db.exec("UPDATE modules SET review=? WHERE id=?", (jdumps({"at": now_iso(), "error": str(e), "corrections": [], "sources": []}), m["id"]))


async def generate_module(db: Database, llm, p: dict, outline: dict, m: dict, covered: list[str], extra: str = "",
                          priority: str = "normal") -> None:
    lang_name = LANG_NAME.get(p["language"], "German")
    seq = "\n".join(f"{x['position'] if 'position' in x else i + 1}. {x['title']}" for i, x in enumerate(outline["modules"]))
    detail = await llm.chat_json("tutor", [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content":
            f"Programme: {outline['title']} ({p['depth']} depth)\nModule sequence:\n{seq}\n\n"
            f"Write the detailed plan for module {m['position']}: \"{m['title']}\" — {m['summary']}\n"
            f"Concepts already covered by earlier modules (do not repeat them as concepts; you may list them as prerequisites): "
            f"{', '.join(covered[-40:]) or 'none'}.\n"
            "objectives: precise, assessable learning outcomes (start with a verb such as derive, explain, apply, compare).\n"
            "concepts: the key ideas of this module, each with a one-sentence precise description.\n"
            "reading: what to read about (a topic and what to look for) — NOT book titles.\n"
            "exercises: genuine practice problems or tasks; for quantitative subjects include calculations/derivations "
            "with concrete numbers; use LaTeX ($...$) for mathematics.\n"
            "applications: concrete real-world uses or consequences.\n"
            "check_questions: short comprehension questions that test understanding, not recall of wording.\n"
            "Be concise: every item is one or two sentences; no preamble.\n"
            f"{extra}Write all text in {lang_name}."},
    ], MODULE_SCHEMA, priority=priority)
    status = "available"
    with db.tx() as c:
        c.execute(
            "UPDATE modules SET objectives=?, prerequisites=?, concepts=?, readings=?, exercises=?, applications=?, "
            "estimated_hours=coalesce(?, estimated_hours), status=CASE WHEN status='pending' THEN ? ELSE status END WHERE id=?",
            (jdumps(detail["objectives"]), jdumps(detail["prerequisites"]), jdumps(detail["concepts"]),
             jdumps(detail["reading"]), jdumps(detail["exercises"]),
             jdumps({"applications": detail["applications"], "check_questions": detail["check_questions"]}),
             detail.get("estimated_hours"), status, m["id"]),
        )
    prev = None
    for cdef in detail["concepts"]:
        cid = C.upsert(db, cdef["name"], subject=p["subject"], description=cdef["description"],
                       programme_id=p["id"], module_id=m["id"])
        if prev:
            C.link(db, prev, cid, "related", 0.5)
        prev = cid
    for pre in detail["prerequisites"]:
        existing = C.find(db, pre)
        if existing and prev:
            for cdef in detail["concepts"]:
                tgt = C.find(db, cdef["name"])
                if tgt:
                    C.link(db, existing["id"], tgt["id"], "prerequisite", 1.0)


def _strip_prefix(title: str) -> str:
    import re
    return re.sub(r"^\s*(module|modul|unit|einheit|kapitel|chapter)\s*\d+\s*[:.\-–—]\s*", "", title, flags=re.I).strip() or title


def _learner_background(db: Database, exclude: int | None = None) -> str:
    rows = db.q("SELECT title FROM programmes WHERE id != ? AND status != 'archived' ORDER BY updated_at DESC LIMIT 8", (exclude or 0,))
    if not rows:
        return ""
    return "The learner has also studied: " + "; ".join(r["title"] for r in rows) + ". Connect to that knowledge where useful."


# ---------------------------------------------------------------------------
# Reading the programme back


def module_view(db: Database, m: dict) -> dict:
    from ..knowledge.mastery import all_mastery

    m = dict(m)
    for k in ("objectives", "prerequisites", "concepts", "readings", "exercises"):
        m[k] = jloads(m[k], [])
    extra = jloads(m.pop("applications"), {})
    if isinstance(extra, list):
        extra = {"applications": extra, "check_questions": []}
    m["applications"] = extra.get("applications", [])
    m["check_questions"] = extra.get("check_questions", [])
    supplementary = extra.get("supplementary")
    if supplementary:
        m["supplementary"] = supplementary
    # attach concept ids + mastery
    ids = []
    for c in m["concepts"]:
        row = C.find(db, c["name"])
        c["id"] = row["id"] if row else None
        if row:
            ids.append(row["id"])
    mastery = all_mastery(db, ids)
    for c in m["concepts"]:
        c["mastery"] = mastery.get(c["id"], {"level": "unassessed"}) if c["id"] else {"level": "unassessed"}
    m["revision_plan"] = revision_plan(m)
    m["review"] = jloads(m.get("review"), None)
    return m


def revision_plan(m: dict) -> list[dict]:
    """Planned spaced revisions after a module is completed (1, 3, 7, 30 days)."""
    if not m.get("completed_at"):
        return [{"offset_days": d, "label": lbl} for d, lbl in
                ((1, "Review the key concepts"), (3, "Test the difficult material"),
                 (7, "Review the complete module"), (30, "Check long-term retention"))]
    done = datetime.fromisoformat(m["completed_at"])
    if done.tzinfo is None:
        done = done.replace(tzinfo=timezone.utc)
    return [{"offset_days": d, "label": lbl, "date": (done + timedelta(days=d)).date().isoformat()} for d, lbl in
            ((1, "Review the key concepts"), (3, "Test the difficult material"),
             (7, "Review the complete module"), (30, "Check long-term retention"))]


def programme_view(db: Database, pid: int) -> dict:
    p = db.one("SELECT * FROM programmes WHERE id=?", (pid,))
    if not p:
        raise LookupError(f"programme {pid} not found")
    mods = [module_view(db, m) for m in db.q("SELECT * FROM modules WHERE programme_id=? ORDER BY position", (pid,))]
    p["modules"] = mods
    p["progress"] = programme_progress(mods)
    return p


def programme_progress(mods: list[dict]) -> dict:
    total = len(mods)
    done = sum(1 for m in mods if m["status"] in ("completed", "skipped"))
    hours = sum((m.get("estimated_hours") or 0) for m in mods)
    hours_left = sum((m.get("estimated_hours") or 0) for m in mods if m["status"] not in ("completed", "skipped"))
    return {"modules_total": total, "modules_done": done, "fraction": done / total if total else 0.0,
            "hours_total": round(hours, 1), "hours_left": round(hours_left, 1)}


def list_programmes(db: Database, status: str | None = None) -> list[dict]:
    rows = db.q("SELECT * FROM programmes WHERE (? IS NULL AND status != 'archived') OR status=? ORDER BY coalesce(last_opened_at, updated_at) DESC",
                (status, status))
    for r in rows:
        mods = db.q("SELECT id, title, status, estimated_hours, position FROM modules WHERE programme_id=? ORDER BY position", (r["id"],))
        r["progress"] = programme_progress(mods)
        cur = next((m for m in mods if m["id"] == r["current_module_id"]), None) or next(
            (m for m in mods if m["status"] not in ("completed", "skipped")), None)
        r["current_module"] = {"id": cur["id"], "title": cur["title"], "position": cur["position"]} if cur else None
    return rows


def set_module_status(db: Database, module_id: int, status: str) -> dict:
    m = db.one("SELECT * FROM modules WHERE id=?", (module_id,))
    if not m:
        raise LookupError("module not found")
    ts = now_iso()
    if status == "in_progress":
        db.exec("UPDATE modules SET status=?, started_at=coalesce(started_at, ?) WHERE id=?", (status, ts, module_id))
        db.exec("UPDATE programmes SET current_module_id=?, updated_at=?, last_opened_at=? WHERE id=?", (module_id, ts, ts, m["programme_id"]))
    elif status in ("completed", "skipped"):
        db.exec("UPDATE modules SET status=?, completed_at=?, started_at=coalesce(started_at, ?) WHERE id=?", (status, ts, ts, module_id))
        nxt = db.one("SELECT id FROM modules WHERE programme_id=? AND position>? AND status NOT IN ('completed','skipped') ORDER BY position LIMIT 1",
                     (m["programme_id"], m["position"]))
        db.exec("UPDATE programmes SET current_module_id=?, updated_at=? WHERE id=?", (nxt["id"] if nxt else None, ts, m["programme_id"]))
        if not nxt:
            db.exec("UPDATE programmes SET status='completed' WHERE id=?", (m["programme_id"],))
        # Completed concepts enter spaced repetition.
        from ..srs.scheduler import enroll_module
        enroll_module(db, module_id)
    else:
        db.exec("UPDATE modules SET status=? WHERE id=?", (status, module_id))
    return module_view(db, db.one("SELECT * FROM modules WHERE id=?", (module_id,)))


SUPPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "explanation": {"type": "string"},
        "worked_examples": {"type": "array", "items": {"type": "object", "properties": {
            "problem": {"type": "string"}, "solution": {"type": "string"}}, "required": ["problem", "solution"]}},
        "exercises": {"type": "array", "items": {"type": "object", "properties": {
            "prompt": {"type": "string"}, "hint": {"type": "string"}, "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]}},
            "required": ["prompt", "hint", "difficulty"]}},
    },
    "required": ["explanation", "worked_examples", "exercises"],
}


async def add_support(db: Database, llm, module_id: int) -> dict:
    """The learner is struggling: generate extra explanation, worked examples and graded exercises
    focused on the module's weakest concepts."""
    from ..knowledge.mastery import all_mastery

    m = db.one("SELECT * FROM modules WHERE id=?", (module_id,))
    p = db.one("SELECT * FROM programmes WHERE id=?", (m["programme_id"],))
    view = module_view(db, m)
    ids = [c["id"] for c in view["concepts"] if c["id"]]
    mast = all_mastery(db, ids)
    weak = [c["name"] for c in view["concepts"] if c["id"] and mast.get(c["id"], {}).get("level") in ("introduced", "developing")]
    target = weak or [c["name"] for c in view["concepts"]]
    misconceptions = db.q(
        "SELECT a.misconceptions FROM answers a JOIN questions q ON q.id=a.question_id JOIN exams e ON e.id=q.exam_id "
        "WHERE e.module_id=? AND a.misconceptions != '[]' ORDER BY a.id DESC LIMIT 8", (module_id,))
    mis = [x for r in misconceptions for x in jloads(r["misconceptions"], [])]
    level = (m["support_level"] or 0) + 1
    out = await llm.chat_json("tutor", [
        {"role": "system", "content": "You are a patient, rigorous university tutor writing supplementary material for a "
         "student who is struggling. Explain from first principles with concrete intuition before formalism. Use LaTeX ($...$) for mathematics."},
        {"role": "user", "content":
            f"Module: {m['title']} (programme: {p['title']}).\nConcepts the student finds difficult: {', '.join(target)}.\n"
            f"Observed misconceptions: {'; '.join(mis) or 'none recorded'}.\n"
            f"Support round {level}: {'start more gently than the main text' if level == 1 else 'try a different angle than before, with more steps'}.\n"
            f"Write: a clear explanation (markdown, 250–450 words) addressing the misconceptions directly; 2–3 fully worked "
            f"examples with step-by-step solutions; 4–6 graded exercises from easy to medium with hints. Language: {LANG_NAME.get(p['language'], 'German')}."},
    ], SUPPORT_SCHEMA)
    extra = jloads(m["applications"], {})
    if isinstance(extra, list):
        extra = {"applications": extra}
    extra.setdefault("supplementary", []).append({"round": level, "created_at": now_iso(), "focus": target, **out})
    db.exec("UPDATE modules SET applications=?, support_level=? WHERE id=?", (jdumps(extra), level, module_id))
    return module_view(db, db.one("SELECT * FROM modules WHERE id=?", (module_id,)))


async def extend(db: Database, llm, programme_id: int, depth: str, progress) -> dict:
    """Deepen an existing programme to a higher level by appending modules."""
    p = db.one("SELECT * FROM programmes WHERE id=?", (programme_id,))
    mods = db.q("SELECT * FROM modules WHERE programme_id=? ORDER BY position", (programme_id,))
    lang_name = LANG_NAME.get(p["language"], "German")
    progress(0.05, f"Module der Stufe „{ {'foundation': 'Grundlagen', 'intermediate': 'Mittelstufe', 'advanced': 'Fortgeschritten'}.get(depth, depth) }“ werden geplant")
    schema = {"type": "object", "properties": {"modules": OUTLINE_SCHEMA["properties"]["modules"]}, "required": ["modules"]}
    schema["properties"]["modules"] = {**schema["properties"]["modules"], "minItems": 2, "maxItems": 6}
    out = await llm.chat_json("tutor", [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content":
            f"Programme '{p['title']}' currently has these modules:\n" + "\n".join(f"{m['position']}. {m['title']}" for m in mods) +
            f"\nAppend 3–6 further modules that take the learner to {DEPTH_GUIDE[depth]} Do not repeat existing material. "
            f"Write in {lang_name}."},
    ], schema)
    start = len(mods)
    for i, m in enumerate(out["modules"]):
        db.exec("INSERT INTO modules(programme_id, position, title, summary, depth, estimated_hours, status) VALUES(?,?,?,?,?,?,'pending')",
                (programme_id, start + i + 1, m["title"], m["summary"], depth, m.get("estimated_hours")))
    db.exec("UPDATE programmes SET depth=?, status='active', updated_at=? WHERE id=?", (depth, now_iso(), programme_id))
    all_mods = db.q("SELECT * FROM modules WHERE programme_id=? ORDER BY position", (programme_id,))
    outline = {"title": p["title"], "modules": [{"title": m["title"], "position": m["position"]} for m in all_mods]}
    covered = [c["name"] for m in all_mods if m["status"] != "pending" for c in jloads(m["concepts"], [])]
    new = [m for m in all_mods if m["status"] == "pending"]
    for i, m in enumerate(new):
        progress(0.15 + 0.8 * i / len(new), f"Modul {m['position']} wird geschrieben: {m['title']}", step=i, steps=len(new))
        await generate_module(db, llm, p, outline, m, covered)
        covered += [c["name"] for c in jloads(db.scalar("SELECT concepts FROM modules WHERE id=?", (m["id"],)), [])]
    return {"added": len(new)}


# ---------------------------------------------------------------------------- programme from research
async def generate_from_research(db: Database, llm, programme_id: int, report_id: int, progress) -> dict:
    """A learning programme built on the resources a research report actually found: modules follow the
    prerequisites and the material; every found resource is assigned to the module it serves, stored with
    that module (source references stay attached), and named as reading/exercise material in the module text."""
    from ..research import resource_engine
    from ..research.report import get as get_report

    rep = get_report(db, report_id)
    res = (rep.get("meta") or {}).get("resources") or {}
    items = [r for cat in ("books", "lectures", "online_courses", "videos", "extras") for r in res.get(cat, [])]
    read = rep.get("sources") or []
    if not items and not read:
        raise RuntimeError("Dieser Bericht enthält keine bewerteten Ressourcen, aus denen sich ein Lernprogramm bauen ließe.")
    listing = "\n".join(f"[{r['rid']}] ({r['category']}) {r['title']} — {r.get('institution') or ''}; "
                        f"{r.get('rationale') or ''}; Niveau: {(r.get('evaluation_raw') or {}).get('difficulty') or '?'}" for r in items)
    lit = "\n".join(f"[L{s['n']}] {s['title']} ({s.get('year') or 'o. J.'}) — gelesen; " +
                    "; ".join(f["claim"] for f in (s.get("findings") or [])[:3]) for s in read)
    hint = ("Baue das Lernprogramm auf den folgenden, in einer Recherche tatsächlich gefundenen und bewerteten Ressourcen "
            "auf. Ordne die Module so, dass notwendige Voraussetzungen zuerst kommen (eigenes Grundlagenmodul, wenn die "
            "Ressourcen Vorkenntnisse voraussetzen), dann Kern, dann Vertiefung und Anwendung. Schätze die Lernzeit "
            "realistisch aus Umfang und Art der Ressourcen (Vorlesungsreihe, Buch, Videos).\nRessourcen:\n" + listing +
            (f"\nGelesene Literatur:\n{lit}" if lit else ""))

    async def assign(outline, module_rows) -> dict[int, str]:
        from .discover import chat_rows
        progress(0.08, "Gefundene Ressourcen werden den Modulen zugeordnet")
        mods = "\n".join(f"{m['position']}. {m['title']}: {m['summary']}" for m in module_rows)
        rows = await chat_rows(llm, "research", [
            {"role": "system", "content": "Ordne jede Ressource dem Modul zu, in dem sie am meisten hilft (Modulnummer), oder 0, "
             "wenn sie in keines passt. reason: ein kurzer deutscher Satz, wofür sie in diesem Modul dient."},
            {"role": "user", "content": f"Module:\n{mods}\n\nRessourcen:\n{listing}"},
        ], ["rid", "module", "reason"], {}, schema=None)
        by_mod: dict[int, list[dict]] = {}
        known = {r["rid"]: r for r in items}
        for x in rows:
            rid = x["rid"].strip("[] ")
            try:
                pos = int(re.sub(r"\D", "", x["module"]) or 0)
            except ValueError:
                continue
            if rid in known and 1 <= pos <= len(module_rows):
                by_mod.setdefault(pos, []).append({**known[rid], "assign_reason": x["reason"]})
        extra: dict[int, str] = {}
        for m in module_rows:
            assigned = by_mod.get(m["position"], [])
            store = [{"kind": r.get("kind") or "website", "title": r["title"], "url": r.get("url"), "institution": r.get("institution"),
                      "source": r.get("source") or "research", "access": r.get("access"), "language": r.get("language"),
                      "description": r.get("rationale"), "difficulty": (r.get("evaluation_raw") or {}).get("difficulty"),
                      "rationale": r["assign_reason"], "score": None,
                      "metadata": {"from_research": report_id, "rid": r["rid"], "evaluation": r.get("evaluation")},
                      "verification": {"method": r.get("verification") or "Recherche", "report_id": report_id}} for r in assigned]
            if store:
                resource_engine.store(db, programme_id, m["id"], store)
                extra[m["id"]] = ("Nutze als Lektüre, Vorlesungsmaterial und Übungsquelle ausschließlich diese in der Recherche "
                                  "gefundenen Ressourcen (Titel unverändert nennen, keine weiteren erfinden):\n" +
                                  "\n".join(f"- {r['title']} ({r.get('institution') or ''}) – {r['assign_reason']}" for r in assigned))
        db.set_setting(f"programme.research.{programme_id}", {"report_id": report_id,
                       "assigned": {m["id"]: [r["rid"] for r in by_mod.get(m["position"], [])] for m in module_rows}})
        return extra

    out = await generate(db, llm, programme_id, progress, outline_hint=hint, after_outline=assign)
    out["report_id"] = report_id
    return out
