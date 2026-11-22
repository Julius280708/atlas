"""Make model-written LaTeX body code safe to compile, without changing its content.

A small scanner tracks text vs. maths mode and the environment stack:
  * text mode: _ ^ # % & (outside tables/alignments) are escaped, Unicode symbols become LaTeX
  * maths mode: Unicode symbols become maths commands, $$…$$ becomes \\[…\\]
  * environments: unknown ones are unwrapped, mismatched \\end is repaired, open ones are closed
  * preamble-level commands (\\documentclass, \\usepackage, \\begin{document}, …) are removed
  * Markdown remnants (# headings, **bold**, "- " lists) are converted
  * headings get the writer's own numbering: \\section{1.1 Titel} → \\nsection{1.1}{Titel}
Uncertainty sentinels (U+E000…U+E002) pass through unchanged in both modes.
"""
from __future__ import annotations

import re

from ..notebook.latex import text_char, unicode_math

S_OPEN, S_SEP, S_CLOSE = "\ue000", "\ue001", "\ue002"
SENTINELS = S_OPEN + S_SEP + S_CLOSE

MATH_ENVS = {"equation", "equation*", "align", "align*", "gather", "gather*", "multline", "multline*", "flalign*"}
INNER_MATH_ENVS = {"cases", "pmatrix", "bmatrix", "vmatrix", "Vmatrix", "matrix", "smallmatrix", "array", "aligned",
                   "split", "gathered", "dcases", "rcases"}
TEXT_ENVS = {"itemize", "enumerate", "description", "definition", "theorem", "lemma", "corollary", "example", "remark",
             "note", "proof", "tabular", "tabularx", "center", "quote", "figure", "table", "tikzpicture", "axis",
             "minipage", "flushleft", "flushright", "originalskizze"}
TABLE_ENVS = {"tabular", "tabularx", "array"}
VERBATIM_ENVS = {"tikzpicture", "axis"}          # TikZ code is passed through untouched
ENV_ALIASES = {"satz": "theorem", "beispiel": "example", "bemerkung": "remark", "folgerung": "corollary",
               "merke": "note", "beweis": "proof", "korollar": "corollary", "theorem*": "theorem", "definition*": "definition",
               "bsp": "example", "lemma*": "lemma", "displaymath": "equation*", "eqnarray": "align", "eqnarray*": "align*"}
FORBIDDEN = re.compile(r"\\(documentclass|usepackage|maketitle|tableofcontents|input|include|write18|immediate|openout|"
                       r"newcommand|renewcommand|def|title|author|date|pagestyle|thispagestyle|clearpage|newpage)\b(\[[^\]]*\])?(\{[^{}]*\})?")
HEADING_NUM = re.compile(r"^\s*((?:§\s*)?\d+(?:\.\d+)*\.?|[A-Za-z]\)|[IVX]+\.|§\s*\d+\.?)\s+(.+)$", re.S)


EXTRA_MATH = {"↯": "\\lightning ", "≙": "\\entspricht ", "⇔": "\\Leftrightarrow ", "⟹": "\\Longrightarrow ",
              "∡": "\\measuredangle ", "∠": "\\angle ", "⊥": "\\perp ", "∥": "\\parallel ", "≡": "\\equiv ",
              "∅": "\\emptyset ", "ℝ": "\\mathbb{R}", "ℕ": "\\mathbb{N}", "ℤ": "\\mathbb{Z}", "ℚ": "\\mathbb{Q}",
              "ℂ": "\\mathbb{C}", "°": "^{\\circ}", "∘": "\\circ ", "∝": "\\propto ", "≪": "\\ll ", "≫": "\\gg "}
EXTRA_TEXT = {k: "$" + v.strip() + "$" for k, v in EXTRA_MATH.items() if k != "°"}


def _text_inner(ch: str) -> str:
    import unicodedata
    if ord(ch) <= 127:
        return ch
    if unicodedata.category(ch) in ("Mn", "Cf", "Cc", "Co"):
        return ""                               # zero-width / combining / private characters
    if ch in EXTRA_TEXT:
        return EXTRA_TEXT[ch]
    t = text_char(ch)
    if t == r"\textbf{?}":
        m = unicode_math(ch)
        return f"\\ensuremath{{{m}}}" if m else ""
    return t


def _markdown_remnants(s: str) -> str:
    lines = s.split("\n")
    out, in_list = [], False
    for ln in lines:
        m = re.match(r"^\s*(#{1,4})\s+(.*)$", ln)
        if m:
            cmd = {1: "section", 2: "subsection", 3: "subsubsection", 4: "subsubsection"}[len(m.group(1))]
            ln = f"\\{cmd}{{{m.group(2).strip()}}}"
        b = re.match(r"^\s*[-•*]\s+(.*)$", ln)
        if b and not re.match(r"^\s*-\s*\$", ln):
            if not in_list:
                out.append("\\begin{itemize}")
                in_list = True
            out.append("\\item " + b.group(1))
            continue
        if in_list and ln.strip() and not ln.lstrip().startswith("\\item"):
            if re.match(r"^\s{2,}\S", ln):          # continuation line of the previous item
                out.append(ln)
                continue
            out.append("\\end{itemize}")
            in_list = False
        out.append(ln)
    if in_list:
        out.append("\\end{itemize}")
    s = "\n".join(out)
    s = re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", s)
    s = re.sub(r"```(?:latex|tex)?", "", s)
    return s


def _headings(s: str) -> str:
    def rep(m):
        level, title = m.group(1), m.group(2).strip()
        # a heading is one line: when the reader wrapped a whole block in \\section{…}, the heading ends with its first
        # line and the rest stays body text (found in the final V4 evaluation, 11-11 Religion p3: a list inside the
        # heading argument broke the compilation — after the measurement; V3 the same)
        rest = ""
        if "\n" in title:
            title, rest = title.split("\n", 1)
            title, rest = title.strip(), "\n" + rest.strip()
        # headings are bold already: drop emphasis the model copied from underlining/highlighting
        for _ in range(2):
            title = re.sub(r"\\(term|textbf|underline|emph|textit|uline)\{((?:[^{}]|\{[^{}]*\})*)\}", r"\2", title)
        title = title.replace("\\ ", " ").strip()
        num = ""
        hm = HEADING_NUM.match(title)
        if hm and len(hm.group(2).strip()) > 1:
            num, title = hm.group(1).strip(), hm.group(2).strip()
        return f"\\n{level}{{{num}}}{{{title}}}" + rest
    return re.sub(r"\\((?:sub){0,2}section)\*?\{((?:[^{}]|\{[^{}]*\})*)\}", rep, s)


_UML = {"a": "ä", "o": "ö", "u": "ü", "A": "Ä", "O": "Ö", "U": "Ü"}


def text_umlauts(s: str) -> str:
    """TeX umlaut escapes written by the reader (`Gef\\"uhl`, `\\"{a}`, `\\ss{}`) → the UTF-8 letters, so the source,
    the search text and the review match what is typeset (seen in block reading, 8 times in 16 pages)."""
    s = re.sub(r'\\"\{?([aouAOU])\}?', lambda m: _UML[m.group(1)], s)
    return re.sub(r"\\ss(?:\{\}|\b ?)", "ß", s)


def sanitize(src: str) -> str:
    s = src.replace("\r\n", "\n")
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S)
    s = re.sub(r"^\s*```(?:latex|tex)?\s*\n?|\n?\s*```\s*$", "", s.strip())
    s = re.sub(r"\\begin\{document\}|\\end\{document\}", "", s)
    s = FORBIDDEN.sub("", s)
    s = _markdown_remnants(s)
    s = text_umlauts(s)
    s = s.replace("$$", "\x01")                        # display-math dollars, resolved by the scanner
    out: list[str] = []
    env: list[str] = []
    math: str | None = None                            # None | "$" | "\\[" | "\\(" | env name
    open_dollar = 0
    i, n = 0, len(s)

    def in_table() -> bool:
        return any(e in TABLE_ENVS or e in MATH_ENVS or e in INNER_MATH_ENVS for e in env)

    while i < n:
        c = s[i]
        if env and env[-1] in VERBATIM_ENVS and not s.startswith("\\end{" + env[-1] + "}", i):
            # inside TikZ: copy verbatim up to the matching \end
            j = s.find("\\end{" + env[-1] + "}", i)
            if j < 0:
                out.append(s[i:])
                i = n
                continue
            out.append(s[i:j])
            i = j
            continue
        if c == "\x01":                                # $$
            if math is None:
                out.append("\\[")
                math = "\\["
            elif math == "\\[":
                out.append("\\]")
                math = None
            else:
                out.append(" ")
            i += 1
            continue
        if c == "\\":
            m = re.match(r"\\(begin|end)\{([^{}]+)\}", s[i:])
            if m:
                kind, name = m.group(1), m.group(2).strip()
                name = ENV_ALIASES.get(name.lower(), name)
                known = name in MATH_ENVS or name in INNER_MATH_ENVS or name in TEXT_ENVS
                if kind == "begin":
                    if not known:
                        i += m.end()                   # unknown environment: unwrap
                        # its optional argument (e.g. [Titel]) becomes text
                        continue
                    if name in MATH_ENVS:
                        if math is not None:           # display env nested in maths: drop it
                            i += m.end()
                            continue
                        math = name
                    if name in INNER_MATH_ENVS and math is None:
                        out.append("\\[")          # e.g. pmatrix in text: give it a display
                        math = "\\[auto"
                    env.append(name)
                    out.append(f"\\begin{{{name}}}")
                    i += m.end()
                    continue
                # \end
                if not known or name not in env:
                    i += m.end()
                    continue
                while env and env[-1] != name:         # close anything left open inside
                    inner = env.pop()
                    if inner in MATH_ENVS and math == inner:
                        math = None
                    out.append(f"\\end{{{inner}}}")
                env.pop()
                out.append(f"\\end{{{name}}}")
                if name in MATH_ENVS and math == name:
                    math = None
                if name in INNER_MATH_ENVS and math == "\\[auto" and not any(e in INNER_MATH_ENVS for e in env):
                    out.append("\\]")
                    math = None
                i += m.end()
                continue
            two = s[i:i + 2]
            if two in ("\\[", "\\("):
                if math is None:
                    math = two
                    out.append(two)
                i += 2
                continue
            if two in ("\\]", "\\)"):
                if math in ("\\[", "\\("):
                    out.append(two)
                    math = None
                i += 2
                continue
            m = re.match(r"\\([A-Za-z]+|.)", s[i:])
            tok = m.group(0) if m else "\\"
            if math is not None and tok in ("\\text", "\\textrm", "\\textit", "\\textbf", "\\mathrm", "\\operatorname",
                                            "\\mbox") and s[i + len(tok):i + len(tok) + 1] == "{":
                # a text argument inside maths keeps its letters (umlauts) — copy the balanced group as text
                j, depth = i + len(tok) + 1, 1
                while j < n and depth:
                    depth += {"{": 1, "}": -1}.get(s[j], 0)
                    j += 1
                inner = s[i + len(tok) + 1:j - 1]
                inner = re.sub(r"(?<!\\)\$((?:[^$\\]|\\.)*?)(?<!\\)\$", r"\\ensuremath{\1}", inner)   # no nested $…$
                out.append(tok + "{" + "".join(_text_inner(ch) for ch in inner) + "}")
                i = j
                continue
            if tok == "\\":
                out.append("\\textbackslash{}" if math is None else "")
            else:
                out.append(tok)
            i += len(tok)
            continue
        if c == "$":
            if math is None:
                math = "$"
                open_dollar = len(out)
                out.append("$")
            elif math == "$":
                math = None
                out.append("$")
            else:
                out.append(" ")                        # stray $ inside display maths
            i += 1
            continue
        if c in SENTINELS:
            out.append(c)
            i += 1
            continue
        if math is None:
            if c in "_^#%":
                out.append({"_": "\\_", "^": "\\textasciicircum{}", "#": "\\#", "%": "\\%"}[c])
            elif c == "&" and not in_table():
                out.append("\\&")
            elif c in EXTRA_TEXT:
                out.append(EXTRA_TEXT[c])
            elif ord(c) > 127:
                out.append(text_char(c))
            else:
                out.append(c)
        else:
            if c in "#%":
                out.append("\\" + c)
            elif c in EXTRA_MATH:
                out.append(EXTRA_MATH[c])
            elif ord(c) > 127:
                rep = unicode_math(c)
                out.append((rep + " ") if rep and rep.startswith("\\") else (rep or ""))
            elif c == "\n" and math == "$":
                out.append(" ")                        # inline maths never spans lines
            else:
                out.append(c)
        i += 1
    if math == "$":
        if "".join(out[open_dollar + 1:]).strip():
            out.append("$")
        else:
            del out[open_dollar]                      # a lone trailing "$": closing it would give "$$" (display maths)
    elif math in ("\\[", "\\[auto"):
        out.append("\\]")
    elif math == "\\(":
        out.append("\\)")
    while env:
        out.append(f"\\end{{{env.pop()}}}")
        if math and math not in ("$", "\\[", "\\(", "\\[auto"):
            math = None
    t = "".join(out)
    t = _balance_braces(t)
    t = _headings(t)
    t = _line_breaks(t)
    t = _orphan_items(t)
    t = _stray_tags(t)
    t = _multiline_displays(t)
    t = _label_headings(t)
    t = _env_titles(t)
    # a sentence put into display maths as \text{...}: it is text
    t = re.sub(r"\\\[\s*\\text\{([^{}$]*)\}\s*\\\]", lambda m: m.group(1).strip(), t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    t = re.sub(r"\\\[\s*\\\]", "", t)
    return t.strip()


ENV_WORDS = {"definition": r"Definition|Def\.?", "theorem": r"Satz|Theorem", "lemma": r"Lemma",
             "corollary": r"Folgerung|Korollar|Corollary", "example": r"Beispiele?|Bsp\.?|Example",
             "remark": r"Bemerkung|Bem\.?|Remark", "note": r"Merke|Note", "proof": r"Beweis|Bew\.?|Proof"}


def _multiline_displays(t: str) -> str:
    """\\[ a \\\\ b \\] keeps one line in LaTeX (the \\\\ is ignored): the writer's lines become gather*/align*."""
    def rep(m):
        body = m.group(1)
        # top-level \\ only (not inside an environment such as cases/pmatrix/aligned)
        depth, top = 0, False
        for tok in re.finditer(r"\\begin\{|\\end\{|\\\\", body):
            if tok.group(0) == "\\begin{":
                depth += 1
            elif tok.group(0) == "\\end{":
                depth -= 1
            elif depth == 0:
                top = True
        if not top:
            return m.group(0)
        env = "align*" if re.search(r"(?<!\\)&", re.sub(r"\\begin\{(\w+\*?)\}.*?\\end\{\1\}", "", body, flags=re.S)) else "gather*"
        return f"\\begin{{{env}}}{body}\\end{{{env}}}"
    return re.sub(r"(?<!\\)\\\[(.*?)(?<!\\)\\\]", rep, t, flags=re.S)


def _stray_tags(t: str) -> str:
    """\\tag{…} written after a display formula moves into it; any other \\tag outside maths becomes "(…)"."""
    t = re.sub(r"\\\]\s*\\tag\{((?:[^{}]|\{[^{}]*\})*)\}", lambda m: " \\tag{" + m.group(1).replace("$", "") + "} \\]", t)
    out, pos = [], 0
    for m in re.finditer(r"\\tag\{((?:[^{}]|\{[^{}]*\})*)\}", t):
        before = t[:m.start()]
        inside = before.count("\\[") > before.count("\\]") or len(re.findall(r"\\begin\{(equation|align|gather)", before)) > \
            len(re.findall(r"\\end\{(equation|align|gather)", before))
        out.append(t[pos:m.start()])
        out.append(m.group(0) if inside else "(" + m.group(1) + ")")
        pos = m.end()
    out.append(t[pos:])
    return "".join(out)


def _label_headings(t: str) -> str:
    """Labels written as headings: \\nsection{}{Definition 2: Die Zahl …} → definition environment; a heading that is only
    a label (\\nsection{}{Folgerung}) → run-in bold label."""
    def rep(m):
        num, title = m.group(2).strip(), m.group(3).strip()
        if num:
            return m.group(0)
        for env, words in ENV_WORDS.items():
            mm = re.match(r"^(?:\\textbf\{)?(" + words + r")\}?\s*([0-9]+[a-z]?|[IVX]+)?\s*[:.]?\s*(.*)$", title, re.S)
            if not mm:
                continue
            label, no, rest = mm.group(1), (mm.group(2) or "").strip(), mm.group(3).strip()
            if rest:
                return f"\\begin{{{env}}}" + (f"[{no}]" if no else "") + f"\n{rest}\n\\end{{{env}}}"
            return "\\par\\noindent\\textbf{" + label + (" " + no if no else "") + ":}"
        return m.group(0)
    return re.sub(r"\\n((?:sub){0,2}section)\{([^{}]*)\}\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}", rep, t)


def _env_titles(t: str) -> str:
    """\begin{definition}[Definition 3:] → \begin{definition}[3] (the environment already prints its name)."""
    def rep(m):
        env, arg = m.group(1), m.group(2)
        words = ENV_WORDS.get(env)
        body = ""
        if words:
            arg = re.sub(r"^\s*(?:" + words + r")\s*", "", arg).strip().rstrip(":").strip()
            mm = re.match(r"^([0-9]+[a-z]?|[IVX]+)\s*[:.]\s*(.+)$", arg, re.S)
            if mm and len(mm.group(2).split()) > 3:          # content written into the title: it belongs to the body
                arg, body = mm.group(1), mm.group(2).strip() + " "
        return f"\\begin{{{env}}}" + (f"[{arg}]" if arg else "") + (" " + body if body else "")
    return re.sub(r"\\begin\{(\w+)\}\[([^\]]*)\]", rep, t)


def _line_breaks(t: str) -> str:
    """Handwritten line breaks written as \\\\ outside tables/maths become paragraph breaks."""
    out, depth = [], 0
    for ln in t.split("\n"):
        opens = len(re.findall(r"\\begin\{(?:tabular|tabularx|array|align\*?|gather\*?|cases|aligned|pmatrix|bmatrix|vmatrix|matrix|split|multline\*?)\}", ln))
        closes = len(re.findall(r"\\end\{(?:tabular|tabularx|array|align\*?|gather\*?|cases|aligned|pmatrix|bmatrix|vmatrix|matrix|split|multline\*?)\}", ln))
        inside = depth > 0 or opens > 0 or "\\[" in ln
        depth = max(0, depth + opens - closes)
        if not inside and re.search(r"\\\\\s*$", ln):
            ln = re.sub(r"\s*\\\\\s*$", "", ln)
            out.append(ln)
            if not ln.lstrip().startswith("\\item"):
                out.append("")
            continue
        out.append(ln)
    return "\n".join(out)


def _orphan_items(t: str) -> str:
    r"""\item outside any list (a list continued from the previous strip) gets its own itemize."""
    lines, out, depth, opened = t.split("\n"), [], 0, False
    for ln in lines:
        depth += len(re.findall(r"\\begin\{(?:itemize|enumerate|description)\}", ln))
        if ln.lstrip().startswith("\\item") and depth == 0 and not opened:
            out.append("\\begin{itemize}")
            opened = True
        elif opened and ln.strip() and not ln.lstrip().startswith("\\item") and not ln.startswith(("  ", "\t")) \
                and depth == 0 and not re.match(r"\s*(\$|\\\[|\\unsicher|[a-zäöüA-ZÄÖÜ])", ln):
            out.append("\\end{itemize}")
            opened = False
        depth -= len(re.findall(r"\\end\{(?:itemize|enumerate|description)\}", ln))
        depth = max(0, depth)
        out.append(ln)
    if opened:
        out.append("\\end{itemize}")
    return "\n".join(out)


def _balance_braces(t: str) -> str:
    out, depth = [], 0
    i = 0
    while i < len(t):
        c = t[i]
        if c == "\\" and i + 1 < len(t):
            out.append(t[i:i + 2])
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            if depth == 0:
                i += 1
                continue                               # unmatched closing brace
            depth -= 1
        out.append(c)
        i += 1
    return "".join(out) + "}" * depth


# ---- uncertainty sentinels → review macros ---------------------------------------------------------------------------

PRUEFEN_FORMULA = "Formel unsicher gelesen"
PRUEFEN_SECOND = "Zweiter Leser liest die Formel anders"
PRUEFEN_UNCONFIRMED = "Formel nicht unabhängig bestätigt"
_MATH_SEG = re.compile(r"((?<!\\)\$(?:[^$\\]|\\.)+?(?<!\\)\$|(?<!\\)\\\[.*?(?<!\\)\\\]|\\begin\{(equation|align|gather|multline)\*?\}.*?\\end\{\2\*?\})", re.S)
_SENT = re.compile(S_OPEN + r"(\d+)" + S_SEP + r"(.*?)" + S_CLOSE, re.S)


def strip_sentinels(t: str) -> str:
    """Remove uncertainty placeholders of the main reader's raw text (used where a reading is taken without its marks:
    formula candidates, paragraph texts, joined line readings). Left in, pdflatex fails on the private-use characters
    and the whole line is commented out (measured: the formula ledger re-inserted such formulas on 3 V3 pages)."""
    if not t or not any(ch in t for ch in SENTINELS):
        return t
    t = re.sub(S_OPEN + r"\d+" + S_SEP, "", t)
    return t.replace(S_CLOSE, "").replace(S_OPEN, "").replace(S_SEP, "")


def apply_marks(t: str, marks: list[dict]) -> tuple[str, list[dict]]:
    """Replace sentinels with \\unsicher / \\pruefen. marks[i] = {"alts": [...], ...}. Returns text and a list of
    flagged items (kind word|inline_math|display_math, reading, alternatives)."""
    flagged: list[dict] = []

    def math_rep(m):
        seg = m.group(0)
        idx = [int(x) for x in re.findall(S_OPEN + r"(\d+)" + S_SEP, seg)]
        if not idx:
            return seg
        clean = re.sub(S_OPEN + r"\d+" + S_SEP, "", seg)
        clean = clean.replace(S_CLOSE, "")
        alts = [a for k in idx if k < len(marks) for a in marks[k].get("alts", [])]
        if seg.startswith("$"):
            marker = f"\\unsicher{{{clean}}}"
            flagged.append({"kind": "inline_math", "reading": clean, "alternatives": alts[:4], "marker": marker})
            return marker
        marker = "\\pruefen{" + PRUEFEN_FORMULA + "}" + clean
        flagged.append({"kind": "display_math", "reading": clean, "alternatives": alts[:4], "marker": marker})
        return marker

    t = _MATH_SEG.sub(math_rep, t)

    def word_rep(m):
        k, word = int(m.group(1)), m.group(2)
        alts = marks[k].get("alts", []) if k < len(marks) else []
        marker = f"\\unsicher[{_esc_alt(', '.join(alts[:3]))}]{{{word}}}" if alts else f"\\unsicher{{{word}}}"
        flagged.append({"kind": "word", "reading": word, "alternatives": alts[:4], "marker": marker})
        return marker

    t = _SENT.sub(word_rep, t)
    t = re.sub("[" + SENTINELS + "]", "", t)
    return t, flagged


def _esc_alt(s: str) -> str:
    # alternatives are typeset in the review list: plain text, no brackets that end the optional argument
    s = s.replace("]", ")").replace("[", "(")
    out = []
    in_math = False
    for c in s:
        if c == "$":
            in_math = not in_math
            out.append(c)
        elif not in_math and c in "_^#%&":
            out.append("\\" + c if c not in "^" else "\\textasciicircum{}")
        elif not in_math and c == "\\":
            out.append("\\textbackslash{}")
        elif not in_math and c in "{}":
            continue
        elif not in_math and ord(c) > 127:
            out.append(text_char(c))
        else:
            out.append(c)
    if in_math:
        out.append("$")
    return "".join(out)
