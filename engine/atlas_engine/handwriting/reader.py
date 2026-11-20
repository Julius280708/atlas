"""Handwriting recognition for one page: drawings, LaTeX transcription with per-word confidence, equation check.

Models (all local):
  * vision-language model (Ollama, default qwen3.5:9b): reads each band of the page directly into LaTeX body code.
    Ollama's token log-probabilities give a confidence for every word; where the model hesitated between different
    words, the reading is marked \\unsicher with the model's own alternatives.
  * TexTeller 3.0 (formula recogniser, in-process): reads each displayed equation again from an enlarged crop; a
    disagreement with the page reading marks the equation for checking.
  * the personal profile (personal.py) adds confirmed examples and vocabulary of this writer.
Measured on the user's own pages (tests/live/hw_eval.py) — see DEVELOPMENT_LOG for the numbers.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

from PIL import Image

from . import latexfix as LF
from . import pages as P
from .personal import Profile

P_WORD = 0.45          # a word token below this probability, with a different word as alternative, is uncertain
P_MATH = 0.40
ALT_MIN = 0.08

FIGURE_PROMPT = ('Find every hand-drawn figure on this page: sketches, function graphs, coordinate systems, geometric '
                 'figures, force or free-body diagrams, mechanical systems, set diagrams, particle or lattice drawings, '
                 'flowcharts, circuit sketches. Ignore ordinary handwritten text lines, single equations, tables and '
                 'highlighting. The box contains the drawing and the labels written on it (axis names, ticks, labels '
                 'of curves) — not formulas or sentences written above, below or beside it. Output a JSON list '
                 '[{"bbox_2d": [x1, y1, x2, y2], "kind": "...", "description": "..."}] with coordinates 0-1000 relative '
                 'to the image. Output [] if there is none.')

BAND_PROMPT = r"""You transcribe one horizontal strip of a handwritten {subject}page into LaTeX body code.

Faithfulness (most important):
- Write exactly what is written. Never correct, complete, summarise, translate or explain. Keep the writer's language
  ({language}), spelling, abbreviations ("Bsp.", "bzw.", "z.B.") and symbols.
- Crossed-out or scribbled-over text: leave it out. Printed elements of the paper (brand logos such as BRUNNEN, page
  frames, printed lines) are not part of the notes: leave them out.
- A word you cannot read at all: \unleserlich
- Annotations with arrows pointing at parts of a formula (e.g. "Parameter", "Variable"): write them after the formula
  in parentheses, e.g. $f_k(x)=2x+k$ (Parameter: $k$, Variable: $x$).

LaTeX:
- Headings: \section{{<number exactly as written> <title>}}, likewise \subsection and \subsubsection. Copy the
  number character by character (do not renumber, do not invent letters).
- Labelled blocks: \begin{{definition}}[number or title as written] ... \end{{definition}}; likewise theorem (Satz),
  corollary (Folgerung), example (Beispiel, Bsp.), remark (Bemerkung), note (Merke), proof (Beweis).
- Bullet lines (-, •) → itemize; numbered lines → enumerate. A line starting with an arrow keeps it: $\Rightarrow$ ...
- Mathematics: inline $...$; a formula on its own line \[ ... \]; several aligned lines \begin{{align*}} ... \end{{align*}};
  matrices pmatrix; case distinctions cases; vectors \vec{{}}; chemistry \ce{{}}. Numbered equations "(1)" → \tag{{1}}.
- Underlined or highlighted key terms: \term{{...}}.
- Tables: tabular with booktabs rules.
- A red frame tagged "ABBILDUNG n" marks a drawing that is handled separately: write \ABBILDUNG{{n}} once, on its own
  line, at that position. Do not transcribe the drawing itself or its own labels (axis names, tick numbers, labels of
  curves). But sentences and formulas that happen to lie inside the frame are normal text: transcribe them.
- No preamble, no \begin{{document}}, no comments, no Markdown. Close every environment you open.
- If the strip contains no handwriting at all (only paper, grid, logos), output exactly: %LEER
{continuation}{profile}
Output only the LaTeX code."""


META = re.compile(r"(the (page|strip|image) (is|appears|contains)|no handwrit|nothing to (transcribe|write|output)|"
                  r"there (is|are) no (handwritten|text|notes)|keine handschrift|nichts zu transkribieren|leere? (seite|streifen))",
                  re.I)


def is_meta_reply(s: str) -> bool:
    """The model talking about the image instead of transcribing it (happens on blank strips)."""
    t = s.strip()
    return t.startswith("%LEER") or (len(t) < 900 and bool(META.search(t)) and not re.search(r"\\(section|item|begin)", t))


def strip_reply(s: str) -> str:
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S)
    s = re.sub(r"^\s*```(?:latex|tex|json)?\s*\n?|\n?\s*```\s*$", "", s.strip())
    return s.strip()


# ---- drawings ----------------------------------------------------------------------------------------------------------

async def detect_figures(llm, img: Image.Image, mask, scale: float) -> list[dict]:
    from ..llm import parse_json
    raw = await llm.chat("vision", [{"role": "user", "content": FIGURE_PROMPT}], images=[P.to_b64(img, max_side=1400)],
                         options={"temperature": 0.0, "num_ctx": 8192})
    try:
        items = parse_json(strip_reply(raw))
    except ValueError:
        items = []
    if isinstance(items, dict):
        items = items.get("figures") or items.get("items") or [items]
    W, H = img.size
    out: list[dict] = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        bb = it.get("bbox_2d") or it.get("bbox")
        if not (isinstance(bb, list) and len(bb) == 4 and all(isinstance(v, (int, float)) for v in bb)):
            continue
        kind = str(it.get("kind") or it.get("label") or "").lower()
        if re.search(r"equation|formula|text|table|gleichung|tabelle|highlight", kind):
            continue
        x0, y0, x1, y1 = [max(0.0, min(1000.0, float(v))) for v in bb]
        if x1 - x0 < 30 or y1 - y0 < 25:
            continue
        box = (int(x0 / 1000 * W), int(y0 / 1000 * H), int(x1 / 1000 * W), int(y1 / 1000 * H))
        box = P.refine_box(mask, scale, box)
        area = (box[2] - box[0]) * (box[3] - box[1]) / (W * H)
        if area < 0.006 or area > 0.75 or (box[3] - box[1]) < 0.05 * H:
            continue                                  # a line-height box is a row of symbols in the text, not a drawing
        out.append({"box": box, "kind": kind or "drawing", "description": str(it.get("description") or "")[:300]})
    # merge overlapping boxes (the model sometimes reports one drawing twice)
    merged: list[dict] = []
    for f in sorted(out, key=lambda f: (f["box"][1], f["box"][0])):
        for g in merged:
            if _overlap(f["box"], g["box"]) > 0.4:
                g["box"] = (min(f["box"][0], g["box"][0]), min(f["box"][1], g["box"][1]),
                            max(f["box"][2], g["box"][2]), max(f["box"][3], g["box"][3]))
                break
        else:
            merged.append(f)
    return merged


def _overlap(a, b) -> float:
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])) or 1
    return inter / small


# ---- uncertainty from token probabilities ----------------------------------------------------------------------------

def _math_spans(t: str) -> list[tuple[int, int, int]]:
    """(start, end, content_start) of maths segments in raw model output."""
    spans = []
    for m in re.finditer(r"(?<!\\)\$\$(.+?)\$\$|(?<!\\)\$((?:[^$\\]|\\.)+?)(?<!\\)\$|\\\[(.+?)\\\]|\\\((.+?)\\\)|"
                         r"\\begin\{(equation|align|gather|multline)(\*?)\}(.+?)\\end\{\5\6\}", t, re.S):
        g = next(i for i in (1, 2, 3, 4, 7) if m.group(i) is not None)
        spans.append((m.start(), m.end(), m.start(g)))
    return spans


_GREEK = ("alpha|beta|gamma|delta|epsilon|varepsilon|zeta|eta|theta|vartheta|iota|kappa|lambda|mu|nu|xi|pi|rho|"
          "varrho|sigma|tau|upsilon|phi|varphi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Phi|Psi|Omega")


def _content_token(tok: str) -> bool:
    """A maths token that carries a reading (a letter, digit, Greek letter, operator) — not structure or spacing."""
    t = tok.strip()
    return bool(re.fullmatch(r"[A-Za-z0-9]{1,3}|[+\-=<>/*!|',.]|\\(" + _GREEK + r"|times|cdot|pm|mp|int|sum|prod|partial|"
                             r"nabla|infty|leq|geq|neq|approx|sim|in|subset|cup|cap|to|rightarrow|Rightarrow)", t))


def mark_uncertain(tokens: list, profile: Profile | None = None) -> tuple[str, list[dict], list[dict]]:
    """Insert uncertainty sentinels into the raw model output. Returns (text, marks, profile_actions)."""
    text = "".join(t[0] for t in tokens)
    starts, pos = [], 0
    for t in tokens:
        starts.append(pos)
        pos += len(t[0])
    spans = _math_spans(text)

    def math_seg(i):
        for s, e, cs in spans:
            if s <= i < e:
                return s, e, cs
        return None

    word_marks: dict[tuple[int, int], dict] = {}
    math_marks: dict[int, dict] = {}
    for k, (tok, p, alts) in enumerate(tokens):
        st = tok.strip()
        if not st or p >= max(P_WORD, P_MATH):
            continue
        a0 = starts[k] + (len(tok) - len(tok.lstrip()))
        seg = math_seg(a0)
        others = [(a, q) for a, q in alts if a.strip() and a.strip() != st and q >= ALT_MIN]
        if seg is None:
            if p >= P_WORD or not re.search(r"[A-Za-zÄÖÜäöüß]", st) or st.startswith("\\"):
                continue
            word_alts = [(a.strip(), q) for a, q in others if re.fullmatch(r"[A-Za-zÄÖÜäöüß\-]+", a.strip())
                         and a.strip().lower() != st.lower()]
            if not word_alts:
                continue                               # hesitation about formatting/punctuation, not about the word
            ws, we = a0, a0 + len(st)
            while ws > 0 and re.match(r"[A-Za-zÄÖÜäöüß\-]", text[ws - 1]):
                ws -= 1
            while we < len(text) and re.match(r"[A-Za-zÄÖÜäöüß\-]", text[we]):
                we += 1
            if ws > 0 and text[ws - 1] == "\\" or re.search(r"\\(begin|end)\{$", text[max(0, ws - 8):ws]):
                continue                               # a LaTeX command or environment name, not a written word
            whole = ws == a0 and we == a0 + len(st)
            m = word_marks.setdefault((ws, we), {"p": p, "alts": []})
            m["p"] = min(m["p"], p)
            if whole:
                m["alts"] += [a for a, _ in word_alts if a not in m["alts"]]
        else:
            others = [(a, q) for a, q in others if _content_token(a) and _content_token(tok)
                      and a.strip().lstrip("\\") != st.lstrip("\\")]
            if p >= P_MATH or not others:
                continue
            s, e, cs = seg
            m = math_marks.setdefault(cs, {"p": p, "alts": [], "seg": (s, e)})
            m["p"] = min(m["p"], p)
            for a, _ in others[:2]:
                inner_start = cs
                body = text[inner_start:e]
                rel = starts[k] - inner_start
                alt_body = body[:rel] + a + body[rel + len(tok):]
                alt_inner = re.sub(r"(\$\$|\$|\\\]|\\\)|\\end\{\w+\*?\})$", "", alt_body).strip()
                if alt_inner and alt_inner not in m["alts"]:
                    m["alts"].append(alt_inner)
    marks: list[dict] = []
    actions: list[dict] = []
    inserts: list[tuple[int, str]] = []
    for (ws, we), m in sorted(word_marks.items()):
        word = text[ws:we]
        if profile is not None and not profile.empty:
            new, act = profile.resolve(word, m["alts"], m["p"])
            if act:
                actions.append({"reading": word, "result": new, "action": act, "p": round(m["p"], 3)})
                if new != word:
                    inserts.append((ws, "\ue003" + str(len(actions) - 1) + "\ue004"))   # replacement placeholder
                    inserts.append((we, "\ue005"))
                continue
        idx = len(marks)
        marks.append({"kind": "word", "reading": word, "alts": m["alts"][:4], "p": round(m["p"], 3)})
        inserts.append((ws, LF.S_OPEN + str(idx) + LF.S_SEP))
        inserts.append((we, LF.S_CLOSE))
    for cs, m in sorted(math_marks.items()):
        idx = len(marks)
        marks.append({"kind": "math", "alts": m["alts"][:3], "p": round(m["p"], 3)})
        inserts.append((cs, LF.S_OPEN + str(idx) + LF.S_SEP + LF.S_CLOSE))
    out = text
    for at, s in sorted(inserts, key=lambda x: -x[0]):
        out = out[:at] + s + out[at:]
    # profile replacements: ⟨\ue003 k \ue004 old \ue005⟩ → new word
    out = re.sub("\ue003(\\d+)\ue004(.*?)\ue005", lambda mm: actions[int(mm.group(1))]["result"], out, flags=re.S)
    return out, marks, actions


# ---- reading a band ----------------------------------------------------------------------------------------------------

async def read_band(llm, band_img: Image.Image, *, profile: Profile | None, lang: str, subject: str = "",
                    previous_tail: str = "") -> dict:
    language = "German" if lang == "de" else "English"
    cont = ""
    if previous_tail.strip():
        cont = ("\nThe strip above ended with (for context only, do not repeat it):\n" + previous_tail[-300:] + "\n")
    prof = ("\n" + profile.prompt_block(lang) + "\n") if profile is not None and not profile.empty else ""
    prompt = BAND_PROMPT.format(subject=(subject + " ") if subject else "", language=language, continuation=cont, profile=prof)
    msgs = []
    if profile is not None and not profile.empty:
        msgs += profile.example_messages(lambda p: P.to_b64(Image.open(p), max_side=900))
    msgs.append({"role": "user", "content": prompt, "images": [P.to_b64(band_img, max_side=2300)]})
    r = await llm.chat_detailed("vision", msgs, options={"temperature": 0.0, "num_ctx": 12288, "num_predict": 2500})
    tokens = r["tokens"]
    if tokens and "".join(t[0] for t in tokens).strip():
        raw, marks, actions = mark_uncertain(tokens, profile)
    else:
        raw, marks, actions = r["text"], [], []
    raw = strip_reply(raw)
    if is_meta_reply(r["text"]):
        return {"raw": "", "marks": [], "profile_actions": [], "mean_p": None, "tokens": len(tokens), "plain": "", "empty": True}
    words = [t for t in tokens if t[0].strip()]
    mean_p = sum(t[1] for t in words) / len(words) if words else None
    return {"raw": raw, "marks": marks, "profile_actions": actions, "mean_p": mean_p, "tokens": len(tokens),
            "plain": strip_reply(r["text"])}


# ---- locating uncertain readings for the review crops -------------------------------------------------------------------

LOCATE_PROMPT = ('In this handwritten strip, find where each of the following readings is written. Output a JSON list '
                 '[{{"n": number, "bbox_2d": [x1, y1, x2, y2]}}] with coordinates 0-1000 relative to the image; skip '
                 'readings you cannot find.\n{items}')


async def locate(llm, band_img: Image.Image, readings: list[str]) -> dict[int, tuple[float, float, float, float]]:
    from ..llm import parse_json
    if not readings:
        return {}
    items = "\n".join(f"{i + 1}. {r[:120]}" for i, r in enumerate(readings))
    raw = await llm.chat("vision", [{"role": "user", "content": LOCATE_PROMPT.format(items=items)}],
                         images=[P.to_b64(band_img, max_side=1400)], options={"temperature": 0.0, "num_ctx": 8192})
    try:
        data = parse_json(strip_reply(raw))
    except ValueError:
        return {}
    out = {}
    items = [it for it in (data if isinstance(data, list) else []) if isinstance(it, dict)]
    import difflib
    used: set[int] = set()
    for pos, it in enumerate(items):
        try:
            x0, y0, x1, y1 = [max(0.0, min(1000.0, float(v))) / 1000 for v in (it.get("bbox_2d") or it.get("bbox"))]
        except (TypeError, ValueError):
            continue
        if not (x1 > x0 and y1 > y0):
            continue
        n = None
        if str(it.get("n", "")).strip().isdigit():
            n = int(it["n"]) - 1
        else:                                      # the model often answers with the reading as "label" instead of "n"
            lab = str(it.get("label") or it.get("text") or it.get("reading") or "")
            if lab:
                scores = [(difflib.SequenceMatcher(None, lab, r).ratio(), i) for i, r in enumerate(readings) if i not in used]
                if scores and max(scores)[0] >= 0.6:
                    n = max(scores)[1]
            if n is None and len(items) == len(readings):
                n = pos
        if n is not None and 0 <= n < len(readings) and n not in used:
            used.add(n)
            out[n] = (x0, y0, x1, y1)
    return out


# ---- equations: second, independent reading -------------------------------------------------------------------------

def display_equations(latex: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), (m.group(1) or m.group(3) or "").strip())
            for m in re.finditer(r"\\\[(.+?)\\\]|\\begin\{(align|gather)\*?\}(.+?)\\end\{\2\*?\}", latex, re.S)]


async def check_equations(llm, band_img: Image.Image, latex: str) -> list[dict]:
    """Locate each displayed equation, read the crop with TexTeller and compare with the page reading.
    Returns [{"index", "reading", "texteller", "confidence", "distance", "agree", "box"}]."""
    from ..notebook.recognize import tex_distance
    from ..notebook.texteller import TexTeller
    eqs = display_equations(latex)
    if not eqs:
        return []
    tt = await asyncio.to_thread(TexTeller.get)
    boxes = await locate(llm, band_img, [re.sub(r"\s+", " ", e[2]) for e in eqs])
    out = []
    W, H = band_img.size
    for i, (_, _, tex) in enumerate(eqs):
        box = boxes.get(i)
        rec = {"index": i, "reading": tex, "texteller": None, "confidence": None, "distance": None, "agree": None,
               "box": box}
        if box and tt is not None:
            x0, y0, x1, y1 = box
            c = band_img.crop((int(max(0, x0 - 0.01) * W), int(max(0, y0 - 0.02) * H),
                               int(min(1, x1 + 0.01) * W), int(min(1, y1 + 0.02) * H)))
            try:
                r = await asyncio.to_thread(tt.recognize, c)
                rec["texteller"], rec["confidence"] = r.get("latex"), r.get("confidence")
                d = tex_distance(tex.replace("&", "").replace("\\\\", ""), (r.get("latex") or "").replace("&", "").replace("\\\\", ""))
                rec["distance"] = round(d, 3)
                rec["agree"] = d <= 0.12
            except Exception:  # noqa: BLE001 - the second reading is a check, never a requirement
                pass
        out.append(rec)
    return out
