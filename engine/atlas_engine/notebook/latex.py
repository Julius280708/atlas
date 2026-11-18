"""Structured blocks → compilable LaTeX, with automatic validation and repair.

Generation is deterministic. Validation compiles the document with the local
TeX distribution (latexmk + pdflatex — the same engine Overleaf uses by
default). Compiler errors are mapped back to the block that produced them; the
document assistant repairs only that block's LaTeX, and anything still failing
is preserved verbatim and flagged, so the exported source always compiles.
"""
from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import tempfile
from datetime import date
from pathlib import Path

from ..textutil import clip

ENV_NAMES = {
    "en": {"definition": "Definition", "theorem": "Theorem", "lemma": "Lemma", "corollary": "Corollary",
           "proposition": "Proposition", "example": "Example", "remark": "Remark", "observation": "Observation",
           "ai": "AI clarification", "verified": "Verified correction", "contents": "Contents", "diagram": "Diagram",
           "seepage": "see original page", "uncertain": "uncertain reading", "illegible": "illegible"},
    "de": {"definition": "Definition", "theorem": "Satz", "lemma": "Lemma", "corollary": "Korollar",
           "proposition": "Proposition", "example": "Beispiel", "remark": "Bemerkung", "observation": "Beobachtung",
           "ai": "KI-Erläuterung", "verified": "Geprüfte Korrektur", "contents": "Inhaltsverzeichnis", "diagram": "Skizze",
           "seepage": "siehe Originalseite", "uncertain": "unsichere Lesung", "illegible": "unleserlich"},
}

# Unicode that pdflatex cannot typeset in text mode → LaTeX
UNICODE_TEXT = {
    "→": r"$\rightarrow$", "←": r"$\leftarrow$", "⇒": r"$\Rightarrow$", "⇔": r"$\Leftrightarrow$", "↔": r"$\leftrightarrow$",
    "≤": r"$\leq$", "≥": r"$\geq$", "≠": r"$\neq$", "≈": r"$\approx$", "±": r"$\pm$", "×": r"$\times$", "·": r"$\cdot$",
    "∞": r"$\infty$", "∈": r"$\in$", "∉": r"$\notin$", "⊂": r"$\subset$", "⊆": r"$\subseteq$", "∪": r"$\cup$", "∩": r"$\cap$",
    "∀": r"$\forall$", "∃": r"$\exists$", "∑": r"$\sum$", "∫": r"$\int$", "√": r"$\sqrt{}$", "∂": r"$\partial$", "∇": r"$\nabla$",
    "α": r"$\alpha$", "β": r"$\beta$", "γ": r"$\gamma$", "δ": r"$\delta$", "ε": r"$\varepsilon$", "θ": r"$\theta$",
    "λ": r"$\lambda$", "μ": r"$\mu$", "π": r"$\pi$", "ρ": r"$\rho$", "σ": r"$\sigma$", "τ": r"$\tau$", "φ": r"$\varphi$",
    "ψ": r"$\psi$", "ω": r"$\omega$", "Δ": r"$\Delta$", "Σ": r"$\Sigma$", "Ω": r"$\Omega$", "Φ": r"$\Phi$", "Ψ": r"$\Psi$",
    "ħ": r"$\hbar$", "°": r"\textdegree{}", "€": r"\euro{}", "…": r"\ldots{}", "–": "--", "—": "---", "„": ",,", "“": "``",
    "”": "''", "‘": "`", "’": "'", "²": r"\textsuperscript{2}", "³": r"\textsuperscript{3}", "½": r"$\frac12$", "✓": r"$\checkmark$",
}
UNICODE_MATH = {k: v.strip("$") + " " for k, v in UNICODE_TEXT.items() if v.startswith("$")}
UNICODE_MATH.update({"²": "^{2}", "³": "^{3}", "·": r"\cdot ", "−": "-", "′": "'", "ℝ": r"\mathbb{R}", "ℕ": r"\mathbb{N}",
                     "ℤ": r"\mathbb{Z}", "ℚ": r"\mathbb{Q}", "ℂ": r"\mathbb{C}", "⟨": r"\langle ", "⟩": r"\rangle "})

PREAMBLE = r"""\documentclass[11pt,a4paper]{article}
\usepackage[utf8]{inputenc}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage[%(babel)s]{babel}
\usepackage{amsmath,amssymb,amsthm,mathtools}
\usepackage{physics}
\usepackage[margin=2.5cm]{geometry}
\usepackage{microtype}
\usepackage{booktabs}
\usepackage{graphicx}
\usepackage{xcolor}
\usepackage{eurosym}
\usepackage[most]{tcolorbox}
\usepackage[hidelinks]{hyperref}

%% Theorem-like environments
\theoremstyle{definition}
\newtheorem{definition}{%(definition)s}[section]
\newtheorem{example}[definition]{%(example)s}
\theoremstyle{plain}
\newtheorem{theorem}[definition]{%(theorem)s}
\newtheorem{lemma}[definition]{%(lemma)s}
\newtheorem{corollary}[definition]{%(corollary)s}
\newtheorem{proposition}[definition]{%(proposition)s}
\theoremstyle{remark}
\newtheorem{remark}[definition]{%(remark)s}
\newtheorem{observation}[definition]{%(observation)s}

%% Provenance: AI clarifications and verified corrections are visibly distinct from the original notes
\newtcolorbox{aiclarification}{colback=orange!4,colframe=orange!50!black,boxrule=0.4pt,arc=1pt,left=6pt,right=6pt,top=4pt,bottom=4pt,
  title={\small\sffamily %(ai)s},fonttitle=\bfseries,coltitle=orange!40!black,colbacktitle=orange!12}
\newtcolorbox{verifiedcorrection}[1][]{colback=green!3,colframe=green!40!black,boxrule=0.4pt,arc=1pt,left=6pt,right=6pt,top=4pt,bottom=4pt,
  title={\small\sffamily %(verified)s #1},fonttitle=\bfseries,coltitle=green!30!black,colbacktitle=green!10}
\newcommand{\uncertain}[1]{\textcolor{orange!80!black}{#1\textsuperscript{\,?}}}
\newcommand{\illegible}{\textcolor{orange!80!black}{[\textit{%(illegible)s}]}}

\title{%(title)s}
\author{%(author)s}
\date{%(date)s}
"""


import unicodedata

_GREEK = {"ALPHA": "alpha", "BETA": "beta", "GAMMA": "gamma", "DELTA": "delta", "EPSILON": "varepsilon", "ZETA": "zeta",
          "ETA": "eta", "THETA": "theta", "IOTA": "iota", "KAPPA": "kappa", "LAMDA": "lambda", "LAMBDA": "lambda", "MU": "mu",
          "NU": "nu", "XI": "xi", "OMICRON": "o", "PI": "pi", "RHO": "rho", "SIGMA": "sigma", "TAU": "tau", "UPSILON": "upsilon",
          "PHI": "varphi", "CHI": "chi", "PSI": "psi", "OMEGA": "omega"}
_SUP = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5", "⁶": "6", "⁷": "7", "⁸": "8", "⁹": "9", "⁺": "+", "⁻": "-", "ⁿ": "n", "ⁱ": "i"}
_SUB = {"₀": "0", "₁": "1", "₂": "2", "₃": "3", "₄": "4", "₅": "5", "₆": "6", "₇": "7", "₈": "8", "₉": "9", "₊": "+", "₋": "-", "ₙ": "n", "ᵢ": "i", "ⱼ": "j"}


def unicode_math(ch: str) -> str | None:
    """LaTeX (math mode) for a Unicode symbol, derived from its Unicode name."""
    if ch in UNICODE_MATH:
        return UNICODE_MATH[ch].strip()
    if ch in _SUP:
        return "^{" + _SUP[ch] + "}"
    if ch in _SUB:
        return "_{" + _SUB[ch] + "}"
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return None
    m = re.match(r"(?:MATHEMATICAL )?(SCRIPT|DOUBLE-STRUCK|BLACK-LETTER|FRAKTUR|BOLD|ITALIC|BOLD ITALIC|SANS-SERIF) (CAPITAL|SMALL) ([A-Z])$", name)
    if m:
        style, case, letter = m.groups()
        letter = letter if case == "CAPITAL" else letter.lower()
        cmd = {"SCRIPT": "mathcal", "DOUBLE-STRUCK": "mathbb", "BLACK-LETTER": "mathfrak", "FRAKTUR": "mathfrak",
               "BOLD": "mathbf", "ITALIC": "mathit", "BOLD ITALIC": "boldsymbol", "SANS-SERIF": "mathsf"}[style]
        if cmd in ("mathcal", "mathbb") and case == "SMALL":
            cmd = "mathit"
        return f"\\{cmd}{{{letter}}}"
    m = re.match(r"(?:MATHEMATICAL (?:BOLD |ITALIC )*)?GREEK (CAPITAL|SMALL) LETTER ([A-Z]+)", name)
    if m:
        g = _GREEK.get(m.group(2))
        if g:
            if m.group(1) == "CAPITAL":
                cap = g.replace("var", "").capitalize()
                return f"\\{cap}" if cap in ("Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Upsilon", "Phi", "Psi", "Omega") else cap[0]
            return f"\\{g}"
    base = unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode()
    return base or None


def text_char(ch: str) -> str:
    if ch in UNICODE_TEXT:
        return UNICODE_TEXT[ch]
    if ord(ch) < 0x250 or unicodedata.category(ch).startswith("Z"):
        return ch                     # Latin + Latin-1 + Latin Extended work with T1 fonts
    m = unicode_math(ch)
    if m:
        return "$" + m + "$" if (m.startswith("\\") or m.startswith(("^", "_"))) else m
    return r"\textbf{?}"


def escape_text(s: str) -> str:
    """Escape LaTeX specials in ordinary text (not maths)."""
    out = []
    for ch in s:
        if ch == "\\":
            out.append(r"\textbackslash{}")
        elif ch in "&%$#_{}":
            out.append("\\" + ch)
        elif ch == "~":
            out.append(r"\textasciitilde{}")
        elif ch == "^":
            out.append(r"\textasciicircum{}")
        elif ch in UNICODE_TEXT or ord(ch) >= 0x250:
            out.append(text_char(ch))
        else:
            out.append(ch)
    return "".join(out)


def clean_math(tex: str) -> str:
    out = []
    for ch in tex:
        if ord(ch) > 127:
            rep = unicode_math(ch)
            out.append((rep + " ") if rep and rep.startswith("\\") else (rep if rep is not None else ""))
        else:
            out.append(ch)
    tex = "".join(out)
    tex = re.sub(r"\[\?([^\]]*)\?\]", r"\1", tex)           # uncertainty markers inside maths: keep the reading
    tex = tex.replace("[illegible]", r"\square")
    tex = re.sub(r"\\label\{[^}]*\}", "", tex)
    tex = re.sub(r"\\(begin|end)\{(equation|align)\*?\}", "", tex)  # nested display envs are not allowed
    return tex.strip()


_INLINE_MATH = re.compile(r"\$\$(.+?)\$\$|\$([^$\n]+?)\$|\\\((.+?)\\\)", re.S)


def inline(md: str, lang: str = "en") -> str:
    """Markdown inline text (with $maths$) → LaTeX."""
    parts = []
    pos = 0
    for m in _INLINE_MATH.finditer(md):
        parts.append(("text", md[pos:m.start()]))
        tex = m.group(1) or m.group(2) or m.group(3) or ""
        parts.append(("math", tex))
        pos = m.end()
    parts.append(("text", md[pos:]))
    out = []
    names = ENV_NAMES.get(lang, ENV_NAMES["en"])
    for kind, val in parts:
        if kind == "math":
            out.append("$" + clean_math(val) + "$")
            continue
        t = re.sub(r"\[\?alt:.*?\?\]", "", val, flags=re.S)    # review artefacts never reach the LaTeX
        # protect markdown constructs before escaping
        tokens: list[str] = []

        def keep(latex: str) -> str:
            tokens.append(latex)
            return f"\x00{len(tokens) - 1}\x00"

        t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", lambda m: keep(r"\href{" + m.group(2).replace("%", r"\%").replace("#", r"\#") + "}{" + escape_text(m.group(1)) + "}"), t)
        t = re.sub(r"\[\?([^\]]*)\?\]", lambda m: keep(r"\uncertain{" + escape_text(m.group(1)) + "}"), t)
        t = re.sub(r"\[(?:illegible|unleserlich)\]", lambda m: keep(r"\illegible{}"), t, flags=re.I)
        t = re.sub(r"`([^`]+)`", lambda m: keep(r"\texttt{" + escape_text(m.group(1)) + "}"), t)
        t = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: keep(r"\textbf{" + escape_text(m.group(1) or m.group(2)) + "}"), t)
        t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])|(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])",
                   lambda m: keep(r"\emph{" + escape_text(m.group(1) or m.group(2)) + "}"), t)
        t = escape_text(t)
        t = re.sub(r"\x00(\d+)\x00", lambda m: tokens[int(m.group(1))], t)
        out.append(t)
    return "".join(out).replace("\n", " \n")


def _heading_cmd(level: int, shift: int) -> str:
    lv = max(1, level - shift)
    return {1: "section", 2: "subsection", 3: "subsubsection"}.get(lv, "paragraph")


def block_latex(b: dict, lang: str, shift: int, figures: dict[int, str]) -> str:
    t = b["type"]
    names = ENV_NAMES.get(lang, ENV_NAMES["en"])
    if b.get("verbatim"):
        body = b.get("latex") or b.get("text") or ""
        body = body.replace(r"\end{verbatim}", r"\end {verbatim}")
        return "% ATLAS: this block could not be typeset automatically and is reproduced verbatim — please review.\n" \
               "\\begin{verbatim}\n" + body + "\n\\end{verbatim}"
    if t == "heading":
        return f"\\{_heading_cmd(b.get('level', 2), shift)}{{{inline(b['text'], lang)}}}"
    if t == "paragraph":
        return inline(b["text"], lang)
    if t == "equation":
        tex = clean_math(b["latex"])
        if "\\\\" in tex and "&" not in tex and "\\begin{" not in tex:
            return "\\begin{gather}\n" + tex + "\n\\end{gather}"
        if "\\\\" in tex and "&" in tex:
            return "\\begin{align}\n" + tex + "\n\\end{align}"
        return "\\begin{equation}\n" + tex + "\n\\end{equation}"
    if t == "align":
        tex = clean_math(b["latex"])
        if "&" not in tex:
            return "\\begin{gather}\n" + tex + "\n\\end{gather}"
        return "\\begin{align}\n" + tex + "\n\\end{align}"
    if t == "list":
        env = "enumerate" if b.get("ordered") else "itemize"
        lines = [f"\\begin{{{env}}}"]
        nested = False
        for it in b["items"]:
            if it.startswith("  "):
                if not nested:
                    lines.append("  \\begin{itemize}")
                    nested = True
                lines.append("    \\item " + inline(it.strip(), lang))
            else:
                if nested:
                    lines.append("  \\end{itemize}")
                    nested = False
                lines.append("  \\item " + inline(it, lang))
        if nested:
            lines.append("  \\end{itemize}")
        lines.append(f"\\end{{{env}}}")
        return "\n".join(lines)
    if t == "table":
        cols = max([len(b["header"])] + [len(r) for r in b["rows"]]) if b["header"] else 1
        lines = ["\\begin{table}[h]", "\\centering", f"\\begin{{tabular}}{{{'l' * cols}}}", "\\toprule",
                 " & ".join(inline(c, lang) for c in b["header"] + [""] * (cols - len(b["header"]))) + " \\\\", "\\midrule"]
        for r in b["rows"]:
            r = r + [""] * (cols - len(r))
            lines.append(" & ".join(inline(c, lang) for c in r[:cols]) + " \\\\")
        lines += ["\\bottomrule", "\\end{tabular}", "\\end{table}"]
        return "\n".join(lines)
    if t == "figure":
        cap = inline(b.get("caption", ""), lang)
        img = b.get("image") or (figures.get(b.get("page")) if b.get("page") else None)
        if img:
            return ("\\begin{figure}[h]\n\\centering\n\\includegraphics[width=0.8\\linewidth]{" + img + "}\n"
                    f"\\caption{{{names['diagram']}: {cap}}}\n\\end{{figure}}")
        page = f" ({names['seepage']} {b['page']})" if b.get("page") else ""
        return f"\\begin{{center}}\\fbox{{\\parbox{{0.85\\linewidth}}{{\\centering\\small\\textit{{{names['diagram']}: {cap}{page}}}}}}}\\end{{center}}"
    if t in ("definition", "theorem", "lemma", "corollary", "proposition", "example", "remark", "observation"):
        opt = f"[{inline(b['title'], lang)}]" if b.get("title") else ""
        return f"\\begin{{{t}}}{opt}\n{_body(b['text'], lang, shift, figures)}\n\\end{{{t}}}"
    if t == "proof":
        return f"\\begin{{proof}}\n{_body(b['text'], lang, shift, figures)}\n\\end{{proof}}"
    return inline(b.get("text", ""), lang)


def _body(text: str, lang: str, shift: int, figures) -> str:
    """Environment bodies may themselves contain display maths and lists."""
    from .structure import parse

    inner = parse(text)
    return "\n\n".join(block_latex(x, lang, shift, figures) for x in inner)


def build(doc: dict, *, lang: str = "en", author: str = "", figures: dict[int, str] | None = None,
          bibliography: list[dict] | None = None) -> tuple[str, list[tuple[int, int, int]]]:
    """Return (tex, spans) — spans map block index → (start_line, end_line) in the .tex."""
    figures = figures or {}
    blocks = doc["blocks"]
    names = ENV_NAMES.get(lang, ENV_NAMES["en"])
    title = doc.get("title") or "Notes"
    # A single top-level heading equal to the title becomes the document title.
    h1 = [b for b in blocks if b["type"] == "heading" and b.get("level") == 1]
    shift = 0
    body_blocks = list(enumerate(blocks))
    if len(h1) == 1 and blocks and blocks[0] is h1[0]:
        title = h1[0]["text"]
        body_blocks = body_blocks[1:]
        shift = 1
    elif not h1:
        shift = 1 if any(b["type"] == "heading" and b.get("level") == 2 for b in blocks) else 0
    babel = "english,ngerman" if lang == "de" else "ngerman,english"
    pre = PREAMBLE % {**names, "babel": babel, "title": inline(title, lang), "author": escape_text(author),
                      "date": escape_text(doc.get("date") or date.today().strftime("%d.%m.%Y" if lang == "de" else "%d %B %Y"))}
    lines = pre.split("\n")
    lines += ["\\begin{document}", "\\maketitle"]
    if doc.get("subject"):
        lines.append("\\begin{center}\\small\\textsc{" + escape_text(doc["subject"]) + "}\\end{center}")
    if sum(1 for b in blocks if b["type"] == "heading") >= 4:
        lines += ["\\tableofcontents", "\\bigskip"]
    spans: list[tuple[int, int, int]] = []
    open_box = None
    for idx, b in body_blocks:
        origin = b.get("origin", "original")
        if origin != open_box:
            if open_box == "ai":
                lines.append("\\end{aiclarification}")
            elif open_box == "verified":
                lines.append("\\end{verifiedcorrection}")
            if origin == "ai":
                lines.append("\\begin{aiclarification}")
            elif origin == "verified":
                cite = f"[\\cite{{{b['cite']}}}]" if b.get("cite") else ""
                lines.append(f"\\begin{{verifiedcorrection}}{cite}")
            open_box = origin if origin in ("ai", "verified") else None
        start = len(lines) + 1
        chunk = block_latex(b, lang, shift, figures)
        lines += chunk.split("\n")
        lines.append("")
        spans.append((idx, start, len(lines)))
    if open_box == "ai":
        lines.append("\\end{aiclarification}")
    elif open_box == "verified":
        lines.append("\\end{verifiedcorrection}")
    if bibliography:
        lines += ["", "\\begin{thebibliography}{9}"]
        for ref in bibliography:
            lines.append(f"\\bibitem{{{ref['key']}}} {escape_text(ref.get('title', ''))}. "
                         f"\\url{{{ref.get('url', '')}}} ({'abgerufen' if lang == 'de' else 'accessed'} {escape_text(ref.get('accessed', ''))}).")
        lines.append("\\end{thebibliography}")
    lines.append("\\end{document}")
    return "\n".join(lines) + "\n", spans


# ---------------------------------------------------------------------------
# Compilation

def tex_available() -> str | None:
    for p in ("/Library/TeX/texbin/latexmk", shutil.which("latexmk") or ""):
        if p and Path(p).exists():
            return p
    return None


def compile_tex(tex: str, assets: dict[str, Path] | None = None, timeout: int = 120) -> dict:
    """Compile in a temporary directory. Returns {ok, errors[{line, message}], log, pdf(bytes|None)}."""
    latexmk = tex_available()
    if not latexmk:
        return {"ok": None, "errors": [], "log": "No TeX distribution found (install MacTeX or BasicTeX).", "pdf": None}
    with tempfile.TemporaryDirectory(prefix="atlas-tex-") as td:
        d = Path(td)
        (d / "main.tex").write_text(tex, encoding="utf-8")
        for rel, src in (assets or {}).items():
            dest = d / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        env = {"PATH": "/Library/TeX/texbin:/usr/bin:/bin:/opt/homebrew/bin", "HOME": str(Path.home())}
        try:
            r = subprocess.run([latexmk, "-pdf", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
                                "-norc", "main.tex"], cwd=d, capture_output=True, text=True, timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            return {"ok": False, "errors": [{"line": None, "message": "Compilation timed out."}], "log": "", "pdf": None}
        log = (d / "main.log").read_text(errors="replace") if (d / "main.log").exists() else r.stdout + r.stderr
        pdf = (d / "main.pdf").read_bytes() if (d / "main.pdf").exists() and r.returncode == 0 else None
        errors = []
        for m in re.finditer(r"^\./main\.tex:(\d+): (.+)$", log, re.M):
            errors.append({"line": int(m.group(1)), "message": m.group(2).strip()})
        if r.returncode != 0 and not errors:
            for m in re.finditer(r"^! (.+)$", log, re.M):
                lm = re.search(r"^l\.(\d+)", log[m.end():m.end() + 2000], re.M)
                errors.append({"line": int(lm.group(1)) if lm else None, "message": m.group(1).strip()})
        warnings = len(re.findall(r"LaTeX Warning", log))
        return {"ok": r.returncode == 0 and pdf is not None, "errors": errors, "log": log[-6000:], "pdf": pdf,
                "warnings": warnings}


REPAIR_SCHEMA = {"type": "object", "properties": {"fixed": {"type": "string"}}, "required": ["fixed"]}


def structural_problems(tex: str) -> list[str]:
    """Cheap checks that catch errors pdflatex reports without a usable line number."""
    probs = []
    t = re.sub(r"\\[{}]", "", tex)
    depth = 0
    for ch in t:
        depth += (ch == "{") - (ch == "}")
        if depth < 0:
            break
    if depth != 0:
        probs.append("unbalanced braces")
    if len(re.findall(r"\\left\b", tex)) != len(re.findall(r"\\right\b", tex)):
        probs.append("unmatched \\left/\\right")
    if sorted(re.findall(r"\\begin\{([^}]+)\}", tex)) != sorted(re.findall(r"\\end\{([^}]+)\}", tex)):
        probs.append("unmatched \\begin/\\end")
    return probs


def _block_source(b: dict) -> str:
    return b.get("latex") or b.get("text") or ""


def _bisect_failing(doc: dict, lang: str, author: str, figures, assets, bibliography) -> int | None:
    """Find the first block whose inclusion makes the document fail (errors without line numbers)."""
    blocks = doc["blocks"]
    lo, hi = 0, len(blocks)          # invariant: prefix of length lo compiles, length hi fails
    tex, _ = build({**doc, "blocks": []}, lang=lang, author=author, figures=figures, bibliography=bibliography)
    if not compile_tex(tex, assets)["ok"]:
        return None
    while hi - lo > 1:
        mid = (lo + hi) // 2
        tex, _ = build({**doc, "blocks": blocks[:mid]}, lang=lang, author=author, figures=figures, bibliography=bibliography)
        if compile_tex(tex, assets)["ok"]:
            lo = mid
        else:
            hi = mid
    return hi - 1


async def build_validated(llm, doc: dict, *, lang: str, author: str = "", figures: dict[int, str] | None = None,
                          assets: dict[str, Path] | None = None, bibliography: list[dict] | None = None,
                          max_rounds: int = 3) -> dict:
    """Build, compile, repair failing blocks, and guarantee a compiling result."""
    doc = {**doc, "blocks": [dict(b) for b in doc["blocks"]]}
    history = []
    # structural pre-check: fix what pdflatex would report without a line number
    for idx, b in enumerate(doc["blocks"]):
        src = _block_source(b)
        if b.get("verbatim") or not src:
            continue
        maths = src if b["type"] in ("equation", "align") else " ".join(m.group(0) for m in _INLINE_MATH.finditer(src))
        probs = structural_problems(maths)
        if probs:
            await _repair(llm, b, "; ".join(probs), history, idx, final=llm is None)
            if structural_problems(b.get("latex") if b["type"] in ("equation", "align") else
                                   " ".join(m.group(0) for m in _INLINE_MATH.finditer(b.get("text", "")))) and not b.get("verbatim"):
                b["verbatim"] = True
                b["needs_review"] = True
                history.append({"block": idx, "action": "verbatim", "error": "; ".join(probs)})
    for rnd in range(max_rounds + 1):
        tex, spans = build(doc, lang=lang, author=author, figures=figures, bibliography=bibliography)
        res = await asyncio.to_thread(compile_tex, tex, assets)
        if res["ok"] is None:
            return {"tex": tex, "ok": None, "log": res["log"], "pdf": None, "repairs": history, "doc": doc}
        if res["ok"]:
            return {"tex": tex, "ok": True, "log": res["log"], "pdf": res["pdf"], "repairs": history, "doc": doc,
                    "warnings": res.get("warnings", 0)}
        bad = set()
        for e in res["errors"]:
            for idx, a, z in spans:
                if e["line"] and a <= e["line"] <= z:
                    bad.add((idx, e["message"]))
        if not bad:
            culprit = await asyncio.to_thread(_bisect_failing, doc, lang, author, figures, assets, bibliography)
            if culprit is None:
                # error outside any block (preamble/bibliography) — nothing we can repair block-wise
                return {"tex": tex, "ok": False, "log": res["log"], "pdf": None, "repairs": history, "doc": doc,
                        "errors": res["errors"]}
            msg = res["errors"][0]["message"] if res["errors"] else "compilation failed"
            bad = {(culprit, msg)}
        for idx, msg in sorted(bad):
            await _repair(llm, doc["blocks"][idx], msg, history, idx, final=rnd >= max_rounds - 1)
    tex, _ = build(doc, lang=lang, author=author, figures=figures, bibliography=bibliography)
    res = await asyncio.to_thread(compile_tex, tex, assets)
    return {"tex": tex, "ok": bool(res["ok"]), "log": res["log"], "pdf": res["pdf"], "repairs": history, "doc": doc}


async def _repair(llm, b: dict, msg: str, history: list, idx: int, final: bool) -> None:
    def give_up():
        b["verbatim"] = True
        b["needs_review"] = True
        history.append({"block": idx, "action": "verbatim", "error": msg})

    if final or llm is None:
        return give_up()
    field = "latex" if b["type"] in ("equation", "align") else "text"
    original = b.get(field, "")
    try:
        out = await llm.chat_json("document", [
            {"role": "system", "content": "You fix LaTeX so it compiles with pdflatex (amsmath, amssymb, physics loaded). "
             "Change as little as possible and never alter the meaning. "
             + ("Return only the maths (no $ delimiters, no environment)." if field == "latex"
                else "Return the text in the same Markdown-with-$maths$ format.")},
            {"role": "user", "content": f"Compiler error: {msg}\n\nSource:\n{original}"},
        ], REPAIR_SCHEMA)
        fixed = out.get("fixed", "").strip()
    except Exception:  # noqa: BLE001
        return give_up()
    if fixed and fixed != original:
        b[field] = fixed
        history.append({"block": idx, "action": "repaired", "error": msg, "before": clip(original, 300), "after": clip(fixed, 300)})
    else:
        give_up()
