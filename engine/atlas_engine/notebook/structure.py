"""Structured academic documents from notes.

Text → blocks is a deterministic parser (headings, paragraphs, lists, display
maths, align environments, tables, labelled environments, diagram notes), so
restructuring can never invent or drop content. The local model is used only
to *classify* blocks (definition, theorem, example, …) and propose a title.

Every block carries provenance:
  original  — from the learner's notes
  ai        — an AI clarification (added only on request, always labelled)
  verified  — a correction checked against an external source (cited)
"""
from __future__ import annotations

import re

from ..textutil import clip

ENV_TYPES = ("definition", "theorem", "lemma", "corollary", "proposition", "proof", "example", "remark", "observation")
PROVENANCE = ("original", "ai", "verified")

_PAGE = re.compile(r"^<!--\s*page\s+(\d+)\s*-->\s*$", re.I)
_HEADING = re.compile(r"^(#{1,4})\s+(.*\S)\s*$")
_BULLET = re.compile(r"^\s*[-*•]\s+(.*)$")
_ORDERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_DIAGRAM = re.compile(r"^\s*\[(?:Diagram|Skizze|Zeichnung|Figure|Abbildung)\s*:\s*(.*)\]\s*$", re.I)
_FENCE = re.compile(r"^:::\s*(\w+)\s*(.*)$")
_ENV_BEGIN = re.compile(r"^\s*\\begin\{(align\*?|aligned|equation\*?|gather\*?|multline\*?)\}")
_LABEL_START = re.compile(r"^\s*\**\s*(Definition|Def\.|Satz|Theorem|Lemma|Korollar|Corollary|Proposition|Beweis|Proof|Beispiel|Example|Bsp\.|Bemerkung|Remark|Beobachtung|Observation|Merke|Note)\b\s*([^:.]*)[:.]\s*\**\s*(.*)$", re.I)

LABEL_MAP = {
    "definition": "definition", "def.": "definition", "satz": "theorem", "theorem": "theorem", "lemma": "lemma",
    "korollar": "corollary", "corollary": "corollary", "proposition": "proposition", "beweis": "proof", "proof": "proof",
    "beispiel": "example", "example": "example", "bsp.": "example", "bemerkung": "remark", "remark": "remark",
    "beobachtung": "observation", "observation": "observation", "merke": "remark", "note": "remark",
}


def parse(markdown: str, default_origin: str = "original") -> list[dict]:
    markdown = re.sub(r"\n?\[\?alt:.*?\?\]", "", markdown, flags=re.S)   # second-reading markers live only in page review
    lines = markdown.replace("\r\n", "\n").split("\n")
    blocks: list[dict] = []
    page = None
    i = 0
    para: list[str] = []

    def flush_para():
        nonlocal para
        text = "\n".join(para).strip()
        para = []
        if not text:
            return
        m = _LABEL_START.match(text.split("\n", 1)[0])
        if m:
            kind = LABEL_MAP.get(m.group(1).lower(), "remark")
            rest = (m.group(3) + ("\n" + text.split("\n", 1)[1] if "\n" in text else "")).strip()
            title = m.group(2).strip().strip("()") or None
            blocks.append({"type": kind, "title": title, "text": rest, "origin": default_origin, "page": page, "labelled": True})
        else:
            blocks.append({"type": "paragraph", "text": text, "origin": default_origin, "page": page})

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        pm = _PAGE.match(s)
        if pm:
            flush_para()
            page = int(pm.group(1))
            i += 1
            continue
        if not s:
            flush_para()
            i += 1
            continue
        fm = _FENCE.match(s)
        if fm and fm.group(1).lower() in ENV_TYPES + PROVENANCE:
            flush_para()
            kind = fm.group(1).lower()
            title = fm.group(2).strip() or None
            body = []
            i += 1
            while i < len(lines) and lines[i].strip() != ":::":
                body.append(lines[i])
                i += 1
            i += 1
            inner = "\n".join(body).strip()
            if kind in PROVENANCE:
                for b in parse(inner, default_origin=kind):
                    b["page"] = b.get("page") or page
                    if kind == "verified" and title:
                        b["source"] = title
                    blocks.append(b)
            else:
                blocks.append({"type": kind, "title": title, "text": inner, "origin": default_origin, "page": page})
            continue
        hm = _HEADING.match(s)
        if hm:
            flush_para()
            blocks.append({"type": "heading", "level": len(hm.group(1)), "text": hm.group(2).strip("*# "), "origin": default_origin, "page": page})
            i += 1
            continue
        if s.startswith("$$"):
            flush_para()
            buf = [s[2:]]
            if s.endswith("$$") and len(s) > 4:
                buf = [s[2:-2]]
                i += 1
            else:
                i += 1
                while i < len(lines) and not lines[i].strip().endswith("$$"):
                    buf.append(lines[i])
                    i += 1
                if i < len(lines):
                    buf.append(lines[i].strip()[:-2])
                    i += 1
            tex = "\n".join(buf).strip()
            blocks.append(_math_block(tex, default_origin, page))
            continue
        if s.startswith("\\[") :
            flush_para()
            buf = [s[2:]]
            if s.endswith("\\]") and len(s) > 4:
                buf = [s[2:-2]]
                i += 1
            else:
                i += 1
                while i < len(lines) and not lines[i].strip().endswith("\\]"):
                    buf.append(lines[i])
                    i += 1
                if i < len(lines):
                    buf.append(lines[i].strip()[:-2])
                    i += 1
            blocks.append(_math_block("\n".join(buf).strip(), default_origin, page))
            continue
        em = _ENV_BEGIN.match(s)
        if em:
            flush_para()
            env = em.group(1)
            end_tag = f"\\end{{{env}}}"
            buf = []
            while i < len(lines):
                buf.append(lines[i])
                i += 1
                if end_tag in buf[-1]:
                    break
            body = "\n".join(buf).strip()
            inner = re.sub(r"^\\begin\{[^}]+\}", "", body)
            inner = re.sub(r"\\end\{[^}]+\}$", "", inner.strip()).strip()
            blocks.append({"type": "align" if env.startswith(("align", "aligned", "gather", "multline")) else "equation",
                           "latex": inner, "origin": default_origin, "page": page})
            continue
        if s.startswith("|") and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]):
            flush_para()
            header = _cells(s)
            rows = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_cells(lines[i]))
                i += 1
            blocks.append({"type": "table", "header": header, "rows": rows, "origin": default_origin, "page": page})
            continue
        dm = _DIAGRAM.match(s)
        if dm:
            flush_para()
            blocks.append({"type": "figure", "caption": dm.group(1).strip(), "origin": default_origin, "page": page})
            i += 1
            continue
        if _BULLET.match(line) or _ORDERED.match(line):
            flush_para()
            ordered = bool(_ORDERED.match(line)) and not _BULLET.match(line)
            items = []
            while i < len(lines) and (_BULLET.match(lines[i]) or _ORDERED.match(lines[i]) or
                                      (lines[i].startswith("  ") and lines[i].strip() and items)):
                m = _BULLET.match(lines[i]) or _ORDERED.match(lines[i])
                if m and (len(lines[i]) - len(lines[i].lstrip())) < 2:
                    items.append(m.group(1).strip())
                elif m:
                    items.append(("  " + m.group(1).strip()))     # nested item, kept as indented text
                else:
                    items[-1] += " " + lines[i].strip()
                i += 1
            blocks.append({"type": "list", "ordered": ordered, "items": items, "origin": default_origin, "page": page})
            continue
        if s in ("---", "***", "___"):
            flush_para()
            i += 1
            continue
        para.append(line)
        i += 1
    flush_para()
    return blocks


def _math_block(tex: str, origin: str, page) -> dict:
    tex = tex.strip()
    m = re.match(r"^\\begin\{(aligned|align\*?|gathered)\}(.*)\\end\{\1\}$", tex, re.S)
    if m:
        return {"type": "align", "latex": m.group(2).strip(), "origin": origin, "page": page}
    if "\\\\" in tex and "&" in tex and "\\begin{" not in tex:
        return {"type": "align", "latex": tex, "origin": origin, "page": page}
    return {"type": "equation", "latex": tex, "origin": origin, "page": page}


def _cells(row: str) -> list[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [c.strip() for c in row.split("|")]


# ---------------------------------------------------------------------------
# Render blocks back to the ATLAS markdown dialect (display + editing)

def to_markdown(blocks: list[dict], page_markers: bool = False) -> str:
    out: list[str] = []
    last_page = None
    group: list[str] = []
    group_origin = None
    group_source = None

    def close_group():
        nonlocal group, group_origin, group_source
        if group_origin and group_origin != "original":
            title = f" {group_source}" if group_source else ""
            out.append(f"::: {group_origin}{title}\n" + "\n\n".join(group) + "\n:::")
        else:
            out.extend(group)
        group, group_origin, group_source = [], None, None

    for b in blocks:
        if page_markers and b.get("page") and b.get("page") != last_page:
            close_group()
            out.append(f"<!-- page {b['page']} -->")
            last_page = b["page"]
        origin = b.get("origin", "original")
        if origin != group_origin or b.get("source") != group_source:
            close_group()
            group_origin, group_source = origin, b.get("source")
        group.append(_block_md(b))
    close_group()
    return "\n\n".join(x for x in out if x.strip()) + "\n"


def _block_md(b: dict) -> str:
    t = b["type"]
    if t == "heading":
        return "#" * b.get("level", 2) + " " + b["text"]
    if t == "paragraph":
        return b["text"]
    if t == "equation":
        return "$$\n" + b["latex"] + "\n$$"
    if t == "align":
        return "$$\n\\begin{aligned}\n" + b["latex"] + "\n\\end{aligned}\n$$"
    if t == "list":
        return "\n".join((f"{i + 1}. " if b.get("ordered") else "- ") + it.strip() if not it.startswith("  ")
                         else "  - " + it.strip() for i, it in enumerate(b["items"]))
    if t == "table":
        head = "| " + " | ".join(b["header"]) + " |"
        sep = "| " + " | ".join("---" for _ in b["header"]) + " |"
        rows = ["| " + " | ".join(r) + " |" for r in b["rows"]]
        return "\n".join([head, sep, *rows])
    if t == "figure":
        return f"[Diagram: {b.get('caption', '')}]" + (f"\n\n![{b.get('caption', '')}]({b['image']})" if b.get("image") else "")
    if t in ENV_TYPES:
        title = f" {b['title']}" if b.get("title") else ""
        return f"::: {t}{title}\n{b['text']}\n:::"
    return b.get("text", "")


# ---------------------------------------------------------------------------
# Classification by the document assistant (labels only — never new content)

CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "subject": {"type": "string"},
        "language": {"type": "string", "enum": ["de", "en", "other"]},
        "blocks": {"type": "array", "items": {"type": "object", "properties": {
            "n": {"type": "integer"},
            "type": {"type": "string", "enum": ["paragraph", *ENV_TYPES]},
            "title": {"type": "string"},
        }, "required": ["n", "type", "title"]}},
        "concepts": {"type": "array", "items": {"type": "string"}, "maxItems": 12},
    },
    "required": ["title", "subject", "language", "blocks", "concepts"],
}


async def classify(llm, blocks: list[dict], hint_title: str = "") -> dict:
    paras = [(i, b) for i, b in enumerate(blocks) if b["type"] == "paragraph"]
    listing = "\n".join(f"{i}. {clip(b['text'], 280)}" for i, b in paras[:60])
    headings = "; ".join(b["text"] for b in blocks if b["type"] == "heading")[:600]
    first = clip(" ".join(b.get("text", b.get("latex", "")) for b in blocks[:6]), 800)
    out = await llm.chat_json("document", [
        {"role": "system", "content": "You label the parts of a learner's academic notes. You do not write or change "
         "any content. For each numbered paragraph choose its role: definition (defines a term), theorem/lemma/"
         "corollary/proposition (a stated result), proof, example (worked example or illustration), remark, "
         "observation (an empirical or noted fact), or paragraph (ordinary explanation). title: the defined term or "
         "result name if obvious, else empty. Also give a short document title in the SAME language as the notes "
         "(German notes → German title; never translate), the academic "
         "subject, the language, and the key concepts (names as written in the notes)."},
        {"role": "user", "content": f"Existing title (may be empty): {hint_title}\nHeadings: {headings}\nBeginning: {first}\n\n"
         f"Paragraphs:\n{listing or '(none)'}"},
    ], CLASSIFY_SCHEMA)
    by_n = {x["n"]: x for x in out.get("blocks", [])}
    for i, b in paras:
        c = by_n.get(i)
        if c and c["type"] != "paragraph" and not b.get("labelled"):
            b["type"] = c["type"]
            if c.get("title"):
                b["title"] = c["title"]
    return {"title": out.get("title") or hint_title, "subject": out.get("subject"), "language": out.get("language"),
            "concepts": [c for c in out.get("concepts", []) if is_concept_name(c)]}


def is_concept_name(name: str) -> bool:
    """Concept names are words ("stetige Funktion"), not formulas ("L_{10}", "cP(e)")."""
    n = (name or "").strip()
    if len(n) < 3 or re.search(r"[\\_^{}=$]|\(.*\)", n):
        return False
    letters = re.findall(r"[A-Za-zÄÖÜäöüß]", n)
    return len(letters) >= 3 and len(letters) / len(n.replace(" ", "")) > 0.7


def content_tokens(text: str) -> list[str]:
    return re.findall(r"[\wäöüß]+|\\[a-zA-Z]+", text.lower())


def coverage(source_md: str, blocks: list[dict]) -> float:
    """Fraction of source tokens present in the structured document (sanity check: nothing dropped)."""
    src = content_tokens(source_md)
    if not src:
        return 1.0
    doc = set(content_tokens(to_markdown(blocks)))
    return sum(1 for t in src if t in doc) / len(src)
