"""Hand-drawn figure → editable TikZ, compiled and compared with the original.

Pipeline for one drawing (crop of the page):
  1. analyse   the vision model describes the drawing as a scene (JSON): kind, axes, functions, elements with
               positions, labels, arrow directions, colours. Positions use the 0–1000 grid of the crop (the
               grounding coordinates the model was trained on), or data coordinates when there are axes.
  2. generate  deterministic TikZ from the scene (pgfplots for coordinate systems, so a function graph is drawn
               exactly from its formula, not traced)
  3. compile   standalone pdflatex → PNG
  4. compare   the model compares original and rendering (missing elements, labels, arrow directions, positions);
               a stroke-based similarity is recorded as an independent geometric measure
  5. correct   up to two rounds: the model corrects the scene from the list of problems
  6. decide    ok → TikZ in the document; doubtful → TikZ + \\pruefen; failed → the original excerpt in a clearly
               marked box (never a guessed technical drawing)
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from PIL import Image

from . import compiler as C
from . import latexfix as LF
from . import pages as P
from .reader import strip_reply

KINDS = ["function_graph", "coordinate_system", "geometry", "force_diagram", "free_body_diagram", "mechanical_system",
         "stress_strain", "set_diagram", "lattice", "flowchart", "circuit", "table_like", "other"]
COLORS = {"ink": "black", "black": "black", "blue": "atlasblue", "lightblue": "cyan!60!blue", "red": "red!75!black",
          "orange": "orange!90!black", "green": "green!50!black", "purple": "violet", "gray": "black!50",
          "pink": "magenta!70!black", "yellow": "yellow!70!black", "brown": "brown"}
STYLES = {"solid": "", "dashed": "dashed", "dotted": "dotted", "thick": "thick"}
ANCHORS = {"above", "below", "left", "right", "above left", "above right", "below left", "below right", "center"}

SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": KINDS},
        "caption": {"type": "string"},
        "readable": {"type": "boolean"},
        "text_outside": {"type": "string"},
        "axes": {"type": ["object", "null"], "properties": {
            "x_label": {"type": "string"}, "y_label": {"type": "string"},
            "x_min": {"type": "number"}, "x_max": {"type": "number"}, "y_min": {"type": "number"}, "y_max": {"type": "number"},
            "x_ticks": {"type": "array", "items": {"type": "number"}}, "y_ticks": {"type": "array", "items": {"type": "number"}},
            "origin_box": {"type": "array", "items": {"type": "number"}}}},
        "functions": {"type": "array", "items": {"type": "object", "properties": {
            "expr": {"type": "string"}, "domain": {"type": "array", "items": {"type": "number"}},
            "label": {"type": "string"}, "color": {"type": "string"}, "style": {"type": "string"}},
            "required": ["expr"]}},
        "elements": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string", "enum": ["line", "arrow", "double_arrow", "polyline", "curve", "closed_curve", "circle", "ellipse",
                                                "rectangle", "polygon", "point", "label", "angle", "spring", "ground", "dimension"]},
            "points": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
            "radius": {"type": "number"}, "rx": {"type": "number"}, "ry": {"type": "number"},
            "text": {"type": "string"}, "anchor": {"type": "string"},
            "color": {"type": "string"}, "style": {"type": "string"}, "fill": {"type": "string"}},
            "required": ["type", "points"]}},
    },
    "required": ["kind", "caption", "readable", "text_outside", "axes", "functions", "elements"],
}

ANALYSE_PROMPT = """This is a hand-drawn figure from {subject}lecture notes ({language}). Describe it as a scene so that it can
be redrawn exactly as TikZ. Preserve its meaning: every element, every label, every arrow and its direction, the relative
positions and proportions. Do not add anything that is not drawn, and do not redesign it.

Return JSON:
- kind: one of {kinds}
- caption: a short caption in {language} saying what the figure shows (from the drawing and its labels only)
- readable: false if you cannot make out what the drawing shows
- text_outside: formulas or sentences in the image that are NOT part of the drawing (e.g. a formula written below the
  sketch), transcribed exactly in LaTeX body code; "" if there are none. Labels of the drawing are not text_outside.
- axes: if there is a coordinate system: x_label, y_label, x_min, x_max, y_min, y_max (data range visible on the axes),
  x_ticks, y_ticks (only tick values that are written or marked), else null
- functions: graphs of functions you can identify: expr in pgfplots syntax with variable x (e.g. 2*x+1, x^2, -0.5*x^2+1,
  exp(x), ln(x), sin(deg(x))), domain [from, to], label as written (LaTeX allowed, e.g. $f_1$), color, style
- elements: everything else. Each element: type, points, optional text/anchor/color/style/fill/radius.
  Coordinates: {coords}
  types: line, arrow (from first to last point; the head is at the last point), double_arrow, polyline, curve (smooth
  through the points), closed_curve, circle (points=[centre], radius), ellipse (points=[centre], rx, ry), rectangle
  (points=[corner, opposite corner]), polygon, point (a marked dot), label (text at points[0], anchor: above/below/left/
  right/center/...), angle (points=[on first ray, vertex, on second ray], text), spring, ground (hatched support along the
  line), dimension (measurement arrow with text).
  Write text exactly as in the drawing; use LaTeX maths in $...$ for symbols, e.g. $F_G$, $\\vec v$, $\\sigma$.
  color: ink (the normal pen), blue, lightblue, red, orange, green, purple, gray; style: solid, dashed, dotted, thick.
  At most 40 elements; keep the JSON compact.
Output only JSON."""

COORDS_IMAGE = ("positions in the 0-1000 grid of this image: x from 0 (left edge) to 1000 (right edge), y from 0 (top "
                "edge) to 1000 (bottom edge)")
COORDS_DATA = ("if the drawing has axes, use data coordinates of the coordinate system for all elements (estimate them "
               "from the ticks); otherwise " + COORDS_IMAGE)

COMPARE_PROMPT = """Image 1 is a hand-drawn figure from lecture notes. Image 2 is a computer reconstruction of it.
Go through image 1 element by element: every axis, tick label, curve, line, arrow, point, shape and text label. For each,
say whether image 2 contains it correctly ("yes"), contains it but wrong — other direction, other shape, other position,
other label ("wrong"), or does not contain it ("no"). Then list elements of image 2 that are not in image 1.
Judge content, not style (clean lines, fonts, exact colours and thickness do not matter).
Return JSON: {"elements": [{"element": "...", "in_reconstruction": "yes|wrong|no", "note": "..."}], "extra": ["..."]}"""

REFINE_PROMPT = """Image 1 is a hand-drawn figure. The scene JSON below was used to redraw it, but a comparison found
these problems:
{problems}

Current scene:
{scene}

Return the corrected complete scene JSON (same format). Fix only the listed problems; keep everything that was right.
Coordinates: {coords}"""

COMPARE_SCHEMA = {"type": "object", "properties": {
    "elements": {"type": "array", "items": {"type": "object", "properties": {
        "element": {"type": "string"}, "in_reconstruction": {"type": "string", "enum": ["yes", "wrong", "no"]},
        "note": {"type": "string"}}, "required": ["element", "in_reconstruction"]}},
    "extra": {"type": "array", "items": {"type": "string"}}},
    "required": ["elements", "extra"]}


# ---- expressions ---------------------------------------------------------------------------------------------------------

def _wrap_trig(expr: str) -> str:
    out, i = [], 0
    while i < len(expr):
        m = re.match(r"(sin|cos|tan)\(", expr[i:])
        if m and (i == 0 or not expr[i - 1].isalpha()) and not expr[i:].startswith(m.group(1) + "(deg("):
            depth, j = 1, i + len(m.group(0))
            while j < len(expr) and depth:
                depth += {"(": 1, ")": -1}.get(expr[j], 0)
                j += 1
            inner = expr[i + len(m.group(0)):j - 1]
            out.append(f"{m.group(1)}(deg({_wrap_trig(inner)}))")
            i = j
            continue
        out.append(expr[i])
        i += 1
    return "".join(out)


def clean_expr(expr: str) -> str | None:
    """Model expression → pgfplots expression, validated by evaluating it. None if it is not a usable formula."""
    e = (expr or "").strip().strip("$")
    e = re.sub(r"^\s*[a-zA-Z_]\w*(?:_\{?\w+\}?)?\s*\(x\)\s*=\s*|^\s*y\s*=\s*", "", e)     # "f(x) = ..." → rhs
    e = e.replace("\\cdot", "*").replace("·", "*").replace("−", "-").replace("\\left", "").replace("\\right", "")
    e = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"((\1)/(\2))", e)
    e = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", e)
    e = re.sub(r"\be\^\{([^{}]+)\}", r"exp(\1)", e)
    e = re.sub(r"\be\^\(([^()]+)\)", r"exp(\1)", e)
    e = re.sub(r"\be\^(-?[\w.]+)", r"exp(\1)", e)
    e = e.replace("{", "(").replace("}", ")").replace("\\", "")
    e = re.sub(r"(\d)\s*([a-zA-Z(])", r"\1*\2", e)                      # 2x → 2*x
    e = re.sub(r"\)\s*([\w(])", r")*\1", e)                            # (x+1)(x-1)
    e = re.sub(r"\bx\s*(x|\()", r"x*\1", e)
    e = _wrap_trig(e)
    if not re.fullmatch(r"[0-9x+\-*/^().,\s]*(?:(?:exp|ln|log10|sqrt|abs|sin|cos|tan|deg|pi|e)\b[0-9x+\-*/^().,\s]*)*", e):
        return None
    py = e.replace("^", "**").replace("ln(", "log(")
    ns = {"exp": math.exp, "log": math.log, "log10": math.log10, "sqrt": math.sqrt, "abs": abs, "sin": math.sin,
          "cos": math.cos, "tan": math.tan, "deg": math.degrees, "pi": math.pi, "e": math.e}
    ns_rad = dict(ns, sin=lambda d: math.sin(math.radians(d)), cos=lambda d: math.cos(math.radians(d)),
                  tan=lambda d: math.tan(math.radians(d)))
    ok = 0
    for x in (-2.3, -0.7, 0.5, 1.3, 2.9):
        try:
            v = eval(py, {"__builtins__": {}}, dict(ns_rad, x=x))  # noqa: S307 - restricted namespace, validated charset
            if isinstance(v, (int, float)) and math.isfinite(v):
                ok += 1
        except Exception:  # noqa: BLE001
            continue
    return e if ok >= 2 else None


# ---- scene → TikZ ----------------------------------------------------------------------------------------------------------

def _num(v: float) -> str:
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _text(s: str) -> str:
    s = (s or "").strip()
    if not s:
        return ""
    return LF.sanitize(s).replace("\n", " ")


def caption(cap: str) -> str:
    """\\caption with a short form without maths: the caption's argument is moved (list of figures, PDF bookmarks), where
    maths commands such as \\mathbb break the compilation (found on dev page 30-09 VK: a model caption with
    $\\mathbb{Z}$). With an optional short caption, the long one is only typeset."""
    # a caption written as a list ("- …") must not become an itemize inside \\caption (LaTeX error "Not allowed in LR
    # mode"; found in the final V4 evaluation, 11-11 Religion p3, after the measurement — V3 failed the same way)
    cap = re.sub(r"\\(?:begin|end)\{(?:itemize|enumerate|description)\}|\\item\b\s*", " ", cap)
    cap = re.sub(r"\s+", " ", cap).strip() or "Skizze"
    short = LF._MATH_SEG.sub(lambda m: re.sub(r"\\[A-Za-z]+|[{}$\\^_]", "", m.group(0)).strip(), cap)
    short = re.sub(r"\\[A-Za-z]+\*?|[{}\[\]]", "", short)
    short = re.sub(r"\s+", " ", short).strip() or "Skizze"
    return f"\\caption[{short}]{{{cap}}}"


def _color(c: str | None) -> str:
    return COLORS.get((c or "ink").lower().replace(" ", ""), "black")


def _opts(*parts: str) -> str:
    parts = [p for p in parts if p]
    return "[" + ",".join(parts) + "]" if parts else ""


def sanitize_scene(scene: dict) -> tuple[dict, list[str]]:
    """Drop elements the generator cannot place: in a coordinate system, points far outside the axis ranges (the model
    sometimes mixes 0–1000 image coordinates into data coordinates). Returns the cleaned scene and what was dropped."""
    a = scene.get("axes") if isinstance(scene.get("axes"), dict) else None
    if not a or not _axes_ok(a):
        return scene, []
    xmin, xmax, ymin, ymax = (float(a[k]) for k in ("x_min", "x_max", "y_min", "y_max"))
    w, h = xmax - xmin, ymax - ymin
    keep, dropped = [], []
    a = dict(a)
    for e in scene.get("elements") or []:
        pts = [p for p in (e.get("points") or []) if isinstance(p, list) and len(p) >= 2]
        inside = all(xmin - 0.6 * w <= float(p[0]) <= xmax + 0.6 * w and ymin - 0.6 * h <= float(p[1]) <= ymax + 0.6 * h
                     for p in pts if isinstance(p[0], (int, float)) and isinstance(p[1], (int, float)))
        if pts and inside:
            keep.append(e)
        else:
            dropped.append(f"{e.get('type')} {e.get('text') or ''}".strip())
            # the model drew an axis as an element: keep at least its label
            txt = re.sub(r"[$\s]", "", str(e.get("text") or ""))
            if e.get("type") in ("arrow", "line") and txt and len(pts) >= 2:
                horizontal = abs(float(pts[-1][0]) - float(pts[0][0])) >= abs(float(pts[-1][1]) - float(pts[0][1]))
                key = "x_label" if horizontal else "y_label"
                if not str(a.get(key) or "").strip():
                    a[key] = str(e.get("text"))
    return {**scene, "axes": a, "elements": keep}, dropped


def generate(scene: dict, crop_size: tuple[int, int], width_cm: float = 9.0) -> str:
    """Deterministic TikZ for a scene. crop_size = (w, h) of the original crop in pixels."""
    w, h = crop_size
    height_cm = width_cm * h / max(1, w)
    if height_cm > 9.5:
        width_cm *= 9.5 / height_cm
        height_cm = 9.5
    axes = scene.get("axes") if isinstance(scene.get("axes"), dict) else None
    els = [e for e in scene.get("elements") or [] if isinstance(e, dict)]
    if axes and _axes_ok(axes):
        return _axis_picture(scene, axes, els, width_cm, height_cm)

    def pt(p) -> str:
        x = float(p[0]) / 1000 * width_cm
        y = (1000 - float(p[1])) / 1000 * height_cm
        return f"({_num(x)},{_num(y)})"

    def scale(r: float) -> float:
        return float(r) / 1000 * width_cm

    body = [_element(e, pt, scale) for e in els]
    body = [b for b in body if b]
    lines = [r"\begin{tikzpicture}[x=1cm,y=1cm,font=\small]"]
    lines += ["  " + b for b in body]
    lines.append(r"\end{tikzpicture}")
    return "\n".join(lines)


def _axes_ok(a: dict) -> bool:
    try:
        return float(a["x_max"]) > float(a["x_min"]) and float(a["y_max"]) > float(a["y_min"])
    except (KeyError, TypeError, ValueError):
        return False


def _axis_picture(scene: dict, a: dict, els: list[dict], width_cm: float, height_cm: float) -> str:
    xmin, xmax, ymin, ymax = (float(a[k]) for k in ("x_min", "x_max", "y_min", "y_max"))
    xl, yl = _text(a.get("x_label") or ""), _text(a.get("y_label") or "")
    xt = [t for t in a.get("x_ticks") or [] if isinstance(t, (int, float)) and xmin <= t <= xmax and t != 0]
    yt = [t for t in a.get("y_ticks") or [] if isinstance(t, (int, float)) and ymin <= t <= ymax and t != 0]
    opts = ["axis lines=middle", "axis line style={-{Stealth[length=2mm]}}", f"xmin={_num(xmin)}", f"xmax={_num(xmax)}",
            f"ymin={_num(ymin)}", f"ymax={_num(ymax)}", f"width={_num(max(width_cm, 5))}cm", f"height={_num(max(height_cm, 4))}cm",
            "scale only axis", "clip=false", "enlargelimits=false", "tick label style={font=\\footnotesize}",
            f"xtick={{{','.join(_num(t) for t in xt)}}}" if xt else "xtick=\\empty",
            f"ytick={{{','.join(_num(t) for t in yt)}}}" if yt else "ytick=\\empty",
            "xlabel style={at={(ticklabel* cs:1)},anchor=west}", "ylabel style={at={(ticklabel* cs:1)},anchor=south,rotate=-90}"]
    if xl:
        opts.append(f"xlabel={{{xl}}}")
    if yl:
        opts.append(f"ylabel={{{yl}}}")
    lines = [r"\begin{tikzpicture}[font=\small]", r"\begin{axis}[" + ",\n    ".join(opts) + "]"]
    for f in scene.get("functions") or []:
        if not isinstance(f, dict):
            continue
        expr = clean_expr(str(f.get("expr") or ""))
        if not expr:
            continue
        dom = f.get("domain") if isinstance(f.get("domain"), list) and len(f.get("domain")) == 2 else [xmin, xmax]
        try:
            d0, d1 = max(xmin, float(dom[0])), min(xmax, float(dom[1]))
        except (TypeError, ValueError):
            d0, d1 = xmin, xmax
        if d1 <= d0:
            d0, d1 = xmin, xmax
        style = STYLES.get(str(f.get("style") or "solid").lower(), "")
        lab = _text(f.get("label") or "")
        node = f" node[pos=0.92,anchor=south west,inner sep=1pt] {{{lab}}}" if lab else ""
        lines.append(f"  \\addplot[{_color(f.get('color'))},thick,{style + ',' if style else ''}domain={_num(d0)}:{_num(d1)},"
                     f"samples=120,restrict y to domain={_num(ymin - (ymax - ymin))}:{_num(ymax + (ymax - ymin))}] {{{expr}}}{node};")

    def pt(p) -> str:
        return f"({_num(float(p[0]))},{_num(float(p[1]))})"

    def scale(r: float) -> float:
        return float(r) * width_cm / max(1e-6, (xmax - xmin))

    for e in els:
        code = _element(e, pt, scale, axis=True)
        if code:
            lines.append("  " + code)
    lines += [r"\end{axis}", r"\end{tikzpicture}"]
    return "\n".join(lines)


def _element(e: dict, pt, scale, axis: bool = False) -> str | None:
    t = str(e.get("type") or "")
    pts = [p for p in e.get("points") or [] if isinstance(p, list) and len(p) >= 2 and all(isinstance(v, (int, float)) for v in p[:2])]
    color = _color(e.get("color"))
    style = STYLES.get(str(e.get("style") or "solid").lower(), "")
    fill = e.get("fill")
    fill_opt = f"fill={_color(fill)}!15" if isinstance(fill, str) and fill and fill.lower() not in ("none", "false", "no") else ""
    text = _text(e.get("text") or "")
    anchor = str(e.get("anchor") or "").lower().strip()
    pos = anchor if anchor in ANCHORS else "above"
    pos = "anchor=center" if pos == "center" else pos
    lab = (f" node[{pos},inner sep=2pt] {{{text}}}" if text else "")
    if t in ("line", "polyline") and len(pts) >= 2:
        return f"\\draw{_opts(color, style)} " + " -- ".join(pt(p) for p in pts) + lab + ";"
    if t == "arrow" and len(pts) >= 2:
        return f"\\draw{_opts('->', color, style, 'thick')} " + " -- ".join(pt(p) for p in pts) + lab + ";"
    if t in ("double_arrow", "dimension") and len(pts) >= 2:
        return f"\\draw{_opts('<->', color, style)} {pt(pts[0])} -- {pt(pts[-1])}" + \
            (f" node[midway,{pos},fill=white,inner sep=1pt] {{{text}}}" if text else "") + ";"
    if t in ("curve", "closed_curve") and len(pts) >= 2:
        kind = "smooth cycle" if t == "closed_curve" else "smooth"
        return (f"\\draw{_opts(color, style, fill_opt)} plot[{kind},tension=0.7] coordinates {{"
                + " ".join(pt(p) for p in pts) + "}" + lab + ";")
    if t == "circle" and pts:
        r = e.get("radius")
        if not isinstance(r, (int, float)) or r <= 0:
            return None
        inner = f" node {{{text}}}" if text else ""
        return f"\\draw{_opts(color, style, fill_opt)} {pt(pts[0])} circle[radius={_num(scale(r))}]{inner};"
    if t == "ellipse" and pts:
        rx, ry = e.get("rx"), e.get("ry")
        if not all(isinstance(v, (int, float)) and v > 0 for v in (rx, ry)):
            return None
        ry_s = scale(ry) if not axis else scale(ry)
        return f"\\draw{_opts(color, style, fill_opt)} {pt(pts[0])} ellipse[x radius={_num(scale(rx))},y radius={_num(ry_s)}]" + \
            (f" node {{{text}}}" if text else "") + ";"
    if t == "rectangle" and len(pts) >= 2:
        inner = f" node[midway] {{{text}}}" if text else ""
        return f"\\draw{_opts(color, style, fill_opt)} {pt(pts[0])} rectangle {pt(pts[1])}{inner};"
    if t == "polygon" and len(pts) >= 3:
        return f"\\draw{_opts(color, style, fill_opt)} " + " -- ".join(pt(p) for p in pts) + " -- cycle" + lab + ";"
    if t == "point" and pts:
        return f"\\fill[{color}] {pt(pts[0])} circle[radius=1.6pt]" + (f" node[{pos},inner sep=2pt] {{{text}}}" if text else "") + ";"
    if t == "label" and pts and text:
        place = pos if anchor in ANCHORS and anchor not in ("above", "center") else "anchor=center"
        return f"\\node[{place},{color},inner sep=1pt] at {pt(pts[0])} {{{text}}};"
    if t == "angle" and len(pts) >= 3:
        a, v, b = pts[0], pts[1], pts[2]
        quote = f",pic text={{{text}}},angle eccentricity=1.7" if text else ""
        return (f"\\coordinate (atlasA) at {pt(a)}; \\coordinate (atlasV) at {pt(v)}; \\coordinate (atlasB) at {pt(b)}; "
                f"\\pic[draw,{color},angle radius=5mm{quote}] {{angle = atlasA--atlasV--atlasB}};")
    if t == "spring" and len(pts) >= 2:
        return f"\\draw[{color},decorate,decoration={{coil,aspect=0.4,segment length=2.2mm,amplitude=1.6mm,pre length=2mm,post length=2mm}}] " \
               f"{pt(pts[0])} -- {pt(pts[-1])}" + lab + ";"
    if t == "ground" and len(pts) >= 2:
        return f"\\draw[{color},thick,postaction={{draw,decorate,decoration={{border,angle=-45,amplitude=2.5mm,segment length=1.6mm}}}}] " \
               f"{pt(pts[0])} -- {pt(pts[-1])};"
    return None


def standalone(tikz: str) -> str:
    return r"""\documentclass[border=4pt]{standalone}
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{libertinus}
\usepackage{amsmath,amssymb}
\usepackage{stmaryrd}
\usepackage{cancel}
\usepackage{siunitx}
\usepackage[version=4]{mhchem}
\usepackage{xcolor}
\usepackage{tikz}
\usetikzlibrary{arrows.meta,calc,positioning,angles,quotes,patterns,decorations.pathmorphing,decorations.markings,decorations.pathreplacing,shapes.geometric,backgrounds}
\usepackage{pgfplots}
\pgfplotsset{compat=1.18}
\definecolor{atlasblue}{RGB}{36,84,140}
\definecolor{atlasorange}{RGB}{196,98,16}
\newcommand{\term}[1]{\textbf{#1}}
\newcommand{\entspricht}{\mathrel{\widehat{=}}}
\tikzset{every picture/.style={line cap=round,line join=round,>={Stealth[length=2.2mm]}}}
\begin{document}
""" + tikz + "\n\\end{document}\n"


# ---- the loop ----------------------------------------------------------------------------------------------------------

async def _analyse(llm, crop_img: Image.Image, subject: str, lang: str) -> dict:
    language = "German" if lang == "de" else "English"
    prompt = ANALYSE_PROMPT.format(subject=(subject + " ") if subject else "", language=language, kinds=", ".join(KINDS),
                                   coords=COORDS_DATA)
    return await llm.chat_json("vision", [{"role": "user", "content": prompt}], SCENE_SCHEMA,
                               images=[P.to_b64(crop_img, max_side=1200)], options={"temperature": 0.0, "num_ctx": 12288,
                                                                                   "num_predict": 4000})


async def _compare(llm, crop_img: Image.Image, rendered: Image.Image) -> dict:
    """Element-by-element comparison; the score is computed from the list (share of original elements reproduced),
    not asked from the model as a single number."""
    msgs = [{"role": "user", "content": COMPARE_PROMPT}]
    imgs = [P.to_b64(crop_img, max_side=1000), P.to_b64(rendered, max_side=1000)]
    r = await llm.chat_json("vision", msgs, COMPARE_SCHEMA, images=imgs, options={"temperature": 0.0, "num_ctx": 12288, "num_predict": 1500})
    els = [e for e in r.get("elements") or [] if isinstance(e, dict) and e.get("element")]
    if not els and "score" not in r:        # an empty list is a failed comparison, not "nothing matches": ask once more
        r = await llm.chat_json("vision", msgs, COMPARE_SCHEMA, images=imgs,
                                options={"temperature": 0.2, "num_ctx": 12288, "num_predict": 1500})
        els = [e for e in r.get("elements") or [] if isinstance(e, dict) and e.get("element")]
    if "score" in r and not els:                    # older / simplified reply format
        return r
    yes = sum(1 for e in els if e.get("in_reconstruction") == "yes")
    problems = [{"type": "missing" if e.get("in_reconstruction") == "no" else "wrong",
                 "description": (e.get("element") or "") + (f" – {e['note']}" if e.get("note") else "")}
                for e in els if e.get("in_reconstruction") in ("no", "wrong")]
    problems += [{"type": "extra", "description": str(x)} for x in (r.get("extra") or []) if str(x).strip()]
    score = round(10 * yes / len(els), 1) if els else 0.0
    if r.get("extra"):
        score = max(0.0, score - 1.0 * len(r["extra"]))
    return {"score": score, "problems": problems, "elements": len(els)}


async def _refine(llm, crop_img: Image.Image, scene: dict, problems: list[dict]) -> dict:
    prompt = REFINE_PROMPT.format(problems="\n".join(f"- {p.get('type', '')}: {p.get('description', '')}" for p in problems),
                                  scene=json.dumps(scene, ensure_ascii=False), coords=COORDS_DATA)
    return await llm.chat_json("vision", [{"role": "user", "content": prompt}], SCENE_SCHEMA,
                               images=[P.to_b64(crop_img, max_side=1200)], options={"temperature": 0.0, "num_ctx": 12288,
                                                                                   "num_predict": 4000})


def _render(tikz: str, workdir: Path, name: str) -> tuple[dict, Image.Image | None]:
    r = C.compile_snippet(standalone(tikz), workdir, name)
    if not r["ok"]:
        return r, None
    png = workdir / f"{name}.png"
    C.render_pdf_page(Path(r["pdf"]), png, dpi=110)
    return r, Image.open(png).convert("RGB")


SIM_OK = 0.35            # stroke similarity below which a reconstruction cannot count as "ok" (see DEVELOPMENT_LOG)


def _empty_plot(scene: dict) -> bool:
    """A coordinate system / graph with nothing drawn in it."""
    kind = str(scene.get("kind") or "")
    if kind not in ("function_graph", "coordinate_system", "stress_strain"):
        return False
    fs = [f for f in scene.get("functions") or [] if isinstance(f, dict) and clean_expr(str(f.get("expr") or ""))]
    curves = [e for e in scene.get("elements") or [] if isinstance(e, dict) and e.get("type") in ("line", "polyline", "curve", "arrow")]
    return not fs and not curves


def _decide(cmp: dict | None, scene: dict, similarity: float | None = None) -> str:
    if cmp is None or _empty_plot(scene):
        return "flagged"
    score = float(cmp.get("score") or 0)
    serious = [p for p in cmp.get("problems") or [] if str(p.get("type", "")).lower() in ("missing", "wrong", "direction", "axes", "label")]
    status = "flagged"
    if score >= 8 and len(serious) <= 1:
        status = "ok"
    elif score >= 6:
        status = "doubtful"
    if status == "ok" and similarity is not None and similarity < SIM_OK:
        status = "doubtful"
    return status


async def reconstruct(llm, crop_img: Image.Image, workdir: Path, name: str, *, subject: str = "", lang: str = "de",
                      width_cm: float = 9.0, max_rounds: int = 1) -> dict:
    """Returns {"status": ok|doubtful|flagged, "tikz", "scene", "caption", "kind", "score", "similarity", "problems",
    "rounds", "preview"}. Every intermediate (scene, TikZ, rendering, comparison) is kept in workdir."""
    workdir.mkdir(parents=True, exist_ok=True)
    log: list[dict] = []
    try:
        scene = await _analyse(llm, crop_img, subject, lang)
    except Exception as e:  # noqa: BLE001
        return {"status": "flagged", "tikz": None, "scene": None, "caption": "", "kind": "other", "score": None,
                "similarity": None, "problems": [{"type": "analysis", "description": f"Analyse fehlgeschlagen: {e}"}],
                "rounds": 0, "preview": None, "log": log}
    best = None
    for rnd in range(max_rounds + 1):
        if not scene.get("readable", True):
            log.append({"round": rnd, "note": "model: drawing not readable"})
            break
        scene, dropped = sanitize_scene(scene)
        if dropped:
            log.append({"round": rnd, "dropped_elements": dropped})
        tikz = generate(scene, crop_img.size, width_cm)
        n_draw = len(re.findall(r"\\(draw|fill|node|addplot|pic)\b", tikz))
        if n_draw == 0:
            log.append({"round": rnd, "note": "scene produced no drawable element"})
            break
        comp, rendered = _render(tikz, workdir, f"{name}-r{rnd}")
        (workdir / f"{name}-r{rnd}.json").write_text(json.dumps(scene, ensure_ascii=False, indent=1))
        if rendered is None:
            log.append({"round": rnd, "compile_errors": comp["errors"][:3]})
            # one retry with only the parts that are known to compile: axes/functions or plain elements
            slim = {**scene, "elements": [e for e in scene.get("elements") or [] if e.get("type") in
                                          ("line", "arrow", "point", "label", "polyline", "curve", "circle", "rectangle", "polygon")]}
            for e in slim["elements"]:
                if e.get("text"):
                    e["text"] = re.sub(r"[^\w$\\^_{}+\-=()., ]", "", str(e["text"]))[:40]
            tikz = generate(slim, crop_img.size, width_cm)
            comp, rendered = _render(tikz, workdir, f"{name}-r{rnd}b")
            if rendered is None:
                log.append({"round": rnd, "compile_errors_retry": comp["errors"][:3]})
                break
            scene = slim
        sim = P.shape_similarity(crop_img, rendered)
        try:
            cmp = await _compare(llm, crop_img, rendered)
        except Exception as e:  # noqa: BLE001
            cmp = None
            log.append({"round": rnd, "compare_error": str(e)})
        status = _decide(cmp, scene, sim)
        entry = {"round": rnd, "score": (cmp or {}).get("score"), "problems": (cmp or {}).get("problems", []),
                 "similarity": sim, "status": status}
        log.append(entry)
        cand = {"status": status, "tikz": tikz, "scene": scene, "score": entry["score"], "similarity": sim,
                "problems": entry["problems"], "rounds": rnd, "preview": str(workdir / f"{name}-r{rnd}.png")}
        rank = {"ok": 2, "doubtful": 1, "flagged": 0}
        if best is None or (rank[status], entry["score"] or 0) > (rank[best["status"]], best["score"] or 0):
            best = cand
        if status == "ok" or rnd == max_rounds or not entry["problems"]:
            break
        try:
            scene = await _refine(llm, crop_img, scene, entry["problems"])
        except Exception as e:  # noqa: BLE001
            log.append({"round": rnd, "refine_error": str(e)})
            break
    if best is None:
        return {"status": "flagged", "tikz": None, "scene": scene, "caption": str(scene.get("caption") or ""),
                "kind": str(scene.get("kind") or "other"), "score": None, "similarity": None,
                "problems": [{"type": "render", "description": "Keine kompilierbare Rekonstruktion."}], "rounds": len(log),
                "preview": None, "log": log}
    best.update({"caption": str(best["scene"].get("caption") or ""), "kind": str(best["scene"].get("kind") or "other"),
                 "text_outside": str(best["scene"].get("text_outside") or "").strip(), "log": log})
    (workdir / f"{name}-result.json").write_text(json.dumps({k: v for k, v in best.items() if k != "scene"}, ensure_ascii=False, indent=1))
    return best


def outside_text_latex(fig: dict, lang: str = "de") -> str:
    """Formulas or sentences that were inside the drawing box (covered while the page was read) — kept, flagged."""
    t = (fig.get("text_outside") or "").strip()
    if not t or len(t) < 2:
        return ""
    note = "Text aus dem Bereich der Zeichnung – Position prüfen" if lang == "de" else "Text from the drawing area – check position"
    return "\\pruefen{" + note + "}" + LF.sanitize(t)


def figure_latex(fig: dict, label: str, original_rel: str | None, lang: str = "de", width_cm: float = 9.0) -> str:
    """The figure environment for the document."""
    cap = _text(fig.get("caption") or "") or ("Skizze" if lang == "de" else "Sketch")
    if fig.get("status") in ("ok", "doubtful") and fig.get("tikz"):
        check = ""
        if fig["status"] == "doubtful":
            probs = "; ".join(p.get("description", "") for p in fig.get("problems") or [])[:120]
            check = "\\pruefen{" + _text("Zeichnung prüfen" + (": " + probs if probs else "")) + "}\n"
        return (f"\\begin{{figure}}[htbp]\n\\centering\n{check}{fig['tikz']}\n{caption(cap)}\\label{{{label}}}\n\\end{{figure}}")
    img = f"\\includegraphics[width={_num(min(width_cm, 12))}cm,height=8cm,keepaspectratio]{{{original_rel}}}" if original_rel else ""
    return (f"\\begin{{figure}}[htbp]\n\\centering\n\\pruefen{{Skizze nicht rekonstruiert}}\n\\begin{{originalskizze}}\n{img}\n"
            f"\\end{{originalskizze}}\n{caption(cap)}\\label{{{label}}}\n\\end{{figure}}")
