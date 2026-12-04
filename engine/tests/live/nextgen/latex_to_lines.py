"""Turn the writer's own full-LaTeX transcriptions into the reference line format (format change only).

    latex_to_lines.py <work_dir>            dry run: writes <work_dir>/_converted-preview/<page>.txt, changes nothing else
    latex_to_lines.py <work_dir> --apply    page .txt gets the converted body as a DRAFT (verified_by_user: no);
                                            the writer's LaTeX is kept unchanged in <work_dir>/latex-originals/<page>.tex

Only the writer's own text is used: no page image, no reader output. Nothing is added that is not in the LaTeX;
layout (titles in center, boxes, colours, sizes, lists) becomes plain lines. The writer then trims in the reference
studio what is not on the paper and marks the page verified again.

Rules: own \\newcommand macros are expanded; drawings (tikzpicture, circuitikz) become "% latex: figure|graph|diagram"
blocks, tabular a "% latex: table" block, kept verbatim; display maths (\\[…\\], align*, …) gives one $…$ line per
row; \\section*, \\item, \\\\ and source line breaks start new lines; \\SI/\\si become plain units.
"""
import re
import sys
import textwrap
from pathlib import Path

DRAW_ENVS = ("tikzpicture", "circuitikz")
MATH_ENVS = ("align", "align*", "equation", "equation*", "gather", "gather*", "multline", "multline*", "flalign*")
UNITS = {"milli": "m", "kilo": "k", "centi": "c", "micro": "\\mu ", "nano": "n", "mega": "M",
         "ampere": "A", "volt": "V", "second": "s", "metre": "m", "meter": "m", "coulomb": "C", "joule": "J",
         "farad": "F", "ohm": "\\Omega", "kilogram": "kg", "gram": "g", "newton": "N", "watt": "W", "hertz": "Hz",
         "percent": "\\%", "tesla": "T", "kelvin": "K", "celsius": "^\\circ C", "degree": "^\\circ", "hour": "h",
         "minute": "min"}
WRAP1 = ("textbf", "textit", "emph", "underline", "texttt", "textsc", "textrm", "textsf", "mbox", "fbox", "text",
         "uline", "hl")  # \cmd{X} → X (outside maths)
DROP0 = ("centering", "raggedright", "raggedleft", "hfill", "vfill", "medskip", "bigskip", "smallskip", "noindent",
         "newpage", "clearpage", "LARGE", "Large", "large", "small", "footnotesize", "scriptsize", "tiny", "normalsize",
         "huge", "Huge", "bfseries", "itshape", "mdseries", "upshape", "scshape", "normalfont", "par", "relax",
         "linebreak", "newline", "toprule", "midrule", "bottomrule", "hline", "maketitle", "selectfont", "sffamily")


def group(s: str, i: int, o: str = "{", c: str = "}") -> tuple[str, int]:
    """s[i] == o: content of the balanced group and the index after it."""
    depth, j = 0, i
    while j < len(s):
        ch = s[j]
        if ch == "\\":
            j += 2
            continue
        if ch == o:
            depth += 1
        elif ch == c:
            depth -= 1
            if depth == 0:
                return s[i + 1:j], j + 1
        j += 1
    return s[i + 1:], len(s)


def skip_ws(s: str, i: int) -> int:
    while i < len(s) and s[i] in " \t\n":
        i += 1
    return i


def args(s: str, i: int, n_opt: int = 0, n_req: int = 0) -> tuple[list, list, int]:
    """Read up to n_opt [..] and n_req {..} arguments from s[i:]."""
    opts, reqs = [], []
    for _ in range(n_opt):
        k = skip_ws(s, i)
        if k < len(s) and s[k] == "[":
            a, i = group(s, k, "[", "]")
            opts.append(a)
    for _ in range(n_req):
        k = skip_ws(s, i)
        if k < len(s) and s[k] == "{":
            a, i = group(s, k)
            reqs.append(a)
        elif k < len(s) and s[k] == "\\":
            m = re.match(r"\\[A-Za-z]+|\\.", s[k:])
            reqs.append(m.group(0))
            i = k + len(m.group(0))
        elif k < len(s):
            reqs.append(s[k])
            i = k + 1
    return opts, reqs, i


def strip_comments(t: str) -> str:
    return "\n".join(re.sub(r"(?<!\\)%.*$", "", ln) if not re.match(r"\s*%", ln) else "" for ln in t.splitlines())


def macros(pre: str) -> dict:
    out = {}
    for m in re.finditer(r"\\(?:re)?newcommand\*?\s*\{?\\([A-Za-z]+)\}?\s*(?:\[(\d)\])?\s*(?:\[([^\]]*)\])?\s*(?=\{)", pre):
        body, _ = group(pre, m.end())
        out[m.group(1)] = (int(m.group(2) or 0), m.group(3), body)
    return out


def expand(t: str, macs: dict) -> str:
    for _ in range(6):
        changed = False
        for name, (n, default, body) in macs.items():
            pat = re.compile(r"\\" + name + r"(?![A-Za-z])")
            m = pat.search(t)
            while m:
                i = m.end()
                vals = []
                if default is not None:
                    o, _, i2 = args(t, i, 1, 0)
                    vals.append(o[0] if o else default)
                    i = i2
                _, reqs, i = args(t, i, 0, n - len(vals))
                vals += reqs
                rep = body
                for k, v in enumerate(vals, 1):
                    rep = rep.replace(f"#{k}", v)
                t = t[:m.start()] + rep + t[i:]
                changed = True
                m = pat.search(t, m.start() + len(rep))
        if not changed:
            break
    return t


def units(u: str) -> str:
    u = re.sub(r"\\per(?![A-Za-z])\s*", "/", u)
    u = re.sub(r"\\(square|squared)(?![A-Za-z])\s*", "", u)
    u = re.sub(r"\\([A-Za-z]+)\s*", lambda m: UNITS.get(m.group(1), m.group(0)), u)  # one pass: \milli\ampere → mA
    return u.strip()


def si(t: str, in_math: bool) -> str:
    def sub_cmd(t, cmd, fn):
        out, i = [], 0
        for m in re.finditer(r"\\" + cmd + r"(?![A-Za-z])", t):
            if m.start() < i:
                continue
            _, reqs, j = args(t, m.end(), 1, 2 if cmd == "SI" else 1)
            out.append(t[i:m.start()] + fn(reqs))
            i = j
        return "".join(out) + t[i:]
    if in_math:
        t = sub_cmd(t, "SI", lambda r: f"{r[0]}\\,\\mathrm{{{units(r[1])}}}" if len(r) == 2 else "")
        t = sub_cmd(t, "si", lambda r: f"\\mathrm{{{units(r[0])}}}" if r else "")
        t = sub_cmd(t, "num", lambda r: r[0] if r else "")
        return sub_cmd(t, "ang", lambda r: f"{r[0]}^\\circ" if r else "")
    plain = lambda u: units(u).replace("\\mu ", "µ").replace("\\Omega", "Ω").replace("\\%", "%").replace("^\\circ ", "°").replace("^\\circ", "°")
    t = sub_cmd(t, "SI", lambda r: f"{r[0]} {plain(r[1])}" if len(r) == 2 else "")
    t = sub_cmd(t, "si", lambda r: plain(r[0]) if r else "")
    t = sub_cmd(t, "num", lambda r: r[0] if r else "")
    return sub_cmd(t, "ang", lambda r: f"{r[0]}°" if r else "")


def env_spans(t: str, names) -> list:
    """Outermost \\begin{name}…\\end{name} spans (balanced for the same name)."""
    out, i = [], 0
    pat = re.compile(r"\\begin\{(" + "|".join(re.escape(n) for n in names) + r")\}")
    while True:
        m = pat.search(t, i)
        if not m:
            return out
        name, depth, j = m.group(1), 0, m.start()
        tok = re.compile(r"\\(begin|end)\{" + re.escape(name) + r"\}")
        for k in tok.finditer(t, m.start()):
            depth += 1 if k.group(1) == "begin" else -1
            if depth == 0:
                j = k.end()
                break
        else:
            j = len(t)
        out.append((m.start(), j, name))
        i = j


def math_rows(body: str) -> list[str]:
    body = re.sub(r"\\(begin|end)\{(aligned|split|gathered|cases)\}(\{[^}]*\})?", lambda m: m.group(0) if m.group(2) == "cases" else "", body)
    if "\\begin{cases}" in body:
        return [re.sub(r"\s+", " ", body).strip()]
    rows = re.split(r"\\\\(?:\s*\[[^\]]*\])?", body)
    out = []
    for r in rows:
        r = re.sub(r"\\(tag|label)\*?\{[^}]*\}|\\notag|\\nonumber", "", r).replace("&", " ")
        r = r.replace("\\Aboxed", "\\boxed")  # mathtools' boxed-in-align: same content, shown boxed
        r = re.sub(r"\s+", " ", r).strip()
        if r:
            out.append(r)
    return out


def convert(doc: str) -> tuple[str, dict]:
    doc = strip_comments(doc)
    if "\\begin{document}" in doc:
        pre, body = doc.split("\\begin{document}", 1)
        body = body.split("\\end{document}", 1)[0]
    else:
        pre, body = "", doc
    macs = macros(pre)
    enum_alpha = bool(re.search(r"\\setlist\[enumerate(,1)?\]\{[^}]*label=\\alph", pre))
    body = expand(body, macs)
    # macro definitions inside the body (e.g. \renewcommand{\thesection}…): layout, not page text
    for m in reversed(list(re.finditer(r"\\(?:re)?newcommand\*?\s*\{?\\[A-Za-z]+\}?\s*(?:\[\d\])?\s*(?:\[[^\]]*\])?\s*(?=\{)", body))):
        _, end = group(body, m.end())
        body = body[:m.start()] + body[end:]
    stats = {"blocks": {}, "unknown": set()}
    store = []

    def keep(s: str) -> str:
        store.append(s)
        return f"\x00{len(store) - 1}\x00"

    # 1. drawings and tables → verbatim blocks
    for name_set, kindf in ((DRAW_ENVS, lambda s, n: "diagram" if n == "circuitikz" else
                             ("graph" if re.search(r"\\begin\{axis\}|\\addplot", s) else "figure")),
                            (("tabular", "tabularx", "array"), lambda s, n: "table")):
        for a, b, n in reversed(env_spans(body, name_set)):
            seg = body[a:b]
            kind = kindf(seg, n)
            stats["blocks"][kind] = stats["blocks"].get(kind, 0) + 1
            first, *rest = seg.strip("\n").splitlines()
            code = "\n".join([first.strip()] + textwrap.dedent("\n".join(rest)).splitlines())
            code = re.sub(r"\n\s*\n", "\n", code)
            body = body[:a] + "\n" + keep(f"% latex: {kind}\n{code}\n% end latex") + "\n" + body[b:]
    # 2. display maths → one $row$ line per row
    def disp(inner: str) -> str:
        inner = si(inner, True)
        return "\n" + "\n".join(keep(f"${r}$") for r in math_rows(inner)) + "\n"
    for a, b, n in reversed(env_spans(body, MATH_ENVS)):
        inner = re.sub(r"^\\begin\{[^}]*\}|\\end\{[^}]*\}$", "", body[a:b])
        body = body[:a] + disp(inner) + body[b:]
    body = re.sub(r"(?<!\\)\\\[(.+?)(?<!\\)\\\]", lambda m: disp(m.group(1)), body, flags=re.S)
    body = re.sub(r"(?<!\\)\$\$(.+?)(?<!\\)\$\$", lambda m: disp(m.group(1)), body, flags=re.S)
    # 3. inline maths kept as $…$ (protected from the text rules)
    body = re.sub(r"\\\((.+?)\\\)", lambda m: "$" + m.group(1) + "$", body, flags=re.S)
    body = re.sub(r"(?<!\\)\$((?:[^$\\]|\\.)+?)(?<!\\)\$",
                  lambda m: keep("$" + re.sub(r"\s*\n\s*", " ", si(m.group(1), True)).strip() + "$"), body, flags=re.S)
    # 4. text: units, structure, wrappers
    text = text_pass(si(body, False), {"enum_alpha": enum_alpha, "stack": []}, stats)
    text = re.sub(r"(?<!\\)[{}]", "", text).replace("\x02", "{").replace("\x03", "}")
    text = text.replace("--", "-")
    lines = []
    for ln in text.splitlines():
        ln = re.sub(r"[ \t]+", " ", ln).strip()
        if ln:
            lines.append(ln)
    res = "\n".join(lines)
    for _ in range(3):
        res = re.sub(r"\x00(\d+)\x00", lambda m: store[int(m.group(1))], res)
    stats["unknown"] = sorted(stats["unknown"])
    return res, stats


def text_pass(body: str, ctx: dict, stats: dict) -> str:
    """Text outside maths and blocks: structure becomes line breaks, layout commands go, wrappers keep their text."""
    out, i = [], 0
    rec = lambda t: text_pass(t, ctx, stats)
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            out.append(" " if ch == "~" else ch)
            i += 1
            continue
        m = re.match(r"\\([A-Za-z]+\*?|.)", body[i:])
        if not m:
            i += 1
            continue
        cmd, j = m.group(1), i + len(m.group(0))
        if cmd == "\\":  # line break \\ or \\[4pt]
            k = skip_ws(body, j)
            if k < len(body) and body[k] == "[":
                _, j = group(body, k, "[", "]")
            out.append("\n")
            i = j
        elif cmd in (",", ";", ":", " ", "quad", "qquad", "enspace", "thinspace"):
            out.append(" ")
            i = j
        elif cmd in ("!", "/"):
            i = j
        elif cmd in ("%", "&", "#", "_", "{", "}", "$"):
            out.append({"{": "\x02", "}": "\x03"}.get(cmd, cmd))
            i = j
        elif cmd in ("begin", "end"):
            _, reqs, i = args(body, j, 0, 1)
            env = reqs[0] if reqs else ""
            if cmd == "begin":
                if env == "minipage":
                    _, _, i = args(body, i, 1, 1)
                elif env in ("multicols", "multicols*"):
                    _, _, i = args(body, i, 0, 1)
                elif env == "merkbox":
                    _, reqs, i = args(body, i, 1, 1)
                    out.append("\n" + rec(reqs[0] if reqs else "") + "\n")
                elif env in ("enumerate", "itemize", "description"):
                    opts, _, i = args(body, i, 1, 0)
                    lab = opts[0] if opts else ""
                    style = "none"
                    if env == "enumerate":
                        style = "arabic" if "\\arabic" in lab else ("alph" if ("\\alph" in lab or (not lab and ctx["enum_alpha"])) else "arabic")
                    ctx["stack"].append([style, 0])
                else:
                    _, _, i = args(body, i, 1, 0)
            elif env in ("enumerate", "itemize", "description") and ctx["stack"]:
                ctx["stack"].pop()
            out.append("\n")
        elif cmd == "item":
            opts, _, i = args(body, j, 1, 0)
            lab = ""
            if opts:
                lab = rec(opts[0]) + " "
            elif ctx["stack"] and ctx["stack"][-1][0] != "none":
                ctx["stack"][-1][1] += 1
                n = ctx["stack"][-1][1]
                lab = (chr(96 + n) + ") ") if ctx["stack"][-1][0] == "alph" else f"{n}. "
            out.append("\n" + lab)
        elif cmd.rstrip("*") in ("section", "subsection", "subsubsection", "paragraph", "title"):
            _, reqs, i = args(body, j, 1, 1)
            out.append("\n" + rec(reqs[0] if reqs else "") + "\n")
        elif cmd in WRAP1 or cmd == "enquote":
            _, reqs, i = args(body, j, 0, 1)
            inner = rec(reqs[0] if reqs else "")
            out.append(f'"{inner}"' if cmd == "enquote" else inner)
        elif cmd in ("textcolor", "colorbox"):
            _, reqs, i = args(body, j, 1, 2)
            out.append(rec(reqs[1]) if len(reqs) > 1 else "")
        elif cmd in ("tcbox", "boxed"):
            _, reqs, i = args(body, j, 1, 1)
            out.append(rec(reqs[0]) if reqs else "")
        elif cmd in ("color", "pagecolor", "vspace", "vspace*", "hspace", "hspace*", "needspace", "setcounter",
                     "addtocounter", "label", "pagestyle", "thispagestyle", "setlength", "addvspace", "phantom"):
            n = 2 if cmd in ("setcounter", "addtocounter", "setlength") else 1
            _, _, i = args(body, j, 1, n)
        elif cmd in DROP0:
            i = j
        elif cmd in ("dots", "ldots"):
            out.append("…")
            i = j
        elif cmd == "textbullet":
            out.append("•")
            i = j
        else:
            stats["unknown"].add(cmd)
            out.append("\\" + cmd)
            i = j
    return "".join(out)


def page_parts(txt: str) -> tuple[list[str], str]:
    head, body = [], []
    for ln in txt.splitlines():
        (head if ln.startswith("#") else body).append(ln)
    return head, "\n".join(body)


def main(work: str, apply: bool) -> None:
    work = Path(work).expanduser()
    prev, orig = work / "_converted-preview", work / "latex-originals"
    prev.mkdir(exist_ok=True)
    done = []
    for p in sorted(work.glob("*.txt")):
        head, body = page_parts(p.read_text())
        if "\\begin{document}" not in body and "\\documentclass" not in body:
            continue
        lines, st = convert(body)
        newhead = [re.sub(r"^# verified_by_user:.*$", "# verified_by_user: no", h) if h.startswith("# verified_by_user:") else
                   (re.sub(r"^# transcribed_by:.*$", "# transcribed_by: writer (own LaTeX, converted to lines; trim against the page)", h)
                    if h.startswith("# transcribed_by:") else h) for h in head]
        new = "\n".join(newhead) + "\n" + lines + "\n"
        (prev / p.name).write_text(new)
        done.append((p.stem, len(lines.splitlines()), st["blocks"], st["unknown"]))
        if apply:
            orig.mkdir(exist_ok=True)
            o = orig / f"{p.stem}.tex"
            if not o.exists():
                o.write_text(body.strip("\n") + "\n")
            tmp = p.with_suffix(".tmp")
            tmp.write_text(new)
            tmp.replace(p)
    for stem, n, bl, unk in done:
        print(f"{stem:32s} {n:4d} lines  blocks {bl}  unknown {unk}")
    print(f"{len(done)} pages {'converted (drafts; originals in latex-originals/)' if apply else 'previewed in _converted-preview/'}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1], "--apply" in sys.argv)
