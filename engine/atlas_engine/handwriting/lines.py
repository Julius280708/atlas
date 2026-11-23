"""Handwriting V2 — every written region of a page is read on its own by two independent readers.

Measured on the user's five reference pages (tests/live, DEVELOPMENT_LOG "Handwriting studio V2"):
  * reading one line at a time is far more faithful than reading strips of several lines, and qwen3-vl:8b-instruct
    reads this handwriting best of the locally available models (text CER 0.16 vs 0.24 for qwen3.5 strips);
  * the reader is often confidently wrong, so token probability alone misses most errors. A second reader of a
    different model (qwen3.5:9b) reads the same crop; where the two disagree, the passage is marked with the other
    reading as alternative. Agreement is not proof (both can make the same mistake — e.g. the writer's "t" read as
    "+" by both), so known confusions from the personal profile and simple mathematical consistency checks mark
    passages even when both readers agree;
  * nothing disappears silently: every region gets an output, the second reading fills a region the first reader
    returned empty, and a formula only the second reader found is inserted and marked. A region nobody could read is
    shown as an explicitly labelled crop of the original (\\originalzeile), never as invented text.
"""
from __future__ import annotations

import difflib
import re

from PIL import Image

from . import latexfix as LF
from . import layout as L
from . import pages as P
from . import reader as R
from .personal import Profile, example_class

PRIMARY_PROMPT = r"""You transcribe one cut-out of a handwritten {subject}page (normally a single line, sometimes a small
block) into LaTeX body code.

Faithfulness (most important):
- Write exactly what is written, character by character. Never correct, complete, summarise, translate or explain.
  Keep the writer's language ({language}), spelling, abbreviations ("Bsp.", "bzw.", "z.B.", "NS", "HOP") and symbols.
- Crossed-out or scribbled-over text: leave it out. Printed paper elements (logos such as BRUNNEN): leave out.
- A word you cannot read at all: \unleserlich
- Annotations with arrows pointing at parts of a formula: write them after the formula in parentheses.

LaTeX:
- A numbered heading ("1.2 Funktionsscharen", "§ 1. ...", "a) Die imaginäre Einheit"): \section{{<number exactly as
  written> <title>}}. A label at the start of the line ("Definition 3:", "Satz 2:", "Bsp.:", "Beweis:"): keep it as
  written, as plain text.
- A line starting with a dash or bullet: keep it as "- ...". An arrow: $\Rightarrow$ / $\rightarrow$.
- Mathematics: inline $...$ (also single variables like $a$ in a sentence); a line that is only a formula: \[ ... \];
  several aligned formula lines: \begin{{align*}} ... \end{{align*}}. Fractions \frac, roots \sqrt{{}}, overlines
  \overline{{}}, vectors \vec{{}}, chemistry \ce{{}}, "=!" as \overset{{!}}{{=}}, ≙ as \entspricht.
- No preamble, no comments, no Markdown.
- If the cut-out contains no handwriting: %LEER. If it is a drawing (graph, sketch): %ABBILDUNG
{profile}
Output only the LaTeX code."""

SECOND_PROMPT = ("Transcribe the handwriting in this image exactly as written (German school/university notes). Keep the "
                 "writer's spelling, abbreviations and symbols; never correct or complete anything. Crossed-out text: leave "
                 "it out. Plain text stays plain text; mathematics in LaTeX between $...$; a line that is only a formula: "
                 "\\[ ... \\]. If it contains no handwriting, output %LEER. Output only the transcription.")

MATH_AGREE = 0.12                 # normalised edit distance below which two formula readings agree
WORD_RE = re.compile(r"[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß\-]*")


# ---- reading --------------------------------------------------------------------------------------------------------------

def crop_for(img: Image.Image, region: L.Region, regions: list[L.Region]) -> Image.Image:
    """Region crop with margin; rows of neighbouring regions are painted white (no half-visible lines).

    The region's own box is never painted: inside its own rows only the part of a neighbour's box that lies outside
    the region's x-range is painted. Painting whole rows erased the region itself whenever a narrow neighbour (a frame
    side kept as a sketch) spanned its rows — V5 Phase 1: 9 regions on 4 of 26 pages had ≥ 50 % of their rows painted,
    their readings were empty ("Diese Darstellung heißt Polarform …" on 21-10 VK p2)."""
    from PIL import ImageDraw
    x0, y0, x1, y1 = region.box
    h = y1 - y0
    cx0, cy0 = max(0, x0 - 25), max(0, int(y0 - 0.25 * h) - 8)
    cx1, cy1 = min(img.width, x1 + 25), min(img.height, int(y1 + 0.25 * h) + 8)
    c = img.crop((cx0, cy0, cx1, cy1))
    d = ImageDraw.Draw(c)
    for o in regions:
        if o is region:
            continue
        oy0, oy1 = o.box[1], o.box[3]
        if oy1 <= cy0 or oy0 >= cy1:
            continue
        a, b = max(oy0, cy0), min(oy1, cy1)
        if oy0 >= y1:
            a = max(a, y1)
        if oy1 <= y0:
            b = min(b, y0)
        if b <= a:
            continue
        # rows above / below the region: whole width (as before)
        for ra, rb in ((a, min(b, y0)), (max(a, y1), b)):
            if rb > ra:
                d.rectangle((0, ra - cy0, c.width, rb - cy0), fill="white")
        # rows the region itself occupies: only the neighbour's box outside the region's x-range
        ra, rb = max(a, y0), min(b, y1)
        if rb > ra:
            ox0, ox1 = max(o.box[0], cx0), min(o.box[2], cx1)
            for xa, xb in ((ox0, min(ox1, x0)), (max(ox0, x1), ox1)):
                if xb > xa:
                    d.rectangle((xa - cx0, ra - cy0, xb - cx0, rb - cy0), fill="white")
    return c


def _echoes_example(text: str, profile: Profile) -> bool:
    norm = lambda t: re.sub(r"[\s$\\{}\[\]]+", "", t).lower()  # noqa: E731
    out = norm(text)
    if len(out) < 3:
        return False
    for ex in profile.examples:
        e = norm(ex.get("text") or "")
        if e and difflib.SequenceMatcher(None, out, e, autojunk=False).ratio() >= 0.85:
            return True
    return False


_NG_WORD = re.compile(r"[A-Za-zÄÖÜäöüß0-9]+")


def _words(tex: str) -> list[str]:
    """Written words of a reading (LaTeX commands removed), lower case — the unit of the copy checks."""
    return [w.lower() for w in _NG_WORD.findall(re.sub(r"\\[A-Za-z]+", " ", tex or ""))]


def ngrams(tex: str, n: int = 4) -> set[tuple[str, ...]]:
    """Runs of n written words with at least two real words (number runs like '0 0 0 3' recur in any maths page)."""
    w = [x for x in _words(tex) if len(x) >= 2 or x.isdigit()]
    grams = (tuple(w[i:i + n]) for i in range(len(w) - n + 1))
    return {g for g in grams if sum(1 for x in g if len(x) >= 3 and not x.isdigit()) >= 2}


def leak_check(reading: str, second: str, example_texts: list[str], neighbour_seconds: list[str], n: int = 4) -> dict:
    """Signs that a reading is not (only) what is written in this crop. Measured failure: with personal image
    examples the reader copied sentences of the examples ("gibt es keine Extrempunkte") into unrelated pages and read
    neighbouring lines instead of the cropped one.

      example     a run of n words that occurs in a personal example text but not in this crop's second reading
                  (also a short reading completely contained in an example text)
      neighbour   a run of n words that the second reader found in a NEIGHBOURING region but not in this one
      unlocated   the second reader read a clearly different text in the same crop (word overlap < 25 %)
    The second reader never sees the personal examples, so it is the independent witness of what the crop contains."""
    own, sec = ngrams(reading, n), ngrams(second, n)
    ex = set().union(*(ngrams(t, n) for t in example_texts)) if example_texts else set()
    nb = set().union(*(ngrams(t, n) for t in neighbour_seconds)) if neighbour_seconds else set()
    ex_hits = sorted(" ".join(g) for g in own if g in ex and g not in sec)
    rw, sw = _words(reading), _words(second)
    if not ex_hits and 2 <= len(rw) < n:
        joined = " ".join(rw)
        if any(joined in " ".join(_words(t)) for t in example_texts) and joined not in " ".join(sw):
            ex_hits = [joined]
    nb_hits = sorted(" ".join(g) for g in own if g in nb and g not in sec and g not in ex)
    unlocated = False
    if len(sw) >= 3 and len(rw) >= 4:
        sm = difflib.SequenceMatcher(None, rw, sw, autojunk=False)
        overlap = sum(b.size for b in sm.get_matching_blocks()) / max(1, min(len(rw), len(sw)))
        unlocated = overlap < 0.25
    return {"example": ex_hits[:5], "neighbour": nb_hits[:5], "unlocated": unlocated}


def degenerate(text: str) -> bool:
    """A reader caught in a loop (often on crossed-out lines): '$\\mathrm{A}$ $\\mathrm{B}$ $\\mathrm{C}$ …' or the same few
    tokens repeated. Such output is not a reading."""
    toks = re.findall(r"\S+", text)
    if len(toks) >= 12 and len(set(toks)) / len(toks) < 0.3:
        return True
    singles = re.findall(r"\$\s*(?:\\math(?:rm|bf|it)\{)?[A-Za-z]\}?\s*\$", text)
    return len(singles) >= 6 and len(singles) >= 0.5 * max(1, len(toks))


async def read_primary(llm, model: str | None, crop: Image.Image, *, profile: Profile | None, lang: str,
                       subject: str = "", second: str | None = None) -> dict:
    """second = the second reader's text for this crop (already read in pass A): decides whether the personal
    examples shown are formula lines or prose lines."""
    language = "German" if lang == "de" else "English"
    prof = ("\n" + profile.prompt_block(lang) + "\n") if profile is not None and not profile.empty else ""
    prompt = PRIMARY_PROMPT.format(subject=(subject + " ") if subject else "", language=language, profile=prof)
    msgs = []
    if profile is not None and not profile.empty:
        cls = example_class(second) if second else None     # unknown → no images (except in legacy mode)
        msgs += profile.example_messages(lambda p: P.to_b64(Image.open(p), max_side=900), cls)
    msgs.append({"role": "user", "content": prompt, "images": [P.to_b64(crop, max_side=1400)]})
    r = await llm.chat_detailed("vision", msgs, model=model, options={"temperature": 0.0, "num_ctx": 8192, "num_predict": 900})
    text = r["text"]
    tokens = r["tokens"]
    if R.is_meta_reply(text) or text.strip().startswith("%LEER"):
        return {"raw": "", "marks": [], "profile_actions": [], "mean_p": None, "plain": "", "empty": True, "figure": False}
    if text.strip().startswith("%ABBILDUNG"):
        return {"raw": "", "marks": [], "profile_actions": [], "mean_p": None, "plain": "", "empty": True, "figure": True}
    if profile is not None and not profile.empty and _echoes_example(text, profile):
        # the reader copied one of the personal example transcriptions (happens on nearly empty crops): not a reading
        return {"raw": "", "marks": [], "profile_actions": [], "mean_p": None, "plain": text[:200], "empty": True,
                "figure": False, "echo": True}
    if degenerate(text):
        return {"raw": "", "marks": [], "profile_actions": [], "mean_p": None, "plain": text[:200], "empty": True,
                "figure": False, "degenerate": True}
    if tokens and "".join(t[0] for t in tokens).strip():
        raw, marks, actions = R.mark_uncertain(tokens, profile)
    else:
        raw, marks, actions = text, [], []
    words = [t for t in tokens if t[0].strip()]
    return {"raw": R.strip_reply(raw), "marks": marks, "profile_actions": actions,
            "mean_p": (sum(t[1] for t in words) / len(words)) if words else None,
            "plain": R.strip_reply(text), "empty": False, "figure": False}


async def read_second(llm, model: str | None, crop: Image.Image) -> str:
    msgs = [{"role": "user", "content": SECOND_PROMPT, "images": [P.to_b64(crop, max_side=1400)]}]
    r = await llm.chat_detailed("vision", msgs, model=model, options={"temperature": 0.0, "num_ctx": 8192, "num_predict": 700})
    t = R.strip_reply(r["text"])
    if R.is_meta_reply(t) or t.startswith("%LEER"):
        return ""
    return t


# ---- formula pass (hybrid configuration, hw.formula_pass) --------------------------------------------------------------

FORMULA_PROMPT = ("This cut-out shows one handwritten mathematical expression (school / university mathematics, German "
                  "notes). Transcribe it into LaTeX exactly as written, symbol by symbol: every sign, exponent, index, "
                  "fraction, root, bracket and decimal comma. Never simplify, solve, correct or complete it. Output only "
                  "the LaTeX of the expression without $ or \\[ \\] delimiters. If the cut-out contains no mathematics, "
                  "output %LEER.")
FORMULA_AGREE = 0.05


def formula_only(text: str) -> str | None:
    """The expression of a reading that consists of one formula and nothing else (no words outside maths), else None."""
    t = (text or "").strip()
    if not t:
        return None
    segs = math_list(t)
    if segs:
        rest = t
        for a, b, _, _ in reversed(segs):
            rest = rest[:a] + " " + rest[b:]
        if re.search(r"[A-Za-zÄÖÜäöüß]{2,}", re.sub(r"\\[A-Za-z]+", " ", rest)) or len(segs) != 1:
            return None
        return segs[0][2].strip() or None
    if _mathy(t) and not re.search(r"[A-Za-zÄÖÜäöüß]{4,}", re.sub(r"\\[A-Za-z]+", " ", t)):
        return t
    return None


def formula_crop(crop: Image.Image, min_h: int = 220) -> Image.Image:
    """Small formulas are enlarged (thin strokes of exponents and indices become several pixels wide)."""
    if crop.height >= min_h:
        return crop
    f = min_h / max(1, crop.height)
    return crop.resize((round(crop.width * f), round(crop.height * f)), Image.LANCZOS)


async def read_formula(llm, model: str | None, crop: Image.Image, examples: list[dict] | None = None) -> str:
    """Formula-only reading of an isolated formula region. examples: confirmed formula corrections of the writer (image
    + LaTeX) — only real confirmations, shown only for this formula pass, never for text lines."""
    msgs: list[dict] = []
    for ex in examples or []:
        try:
            msgs.append({"role": "user", "content": FORMULA_PROMPT, "images": [P.to_b64(Image.open(ex["image"]), max_side=900)]})
            msgs.append({"role": "assistant", "content": ex["text"].strip().strip("$")})
        except OSError:
            continue
    msgs.append({"role": "user", "content": FORMULA_PROMPT, "images": [P.to_b64(formula_crop(crop), max_side=1400)]})
    r = await llm.chat_detailed("vision", msgs, model=model, options={"temperature": 0.0, "num_ctx": 8192, "num_predict": 400})
    t = R.strip_reply(r["text"]).strip()
    if not t or t.startswith("%LEER") or R.is_meta_reply(t):
        return ""
    t = re.sub(r"^\$+|\$+$", "", t).strip()
    t = re.sub(r"^\\\[|\\\]$", "", t).strip()
    return t


def formula_vote(main: str | None, second: str | None, third: str | None) -> tuple[str, str]:
    """2-of-3 decision for an isolated formula → (chosen expression, decision):
      agree     the formula reading matches the main reading (kept)
      majority  the formula reading matches the second reading and the main reading does not → majority reading
      main      no majority against the main reading (kept; consensus/review decide as before)"""
    from ..notebook.recognize import tex_distance
    if not main or not third:
        return main or "", "main"
    if tex_distance(main, third) <= FORMULA_AGREE:
        return main, "agree"
    if second and tex_distance(second, third) <= FORMULA_AGREE and tex_distance(main, second) > FORMULA_AGREE:
        return third, "majority"
    return main, "main"


# ---- comparison helpers ------------------------------------------------------------------------------------------------

NON_TEXT_ARG = re.compile(r"\\(begin|end|label|ref|eqref|cite|includegraphics|originalzeile|pruefen|tag|ABBILDUNG|hspace|vspace|"
                          r"textcolor|color|ce|url|href)\*?(\[[^\]]*\])?\{[^{}]*\}")


def _mask_spans(tex: str) -> list[tuple[int, int]]:
    """Spans that are not written words: maths, command names, arguments that are LaTeX syntax (environment names,
    labels, file names, review notes)."""
    spans = [(m.start(), m.end()) for m in LF._MATH_SEG.finditer(tex)]
    spans += [(m.start(), m.end()) for m in NON_TEXT_ARG.finditer(tex)]
    spans += [(m.start(), m.end()) for m in re.finditer(r"\\[A-Za-z@]+\*?(\[[^\]]*\])?", tex)]
    return spans


def text_words(tex: str) -> list[tuple[int, int, str]]:
    spans = _mask_spans(tex)
    out = []
    for m in WORD_RE.finditer(tex):
        if any(a <= m.start() < b for a, b in spans):
            continue
        out.append((m.start(), m.end(), m.group(0)))
    return out


def plain_word_spans(text: str) -> list[tuple[int, int, str]]:
    """Words of a reading with their positions (maths and LaTeX syntax blanked with spaces of equal length)."""
    blank = lambda m: " " * (m.end() - m.start())  # noqa: E731
    t = LF._MATH_SEG.sub(blank, text)
    t = NON_TEXT_ARG.sub(blank, t)
    t = re.sub(r"\\[A-Za-z@]+\*?(\[[^\]]*\])?", blank, t)
    return [(m.start(), m.end(), m.group(0)) for m in WORD_RE.finditer(t)]


def plain_words(text: str) -> list[str]:
    t = LF._MATH_SEG.sub(" ", text)
    t = NON_TEXT_ARG.sub(" ", t)
    t = re.sub(r"\\[A-Za-z@]+\*?(\[[^\]]*\])?", " ", t)
    return WORD_RE.findall(t)


def math_list(tex: str) -> list[tuple[int, int, str, bool]]:
    out = []
    for m in LF._MATH_SEG.finditer(tex):
        seg = m.group(0)
        display = not seg.startswith("$")
        inner = re.sub(r"^\$|\$$|^\\\[|\\\]$|^\\begin\{\w+\*?\}|\\end\{\w+\*?\}$", "", seg).strip()
        out.append((m.start(), m.end(), inner, display))
    return out


def _norm_word(w: str) -> str:
    return w.lower().strip("-")


def confusion_pairs(a: str, b: str) -> list[tuple[str, str]]:
    """Character substitutions between two formula readings (after normalisation), e.g. [("t", "+")]."""
    from ..notebook.recognize import norm_tex
    x, y = norm_tex(a), norm_tex(b)
    pairs = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if op == "replace" and (i2 - i1) <= 3 and (j2 - j1) <= 3:
            pairs.append((x[i1:i2], y[j1:j2]))
        elif op in ("delete", "insert") and max(i2 - i1, j2 - j1) <= 2:
            pairs.append((x[i1:i2] or "∅", y[j1:j2] or "∅"))
    return pairs[:3]


def numeric_check(tex: str) -> bool | None:
    """For a formula with only numbers: do all '='-separated parts have the same value? None if not checkable."""
    t = re.sub(r"\\(cdot|times)", "*", tex)
    t = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"((\1)/(\2))", t)
    t = t.replace("^", "**").replace("{", "(").replace("}", ")").replace("\\left", "").replace("\\right", "")
    parts = [p.strip() for p in t.split("=")]
    if len(parts) < 2 or not all(parts) or not all(re.fullmatch(r"[0-9+\-*/(). ]+", p) for p in parts):
        return None
    try:
        vals = [eval(p, {"__builtins__": {}}, {}) for p in parts]  # noqa: S307 - digits and operators only (checked above)
    except Exception:  # noqa: BLE001
        return None
    return all(abs(v - vals[0]) < 1e-9 * max(1, abs(vals[0])) for v in vals)


def brackets_balanced(tex: str) -> bool:
    t = re.sub(r"\\[{}]|\\left.|\\right.", "", tex)
    depth = {"(": 0, "[": 0}
    for ch in t:
        if ch == "(":
            depth["("] += 1
        elif ch == ")":
            depth["("] -= 1
        if depth["("] < 0:
            return False
    return depth["("] == 0


# ---- consensus ------------------------------------------------------------------------------------------------------------

def consensus(tex: str, second: str, profile: Profile | None, lang: str = "de",
              allow_missing: bool = True) -> tuple[str, list[dict], dict]:
    """Mark passages where the second reading disagrees, plus mathematical inconsistencies and known confusions.
    tex = sanitised primary reading with review markers already applied. Returns (tex, new items, stats)."""
    items: list[dict] = []
    stats = {"word_disagree": 0, "math_disagree": 0, "math_agree": 0, "math_unchecked": 0, "math_inconsistent": 0,
             "known_confusion": 0}
    vocab = profile.vocabulary if profile is not None and not profile.empty else set()
    inserts: list[tuple[int, int, str, dict]] = []
    missing_words: list[str] = []
    marked = [(m.start(), m.end()) for m in re.finditer(r"\\(unsicher(\[[^\]]*\])?\{(?:[^{}]|\{[^{}]*\})*\}|pruefen\{[^{}]*\})", tex)]

    def is_marked(a: int, b: int) -> bool:
        return any(x <= a < y or x < b <= y for x, y in marked)

    # words
    if second:
        pw = text_words(tex)
        sws = plain_word_spans(second)
        sw = [w for _, _, w in sws]
        sm = difflib.SequenceMatcher(None, [_norm_word(w[2]) for w in pw], [_norm_word(w) for w in sw], autojunk=False)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            # words only the second reader saw (the main reader skipped a line or part of it): kept, marked
            if allow_missing and ((op == "insert" and (j2 - j1) >= 3) or (op == "replace" and (j2 - j1) - (i2 - i1) >= 4)):
                a_, b_ = sws[j1][0], sws[j2 - 1][1]
                if j2 < len(sws) and second[b_:sws[j2][0]].strip(" ").startswith((")", ".", ",", ";", ":")):
                    b_ += len(second[b_:sws[j2][0]]) - len(second[b_:sws[j2][0]].lstrip(" ").lstrip(").,;:"))
                a_ = second.rfind("(", max(0, a_ - 2), a_) if second[max(0, a_ - 2):a_].strip() == "(" else a_
                chunk = [_norm_word(w) for w in sw[j1:j2]]
                main_words = [_norm_word(w[2]) for w in pw]
                found = sum(x.size for x in difflib.SequenceMatcher(None, chunk, main_words, autojunk=False).get_matching_blocks())
                if found >= 0.7 * len(chunk):
                    # the main reader has these words at another position (it put a line of the block elsewhere):
                    # a reordering, not missing text — inserting it again would duplicate the line
                    stats["text_reordered"] = stats.get("text_reordered", 0) + 1
                    continue
                missing_words.append(re.sub(r"\s+", " ", second[a_:b_]).strip())
                continue
            if op != "replace" or (i2 - i1) > 3 or (j2 - j1) > 3:
                continue
            alts = sw[j1:j2]
            for k in range(i1, i2):
                a, b, w = pw[k]
                if is_marked(a, b) or len(w) < 2 or w in vocab or w.lower() in {v.lower() for v in vocab}:
                    continue
                alt = alts[min(k - i1, len(alts) - 1)] if alts else ""
                if not alt or _norm_word(alt) == _norm_word(w):
                    continue
                marker = f"\\unsicher[{LF._esc_alt(alt)}]{{{w}}}"
                inserts.append((a, b, marker, {"kind": "word", "reading": w, "alternatives": [alt], "marker": marker,
                                               "source": "disagreement"}))
                stats["word_disagree"] += 1
    # formulas
    from ..notebook.recognize import tex_distance
    second_math = [despace(m[2]) for m in math_list(LF.sanitize(second))] if second else []
    used = set()
    known = profile.confusions if profile is not None and not profile.empty else {}
    for a, b, inner, display in math_list(tex):
        if is_marked(a, b) or not inner.strip():
            continue
        reasons, alts = [], []
        best, bd = None, 9.0
        for j, s in enumerate(second_math):
            if j in used:
                continue
            d = tex_distance(inner, s)
            if d < bd:
                best, bd = j, d
        far_pair = (best is not None and bd > 0.6 and len(second_math) == len(math_list(tex)) and _mathy(second_math[best]))
        if best is not None and (bd <= 0.6 or far_pair):
            used.add(best)
            if bd > MATH_AGREE:
                pairs = confusion_pairs(inner, second_math[best])
                what = ", ".join(f"„{x}“ oder „{y}“".replace("*", "·") for x, y in pairs if x != "∅" and y != "∅")
                reasons.append(("Leser uneinig" + (": " + what + "?" if what else "")) if lang == "de" else "Readers disagree")
                alts.append(second_math[best])
                stats["math_disagree"] += 1
            else:
                stats["math_agree"] += 1
        elif second:
            stats["math_unchecked"] += 1
            if display:
                reasons.append(LF.PRUEFEN_UNCONFIRMED)
        ok = numeric_check(inner)
        if ok is False:
            reasons.append("Rechnung geht nicht auf – Lesung prüfen" if lang == "de" else "Arithmetic does not hold – check")
            stats["math_inconsistent"] += 1
        if not brackets_balanced(inner):
            reasons.append("Klammern unvollständig" if lang == "de" else "Unbalanced brackets")
            stats["math_inconsistent"] += 1
        if not reasons and known:
            # both readers agree, but the formula contains a symbol this writer's handwriting is known to be misread as
            hits = [f"„{x}“ (oft für „{y}“)" for x, y in known.items() if x and x in inner]
            if hits:
                reasons.append("Bekannte Verwechslung: " + ", ".join(hits[:2]))
                stats["known_confusion"] += 1
        if not reasons:
            continue
        seg = tex[a:b]
        why = LF._esc_alt("; ".join(dict.fromkeys(reasons)))[:150]
        if display:
            marker = "\\pruefen{" + why + "}" + seg
            kind = "display_math"
        else:
            marker = f"\\unsicher[{LF._esc_alt(', '.join('$' + x + '$' for x in alts[:2]) or why)}]{{{seg}}}"
            kind = "inline_math"
        inserts.append((a, b, marker, {"kind": kind, "reading": seg if display else seg, "alternatives": alts[:3],
                                       "marker": marker, "source": "consensus", "why": "; ".join(reasons)}))
    # primary formulas without a counterpart while the second reader has unmatched formulas in the same region:
    # the readers saw the same formula differently (e.g. one read nonsense) → mark with the other reading
    left = [j for j, s_ in enumerate(second_math) if j not in used and _mathy(s_)]
    if left:
        for a, b, inner, display in math_list(tex):
            if not left or is_marked(a, b) or any(x[0] == a for x in inserts) or not inner.strip():
                continue
            j = left.pop(0)
            used.add(j)
            seg = tex[a:b]
            why = "Leser uneinig" if lang == "de" else "Readers disagree"
            if display:
                marker = "\\pruefen{" + why + "}" + seg
                kind = "display_math"
            else:
                marker = f"\\unsicher[{LF._esc_alt('$' + second_math[j] + '$')}]{{{seg}}}"
                kind = "inline_math"
            inserts.append((a, b, marker, {"kind": kind, "reading": seg, "alternatives": [second_math[j]], "marker": marker,
                                           "source": "consensus", "why": why}))
            stats["math_disagree"] += 1
    # formulas only the second reader found (the first reader dropped them)
    plain_primary = " ".join(w[2].lower() for w in text_words(tex))
    missing = [s for j, s in enumerate(second_math) if allow_missing and j not in used and _mathy(s)
               and all(tex_distance(s, m[2]) > 0.6 for m in math_list(tex))
               and not _words_present(s, plain_primary)]
    for a, b, marker, item in sorted(inserts, key=lambda x: -x[0]):
        tex = tex[:a] + marker + tex[b:]
        items.insert(0, item)
    if stats.get("text_reordered"):
        note = ("Zeilenreihenfolge prüfen – die Leser geben die Zeilen in anderer Reihenfolge wieder" if lang == "de"
                else "Check the line order – the readers give the lines in a different order")
        marker = "\\pruefen{" + note + "}"
        tex = marker + tex
        items.append({"kind": "region", "reading": "", "alternatives": [second], "marker": marker, "source": "line_order",
                      "why": note})
    for words in missing_words:
        note = ("Text nur vom zweiten Leser gelesen – Position prüfen" if lang == "de"
                else "Text read only by the second reader – check position")
        body = LF.sanitize(words)
        marker = "\\pruefen{" + note + "}" + body
        tex = tex.rstrip() + "\n\n" + marker
        items.append({"kind": "region", "reading": body, "alternatives": [], "marker": marker, "source": "second_only"})
        stats["text_second_only"] = stats.get("text_second_only", 0) + 1
    for s in missing:
        note = "Formel nur vom zweiten Leser gefunden" if lang == "de" else "Formula found only by the second reader"
        marker = "\\pruefen{" + note + "}\\[ " + s + " \\]"
        tex = tex.rstrip() + "\n" + marker
        items.append({"kind": "display_math", "reading": "\\[ " + s + " \\]", "alternatives": [], "marker": marker,
                      "source": "second_only"})
        stats.setdefault("math_second_only", 0)
        stats["math_second_only"] += 1
    return tex, items, stats


def _mathy(s: str) -> bool:
    """Looks like a formula (operators, digits, maths commands) rather than a sentence wrapped in maths delimiters."""
    words = re.findall(r"[A-Za-zÄÖÜäöüß]{4,}", re.sub(r"\\[A-Za-z]+", " ", s))
    signal = len(re.findall(r"[=<>+\-*/^_]|\\(frac|sqrt|sum|int|cdot|Rightarrow|leq|geq|neq|pm)|\d", s))
    return signal >= 2 and len(words) <= 2


def despace(s: str, force: bool = False) -> str:
    """'F _ { A n z i e h u n g } = q ^ { + }' → 'F_{Anziehung} = q^{+}' (spaces kept only after command names)."""
    if not (force or _spaced_ocr(s)):
        return s
    toks = s.split(" ")
    out = ""
    for t in toks:
        if not t:
            continue
        if out and (re.search(r"\\[A-Za-z]+$", out) and re.match(r"[A-Za-z]", t) or t in ("=", "+", "-", "\\cdot", "<", ">")
                    or out.endswith(("=", "+", "<", ">"))):
            out += " "
        out += t
    return out


def _spaced_ocr(s: str) -> bool:
    """'f _ { a } ( x ) = ...' — token-spaced OCR style; on empty paper the second reader produces such fantasy formulas,
    so a formula found only in this style is not inserted as missing content."""
    return len(re.findall(r"(?:^|\s)[\w{}^_](?=\s)", s)) >= 8


def _words_present(s: str, plain_primary: str) -> bool:
    ws = [w.lower() for w in re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", re.sub(r"\\[A-Za-z]+", " ", s))]
    return bool(ws) and sum(1 for w in ws if w in plain_primary) >= 0.6 * len(ws)


def word_box(region_box: tuple[int, int, int, int], plain: str, word: str) -> tuple[int, int, int, int]:
    """Approximate position of a word inside a region (review crop): the text line that contains it gets its share of
    the region's height, the word its share of that line's width (character offset), widened to at least 3 line heights
    and 15 % of the region. V5: the old one-line rule gave a narrow strip across all lines of a multi-line region (seen
    in the V4 visual inspection: a word crop that did not show the word)."""
    x0, y0, x1, y1 = region_box
    lines_ = [ln for ln in (plain or "").split("\n") if ln.strip()] or [plain or ""]
    li = next((k for k, ln in enumerate(lines_) if word in ln), None)
    if li is None or not word:
        return region_box
    ln = lines_[li]
    lh = (y1 - y0) / len(lines_)
    ya, yb = y0 + li * lh, y0 + (li + 1) * lh
    w = x1 - x0
    i = ln.find(word)
    a = x0 + w * max(0.0, i / max(1, len(ln)) - 0.05)
    b = x0 + w * min(1.0, (i + len(word)) / max(1, len(ln)) + 0.05)
    need = max(3 * lh, 0.15 * w)
    if b - a < need:
        c = (a + b) / 2
        a, b = max(x0, c - need / 2), min(x1, c + need / 2)
    return int(a), int(ya), int(b), int(yb)
