"""V6: learning from verified corrections — retrieval-based, local, explainable.

NOT fine-tuning: no model weight changes. A verified correction (explicitly saved by the user in the review) is stored
with its original crop (hw_samples); from it ATLAS derives
  * a visual descriptor of the handwriting (gradient-orientation histogram of the normalised ink image), so later
    crops that LOOK like it can be found (visual similarity retrieval);
  * structured patterns of what changed (word substitutions; for maths, token-level changes that keep the LaTeX
    structure: v → \\nu, x2 → x^{2} is "digit read on the baseline, really a superscript", R → \\mathbb{R});
  * a category (text, word, math, symbol, greek, subsup, number_set, operator, structure, heading, label, order).
At recognition time an uncertain reading is compared with visually similar verified examples from OTHER documents;
a learned pattern is applied only when it fits the current reading (the pattern's source occurs in it, same family
text/maths) and enough evidence exists; otherwise it is offered as an alternative in the review. Every influence is
logged (hw_learning_uses) and explainable; examples can be disabled / rolled back (hw_learning_log)."""
from __future__ import annotations

import re

import numpy as np
from PIL import Image

DESC_H, DESC_W = 32, 128


# ---- visual descriptor --------------------------------------------------------------------------------------------------

def ink_image(img: Image.Image) -> np.ndarray:
    """Handwriting strokes (0/1) without the printed grid — the colour-preserving drawing mask (vectorize), cropped to
    the ink's bounding box. (A plain darkness threshold keeps the grid lines, which then dominate every descriptor.)"""
    from .vectorize import drawing_mask
    m = drawing_mask(img.convert("RGB")).astype(np.float32)
    ys, xs = np.nonzero(m)
    if len(ys) == 0:
        return np.zeros((DESC_H, DESC_W), dtype=np.float32)
    return m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def descriptor(img: Image.Image) -> np.ndarray:
    """HOG on the ink image resized to 32×128 (4×16 cells of 8 px, 9 unsigned orientations), cell-normalised, plus the
    aspect ratio; L2-normalised float32 vector (577 values)."""
    ink = ink_image(img)
    h, w = ink.shape
    aspect = float(np.log(max(1, w) / max(1, h)))
    im = np.asarray(Image.fromarray((ink * 255).astype(np.uint8)).resize((DESC_W, DESC_H), Image.BILINEAR),
                    dtype=np.float32) / 255.0
    gy, gx = np.gradient(im)
    mag = np.hypot(gx, gy)
    ang = (np.degrees(np.arctan2(gy, gx)) + 180.0) % 180.0
    bins = np.minimum((ang / 20.0).astype(int), 8)
    cells = []
    for cy in range(0, DESC_H, 8):
        for cx in range(0, DESC_W, 8):
            hist = np.bincount(bins[cy:cy + 8, cx:cx + 8].ravel(), weights=mag[cy:cy + 8, cx:cx + 8].ravel(), minlength=9)
            n = np.linalg.norm(hist)
            cells.append(hist / n if n > 1e-6 else hist)
    v = np.concatenate(cells + [np.array([aspect * 2.0])]).astype(np.float32)
    n = np.linalg.norm(v)
    return v / n if n > 0 else v


def similarity(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None or a.shape != b.shape:
        return 0.0
    return float(np.dot(a, b))


def to_blob(v: np.ndarray) -> bytes:
    return v.astype(np.float32).tobytes()


def from_blob(b: bytes | None) -> np.ndarray | None:
    return np.frombuffer(b, dtype=np.float32).copy() if b else None


# ---- structure of what was corrected -----------------------------------------------------------------------------------

GREEK = {"alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta", "vartheta", "iota", "kappa",
         "lambda", "mu", "nu", "xi", "pi", "varpi", "rho", "varrho", "sigma", "varsigma", "tau", "upsilon", "phi", "varphi",
         "chi", "psi", "omega", "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon", "Phi", "Psi", "Omega"}
OPERATORS = {"+", "-", "=", "<", ">", "\\cdot", "\\times", "\\div", "\\pm", "\\mp", "\\leq", "\\geq", "\\le", "\\ge",
             "\\neq", "\\ne", "\\approx", "\\equiv", "\\in", "\\notin", "\\subset", "\\subseteq", "\\cup", "\\cap",
             "\\rightarrow", "\\Rightarrow", "\\to", "\\Leftrightarrow", "\\setminus", "\\infty", "\\partial", "\\nabla",
             "*", "/", "\\ast", "\\circ"}
STRUCT = {"\\frac": "fraction", "\\dfrac": "fraction", "\\sqrt": "root", "\\int": "integral", "\\iint": "integral",
          "\\oint": "integral", "\\sum": "summation", "\\prod": "product", "\\lim": "limit",
          "\\begin{pmatrix}": "matrix", "\\begin{bmatrix}": "matrix", "\\begin{matrix}": "matrix",
          "\\overline": "overline", "\\vec": "vector", "\\hat": "accent", "\\bar": "accent"}
CATEGORIES = ("text", "word", "math", "symbol", "greek", "subsup", "number_set", "operator", "structure", "heading",
              "label", "order", "classification")


def _group(s: str, i: int) -> int:
    """End index of the balanced {...} group starting at s[i] == '{'."""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return j + 1
    return len(s)


def tex_atoms(tex: str) -> list[str]:
    """LaTeX maths → atoms that keep the structure: a command with its braced arguments is one atom
    (\\frac{a}{b}, \\mathbb{R}, \\sqrt{x}), a superscript / subscript is one atom with its content ('^{2}', '_{2}'),
    every other character is its own atom. Spaces and $ / \\[ \\] delimiters are dropped; '^2' and '^{2}' give the
    same atom. So 'x2' → [x, 2], 'x^2' → [x, ^{2}], 'x_2' → [x, _{2}] — three different structures."""
    s = re.sub(r"^\s*(\$\$?|\\\[)|(\$\$?|\\\])\s*$", "", (tex or "").strip())
    s = re.sub(r"\\[,;:! ]|\\quad|\\qquad|~", " ", s)
    out: list[str] = []
    i = 0
    while i < len(s):
        c = s[i]
        if c.isspace():
            i += 1
            continue
        if c in "^_":
            j = i + 1
            while j < len(s) and s[j].isspace():
                j += 1
            if j < len(s) and s[j] == "{":
                k = _group(s, j)
                body = "".join(tex_atoms(s[j + 1:k - 1]))
            elif j < len(s) and s[j] == "\\":
                m = re.match(r"\\[A-Za-z]+", s[j:])
                k = j + (m.end() if m else 1)
                body = s[j:k]
            else:
                k = j + 1
                body = s[j:k]
            out.append(f"{c}{{{body}}}")
            i = k
            continue
        if c == "\\":
            m = re.match(r"\\(begin|end)\{[a-z*]+\}|\\[A-Za-z]+|\\.", s[i:])
            j = i + m.end()
            cmd = s[i:j]
            # braced arguments belong to the command (\frac{a}{b}, \mathbb{R}, \sqrt{x})
            while j < len(s) and s[j] == "{" and not cmd.startswith("\\begin"):
                k = _group(s, j)
                cmd += "{" + "".join(tex_atoms(s[j + 1:k - 1])) + "}"
                j = k
            out.append(cmd)
            i = j
            continue
        out.append(c)
        i += 1
    return out


def atoms_to_tex(atoms: list[str]) -> str:
    """Atoms back to readable LaTeX: spaces around relations and binary operators and between two letters / commands
    (\\nu x, m b); none before scripts, brackets, primes."""
    rel = {"=", "<", ">", "+", "-", "\\leq", "\\geq", "\\neq", "\\approx", "\\in", "\\Rightarrow", "\\to", "\\cdot",
           "\\times", "\\pm", "\\rightarrow", "\\equiv"}
    out = ""
    prev = ""
    for a in atoms:
        if out:
            if a in rel or prev in rel:
                out += " "
            elif re.match(r"[A-Za-z0-9\\]", a) and re.search(r"[A-Za-z]$|\\[A-Za-z]+(\{.*\})?$", out) \
                    and not a.startswith(("^", "_")):
                out += " "
        out += a
        prev = a
    return out


def _pattern_type(src: list[str], dst: list[str]) -> str:
    joined = "".join(dst)
    if any(a.lstrip("\\") in GREEK for a in dst):
        return "greek"
    if "\\mathbb" in joined:
        return "number_set"
    if any(a.startswith(("^", "_")) for a in dst) or any(a.startswith(("^", "_")) for a in src):
        return "subsup"
    for k, v in STRUCT.items():
        if k in joined:
            return "structure"
    if all(a in OPERATORS for a in dst) and dst:
        return "operator"
    return "symbol"


def math_patterns(machine: str, corrected: str) -> list[dict]:
    """Token-level changes between the machine reading and the corrected formula (≤ 3 atoms each side, the rest of the
    formula must agree): {"type", "from": [atoms], "to": [atoms], "left": atom before or ''}. A pure insertion or
    deletion is recorded with an empty side (it cannot be applied to a new reading, it only counts)."""
    import difflib
    a, b = tex_atoms(machine), tex_atoms(corrected)
    if not a or not b:
        return []
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    same_cmd = (len(a) == 1 and len(b) == 1 and re.match(r"\\[A-Za-z]+|[\^_]", a[0]) is not None
                and re.match(r"\\[A-Za-z]+|[\^_]", a[0]).group(0) == (re.match(r"\\[A-Za-z]+|[\^_]", b[0]) or [None])[0])
    if sm.ratio() < 0.5 and not same_cmd:
        return []                                     # a different formula, not a correction of symbols
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        src, dst = a[i1:i2], b[j1:j2]
        if len(src) == 1 and len(dst) == 1:
            ca, cb = re.match(r"\\[A-Za-z]+|[\^_]", src[0]), re.match(r"\\[A-Za-z]+|[\^_]", dst[0])
            if ca and cb and ca.group(0) == cb.group(0) and src[0] != dst[0]:
                # same command / script, different content: the change is inside (\sqrt{a^2+6^2} → \sqrt{a^2+b^2})
                inner = math_patterns(src[0][len(ca.group(0)):], dst[0][len(cb.group(0)):])
                for q in inner:
                    q["inside"] = ca.group(0)
                out += inner
                continue
        if len(src) > 3 or len(dst) > 3:
            continue
        out.append({"type": _pattern_type(src, dst), "from": src, "to": dst, "left": a[i1 - 1] if i1 > 0 else ""})
    return out


def word_patterns(machine: str, corrected: str) -> list[dict]:
    from .personal import _word_pairs
    return [{"type": "word", "from": [w], "to": [r], "left": ""} for w, r in _word_pairs(machine or "", corrected or "")]


def categorize(sample_kind: str, corrected: str, patterns: list[dict], corrected_kind: str | None = None,
               item_kind: str | None = None) -> str:
    if corrected_kind and item_kind and corrected_kind != item_kind:
        return "classification"
    if sample_kind == "equation":
        types = [p["type"] for p in patterns]
        for t in ("greek", "number_set", "subsup", "structure", "operator", "symbol"):
            if t in types:
                return t
        return "math"
    if sample_kind == "word":
        return "word"
    if re.match(r"\s*\\n?(sub)*section", corrected or ""):
        return "heading"
    return "text"


# ---- the learning store (hw_samples + hw_learning_log / hw_learning_uses) ----------------------------------------------

VISUAL_STRONG = 0.80     # one example may be applied alone only above this similarity (word crops). Measured on 73
                         # labelled word crops of the 26 pages (docs/handwriting-v6.md §4): the highest similarity of two
                         # DIFFERENT words across documents was 0.775; same-word pairs had a median of 0.43 — similarity
                         # is weak evidence, so below this it only ranks examples
MIN_DOCS_APPLY = 2       # otherwise: a pattern is applied when it was corrected the same way in ≥ 2 other documents
MAX_PER_DOC = 2          # examples of one pattern counted per document (one page full of the same fix does not dominate)
LEARNING_MODES = ("off", "text", "text_math")
DEFAULT_LEARNING = "text_math"


def learning_mode(db) -> str:
    m = db.get_setting("hw.learning") if hasattr(db, "get_setting") else None
    return m if m in LEARNING_MODES else DEFAULT_LEARNING


def log(db, sample_id: int | None, action: str, note: str = "") -> None:
    from ..db import now_iso
    db.exec("INSERT INTO hw_learning_log(sample_id, action, note, at) VALUES(?,?,?,?)", (sample_id, action, note, now_iso()))


def record_example(db, sid: int, image, *, machine: str, text: str, sample_kind: str, item_kind: str | None,
                   corrected_kind: str | None = None, page: int | None = None, item_box=None) -> dict:
    """Derive the learning fields of a stored, user-verified sample: descriptor of the original crop, structured
    patterns, category. Called right after the review action that created the sample."""
    from ..db import jdumps
    fam_math = sample_kind == "equation" or (corrected_kind in ("inline_math", "display_math"))
    pats = math_patterns(machine or "", text or "") if fam_math else word_patterns(machine or "", text or "")
    if corrected_kind and item_kind and corrected_kind != item_kind:
        pats = [{"type": "classification", "from": [item_kind], "to": [corrected_kind], "left": ""}] + pats
    cat = categorize(sample_kind, text, pats, corrected_kind, item_kind)
    try:
        desc = descriptor(image if isinstance(image, Image.Image) else Image.open(image))
    except Exception:  # noqa: BLE001 - an unreadable crop only loses the visual part
        desc = None
    db.exec("UPDATE hw_samples SET category=?, page=?, item_box=?, corrected_kind=?, patterns=?, descriptor=? WHERE id=?",
            (cat, page, jdumps(item_box) if item_box else None, corrected_kind, jdumps(pats),
             to_blob(desc) if desc is not None else None, sid))
    log(db, sid, "add", cat)
    return {"category": cat, "patterns": pats}


def set_active(db, sid: int, active: bool, note: str = "") -> None:
    """Disable (rollback) / re-enable one learning example; the example and its crop are kept."""
    db.exec("UPDATE hw_samples SET active=? WHERE id=?", (1 if active else 0, sid))
    log(db, sid, "enable" if active else "disable", note)


def examples(db, *, exclude_doc: int | None, family: str) -> list[dict]:
    """Active verified examples of one family ('text' / 'math') from other documents (never the document itself)."""
    from ..db import jloads
    kinds = ("equation",) if family == "math" else ("word", "line")
    rows = db.q("SELECT id, kind, machine, text, doc_id, patterns, descriptor, category FROM hw_samples "
                "WHERE status='confirmed' AND active=1 AND origin IN ('correction','reclassification') AND kind IN (%s)"
                % ",".join("?" * len(kinds)), kinds)
    out = []
    for r in rows:
        if exclude_doc is not None and r["doc_id"] == exclude_doc:
            continue
        r["patterns"] = jloads(r["patterns"], [])
        r["desc"] = from_blob(r["descriptor"])
        out.append(r)
    return out


def _contains(atoms: list[str], src: list[str]) -> int:
    if not src:
        return -1
    for i in range(len(atoms) - len(src) + 1):
        if atoms[i:i + len(src)] == src:
            return i
    return -1


def suggest(reading: str, family: str, exs: list[dict], crop_desc: np.ndarray | None = None) -> dict | None:
    """What verified corrections say about an uncertain reading.

    A learned pattern is a candidate only if its source occurs in the reading (word: the word itself; maths: the atom
    sequence, with the same left neighbour when one was recorded) — context first, appearance second. Evidence per
    candidate: examples (≤ MAX_PER_DOC per document), documents, best visual similarity of the example crops to this
    crop. Decision:
      apply    — ≥ MIN_DOCS_APPLY documents agree and no contradicting correction of the same source, or one example
                 with visual similarity ≥ VISUAL_STRONG and no contradiction;
      suggest  — otherwise (shown as an alternative in the review, the reading is not changed);
    Returns {"decision", "text", "from", "to", "samples", "docs", "similarity", "contradiction"} or None."""
    if not reading or not exs:
        return None
    atoms = tex_atoms(reading) if family == "math" else re.findall(r"\S+", reading)
    cands: dict[tuple, dict] = {}
    for e in exs:
        sim = similarity(crop_desc, e["desc"]) if crop_desc is not None else 0.0
        for p in e["patterns"]:
            if p.get("type") == "classification" or not p.get("from") or not p.get("to"):
                continue
            src, dst = list(p["from"]), list(p["to"])
            if family == "text":
                if reading.strip() != src[0] and src[0] not in atoms:
                    continue
            else:
                i = _contains(atoms, src)
                if i < 0 or (p.get("left") and i > 0 and atoms[i - 1] != p["left"]) or p.get("inside"):
                    continue
            key = (tuple(src), tuple(dst))
            c = cands.setdefault(key, {"samples": [], "per_doc": {}, "sim": 0.0})
            n = c["per_doc"].get(e["doc_id"], 0)
            if n >= MAX_PER_DOC:
                continue
            c["per_doc"][e["doc_id"]] = n + 1
            c["samples"].append(e["id"])
            c["sim"] = max(c["sim"], sim)
    if not cands:
        return None
    by_src: dict[tuple, list] = {}
    for (src, dst), c in cands.items():
        by_src.setdefault(src, []).append((dst, c))
    best = None
    for src, alts in by_src.items():
        alts.sort(key=lambda x: (-len(x[1]["per_doc"]), -len(x[1]["samples"]), -x[1]["sim"]))
        dst, c = alts[0]
        contradiction = len(alts) > 1 and len(alts[1][1]["per_doc"]) * 2 > len(c["per_doc"])
        docs = len(c["per_doc"])
        strong = (docs >= MIN_DOCS_APPLY or c["sim"] >= VISUAL_STRONG) and not contradiction
        if family == "text":
            text = re.sub(r"(?<!\S)" + re.escape(src[0]) + r"(?!\S)", dst[0], reading, count=1)
        else:
            i = _contains(atoms, list(src))
            text = atoms_to_tex(atoms[:i] + list(dst) + atoms[i + len(src):])
        cand = {"decision": "apply" if strong else "suggest", "text": text, "from": "".join(src), "to": "".join(dst),
                "samples": c["samples"], "docs": docs, "similarity": round(c["sim"], 3),
                "contradiction": [("".join(d), len(cc["per_doc"])) for d, cc in alts[1:]] if len(alts) > 1 else []}
        if best is None or (cand["decision"] == "apply" and best["decision"] != "apply") or cand["docs"] > best["docs"]:
            best = cand
    return best


def record_use(db, sug: dict, *, doc_id: int, item_id: int | None, rid: str | None, before: str) -> None:
    from ..db import now_iso
    for sid in sug["samples"]:
        db.exec("INSERT INTO hw_learning_uses(sample_id, doc_id, item_id, rid, decision, similarity, before, after, at) "
                "VALUES(?,?,?,?,?,?,?,?,?)", (sid, doc_id, item_id, rid, sug["decision"], sug["similarity"], before,
                                              sug["text"], now_iso()))
        db.exec("UPDATE hw_samples SET uses = uses + 1 WHERE id=?", (sid,))


def record_outcome(db, item_id: int, kept: bool) -> None:
    """The user reviewed an item ATLAS had changed or suggested from learned examples: kept (confirmed the learned
    reading) → helped; corrected to something else → hurt."""
    uses = db.q("SELECT id, sample_id FROM hw_learning_uses WHERE item_id=? AND outcome IS NULL", (item_id,))
    for u in uses:
        db.exec("UPDATE hw_learning_uses SET outcome=? WHERE id=?", ("kept" if kept else "reverted", u["id"]))
        db.exec(f"UPDATE hw_samples SET {'helped' if kept else 'hurt'} = {'helped' if kept else 'hurt'} + 1 WHERE id=?",
                (u["sample_id"],))


# ---- evaluation: does a correction help on OTHER documents? -----------------------------------------------------------

def evaluate(db) -> dict:
    """Leave-one-document-out on the verified examples: every corrected example of document D is treated as an
    uncertain reading (its machine reading and crop) and the learned examples of all OTHER documents are asked.
      fixed     — the suggestion equals what the user wrote (counts applied and suggested separately)
      wrong     — a suggestion that is not what the user wrote (false personalisation match)
      none      — no learned example applies
    and every confirmed example ("the reading was right") of D: a suggestion that changes it is a regression.
    Effectiveness is reported as NOT ESTABLISHED below 6 corrections from 2 documents (no claims from less)."""
    from ..db import jloads
    rows = db.q("SELECT id, kind, machine, text, doc_id, origin, descriptor FROM hw_samples "
                "WHERE status='confirmed' AND active=1 AND doc_id IS NOT NULL")
    corr = [r for r in rows if r["origin"] == "correction" and (r["machine"] or "") != (r["text"] or "")]
    docs = {r["doc_id"] for r in corr}
    res = {"corrections": len(corr), "documents": len(docs), "fixed_applied": 0, "fixed_suggested": 0, "wrong": 0,
           "none": 0, "regressions": 0, "checked_confirmations": 0, "details": []}
    for r in rows:
        fam = "math" if r["kind"] == "equation" else "text"
        exs = examples(db, exclude_doc=r["doc_id"], family=fam)
        # visual evidence only for words (as in recognition): a formula crop is a whole line, its look says little
        # about one symbol
        sug = suggest(r["machine"] or "", fam, exs, from_blob(r["descriptor"]) if fam == "text" else None)
        norm = (lambda t: "".join(tex_atoms(t))) if fam == "math" else (lambda t: re.sub(r"\s+", " ", t or "").strip())
        if r in corr:
            if sug is None:
                res["none"] += 1
                continue
            ok = norm(sug["text"]) == norm(r["text"])
            if ok:
                res["fixed_applied" if sug["decision"] == "apply" else "fixed_suggested"] += 1
            else:
                res["wrong"] += 1
            res["details"].append({"sample": r["id"], "doc": r["doc_id"], "machine": r["machine"], "user": r["text"],
                                   "suggested": sug["text"], "decision": sug["decision"], "ok": ok})
        elif r["origin"] == "confirmation":
            res["checked_confirmations"] += 1
            if sug is not None and sug["decision"] == "apply" and norm(sug["text"]) != norm(r["text"]):
                res["regressions"] += 1
    enough = res["corrections"] >= 6 and res["documents"] >= 2
    res["status"] = "MEASURED" if enough else "NOT ESTABLISHED"
    res["note"] = ("Leave-one-document-out: corrections of one document are judged only with examples of the others."
                   if enough else
                   f"Zu wenig echte Korrekturen: {res['corrections']} aus {res['documents']} Dokument(en) — mindestens "
                   "6 aus 2 Dokumenten nötig. Wirksamkeit nicht belegt.")
    return res


def report(db) -> dict:
    """Learning overview for the app: counts, patterns, use, effectiveness."""
    from ..db import jloads
    rows = db.q("SELECT id, kind, category, patterns, uses, helped, hurt, active, doc_id, text, machine, confirmed_at, origin "
                "FROM hw_samples WHERE status='confirmed'")
    corr = [r for r in rows if r["origin"] in ("correction", "reclassification")]
    pats = {}
    for r in corr:
        for p in jloads(r["patterns"], []):
            if p.get("from") and p.get("to"):
                k = ("".join(p["from"]), "".join(p["to"]), p.get("type"))
                pats.setdefault(k, set()).add(r["doc_id"])
    uses = db.q("SELECT decision, outcome, COUNT(*) n FROM hw_learning_uses GROUP BY decision, outcome")
    recent = sorted(corr, key=lambda r: r["confirmed_at"] or "", reverse=True)[:8]
    return {"mode": learning_mode(db), "verified": len(rows), "corrections": len(corr),
            "text": sum(1 for r in corr if r["kind"] in ("word", "line")), "math": sum(1 for r in corr if r["kind"] == "equation"),
            "by_category": {c: sum(1 for r in corr if r["category"] == c) for c in CATEGORIES if any(r["category"] == c for r in corr)},
            "patterns": len(pats), "disabled": sum(1 for r in rows if not r["active"]),
            "recent": [{"id": r["id"], "machine": r["machine"], "text": r["text"], "category": r["category"],
                        "pattern": next((" ".join(p["from"]) + " → " + " ".join(p["to"]) for p in jloads(r["patterns"], [])
                                         if p.get("from") and p.get("to")), None),
                        "uses": r["uses"], "helped": r["helped"], "hurt": r["hurt"], "active": bool(r["active"])} for r in recent],
            "uses": {f"{u['decision']}:{u['outcome'] or 'open'}": u["n"] for u in uses},
            "helped": sum(r["helped"] for r in rows), "hurt": sum(r["hurt"] for r in rows),
            "evaluation": evaluate(db)}
