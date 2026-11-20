"""Drawing reconstruction V2: genuine, editable TikZ from the traced pen strokes, validated geometrically.

  1. trace     vectorize.trace(): strokes (lines, curves, circles), arrow heads, axes, ticks, colours, label blobs —
               all measured from the ink, nothing guessed
  2. labels    every label blob is read on its own (small crop, vision model) — text exactly as written
  3. meaning   the vision model names what the drawing shows (kind, caption) and — for function graphs — the scene
               with formulas (tikz.py, the V1 path); the scene is a second candidate, not the default
  4. TikZ      from_trace(): axes, ticks, curves (smooth plots through the traced points), lines with arrow heads where
               the drawing has them, circles, labels at their written positions — grouped and commented for editing
  5. compile   standalone pdflatex
  6. compare   rendered ink vs original ink (precision/recall at a small tolerance after aligning the ink extents) +
               every label placed + arrow heads reproduced
  7. decide    ok / doubtful (TikZ + \\pruefen) / flagged (original kept as reference, TikZ draft kept in the source as
               a comment, marked "manuell rekonstruieren"). An image excerpt is never presented as a reconstruction.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
from PIL import Image

from . import compiler as C
from . import latexfix as LF
from . import pages as P
from . import tikz as TZ
from . import vectorize as V
from .reader import strip_reply

F1_OK = 0.80              # geometric agreement for "ok" (calibrated on the synthetic set, see DEVELOPMENT_LOG)
F1_DOUBT = 0.62

LABEL_PROMPT = ("This is a small label written inside a hand-drawn figure (axis name, tick value, point name, force, "
                "symbol). Write exactly what is written, as LaTeX maths without dollar signs if it is a symbol or "
                "formula (e.g. F_G, \\sigma, x, -2, R_m, \\sqrt{3}), or as plain text if it is a word. If it is not "
                "writing (a stroke, a dot, part of a drawing), output exactly: NONE. Output only the label.")

KIND_PROMPT = """This is a hand-drawn figure from {subject}lecture notes ({language}). The strokes have already been
traced; you only say what it shows. Return JSON: {{"kind": one of {kinds}, "caption": a short caption in {language}
from the drawing and its labels only (no invented content), "readable": true/false}}"""


def _cm(trace: V.Trace, width_cm: float):
    W, H = trace.size
    height_cm = width_cm * H / max(1, W)
    k = width_cm / max(1, W)
    if height_cm > 9.5:
        k *= 9.5 / height_cm

    def pt(p) -> str:
        return f"({TZ._num(p[0] * k)},{TZ._num((H - p[1]) * k)})"
    return pt, k


def from_trace(trace: V.Trace, labels: list[dict], width_cm: float = 9.0, with_labels: bool = True) -> str:
    """Editable TikZ from traced strokes. labels = [{"text", "box", "color"}] in crop px."""
    pt, k = _cm(trace, width_cm)
    out = [r"\begin{tikzpicture}[x=1cm,y=1cm,font=\small,line width=0.6pt]"]
    groups = {"axes": [], "ticks": [], "lines": [], "curves": [], "shapes": [], "labels": []}
    for s in trace.strokes:
        col = TZ._color(s.color)
        if s.kind == "circle":
            groups["shapes"].append(f"\\draw[{col}] {pt(s.points[0])} circle[radius={TZ._num(s.radius * k)}];")
            continue
        if s.kind == "rect":
            groups["shapes"].append(f"\\draw[{col}] {pt(s.points[0])} rectangle {pt(s.points[1])};")
            continue
        arrows = "<->" if s.arrow_start and s.arrow_end else "->" if s.arrow_end else "<-" if s.arrow_start else ""
        opts = ",".join(o for o in (arrows, col, "thick" if s.role in ("x_axis", "y_axis") else "") if o)
        if s.kind == "line":
            code = f"\\draw[{opts}] {pt(s.points[0])} -- {pt(s.points[-1])};"
            key = {"x_axis": "axes", "y_axis": "axes", "tick": "ticks"}.get(s.role, "lines")
            groups[key].append(code)
        elif s.kind == "closed":
            groups["shapes"].append(f"\\draw[{opts}] plot[smooth cycle,tension=0.55] coordinates {{"
                                    + " ".join(pt(p) for p in s.points[:-1]) + "};")
        else:
            groups["curves"].append(f"\\draw[{opts}] plot[smooth,tension=0.55] coordinates {{"
                                    + " ".join(pt(p) for p in s.points) + "};")
    for lab in labels if with_labels else []:
        x0, y0, x1, y1 = lab["box"]
        txt = _label_tex(lab["text"])
        if not txt:
            continue
        groups["labels"].append(f"\\node[{TZ._color(lab.get('color'))},inner sep=1pt] at {pt(((x0 + x1) / 2, (y0 + y1) / 2))} {{{txt}}};")
    names = {"axes": "Achsen", "ticks": "Achsenmarkierungen", "lines": "Linien und Pfeile", "curves": "Kurven",
             "shapes": "Kästen, Kreise und geschlossene Formen", "labels": "Beschriftungen"}
    for g, items in groups.items():
        if items:
            out.append(f"  % {names[g]}")
            out += ["  " + c for c in items]
    out.append(r"\end{tikzpicture}")
    return "\n".join(out)


def _label_tex(t: str) -> str:
    t = (t or "").strip().strip("$").strip()
    if not t or t.upper() == "NONE":
        return ""
    if re.fullmatch(r"[A-Za-zÄÖÜäöüß]{3,}[A-Za-zÄÖÜäöüß .,:-]*", t):
        return LF.sanitize(t)                                  # a word
    return "$" + t + "$"


async def read_labels(llm, crop: Image.Image, trace: V.Trace) -> list[dict]:
    out = []
    for b in trace.texts:
        x0, y0, x1, y1 = b.box
        pad = max(6, int(0.35 * max(x1 - x0, y1 - y0)))
        c = crop.crop((max(0, x0 - pad), max(0, y0 - pad), min(crop.width, x1 + pad), min(crop.height, y1 + pad)))
        if c.width < 8 or c.height < 8:
            continue
        big = c.resize((c.width * 3, c.height * 3), Image.LANCZOS) if max(c.size) < 160 else c
        try:
            raw = await llm.chat("vision", [{"role": "user", "content": LABEL_PROMPT}], images=[P.to_b64(big, max_side=600)],
                                 options={"temperature": 0.0, "num_ctx": 2048, "num_predict": 40})
        except Exception:  # noqa: BLE001
            continue
        txt = strip_reply(raw).strip().strip("`").strip()
        if not txt or txt.upper().startswith("NONE") or len(txt) > 40:
            continue
        out.append({"text": txt, "box": b.box, "color": b.color})
    return out


def _render_mask(tikz: str, workdir: Path, name: str, size: tuple[int, int]) -> tuple[dict, Image.Image | None, np.ndarray | None]:
    r = C.compile_snippet(TZ.standalone(tikz), workdir, name)
    if not r["ok"]:
        return r, None, None
    png = workdir / f"{name}.png"
    C.render_pdf_page(Path(r["pdf"]), png, dpi=150)
    img = Image.open(png).convert("RGB")
    g = np.asarray(img.convert("L"), dtype=np.float32)
    m = g < 200
    return r, img, m


def _fit(mask: np.ndarray) -> np.ndarray:
    """Ink mask cropped to its ink extent."""
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return mask
    return mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]


def geometric_agreement(original: np.ndarray, rendered: np.ndarray) -> dict:
    """Both masks are cropped to their ink extents and brought to the same size, then compared at a tolerance of
    1.2 % of the diagonal. Strokes are thickened to comparable width first."""
    from PIL import ImageFilter
    o, r = _fit(original), _fit(rendered)
    if o.size == 0 or r.size == 0:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}
    H, W = o.shape
    r_img = Image.fromarray(r.astype(np.uint8) * 255).resize((W, H), Image.BILINEAR)
    r2 = np.asarray(r_img) > 60
    tol = max(2, int(0.012 * math.hypot(W, H)))
    sk_o = V.skeletonize(o)
    sk_r = V.skeletonize(r2)
    res = V.compare_masks(sk_o, sk_r, tol=tol)
    return res


async def reconstruct(llm, crop: Image.Image, workdir: Path, name: str, *, subject: str = "", lang: str = "de",
                      width_cm: float = 9.0) -> dict:
    """V2 reconstruction. Returns the same keys as tikz.reconstruct plus "method", "geometry", "labels"."""
    workdir.mkdir(parents=True, exist_ok=True)
    log: list[dict] = []
    tr = V.trace(crop)
    labels = await read_labels(llm, crop, tr)
    log.append({"trace": tr.stats, "labels": [l["text"] for l in labels]})
    language = "German" if lang == "de" else "English"
    try:
        meaning = await llm.chat_json("vision", [{"role": "user", "content": KIND_PROMPT.format(
            subject=(subject + " ") if subject else "", language=language, kinds=", ".join(TZ.KINDS))}],
            {"type": "object", "properties": {"kind": {"type": "string"}, "caption": {"type": "string"},
                                              "readable": {"type": "boolean"}}, "required": ["kind", "caption", "readable"]},
            images=[P.to_b64(crop, max_side=1000)], options={"temperature": 0.0, "num_ctx": 8192, "num_predict": 300})
    except Exception as e:  # noqa: BLE001
        meaning = {"kind": "other", "caption": "", "readable": True}
        log.append({"meaning_error": str(e)})
    cands = []
    # candidate A: traced strokes
    if tr.strokes:
        tikz = from_trace(tr, labels, width_cm)
        comp, img, _ = _render_mask(tikz, workdir, f"{name}-trace", crop.size)
        if img is not None:
            _, _, m = _render_mask(from_trace(tr, labels, width_cm, with_labels=False), workdir, f"{name}-trace-geo", crop.size)
            geo = geometric_agreement(tr.content, m)
            cands.append({"method": "trace", "tikz": tikz, "geometry": geo, "preview": str(workdir / f"{name}-trace.png")})
        else:
            log.append({"trace_compile_errors": comp["errors"][:3]})
    # candidate B: model scene with formulas (function graphs only — there a formula is the better representation)
    if str(meaning.get("kind")) in ("function_graph", "coordinate_system"):
        try:
            res = await TZ.reconstruct(llm, crop, workdir, f"{name}-scene", subject=subject, lang=lang, width_cm=width_cm,
                                       max_rounds=0)
            if res.get("tikz"):
                no_text = re.sub(r"node\[[^\]]*\]\s*\{[^{}]*\}|\\node\[[^\]]*\] at \([^)]*\) \{[^{}]*\};|(x|y)label=\{[^{}]*\}|"
                                 r"(x|y)tick=\{[^{}]*\}", "", res["tikz"])
                comp, img, m = _render_mask(no_text, workdir, f"{name}-scene-geo", crop.size)
                if img is not None:
                    cands.append({"method": "scene", "tikz": res["tikz"], "geometry": geometric_agreement(tr.content, m),
                                  "preview": str(workdir / f"{name}-scene-geo.png"), "scene_status": res["status"]})
        except Exception as e:  # noqa: BLE001
            log.append({"scene_error": str(e)})
    if not cands:
        return {"status": "flagged", "tikz": None, "method": None, "caption": meaning.get("caption", ""),
                "kind": meaning.get("kind", "other"), "score": None, "similarity": None, "geometry": None,
                "labels": labels, "problems": [{"type": "render", "description": "Keine kompilierbare Rekonstruktion."}],
                "rounds": 0, "preview": None, "log": log}
    best = max(cands, key=lambda c: c["geometry"]["f1"])
    problems = []
    f1 = best["geometry"]["f1"]
    n_blobs = len(tr.texts)
    placed = len(labels) if best["method"] == "trace" else sum(1 for l in labels if TZ._text(l["text"]).strip("$") in best["tikz"])
    if best["geometry"]["recall"] < 0.75:
        problems.append({"type": "missing", "description": f"Nur {round(100 * best['geometry']['recall'])} % der Striche nachgebildet"})
    if best["geometry"]["precision"] < 0.75:
        problems.append({"type": "extra", "description": f"{round(100 * (1 - best['geometry']['precision']))} % der Striche ohne Vorbild"})
    if n_blobs and placed < 0.6 * n_blobs:
        problems.append({"type": "label", "description": f"Nur {placed} von {n_blobs} Beschriftungen gelesen"})
    if not meaning.get("readable", True):
        problems.append({"type": "meaning", "description": "Bedeutung der Zeichnung unklar"})
    status = "ok" if f1 >= F1_OK and not problems else "doubtful" if f1 >= F1_DOUBT else "flagged"
    result = {"status": status, "tikz": best["tikz"], "method": best["method"], "caption": meaning.get("caption", ""),
              "kind": meaning.get("kind", "other"), "score": round(10 * f1, 1), "similarity": f1, "geometry": best["geometry"],
              "labels": labels, "problems": problems, "rounds": 0, "preview": best["preview"], "text_outside": "",
              "candidates": [{"method": c["method"], "geometry": c["geometry"]} for c in cands], "log": log}
    (workdir / f"{name}-result.json").write_text(json.dumps({k: v for k, v in result.items()}, ensure_ascii=False, indent=1, default=str))
    return result


def figure_latex(fig: dict, label: str, original_rel: str | None, lang: str = "de", width_cm: float = 9.0) -> str:
    """Figure environment. ok → TikZ; doubtful → TikZ + \\pruefen with the measured problems; flagged → the original
    excerpt in a box that says it is NOT a reconstruction, a "manuell rekonstruieren" marker, and the TikZ draft (if
    any) as a commented block in the source to start from."""
    if fig.get("status") in ("ok", "doubtful") and fig.get("tikz"):
        return TZ.figure_latex(fig, label, original_rel, lang, width_cm)
    cap = TZ._text(fig.get("caption") or "") or ("Skizze" if lang == "de" else "Sketch")
    img = (f"\\includegraphics[width={TZ._num(min(width_cm, 12))}cm,height=8cm,keepaspectratio]{{{original_rel}}}"
           if original_rel else "")
    note = "Zeichnung manuell rekonstruieren" if lang == "de" else "Reconstruct drawing manually"
    probs = "; ".join(p.get("description", "") for p in fig.get("problems") or [])[:110]
    if probs:
        note += ": " + TZ._text(probs)
    draft = ""
    if fig.get("tikz"):
        draft = ("\n% --- TikZ-Entwurf (nicht verlässlich; als Ausgangspunkt zum manuellen Rekonstruieren) ---\n"
                 + "\n".join("% " + ln for ln in fig["tikz"].split("\n")))
    return (f"\\begin{{figure}}[htbp]\n\\centering\n\\pruefen{{{note}}}\n\\begin{{originalskizze}}\n{img}\n"
            f"\\end{{originalskizze}}{draft}\n\\caption{{{cap}}}\\label{{{label}}}\n\\end{{figure}}")
