"""Processing one handwritten document end to end, compiling, and the correction workflow."""
from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

from ..db import Database, jdumps, now_iso
from . import compiler as C
from . import drawing as DR
from . import latexfix as LF
from . import layout as LY
from . import lines as LN
from . import pages as P
from . import personal as PS
from . import verify as V
from . import arbitrate as AR
from . import structure as ST
from . import learning as LE
from . import chars as CH
from . import reader as R
from . import store as S
from . import template as T
from . import tikz as TZ

INK_MIN = 0.0015          # bands with less ink (after grid removal) are blank paper


def _drop_repeats(tex: str, earlier: list[str]) -> str:
    """Remove lines that repeat a line of an earlier strip of the same page (strips are cut at blank rows, so a real
    line never appears twice; a repetition is the model copying)."""
    import difflib
    prev = [ln.strip() for t in earlier for ln in t.split("\n") if len(ln.strip()) > 18]
    if not prev:
        return tex
    out = []
    for ln in tex.split("\n"):
        st = ln.strip()
        if len(st) > 18 and any(difflib.SequenceMatcher(None, st, p).ratio() > 0.9 for p in prev):
            continue
        out.append(ln)
    t = "\n".join(out)
    t = re.sub(r"\\begin\{(itemize|enumerate)\}\s*\\end\{\1\}", "", t)
    t = re.sub(r"\\n(?:sub){0,2}section\{[^{}]*\}\{\s*\d*\s*\}\s*$", "", t.strip())   # a heading left without content
    return t


def _plain(s: str) -> str:
    s = re.sub(r"\\(unsicher|term|textbf|emph)(\[[^\]]*\])?\{([^{}]*)\}", r"\3", s)
    return re.sub(r"\s+", " ", s).strip()


def _crop_rel(img, band: tuple[int, int], box, bimg_size, dest: Path, pad_x: float = 0.03, pad_y: float = 0.35) -> str | None:
    """Crop a located reading (box relative to the band image) from the full page."""
    if not box:
        return None
    x0, y0, x1, y1 = box
    by0, by1 = band
    bh = by1 - by0
    W = img.width
    h = (y1 - y0) * bh
    X0, X1 = max(0, int((x0 - pad_x) * W)), min(W, int((x1 + pad_x) * W))
    Y0, Y1 = max(0, int(by0 + y0 * bh - pad_y * h)), min(img.height, int(by0 + y1 * bh + pad_y * h))
    if X1 - X0 < 8 or Y1 - Y0 < 8:
        return None
    P.crop(img, (X0, Y0, X1, Y1), dest)
    return dest.name


def assemble(pages_out: list[dict], figures: dict[int, dict], lang: str) -> tuple[str, list[tuple[int, int, tuple]]]:
    """Body LaTeX + a map (start_line, end_line, key) of every fragment, key = ("band", page, band) or ("figure", n)."""
    lines: list[str] = []
    spans: list[tuple[int, int, tuple]] = []

    def add(text: str, key: tuple) -> None:
        start = len(lines)
        lines.extend(text.split("\n"))
        spans.append((start, len(lines) - 1, key))

    for pg in pages_out:
        lines.append(f"% ===== Originalseite {pg['page']} =====")
        lines.append(f"\\originalseite{{{pg['page']}}}")
        used = set()
        open_frame = None
        for b in pg["bands"]:
            text = b["tex"]
            # V5: consecutive regions inside one hand-drawn frame are set in a box (the frame is structure, kept)
            fr = b.get("frame") if "\\ABBILDUNG" not in text else None
            if open_frame and fr != open_frame:
                lines.append("\\end{atlasrahmen}")
                open_frame = None
            if fr and fr != open_frame:
                lines.append("\\begin{atlasrahmen}")
                open_frame = fr
            parts = re.split(r"\\ABBILDUNG\{(\d+)\}", text)
            for k, part in enumerate(parts):
                if k % 2 == 0:
                    if part.strip():
                        add(part.strip("\n"), ("band", pg["page"], b["band"]))
                else:
                    n = int(part)
                    f = figures.get(n)
                    if f and n not in used:
                        used.add(n)
                        add(f["latex"], ("figure", n))
            lines.append("")
        if open_frame:
            lines.append("\\end{atlasrahmen}")
        for f in pg["figures"]:
            if f["n"] not in used and f["n"] in figures:
                add(figures[f["n"]]["latex"], ("figure", f["n"]))
                lines.append("")
    return "\n".join(lines), spans


REPAIR_PROMPT = """This LaTeX fragment (body of a document; the preamble loads amsmath, amssymb, mathtools, siunitx,
mhchem, tikz, pgfplots, tcolorbox; defined environments: definition, theorem, lemma, corollary, example, remark, note,
proof; commands: \\term{{}}, \\unsicher[..]{{..}}, \\unleserlich, \\pruefen{{}}, \\nsection{{num}}{{title}},
\\nsubsection{{num}}{{title}}, \\nsubsubsection{{num}}{{title}}) fails to compile:

{error}

Fragment:
{fragment}

Fix only the LaTeX syntax. Do not change any words, numbers or mathematics. Output only the corrected fragment."""


def _undefined_command(err: dict) -> str | None:
    if "Undefined control sequence" not in (err.get("message") or ""):
        return None
    ctx = err.get("context") or ""
    m = re.search(r"l\.\d+\s(.*)", ctx)
    seg = m.group(1) if m else ctx
    cmds = re.findall(r"\\[A-Za-z@]+", seg)
    return cmds[-1] if cmds else None


def _unwrap_command(tex: str, cmd: str) -> str:
    """\\foo[opt]{a}{b} → a b (content kept)."""
    pat = re.compile(re.escape(cmd) + r"(?![A-Za-z])(\[[^\]]*\])?((?:\{(?:[^{}]|\{[^{}]*\})*\})*)")
    def rep(m):
        args = re.findall(r"\{((?:[^{}]|\{[^{}]*\})*)\}", m.group(2) or "")
        return " ".join(a for a in args if a.strip())
    return pat.sub(rep, tex)


async def _repair(llm, fragment: str, error: str) -> str:
    out = await llm.chat("document", [{"role": "user", "content": REPAIR_PROMPT.format(error=error, fragment=fragment)}],
                         options={"temperature": 0.0})
    return LF.sanitize(R.strip_reply(out))


def _same_content(a: str, b: str) -> bool:
    import difflib
    words = lambda t: re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", re.sub(r"\\[A-Za-z]+", " ", t))  # noqa: E731
    delim = lambda t: (t.count("$"), t.count("\\["), t.count("\\]"))  # noqa: E731
    return delim(a) == delim(b) and difflib.SequenceMatcher(None, words(a), words(b)).ratio() >= 0.97


def _close_envs(lines: list[str]) -> list[str]:
    """After commenting out a line, \\begin/\\end may no longer pair up: drop unmatched \\end, close unmatched \\begin."""
    text = "\n".join(lines)
    live = "\n".join(l for l in lines if not l.lstrip().startswith("%"))
    stack = []
    for m in re.finditer(r"\\(begin|end)\{([^}]*)\}", live):
        if m.group(1) == "begin":
            stack.append(m.group(2))
        elif stack and stack[-1] == m.group(2):
            stack.pop()
        else:
            text = text.replace(m.group(0), "", 1)
    return (text + "".join(f"\n\\end{{{e}}}" for e in reversed(stack))).split("\n")


def _comment_out(fragment: str, lang: str, crop_rel: str | None = None) -> str:
    """A line whose LaTeX does not compile. With the region's original crop (V3) the handwriting itself stays in the
    PDF — the content is preserved, only not converted; the recognised source stays below as a comment."""
    if crop_rel:
        note = ("LaTeX dieser Zeile ließ sich nicht übersetzen – Original eingefügt, erkannter Quelltext auskommentiert"
                if lang == "de" else "This line did not compile – original inserted, recognised source commented out")
        return (f"\\pruefen{{{note}}}\\originalzeile{{{crop_rel}}}\n"
                + "\n".join("% " + ln for ln in fragment.split("\n")))
    note = ("Dieser Abschnitt ließ sich nicht übersetzen; der erkannte Quelltext steht auskommentiert darunter."
            if lang == "de" else "This passage did not compile; the recognised source is commented out below.")
    return f"\\pruefen{{{note}}}\\textit{{[{note}]}}\n" + "\n".join("% " + ln for ln in fragment.split("\n"))


async def compile_with_repair(llm, paths, doc: dict, header: dict, pages_out: list[dict], figures: dict[int, dict],
                              progress=None, max_attempts: int = 8) -> tuple[dict, str]:
    lang = doc["lang"]
    attempts = 0
    tried: dict[tuple, int] = {}
    while True:
        body, spans = assemble(pages_out, figures, lang)
        tex = T.document(body=body, **header)
        # line offset of the body inside the document (its first line is the unique page comment)
        tl = tex.split("\n")
        body_start = tl.index(body.split("\n")[0]) if body and body.split("\n")[0] in tl else 0
        S.write_source(paths, doc, tex, reason="recognition")
        res = await asyncio.to_thread(C.compile_document, S.tex_path(paths, doc))
        if res["ok"] or attempts >= max_attempts:
            return res, tex
        attempts += 1
        err = next((e for e in res["errors"] if e.get("line")), None)
        key = None
        if err:
            bl = err["line"] - 1 - body_start
            key = next((k for a, b, k in spans if a <= bl <= b), None)
        if key is None:
            return res, tex                     # an error outside the recognised content (template) — report it
        n = tried.get(key, 0)
        tried[key] = n + 1
        msg = f"{err['message']} {err.get('context', '')}"
        if progress:
            progress(0.95, "Übersetzungsfehler beheben")
        if key[0] == "figure":
            f = figures[key[1]]
            f["result"]["status"] = "flagged"
            f["latex"] = DR.figure_latex(f["result"], f["label"], f["original_rel"], lang)
            if f.get("outside_failed"):
                continue
            extra = TZ.outside_text_latex(f["result"], lang)
            if extra and n == 0:
                f["latex"] += "\n\n" + extra
            else:
                f["outside_failed"] = True
            continue
        band = next(b for pg in pages_out if pg["page"] == key[1] for b in pg["bands"] if b["band"] == key[2])
        undefined = _undefined_command(err)
        if undefined and undefined in band["tex"] and n < 3:
            band["tex"] = _unwrap_command(band["tex"], undefined)     # deterministic: keep the content, drop the command
            continue
        # 1. isolate only the failing line of the strip (the rest stays typeset)
        span = next((a for a, b, k in spans if k == key), None)
        rel = (err["line"] - 1 - body_start - span) if span is not None else None
        lines = band["tex"].split("\n")
        # an error reported at a blank/comment line was caused above it (e.g. a "$" left open): use the nearest earlier
        # line of this fragment with an odd number of unescaped dollars
        if rel is not None and 0 <= rel < len(lines) and (not lines[rel].strip() or lines[rel].lstrip().startswith("%")):
            for j in range(rel - 1, -1, -1):
                if not lines[j].lstrip().startswith("%") and len(re.findall(r"(?<!\\)\$", lines[j])) % 2 == 1:
                    rel = j
                    break
        # 0. maths written without $…$ (e.g. "\Rightarrow HOP (-\sqrt{a} / 2a\sqrt{a})"): put the line in math mode
        if ("Missing $ inserted" in (err.get("message") or "") and rel is not None and 0 <= rel < len(lines)
                and "$" not in lines[rel] and "\\[" not in lines[rel] and not band.get(f"mathwrap{rel}")
                and re.search(r"\\[A-Za-z]+|[_^]", lines[rel]) and not lines[rel].lstrip().startswith(("\\begin", "\\end", "%"))):
            band[f"mathwrap{rel}"] = True
            lines[rel] = "$" + lines[rel].strip() + "$"
            band["tex"] = "\n".join(lines)
            continue
        crop_rel = None
        if band.get("rid") and (S.doc_dir(paths, doc) / "review" / f"region-{band['rid']}.png").exists():
            crop_rel = f"review/region-{band['rid']}.png"
        if n <= 3 and rel is not None and 0 <= rel < len(lines) and not lines[rel].lstrip().startswith("%"):
            lines[rel] = _comment_out(lines[rel], lang, crop_rel)
            band["tex"] = "\n".join(_close_envs(lines))
            band["line_failed"] = band.get("line_failed", 0) + 1
            continue
        # 2. a model repair — accepted only if it keeps the wording and the maths delimiters
        if not band.get("repair_tried"):
            band["repair_tried"] = True
            try:
                fixed = await _repair(llm, band["tex"], msg)
                if _same_content(band["tex"], fixed):
                    band["tex"] = fixed
                    band["repaired"] = True
                    continue
            except Exception:  # noqa: BLE001
                pass
        band["tex"] = _comment_out(band["tex"], lang, crop_rel)
        band["failed"] = True


def _overlap(a, b) -> float:
    """Share of box a covered by box b."""
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    return inter / max(1, (a[2] - a[0]) * (a[3] - a[1]))


def _contains(a, b) -> bool:
    """b lies (almost) entirely inside a — the same drawing reported twice."""
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return ix * iy >= 0.8 * max(1, (b[2] - b[0]) * (b[3] - b[1]))


RUNIN = re.compile(r"^(\s*)((?:Definition|Def\.|Satz|Lemma|Folgerung|Bemerkung|Merke|Beweis|Bsp\.?|Beispiele?|Lsg\.?|Lösung|"
                   r"Trick|Hinweis|Achtung)\s*(?:\d+[a-z]?)?\s*[:.]?)(?=\s|$)")


def _runin_labels(tex: str) -> str:
    """A label written at the start of a line ("Definition 3:", "Bsp.:") → bold run-in label (V2 reads line by line,
    so environments that would span several lines are not built)."""
    out = []
    for ln in tex.split("\n"):
        m = RUNIN.match(ln)
        if m and not ln.lstrip().startswith("\\"):
            ln = m.group(1) + "\\par\\noindent\\textbf{" + m.group(2).strip() + "}" + ln[m.end():]
        out.append(ln)
    return "\n".join(out)


def _dash_items(tex: str) -> str:
    """Consecutive lines starting with "- " → itemize (bullet lines are read one region at a time)."""
    return re.sub(r"^\s*-\s+(?=\S)", r"\\textendash\\ ", tex, flags=re.M)


async def _texteller_region(crop, tex: str, lang: str) -> tuple[str, list[dict], dict]:
    """Formula-only region: TexTeller reads the same crop; disagreement marks the formula (third, independent reader)."""
    from ..notebook.recognize import tex_distance
    from ..notebook.texteller import TexTeller
    st = {"texteller": None}
    eqs = [m for m in LN.math_list(tex) if m[3]]
    if len(eqs) != 1:
        return tex, [], st
    a, b, inner, _ = eqs[0]
    rest = (tex[:a] + tex[b:]).strip()
    if re.search(r"[A-Za-zÄÖÜäöüß]{4,}", re.sub(r"\\[A-Za-z]+(\{[^{}]*\})?", " ", rest)):
        return tex, [], st                               # the region also has text: TexTeller would read it as maths
    tt = await asyncio.to_thread(TexTeller.get)
    if tt is None:
        return tex, [], st
    try:
        r = await asyncio.to_thread(tt.recognize, crop)
    except Exception:  # noqa: BLE001
        return tex, [], st
    other = (r or {}).get("latex") or ""
    clean = lambda s: re.sub(r"\\\\|&|\\(left|right)[.()|\[\]]?|\\[,;!]|\\quad|\\tag\{[^}]*\}", "", s)  # noqa: E731
    d = tex_distance(clean(inner), clean(other)) if other else None
    st["texteller"] = {"reading": other, "distance": round(d, 3) if d is not None else None}
    if d is None or d <= 0.15 or "\\pruefen{" in tex[max(0, a - 80):a]:
        return tex, [], st
    marker = "\\pruefen{" + LF.PRUEFEN_SECOND + "}" + tex[a:b]
    return tex[:a] + marker + tex[b:], [{"kind": "display_math", "reading": tex[a:b], "alternatives": [other],
                                         "marker": marker, "source": "texteller"}], st


class _ReadCache:
    """Region readings of a document, keyed by crop pixels + reader + prompt + profile state. Reprocessing a document
    reads only regions whose input changed (e.g. after the profile grew, every region is read again)."""

    def __init__(self, path: Path, salt: str):
        import hashlib
        import json
        self.path, self.salt, self._h = path, salt, hashlib.sha1
        try:
            self.data = json.loads(path.read_text()) if path.exists() else {}
        except ValueError:
            self.data = {}
        self.hits = 0

    def key(self, kind: str, model: str | None, crop) -> str:
        import io
        b = io.BytesIO()
        crop.save(b, "PNG")
        return self._h(b.getvalue() + f"|{kind}|{model}|{self.salt}".encode()).hexdigest()

    def get(self, k: str):
        v = self.data.get(k)
        if v is not None:
            self.hits += 1
        return v

    def put(self, k: str, v) -> None:
        import json
        self.data[k] = v
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False))


async def read_pages_regions(db: Database, llm, paths, doc: dict, imgs: list, prof, progress, ddir, revdir) -> dict:
    """V2: figures + regions per page; second reader pass, primary reader pass, consensus, completeness."""
    n = len(imgs)
    import hashlib
    psig = hashlib.sha1((LN.PRIMARY_PROMPT + LN.SECOND_PROMPT + "ex-by-class" + prof.mode + str(prof.confirmed) + str([e["id"] for e in prof.examples])
                         + str(sorted(prof.misreadings.items()))).encode()).hexdigest()[:16]
    cache = _ReadCache(ddir / "cache" / "regions.json", psig)
    lang = doc["lang"]
    primary = llm.handwriting_model() if hasattr(llm, "handwriting_model") else None
    vision = llm.role_config("vision").model
    second = vision if (primary and primary != vision) else None
    pages: list[dict] = []
    all_figs: list[dict] = []
    fig_no = 0
    # pass A — vision model: drawings and the second reading of every region
    for pi, ip in enumerate(imgs, 1):
        progress(0.03 + 0.25 * (pi - 1) / n, "Zeichnungen erkennen", pi - 1, n)
        img = P.load(ip)
        mask, sc = P.ink_mask(img)
        figs = await R.detect_figures(llm, img, mask, sc)
        checked = []
        for f, fb in zip(figs, DR.figure_boxes(img, [f["box"] for f in figs])):
            if not fb["drawing"]:
                continue                                  # a row of symbols in the text, not a drawing: read it as text
            if not LY.drawing_has_content(mask, sc, fb["box"]):
                continue                                  # empty paper / printed grid only (V4: grid corner was a "lattice")
            f["detected_box"], f["box"] = f["box"], fb["box"]     # extent of the actual strokes (+ their labels)
            checked.append(f)
        figs = [f for i, f in enumerate(checked) if not any(_contains(g["box"], f["box"]) for g in checked[:i])]
        seg_mode = db.get_setting("hw.segmentation") if hasattr(db, "get_setting") else None
        # V5 (default): page analysis first — frames are containers, graphs are drawings — then V2-style regions on the
        # text that remains (docs/handwriting-v5.md). v2 / v3 / v3-lines / v3-para stay selectable for comparison.
        v5_seg = (seg_mode or "v5") == "v5"
        structure = ST.analyse(img, mask, sc, pi) if v5_seg else None
        if structure:
            for g in structure["graphs"]:
                host = next((f for f in figs if _overlap(g.box, f["box"]) >= 0.3 or _overlap(f["box"], g.box) >= 0.5), None)
                if host is not None:
                    host["box"] = [min(host["box"][0], g.box[0]), min(host["box"][1], g.box[1]),
                                   max(host["box"][2], g.box[2]), max(host["box"][3], g.box[3])]
                    host["graph"] = g.gid
                    continue
                figs.append({"box": list(g.box), "kind": "graph", "source": "structure", "graph": g.gid,
                             "description": ("Graph / Skizze (aus der Seitenanalyse)" if lang == "de" else "Graph (page analysis)")})
        for f in figs:
            fig_no += 1
            f["n"], f["page"] = fig_no, pi
            rel = f"figures/fig-{fig_no}-original.jpg"
            P.crop(img, f["box"], ddir / rel)
            f["original_rel"] = rel
            all_figs.append(f)
        legacy_seg = seg_mode == "v2" or v5_seg
        text_mask = ST.remove_frame_strokes(mask, structure["frames"], structure["hc"]) if structure else mask
        # v3: lines grouped into reading blocks of ≤ 3 lines; v3-lines: every line read alone (first V3 measurement)
        regions = LY.text_regions(text_mask, sc, pi, [f["box"] for f in figs], legacy=legacy_seg,
                                  group={"v3-lines": 1, "v3-para": 8}.get(seg_mode or "", 3))
        if structure:
            for r in regions:
                cx, cy = (r.box[0] + r.box[2]) / 2, (r.box[1] + r.box[3]) / 2
                fr = next((f for f in structure["frames"] if f.box[0] <= cx <= f.box[2] and f.box[1] <= cy <= f.box[3]), None)
                if fr is not None:
                    r.meta["frame"] = fr.fid
        # V3 layout: components that are not characters (sketches, doodles in the margin) are kept out of the line
        # profile. Each one becomes a drawing (confirmed by the stroke analysis, highlighter excluded) or — if it is not
        # a drawing (e.g. a highlighted word block) — a text region that is read like any other line. Never dropped.
        sketches = [r for r in regions if r.kind == "sketch"]
        regions = [r for r in regions if r.kind != "sketch"]
        for r, fb in zip(sketches, DR.figure_boxes(img, [r.box for r in sketches]) if sketches else []):
            if any(_overlap(r.box, f["box"]) >= 0.5 for f in figs):
                continue                                  # part of a drawing the vision model already found
            if fb["drawing"]:
                fig_no += 1
                f = {"box": fb["box"], "detected_box": r.box, "kind": "sketch", "description": "Skizze (Layout)",
                     "n": fig_no, "page": pi, "source": "layout"}
                rel = f"figures/fig-{fig_no}-original.jpg"
                P.crop(img, f["box"], ddir / rel)
                f["original_rel"] = rel
                figs.append(f)
                all_figs.append(f)
            else:
                r.kind = "text"
                r.lines = max(1, r.lines)
                r.meta.update({"ink": 10 ** 6, "density": 1.0, "from_sketch": True})
                regions.append(r)
        regions.sort(key=lambda r: (r.box[1], r.box[0]))
        for k, r in enumerate(regions):
            r.rid = f"p{pi}-r{k + 1:02d}"
        if figs:
            # written lines inside a drawing area (a sentence or formula written across a sketch) are read as text too;
            # after reading, only those with real words or an equation are kept (tick-label rows are dropped)
            hs = sorted(r.box[3] - r.box[1] for r in regions) or [60]
            lh = hs[len(hs) // 2]
            # inside a drawing: single lines (V3 line split) — V2 runs join the drawing's strokes with the writing
            # across it into one tall band (V5 dev finding, 14-10 VK p1: annotations under the vectors were lost)
            for r in LY.text_regions(text_mask, sc, pi, [], legacy=legacy_seg and not v5_seg, group=1):
                if r.kind != "text":
                    continue
                for f in figs:
                    fx0, fy0, fx1, fy1 = f["box"]
                    if (r.box[1] >= fy0 and r.box[3] <= fy1 and r.box[0] >= fx0 - 20 and r.box[2] <= fx1 + 20
                            and (r.box[2] - r.box[0]) >= 0.45 * (fx1 - fx0) and (r.box[3] - r.box[1]) <= 1.6 * lh):
                        r.meta["in_figure"] = f["n"] if "n" in f else True
                        regions.append(r)
                        break
            regions.sort(key=lambda r: (r.box[1], r.box[0]))
            for k, r in enumerate(regions):
                r.rid = f"p{pi}-r{k + 1:02d}"
        uncovered = LY.uncovered_ink(mask, sc, [r.box for r in regions] + [f["box"] for f in figs])
        inks = sorted(r.meta.get("ink", 0) for r in regions)
        med = inks[len(inks) // 2] if inks else 0
        crops = {r.rid: LN.crop_for(img, r, regions) for r in regions}
        for rid_, c_ in crops.items():                    # original of every line: the fallback if its LaTeX fails
            c_.save(revdir / f"region-{rid_}.png")
        seconds: dict[str, str] = {}
        if second:
            for k, r in enumerate(regions):
                progress(0.03 + 0.25 * (pi - 1 + (k + 1) / (len(regions) + 1)) / n,
                         f"Zweiter Leser · Seite {pi}/{n} · Zeile {k + 1}/{len(regions)}", pi - 1, n)
                if r.meta.get("noise"):
                    seconds[r.rid] = ""
                    continue
                ck = cache.key("second", second, crops[r.rid])
                hit = cache.get(ck)
                if hit is not None:
                    seconds[r.rid] = hit
                    continue
                try:
                    seconds[r.rid] = await LN.read_second(llm, second, crops[r.rid])
                    cache.put(ck, seconds[r.rid])
                except Exception:  # noqa: BLE001 - a missing second reading only weakens the check
                    seconds[r.rid] = ""
        pages.append({"page": pi, "img": img, "regions": regions, "crops": crops, "second": seconds, "figs": figs,
                      "median_ink": med, "uncovered": uncovered,
                      "structure": {"frames": [f.as_dict() for f in structure["frames"]],
                                    "graphs": [g.as_dict() for g in structure["graphs"]],
                                    "segmentation": "v5"} if structure else {"segmentation": seg_mode or "v3"}})
    if second and primary and hasattr(llm, "unload"):
        await llm.unload(second)                          # never two 6–7 GB models in memory at once
    # pass B — primary reader (+ formula pass of the hybrid configuration on isolated formula regions)
    total = sum(len(pg["regions"]) for pg in pages) or 1
    done = 0
    formula_pass = bool(db.get_setting("hw.formula_pass", False)) if hasattr(db, "get_setting") else False
    # V4: adaptive recognition (paragraph reading for prose + arbitration); "blocks" = V3 behaviour
    adaptive = ((db.get_setting("hw.recognition") if hasattr(db, "get_setting") else None) or "adaptive") == "adaptive"
    # the V4 adaptive layer (paragraph re-reading of V3 blocks, line re-reading) belongs to the V3 block segmentation;
    # V5 / V2 regions are already paragraph-sized
    seg_now = (db.get_setting("hw.segmentation") if hasattr(db, "get_setting") else None) or "v5"
    adaptive = adaptive and seg_now.startswith("v3")
    f_examples = ([e for e in prof.examples if e.get("cls") == "math"][:3]
                  if (formula_pass and prof.mode == "text_math_img" and not prof.empty) else [])
    # V6: verified corrections of OTHER documents (learning.py) — context-matched patterns, visual evidence
    learn_mode = LE.learning_mode(db) if hasattr(db, "get_setting") else "off"
    if prof.mode == "off":
        learn_mode = "off"                                # personalisation switched off: nothing learned is used
    learn_ex = {"text": LE.examples(db, exclude_doc=doc["id"], family="text") if learn_mode != "off" else [],
                "math": LE.examples(db, exclude_doc=doc["id"], family="math") if learn_mode == "text_math" else []}
    learn_ex["chars_text"] = CH.examples(db, "text", doc["id"]) if learn_mode != "off" else []
    learn_ex["chars_math"] = CH.examples(db, "math", doc["id"]) if learn_mode == "text_math" else []
    prof_reader = prof
    if formula_pass and prof.mode == "text_math_img":
        # hybrid: ordinary recognition stays configuration C (no image examples); formula examples only in the formula pass
        import copy
        prof_reader = copy.copy(prof)
        prof_reader.mode = "text_math"
    for pg in pages:
        pg["primary"] = {}
        pg["formula"] = {}
        for r in pg["regions"]:
            done += 1
            progress(0.28 + 0.42 * done / total, f"Handschrift lesen · Seite {pg['page']}/{n} · Zeile "
                     f"{pg['regions'].index(r) + 1}/{len(pg['regions'])}", pg["page"] - 1, n)
            # weak region (few strokes, sparse): grid remnants and specks; read by the main reader only when the second
            # reader saw writing in it (measured: on the Religion page 15 such regions were all empty)
            small = r.meta.get("ink", 0) < 0.45 * pg["median_ink"] and r.meta.get("density", 1) < 0.085
            if r.meta.get("noise") and not pg["second"].get(r.rid):
                pg["primary"][r.rid] = {"empty": True, "skipped": True}
                continue
            if second and small and not pg["second"].get(r.rid):
                pg["primary"][r.rid] = {"empty": True, "skipped": True}
                continue                                  # tiny speck region the second reader saw nothing in
            ck = cache.key("primary", primary, pg["crops"][r.rid])
            hit = cache.get(ck)
            if hit is not None:
                pg["primary"][r.rid] = hit
                continue
            try:
                pg["primary"][r.rid] = await LN.read_primary(llm, primary, pg["crops"][r.rid], profile=prof_reader, lang=lang,
                                                             subject=doc["subject"] or "",
                                                             second=pg["second"].get(r.rid))
                cache.put(ck, pg["primary"][r.rid])
            except Exception as e:  # noqa: BLE001
                pg["primary"][r.rid] = {"empty": True, "error": str(e)}
        # V4: lines skipped or a looping reader in a multi-line unit — the unit's lines are read one by one (main reader).
        # Triggers: the reading is much shorter than the writing (prose units, page-relative) or the reader looped
        # (degenerate). A line that loops again (crossed out) stays unread; the result is marked for review.
        if adaptive:
            dens, redo = {}, []
            for r in pg["regions"]:
                pr_ = pg["primary"].get(r.rid) or {}
                lb = r.meta.get("line_boxes") or []
                if len(lb) < 2:
                    continue
                if pr_.get("degenerate"):
                    redo.append(r.rid)
                elif not pr_.get("empty") and AR.classify(pr_.get("plain") or "", pg["second"].get(r.rid, "")) == "prose":
                    dens[r.rid] = AR.reading_density(pr_.get("plain") or "", lb)
            redo += AR.short_readings(dens)
            for r in [x for x in pg["regions"] if x.rid in redo]:
                lb = r.meta["line_boxes"]
                lregs = [AR.Region(rid=f"{r.rid}-L{i + 1}", page=r.page, box=tuple(b), lines=1, meta={})
                         for i, b in enumerate(lb)]
                others = [x for x in pg["regions"] if x is not r]
                raws, plains, bad = [], [], 0
                for lr in lregs:
                    crop_l = LN.crop_for(pg["img"], lr, others + lregs)
                    ck = cache.key("primary", primary, crop_l)
                    hit = cache.get(ck)
                    if hit is None:
                        try:
                            hit = await LN.read_primary(llm, primary, crop_l, profile=prof_reader, lang=lang,
                                                        subject=doc["subject"] or "")
                            cache.put(ck, hit)
                        except Exception as e:  # noqa: BLE001 - the block reading stays
                            hit = {"empty": True, "error": str(e)}
                    if hit.get("empty"):
                        bad += 1
                        continue
                    raws.append(hit.get("raw") or "")
                    plains.append(hit.get("plain") or "")
                old_ = pg["primary"].get(r.rid) or {}
                merged = AR.merge_line_readings(old_.get("plain") or "", plains)
                if merged is not None:
                    pg["primary"][r.rid] = {**{k_: v_ for k_, v_ in old_.items() if k_ not in ("degenerate", "empty")},
                                            "raw": LF.strip_sentinels("\n".join(raws)), "plain": merged, "marks": [], "empty": False,
                                            "figure": False, "reread_lines": len(lb), "reread_failed": bad,
                                            "reread_reason": "degenerate" if old_.get("degenerate") else "short"}
        # V4 adaptive recognition: paragraphs (consecutive blocks) that contain prose are read once more as a whole —
        # the main reader needs sentence context for words (measured: prose-line CER 0.112 with paragraphs, 0.190 in
        # blocks of three); formulas keep the block reading. Structure stays the blocks.
        pg["para"] = {}
        if adaptive:
            hs_ = sorted(x.box[3] - x.box[1] for x in pg["regions"] if AR.page_lines(x) == 1 and x.kind == "text") or [60]
            hc_px = hs_[len(hs_) // 2] / 2.2
            for gi, group in enumerate(AR.paragraphs(pg["regions"], hc_px)):
                if len(group) < 2:
                    continue
                cls = [AR.classify((pg["primary"].get(x.rid) or {}).get("plain") or "", pg["second"].get(x.rid, ""))
                       for x in group if not (pg["primary"].get(x.rid) or {}).get("empty")
                       and not AR.illegible((pg["primary"].get(x.rid) or {}).get("plain") or "")]
                if "math" in cls or not cls:
                    continue                              # formulas in the group: the block readings are used
                u = AR.union_region(group, f"p{pg['page']}-P{gi + 1:02d}")
                others = [x for x in pg["regions"] if x not in group]
                crop_u = LN.crop_for(pg["img"], u, others + [u])
                ck = cache.key("primary", primary, crop_u)
                hit = cache.get(ck)
                if hit is None:
                    progress(0.28 + 0.42 * done / total, f"Absätze lesen · Seite {pg['page']}/{n}", pg["page"] - 1, n)
                    try:
                        hit = await LN.read_primary(llm, primary, crop_u, profile=prof_reader, lang=lang,
                                                    subject=doc["subject"] or "")
                        cache.put(ck, hit)
                    except Exception as e:  # noqa: BLE001 - without the paragraph reading the blocks are used
                        hit = {"empty": True, "error": str(e)}
                pg["para"][u.rid] = {"members": [x.rid for x in group], "reading": hit, "box": list(u.box)}
        for r in pg["regions"]:
            pr_ = pg["primary"].get(r.rid) or {}
            if not formula_pass or pr_.get("empty"):
                continue
            sec_ = pg["second"].get(r.rid, "")
            if LN.formula_only(pr_.get("plain") or "") is None or (sec_ and LN.formula_only(sec_) is None):
                continue                                  # only isolated formulas (both readers: no words)
            fk = cache.key("formula", (primary or "") + str([e["id"] for e in f_examples]), pg["crops"][r.rid])
            hit = cache.get(fk)
            if hit is not None:
                pg["formula"][r.rid] = hit
                continue
            try:
                pg["formula"][r.rid] = await LN.read_formula(llm, primary, pg["crops"][r.rid], f_examples)
                cache.put(fk, pg["formula"][r.rid])
            except Exception:  # noqa: BLE001 - the formula pass only adds a vote
                pass
    if primary and primary != vision and hasattr(llm, "unload"):
        await llm.unload(primary)
    # combine
    pages_out, pending, rec_pages = [], [], []
    comp = {"regions": 0, "read": 0, "second_only": 0, "unread": 0, "empty": 0, "figure_like": 0, "formulas": 0,
            "formulas_second_only": 0, "leak_example": 0, "leak_neighbour": 0, "unlocated": 0, "leak_replaced": 0}
    ex_texts = [e["text"] for e in prof.examples] if prof is not None and not prof.empty else []
    cstats_all: dict[str, int] = {}
    for pg in pages:
        pi, img = pg["page"], pg["img"]
        bands, rregs = [], []
        prev_texts: list[str] = []
        para_text: dict[str, str] = {}
        para_of: dict[str, str] = {}
        for pid, pu in (pg.get("para") or {}).items():
            rd = pu["reading"] or {}
            if rd.get("empty") or rd.get("degenerate"):
                pu["status"] = "unusable"
                continue
            mem = pu["members"]
            utexts = [((pg["primary"].get(m) or {}).get("plain") or "") + "\n" + pg["second"].get(m, "") for m in mem]
            per, idx = AR.assign(AR.split_lines(rd.get("raw") or ""), utexts)
            pu.update({"status": "used", "lines": len(idx), "unassigned": sum(1 for i in idx if i is None),
                       "moved": AR.moved_lines(idx)})
            for m, lines_ in zip(mem, per):
                para_of[m] = pid
                if lines_:
                    para_text[m] = "\n".join(lines_)
        decisions: dict[str, dict] = {}
        if adaptive:
            groups_: dict[str, list[dict]] = {}
            for r in pg["regions"]:
                if r.rid not in para_of:
                    continue
                pr_ = pg["primary"].get(r.rid) or {}
                if pr_.get("empty") or AR.illegible(pr_.get("plain") or ""):
                    continue
                sec_ = pg["second"].get(r.rid, "")
                groups_.setdefault(para_of[r.rid], []).append(
                    {"rid": r.rid, "cls": AR.classify(pr_.get("plain") or "", sec_), "block": pr_.get("raw") or "",
                     "para": para_text.get(r.rid), "second": sec_})
            for us in groups_.values():
                decisions.update(AR.decide_group(us))
        for k, r in enumerate(pg["regions"]):
            comp["regions"] += 1
            prim = pg["primary"].get(r.rid) or {"empty": True}
            sec = pg["second"].get(r.rid, "")
            crop = pg["crops"][r.rid]
            status, items, tex, cst = "read", [], "", {}
            arb_info = None
            leak, replace = {"example": [], "neighbour": [], "unlocated": False}, False
            substantial = not (r.meta.get("ink", 0) < 0.45 * pg["median_ink"] and r.meta.get("density", 1) < 0.085)
            if prim.get("figure") and r.lines >= 3:
                comp["figure_like"] += 1
            only_illegible = not prim.get("empty") and re.fullmatch(r"\s*(\\unleserlich\s*)+", prim.get("raw") or "") is not None
            sec_words = re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", re.sub(r"\\[A-Za-z]+", " ", LF._MATH_SEG.sub(" ", sec)))
            if (prim.get("empty") or only_illegible) and (not sec.strip() or (LN._spaced_ocr(sec) and len(sec_words) < 2)):
                if not substantial or prim.get("skipped") or r.meta.get("noise") or r.meta.get("edge"):
                    status = "noise"                         # paper edge, shadow, specks: nothing written that a reader saw
                    comp.setdefault("noise", 0)
                    comp["noise"] += 1
                    rregs.append({**r.as_dict(), "status": status, "primary": (prim.get("plain") or "")[:200],
                                  "second": sec[:200], "items": 0, "consensus": {}})
                    continue
            if only_illegible and sec_words:
                prim = {"empty": True}                       # the second reader read words: use them (marked)
            if r.meta.get("in_figure"):
                txt = (prim.get("plain") or "") + " " + sec
                words = re.findall(r"[A-Za-zÄÖÜäöüß]{3,}", re.sub(r"\\[A-Za-z]+", " ", txt))
                if prim.get("empty") or (len(words) < 2 and "=" not in txt):
                    rregs.append({**r.as_dict(), "status": "in_figure_dropped", "primary": (prim.get("plain") or "")[:200],
                                  "second": sec[:200], "items": 0, "consensus": {}})
                    continue
            if adaptive and (decisions.get(r.rid) or {}).get("source") == "contained":
                # its lines are in the neighbouring unit's paragraph reading — nothing of its own to output
                d_ = decisions[r.rid]
                rregs.append({**r.as_dict(), "status": "contained", "primary": (prim.get("plain") or "")[:200],
                              "second": sec[:200], "items": 0, "consensus": {},
                              "arbitration": {k_: v_ for k_, v_ in d_.items() if k_ != "text"} | {"paragraph": para_of.get(r.rid)}})
                continue
            if re.fullmatch(r"\s*(BRUNNEN|OXFORD|LEITZ|HERLITZ|STAEDTLER|LANDRÉ|LANDRE)[\W\d_]*", sec, re.I):
                sec = ""                                  # printed brand logo of the paper, not handwriting
            if prim.get("echo") and not substantial:
                sec = ""                                  # nearly empty crop: the second reading is as unreliable
            if prim.get("degenerate") and substantial:
                # the main reader looped (typically on a crossed-out line): show the original, the second reading only
                # as a suggestion in the review — never as text of the document
                status = "unread"
                name = f"region-{r.rid}.png"
                crop.save(revdir / name)
                note = "Zeile nicht sicher gelesen (evtl. durchgestrichen)" if lang == "de" else "Line not read reliably"
                tex = "\\pruefen{" + note + "}\\originalzeile{review/" + name + "}"
                items.append({"kind": "region", "reading": "", "alternatives": [LF.sanitize(sec)] if sec.strip() else [],
                              "marker": tex, "source": "unread", "crop": f"review/{name}"})
            elif prim.get("empty"):
                if sec.strip():
                    status = "second_only"
                    note = "Nur vom zweiten Leser gelesen" if lang == "de" else "Read by the second reader only"
                    body = LF.sanitize(sec)
                    tex = "\\pruefen{" + note + "}" + body
                    items.append({"kind": "region", "reading": body, "alternatives": [], "marker": tex, "source": "second_only"})
                elif substantial and not prim.get("skipped"):
                    status = "unread"
                    name = f"region-{r.rid}.png"
                    crop.save(revdir / name)
                    note = "Zeile nicht gelesen" if lang == "de" else "Line not read"
                    tex = "\\pruefen{" + note + "}\\originalzeile{review/" + name + "}"
                    items.append({"kind": "region", "reading": "", "alternatives": [], "marker": tex, "source": "unread",
                                  "crop": f"review/{name}"})
                else:
                    status = "empty"
            else:
                nb_secs = [pg["second"].get(x.rid, "") for x in pg["regions"][max(0, k - 2):k + 3] if x.rid != r.rid]
                leak = LN.leak_check(prim.get("plain") or "", sec, ex_texts, nb_secs)
                if leak["example"]:
                    comp["leak_example"] += 1
                if leak["neighbour"]:
                    comp["leak_neighbour"] += 1
                if leak["unlocated"]:
                    comp["unlocated"] += 1
                replace = bool(sec.strip()) and (bool(leak["example"]) or (bool(leak["neighbour"]) and leak["unlocated"]))
            finfo = None
            fr = pg.get("formula", {}).get(r.rid)
            if fr and not prim.get("empty") and not replace:
                mi = LN.formula_only(prim.get("plain") or "")
                si = LN.formula_only(sec) if sec else None
                choice, decision = LN.formula_vote(mi, si, fr)
                comp["formula_pass_" + decision] = comp.get("formula_pass_" + decision, 0) + 1
                finfo = {"reading": fr, "main": mi, "second": si, "decision": decision}
                if decision == "majority":
                    # two independent readings (second reader + formula pass) against the main reading
                    prim = dict(prim, raw="\\[ " + choice + " \\]", plain="\\[ " + choice + " \\]", marks=[])
            if not prim.get("empty") and replace:
                # the main reading contains text that is not in this crop (copied from a personal example or read from a
                # neighbouring line): the independent second reading is used, marked, the main reading kept as alternative
                note = ("Hauptlesung enthielt fremden Text (" + ("aus Beispiel" if leak["example"] else "aus Nachbarzeile")
                        + ") – zweite Lesung verwendet") if lang == "de" else "Main reading contained foreign text – second reading used"
                body = LF.sanitize(sec)
                tex = "\\pruefen{" + note + "}" + body
                items.append({"kind": "region", "reading": body, "alternatives": [LF.sanitize(prim.get("raw") or "")],
                              "marker": tex, "source": "leak_example" if leak["example"] else "leak_neighbour"})
                comp["leak_replaced"] += 1
            elif not prim.get("empty"):
                raw_used, marks_used = prim["raw"], prim["marks"]
                if adaptive:
                    cls_ = AR.classify(prim.get("plain") or "", sec)
                    if r.rid in decisions:
                        d_ = decisions[r.rid]
                        if d_["source"] == "paragraph":
                            raw_used = d_["text"]
                            # the placeholders in the paragraph text index the paragraph reading's marks
                            marks_used = (((pg.get("para") or {}).get(para_of[r.rid]) or {}).get("reading") or {}).get("marks") or []
                        arb = {k_: v_ for k_, v_ in d_.items() if k_ != "text"}
                        arb.update({"class": cls_, "paragraph": para_of[r.rid]})
                    else:
                        arb = {"class": cls_, "source": "block", "reason": "no paragraph (single unit or pure maths)"}
                    if sec.strip():
                        reord, changed = AR.order_by_second(raw_used, sec)
                        if changed:
                            raw_used, marks_used = reord, []
                            arb["line_order"] = "second reader"
                            note = ("Zeilenreihenfolge nach dem zweiten Leser korrigiert" if lang == "de"
                                    else "Line order corrected following the second reader")
                            arb["line_order_note"] = note
                    arb_info = arb
                tex = LF.sanitize(raw_used)
                tex = _drop_repeats(tex, prev_texts)
                tex, flagged = LF.apply_marks(tex, marks_used)
                tex = LF.strip_sentinels(tex)        # placeholders without a mark (paragraph / re-read text)
                if prim.get("reread_lines"):
                    note_ = (f"Zeilen einzeln nachgelesen (Block unvollständig gelesen) – prüfen" if lang == "de"
                             else "Lines re-read one by one (block reading incomplete) – check")
                    mk_ = "\\pruefen{" + note_ + "}"
                    tex = mk_ + tex
                    items.append({"kind": "region", "reading": tex, "alternatives": [], "marker": mk_,
                                  "source": "lines_reread"})
                    if arb_info is not None:
                        arb_info["reread"] = prim.get("reread_reason")
                if arb_info and arb_info.get("line_order_note"):
                    mk_ = "\\pruefen{" + arb_info["line_order_note"] + "}"
                    tex = mk_ + tex
                    items.append({"kind": "region", "reading": tex, "alternatives": [LF.sanitize(prim["raw"])],
                                  "marker": mk_, "source": "line_order_fixed"})
                for f in flagged:
                    f["source"] = "reader"
                items += flagged
                tex, citems, cst = LN.consensus(tex, sec, prof, lang, allow_missing=substantial)
                items += citems
                tex, titems, tst = await _texteller_region(crop, tex, lang)
                items += titems
                cst.update(tst)
                tex = _runin_labels(_dash_items(tex))
                if finfo and finfo["decision"] == "main" and fr:
                    # all three readings differ: the formula reading becomes one more alternative of the review item
                    for it in items:
                        if it.get("kind") in ("math", "formula") or "\\[" in (it.get("reading") or "") or "$" in (it.get("reading") or ""):
                            if fr not in it.setdefault("alternatives", []):
                                it["alternatives"].append(fr)
                if leak["example"] or leak["neighbour"] or leak["unlocated"]:
                    # suspicious but not clear enough to replace: never accepted silently
                    why = ("Text evtl. aus einem Beispiel übernommen" if leak["example"] else
                           "Text evtl. aus Nachbarzeile" if leak["neighbour"] else "Leser lesen verschiedenen Text")
                    if lang != "de":
                        why = "Possibly foreign text in this line"
                    tex = "\\pruefen{" + why + "}" + tex
                    items.append({"kind": "region", "reading": tex, "alternatives": [LF.sanitize(sec)] if sec.strip() else [],
                                  "marker": "\\pruefen{" + why + "}", "source": "leak_suspect"})
                comp["formulas"] += len(LN.math_list(tex))
                comp["formulas_second_only"] += cst.get("math_second_only", 0)
                for kk, v in cst.items():
                    if isinstance(v, int):
                        cstats_all[kk] = cstats_all.get(kk, 0) + v
            comp[status] += 1
            # formula ledger: every formula a reader found here; one lost on the way is put back (marked) or named
            cands = V.formula_candidates(prim.get("raw") or "" if not prim.get("empty") else "", sec)
            if tex.strip() and cands and status not in ("unread",):
                tmp = {"tex": tex}
                comp["formulas_restored"] = comp.get("formulas_restored", 0) + V.ensure_formulas(tmp, cands, lang)
                tex = tmp["tex"]
            # review crops: the region itself (words: the approximate word position)
            for j, it in enumerate(items):
                if it.get("crop"):
                    continue
                box = r.box
                if it["kind"] == "word":
                    box = LN.word_box(r.box, prim.get("plain") or "", it["reading"])
                name = f"item-{r.rid}-{j}.png"
                P.crop(img, (box[0], max(0, box[1] - int(0.3 * (box[3] - box[1]))), box[2],
                             min(img.height, box[3] + int(0.3 * (box[3] - box[1])))), revdir / name)
                it["crop"], it["bbox"], it["page"] = f"review/{name}", list(box), pi
            if any(learn_ex.values()):
                tex = _apply_learning(items, tex, revdir, learn_ex, comp)
            for it in items:
                it.setdefault("page", pi)
                it.setdefault("rid", r.rid)
            pending += items
            if tex.strip():
                prev_texts.append(tex)
                bands.append({"band": k, "y": [r.box[1], r.box[3]], "tex": tex, "mean_p": prim.get("mean_p"),
                              "profile_actions": prim.get("profile_actions", []), "flagged": len(items), "rid": r.rid,
                              **({"frame": r.meta["frame"]} if r.meta.get("frame") else {})})
            rregs.append({**r.as_dict(), "status": status, "primary": (prim.get("plain") or "")[:2000],
                          "second": sec[:2000], "items": len(items), "consensus": cst, "formulas": cands,
                          "profile_actions": [dict(a, samples=(prof.provenance.get("misreading:" + str(a.get("reading", "")).strip(), {})
                                                               .get("ids") if a.get("action") == "misreading" else None))
                                              for a in (prim.get("profile_actions") or [])],
                          "formula_pass": finfo, "arbitration": arb_info, "final": tex[:2000]})
        # structure: role and indentation of every region (headings, lists, formulas, margin notes, paragraphs)
        left = min((r_["box"][0] for r_ in rregs if r_.get("status") == "read"), default=0)
        cpx = (sorted(r_["box"][3] - r_["box"][1] for r_ in rregs) or [40])[len(rregs) // 2] / 2.2 if rregs else 18
        tex_by = {b["rid"]: b["tex"] for b in bands}
        for r_ in rregs:
            if r_["rid"] in tex_by:
                r_["role"], r_["indent"] = LY.region_role(tex_by[r_["rid"]], tuple(r_["box"]), img.width, left, cpx)
        # drawings at their place in the reading order
        for f in pg["figs"]:
            pos = next((i for i, b in enumerate(bands) if b["y"][0] >= f["box"][1]), len(bands))
            bands.insert(pos, {"band": 1000 + f["n"], "y": [f["box"][1], f["box"][3]], "tex": f"\\ABBILDUNG{{{f['n']}}}",
                               "mean_p": None, "profile_actions": [], "flagged": 0, "rid": f"fig-{f['n']}"})
        for j, ub in enumerate(pg.get("uncovered") or []):
            # ink that no line and no drawing covers: never dropped silently — a review item with its crop
            name = f"uncovered-p{pi}-{j + 1}.png"
            P.crop(img, (max(0, ub[0] - 20), max(0, ub[1] - 20), min(img.width, ub[2] + 20), min(img.height, ub[3] + 20)), revdir / name)
            pending.append({"kind": "region", "reading": "", "alternatives": [], "page": pi, "crop": f"review/{name}",
                            "bbox": list(ub), "marker": "", "source": "uncovered",
                            "why": "Tinte ohne Zuordnung zu einer Zeile oder Zeichnung" if lang == "de" else "Ink not assigned to any line"})
            comp["uncovered_ink"] = comp.get("uncovered_ink", 0) + 1
        pages_out.append({"page": pi, "bands": bands, "figures": pg["figs"]})
        rec_pages.append({"page": pi, "uncovered": [list(b) for b in pg.get("uncovered") or []],
                          "structure": pg.get("structure"),
                          "figures": [{"n": f["n"], "box": f["box"], "kind": f["kind"],
                                                   "description": f["description"]} for f in pg["figs"]],
                          "regions": rregs, "bands": [{k2: v for k2, v in b.items() if k2 != "tex"} for b in bands],
                          "paragraphs": [{"id": pid, "members": pu["members"], "box": pu["box"], "status": pu.get("status"),
                                          "lines": pu.get("lines"), "unassigned": pu.get("unassigned"), "moved": pu.get("moved"),
                                          "reading": ((pu.get("reading") or {}).get("raw") or "")[:4000]}
                                         for pid, pu in (pg.get("para") or {}).items()]})
    comp["cache_hits"] = cache.hits
    comp["lines"] = sum(r.get("lines", 1) for pg in rec_pages for r in pg["regions"] if r.get("status") in ("read", "second_only", "unread"))
    return {"pages_out": pages_out, "all_figs": all_figs, "pending": pending, "rec_pages": rec_pages,
            "completeness": comp, "consensus": cstats_all, "readers": {"primary": primary or vision, "second": second}}


async def _read_pages_strips(db: Database, llm, paths, doc: dict, imgs: list, prof, progress, ddir, revdir, rec: dict,
                             use_tt: bool) -> tuple[list, list, list]:
    """V1 reading (strips of several lines, one reader + TexTeller); kept selectable with the setting hw.reading=strips."""
    did = doc["id"]
    n = len(imgs)
    pages_out: list[dict] = []
    all_figs: list[dict] = []
    pending_items: list[dict] = []
    fig_no = 0
    for pi, ip in enumerate(imgs, 1):
        tp = time.time()
        progress(0.05 + 0.6 * (pi - 1) / n, "Zeichnungen erkennen", pi - 1, n)
        img = P.load(ip)
        mask, sc = P.ink_mask(img)
        figs = await R.detect_figures(llm, img, mask, sc)
        for f in figs:
            fig_no += 1
            f["n"], f["page"] = fig_no, pi
            rel = f"figures/fig-{fig_no}-original.jpg"
            P.crop(img, f["box"], ddir / rel)
            f["original_rel"] = rel
            all_figs.append(f)
        bands = P.bands(img, mask, sc, blocked=[(f["box"][1], f["box"][3]) for f in figs])
        out_bands = []
        tail = ""
        H = mask.shape[0]
        for bi, (y0, y1) in enumerate(bands):
            seg = mask[int(y0 / sc):int(y1 / sc)]
            has_fig = any(not (f["box"][3] <= y0 or f["box"][1] >= y1) for f in figs)
            if seg.size == 0 or (seg.mean() < INK_MIN and not has_fig):
                continue
            progress(0.05 + 0.6 * (pi - 1 + (bi + 1) / (len(bands) + 1)) / n, "Handschrift lesen", pi - 1, n)
            bimg = P.band_image(img, (y0, y1), figs)
            # no context from the previous strip: with it, the model tends to repeat that text on a nearly empty strip
            r = await R.read_band(llm, bimg, profile=prof, lang=doc["lang"], subject=doc["subject"] or "")
            tex = LF.sanitize(r["raw"])
            tex = _drop_repeats(tex, [b["tex"] for b in out_bands])
            tex, flagged = LF.apply_marks(tex, r["marks"])
            # second, independent reading of displayed equations + positions of uncertain readings
            eqs = R.display_equations(tex)
            readings = [_plain(f["reading"]) for f in flagged] + [re.sub(r"\s+", " ", e[2]) for e in eqs]
            boxes = {}
            if readings:
                try:
                    boxes = await R.locate(llm, bimg, readings)
                except Exception:  # noqa: BLE001
                    boxes = {}
            for k, f in enumerate(flagged):
                name = f"item-p{pi}-b{bi}-{k}.png"
                f["crop"] = _crop_rel(img, (y0, y1), boxes.get(k), bimg.size, revdir / name)
                f["crop"] = f"review/{name}" if f["crop"] else None
                f["bbox"] = boxes.get(k)
                f["page"] = pi
                pending_items.append(f)
            if eqs:
                tex = await _texteller_check(img, (y0, y1), eqs, boxes, len(flagged), tex, revdir, pi, bi, pending_items,
                                             enabled=use_tt)
            out_bands.append({"band": bi, "y": [y0, y1], "tex": tex, "mean_p": r["mean_p"],
                              "profile_actions": r["profile_actions"], "flagged": len(flagged)})
            tail = r["plain"][-300:]              # the model's own words, not our internal macros
        pages_out.append({"page": pi, "bands": out_bands, "figures": figs})
        rec["pages"].append({"page": pi, "seconds": round(time.time() - tp, 1), "figures": [
            {"n": f["n"], "box": f["box"], "kind": f["kind"], "description": f["description"]} for f in figs],
            "bands": [{k: v for k, v in b.items() if k != "tex"} for b in out_bands]})
    return pages_out, all_figs, pending_items


async def process(db: Database, llm, paths, did: int, progress) -> dict:
    doc = S.get(db, did)
    if not doc:
        raise ValueError("Dokument nicht gefunden")
    t_start = time.time()
    imgs = S.page_images(paths, doc)
    prof = PS.load(db, paths.hw_profile)
    S.set_status(db, did, status="processing", stage="Seiten lesen")
    db.exec("DELETE FROM hw_items WHERE doc_id=?", (did,))
    ddir = S.doc_dir(paths, doc)
    figdir, revdir = ddir / "figures", ddir / "review"
    for d in (figdir, revdir):
        if d.exists():
            for f in d.iterdir():
                if f.is_file():
                    f.unlink()
        d.mkdir(exist_ok=True)
    use_tt = (db.get_setting("hw.texteller_check") if hasattr(db, "get_setting") else None)
    use_tt = True if use_tt is None else bool(use_tt)
    rec = {"profile_used": {"mode": prof.mode, "confirmed": prof.confirmed, "misreadings": {w: r for w, (r, _) in prof.misreadings.items()},
                            "confusions": prof.confusions, "provenance": prof.provenance,
                            "contradictions_excluded": len(prof.contradictions)},
           "model": llm.role_config("vision").model, "profile_confirmed_samples": prof.confirmed,
           "profile_examples": [e["id"] for e in prof.examples], "profile_mode": prof.mode, "pages": [], "started": now_iso()}
    n = len(imgs)
    mode = (db.get_setting("hw.reading") if hasattr(db, "get_setting") else None) or "regions"
    rec["reading"] = mode
    if mode == "regions":
        out = await read_pages_regions(db, llm, paths, doc, imgs, prof, progress, ddir, revdir)
        pages_out, all_figs, pending_items = out["pages_out"], out["all_figs"], out["pending"]
        rec["pages"] = out["rec_pages"]
        rec.update({"completeness": out["completeness"], "consensus": out["consensus"], "readers": out["readers"]})
    else:
        pages_out, all_figs, pending_items = await _read_pages_strips(db, llm, paths, doc, imgs, prof, progress, ddir,
                                                                      revdir, rec, use_tt)
    # drawings → TikZ
    figures: dict[int, dict] = {}
    width_page = None
    for i, f in enumerate(all_figs, 1):
        progress(0.68 + 0.25 * (i - 1) / max(1, len(all_figs)), "Zeichnungen als TikZ rekonstruieren", i - 1, len(all_figs))
        crop = P.load(ddir / f["original_rel"])
        page_w = P.load(imgs[f["page"] - 1]).width if width_page is None else width_page
        width_cm = max(5.0, min(12.5, 16.0 * (f["box"][2] - f["box"][0]) / page_w))
        if mode == "regions":
            try:
                res = await DR.reconstruct(llm, crop, figdir, f"fig-{f['n']}", subject=doc["subject"] or "",
                                           lang=doc["lang"], width_cm=width_cm)
            except Exception as e:  # noqa: BLE001 - a drawing that cannot be reconstructed never stops the document
                res = {"status": "flagged", "tikz": None, "method": None, "caption": f.get("description", ""),
                       "kind": f.get("kind", "other"), "score": None, "similarity": None, "geometry": None, "labels": [],
                       "problems": [{"type": "error", "description": f"Rekonstruktion fehlgeschlagen: {type(e).__name__}"}],
                       "rounds": 0, "preview": None}
        else:
            res = await TZ.reconstruct(llm, crop, figdir, f"fig-{f['n']}", subject=doc["subject"] or "", lang=doc["lang"],
                                       width_cm=width_cm)
        label = f"fig:{f['n']}"
        latex = DR.figure_latex(res, label, f["original_rel"], doc["lang"], width_cm)
        extra = TZ.outside_text_latex(res, doc["lang"])
        figures[f["n"]] = {"result": res, "label": label, "original_rel": f["original_rel"],
                           "latex": latex + ("\n\n" + extra if extra else "")}
        rec.setdefault("figures", []).append({"n": f["n"], "page": f["page"], "status": res["status"], "score": res.get("score"),
                                              "method": res.get("method"), "geometry": res.get("geometry"),
                                              "labels": [l.get("text") for l in res.get("labels") or []],
                                              "similarity": res.get("similarity"), "kind": res.get("kind"),
                                              "rounds": res.get("rounds"), "problems": res.get("problems"),
                                              "preview": Path(res["preview"]).name if res.get("preview") else None})
    # document
    progress(0.94, "LaTeX-Dokument erzeugen und übersetzen")
    subtitle = doc["subject"] or ""
    header = {"title": doc["title"], "subtitle": subtitle, "lang": doc["lang"], "doc_date": doc["doc_date"]}
    res, tex = await compile_with_repair(llm, paths, doc, header, pages_out, figures, progress)
    # review items (only those whose marker is still in the final source)
    ts = now_iso()
    for it in pending_items:
        iid = db.exec("INSERT INTO hw_items(doc_id,page,kind,reading,alternatives,crop,bbox,status,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (did, it["page"], it["kind"], it["reading"], jdumps(it.get("alternatives") or []), it.get("crop"),
                       jdumps(it.get("bbox")) if it.get("bbox") else None, "open" if (it.get("marker", "") in tex or it.get("source") == "uncovered") else "dismissed",
                       jdumps({"marker": it.get("marker"), "source": it.get("source", "reader"), "why": it.get("why"),
                               "rid": it.get("rid"), **({"learned": it["learned"]} if it.get("learned") else {})}), ts))
        if it.get("learned"):
            LE.record_use(db, it["learned"], doc_id=did, item_id=iid, rid=it.get("rid"), before=it["learned"]["before"])
    for nfig, f in figures.items():
        r_ = f["result"]
        if r_["status"] != "ok":
            db.exec("INSERT INTO hw_items(doc_id,page,kind,reading,alternatives,crop,status,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (did, next(x["page"] for x in all_figs if x["n"] == nfig), "figure", r_.get("caption"), "[]", f["original_rel"],
                     "open", jdumps({"figure": nfig, "status": r_["status"], "problems": r_.get("problems"),
                                     "preview": ("figures/" + Path(r_["preview"]).name) if r_.get("preview") else None}), ts))
    S.refresh_counts(db, did)
    if mode == "regions":
        open_items = db.scalar("SELECT COUNT(*) FROM hw_items WHERE doc_id=? AND status='open'", (did,)) or 0
        try:
            rec["verification"] = V.verify(rec, pages_out, figures, tex, res, Path(res["pdf"]) if res.get("pdf") else None,
                                           T.LABELS.get(doc["lang"], T.LABELS["de"])["review"], open_items)
        except Exception as e:  # noqa: BLE001 - a failing check must be visible, never hide the document
            rec["verification"] = {"overall": "UNVERIFIED", "reasons": [f"Prüfung fehlgeschlagen: {type(e).__name__}: {e}"],
                                   "score": None}
    ps = [b["mean_p"] for pg in pages_out for b in pg["bands"] if b["mean_p"] is not None]
    conf = round(sum(ps) / len(ps), 3) if ps else None
    rec.update({"finished": now_iso(), "seconds": round(time.time() - t_start, 1), "compile": {k: res[k] for k in ("ok", "errors", "seconds")},
                "repaired_bands": sum(1 for pg in pages_out for b in pg["bands"] if b.get("repaired")),
                "failed_bands": sum(1 for pg in pages_out for b in pg["bands"] if b.get("failed"))})
    S.save_recognition(paths, doc, rec)
    n_ok = sum(1 for f in figures.values() if f["result"]["status"] in ("ok", "doubtful"))
    S.set_status(db, did, status="ready" if res["ok"] else "failed", stage=None, confidence=conf,
                 figure_count=len(figures), figures_reconstructed=n_ok, compile_ok=1 if res["ok"] else 0,
                 compile_errors=res["errors"] if not res["ok"] else None, compiled_at=now_iso() if res["ok"] else None)
    _sync_note(db, paths, did)
    return {"doc_id": did, "pages": n, "seconds": rec["seconds"], "compile_ok": res["ok"], "figures": len(figures),
            "figures_reconstructed": n_ok, "review_open": db.scalar("SELECT review_open FROM hw_documents WHERE id=?", (did,))}


async def _texteller_check(img, band, eqs, boxes, offset, tex, revdir, pi, bi, pending_items, enabled: bool = True) -> str:
    """Every displayed equation needs independent confirmation: TexTeller reads the enlarged crop and must agree with
    the page reading. Measured on the user's pages: without this rule 12 of 20 wrong formulas were unflagged.
    Disagreement → \\pruefen (second reading as alternative); no crop / no second reader → \\pruefen (unconfirmed)."""
    from ..notebook.recognize import tex_distance
    from ..notebook.texteller import TexTeller
    tt = await asyncio.to_thread(TexTeller.get) if enabled else None
    out = tex
    clean = lambda s: re.sub(r"\\\\|&|\\(left|right)[.()|\[\]]?|\\[,;!]|\\quad|\\tag\{[^}]*\}", "", s)  # noqa: E731
    for k, (a, b, reading) in reversed(list(enumerate(eqs))):
        if "\\pruefen{" in out[max(0, a - 60):a]:
            continue                                  # already flagged by the page reading
        box = boxes.get(offset + k)
        name = f"eq-p{pi}-b{bi}-{k}.png"
        rel = _crop_rel(img, band, box, None, revdir / name, pad_x=0.01, pad_y=0.15) if box else None
        other, conf, d = "", None, None
        if rel and tt is not None:
            try:
                r = await asyncio.to_thread(tt.recognize, revdir / name)
                other, conf = (r or {}).get("latex") or "", (r or {}).get("confidence")
            except Exception:  # noqa: BLE001
                other = ""
        if other:
            d = tex_distance(clean(reading), clean(other))
            if d <= 0.15:
                continue                              # two independent readers agree
        why = LF.PRUEFEN_SECOND if other else LF.PRUEFEN_UNCONFIRMED
        seg = out[a:b]
        marker = "\\pruefen{" + why + "}" + seg
        out = out[:a] + marker + out[b:]
        pending_items.append({"kind": "display_math", "reading": seg, "alternatives": [other] if other else [],
                              "crop": f"review/{name}" if rel else None, "bbox": box, "page": pi, "marker": marker,
                              "source": "texteller" if other else "unconfirmed", "texteller_confidence": conf,
                              "distance": round(d, 3) if d is not None else None})
    return out


# ---- compile / edit ---------------------------------------------------------------------------------------------------

def save_and_compile(db: Database, paths, did: int, text: str | None) -> dict:
    doc = S.get(db, did)
    if not doc:
        raise ValueError("Dokument nicht gefunden")
    if text is not None:
        S.write_source(paths, doc, text, reason="edit")
        S.set_status(db, did, source_edited_at=now_iso())
    res = C.compile_document(S.tex_path(paths, doc))
    if res["ok"]:
        S.set_status(db, did, compile_ok=1, compile_errors=None, compiled_at=now_iso(),
                     status="ready" if doc["status"] in ("ready", "failed") else doc["status"])
    else:
        S.set_status(db, did, compile_ok=0, compile_errors=res["errors"])
    _sync_open_items(db, paths, did)
    return {**res, "pdf_updated": res["ok"], "compiled_at": now_iso() if res["ok"] else doc["compiled_at"]}


def _sync_open_items(db: Database, paths, did: int) -> None:
    """Items whose marker the learner removed while editing count as resolved (no training sample is made)."""
    doc = S.get(db, did)
    tex = S.read_source(paths, doc)
    for it in S.items(db, did, "open"):
        m = it["meta"].get("marker")
        if m and m not in tex:
            db.exec("UPDATE hw_items SET status='dismissed', updated_at=? WHERE id=?", (now_iso(), it["id"]))
    S.refresh_counts(db, did)


def _context(tex: str, marker: str, n: int = 140) -> str:
    """The written line around a review marker, as plain text (stored with a correction)."""
    i = tex.find(marker) if marker else -1
    if i < 0:
        return ""
    a = tex.rfind("\n\n", 0, i)
    b = tex.find("\n\n", i + len(marker))
    seg = tex[max(0, a, i - n):(b if 0 <= b < i + len(marker) + n else i + len(marker) + n)]
    return re.sub(r"\s+", " ", detex("\\begin{document}" + seg + "\\end{document}"))[:2 * n]


def _reclassify_item(db: Database, paths, it: dict, meta: dict, doc: dict, tex: str, marker: str, found: bool,
                     text: str | None, new_kind: str | None, recompile: bool) -> dict:
    """V6: the item's content is of another kind than ATLAS thought — 'formula' (maths) or 'text'. The content (typed or
    the current reading) is set in the source accordingly, and the change is a verified learning example
    (category 'classification')."""
    from ..db import jloads
    if new_kind not in ("formula", "text"):
        raise ValueError("Typ muss 'formula' oder 'text' sein")
    reading = it["reading"] or ""
    content = (text or "").strip() or re.sub(r"^\\\[|\\\]$|^\$|\$$", "", _plain(reading).strip()).strip()
    if not content:
        raise ValueError("Bitte den Inhalt eingeben")
    old_kind = it["kind"]
    if new_kind == "formula":
        body = content.strip("$")
        target = "display_math" if old_kind in ("region", "display_math") else "inline_math"
        new_seg = ("\\[\n" + body + "\n\\]") if target == "display_math" else "$" + body + "$"
        final = body
    else:
        target = "word" if old_kind in ("word", "inline_math") else "region"
        new_seg = LF.sanitize(content)
        final = content
    changed = False
    if found:
        new_text = tex.replace(marker, new_seg, 1)
        if new_text != tex:
            S.write_source(paths, doc, new_text, reason=f"review-{it['id']}-kind")
            changed = True
    db.exec("UPDATE hw_items SET status='corrected', corrected=?, updated_at=? WHERE id=?", (content, now_iso(), it["id"]))
    sample = None
    crop = S.resolve_file(paths, doc, it["crop"]) if it["crop"] else None
    if crop:
        skind = "equation" if new_kind == "formula" else ("word" if target == "word" else "line")
        sample = PS.add_sample(db, paths.hw_profile, kind=skind, image=crop, machine=_plain(reading), text=final,
                               status="confirmed", origin="reclassification", source=f"{doc['title']}, S. {it['page']}",
                               doc_id=doc["id"], meta={"item": it["id"], "rid": meta.get("rid"), "item_kind": old_kind,
                                                       "corrected_kind": target, "action": "reclassify",
                                                       "corrected_at": now_iso()})
        LE.record_example(db, sample, crop, machine=_plain(reading), text=final, sample_kind=skind, item_kind=old_kind,
                          corrected_kind=target, page=it["page"],
                          item_box=jloads(it["bbox"], None) if it["bbox"] else None, profile_dir=paths.hw_profile,
                          doc_id=doc["id"])
        LE.log(db, sample, "reclassify", f"{old_kind} → {target}")
    S.refresh_counts(db, it["doc_id"])
    out = {"ok": True, "source_changed": changed, "marker_found": found, "sample_id": sample, "kind": target}
    if recompile and changed:
        out["compile"] = save_and_compile(db, paths, it["doc_id"], None)
    return out


def _apply_learning(items: list[dict], tex: str, revdir: Path, learn_ex: dict, comp: dict) -> str:
    """V6: uncertain readings of a region checked against verified corrections of other documents (learning.suggest).
    'apply': the reading is changed, stays marked for review with the original reading as alternative, and the item
    says why ("verbessert mit n bestätigten Beispielen"); 'suggest': the learned reading is offered as first
    alternative, nothing in the text changes. The original recognition is always kept (alternatives, usage log)."""
    from PIL import Image as _Image
    for it in items:
        kind = it.get("kind")
        if kind not in ("word", "inline_math", "display_math") or not it.get("reading"):
            continue
        fam = "text" if kind == "word" else "math"
        exs = learn_ex.get(fam) or []
        if not exs and not learn_ex.get("chars_" + fam):
            continue
        reading = it["reading"]
        m = re.match(r"^(\s*(?:\$\$?|\\\[)\s*)(.*?)(\s*(?:\$\$?|\\\])\s*)$", reading, re.S) if fam == "math" else None
        pre, body, post = (m.group(1), m.group(2), m.group(3)) if m else ("", reading, "")
        desc, votes = None, []
        f = (revdir.parent / it["crop"]) if it.get("crop") else None
        if f is not None and f.exists():
            try:
                im = _Image.open(f).convert("RGB")
                if kind == "word":
                    desc = LE.descriptor(im)
                cex = learn_ex.get("chars_" + fam) or []
                if cex:
                    votes = CH.votes(im, body, fam, cex)   # V7: personal dictionary (only certain glyphs)
            except Exception:  # noqa: BLE001 - without the crop only the context decides
                desc, votes = None, []
        sug = LE.suggest(body, fam, exs, desc, alternatives=[re.sub(r"^\s*(\$\$?|\\\[)|(\$\$?|\\\])\s*$", "", a).strip()
                                                          for a in (it.get("alternatives") or [])],
                         char_votes=votes)
        if not sug or LE.atoms_to_tex(LE.tex_atoms(sug["text"])) == LE.atoms_to_tex(LE.tex_atoms(body)):
            continue
        new_reading = pre + sug["text"] + post
        sug = dict(sug, before=reading)
        it["learned"] = sug
        alts = [a for a in (it.get("alternatives") or []) if a != new_reading]
        if sug["decision"] == "apply" and it.get("marker") and reading in it["marker"] and it["marker"] in tex:
            new_marker = it["marker"].replace(reading, new_reading, 1)
            tex = tex.replace(it["marker"], new_marker, 1)
            it["marker"], it["reading"] = new_marker, new_reading
            it["alternatives"] = [reading] + alts
            it["why"] = (it.get("why") or "") + f" · verbessert mit {len(sug['samples'])} bestätigten Beispiel(en)"
            comp["learned_applied"] = comp.get("learned_applied", 0) + 1
        else:
            it["learned"]["decision"] = "suggest"
            it["alternatives"] = [new_reading] + alts
            comp["learned_suggested"] = comp.get("learned_suggested", 0) + 1
    return tex


def resolve_item(db: Database, paths, iid: int, action: str, text: str | None = None, *, recompile: bool = True,
                 new_kind: str | None = None) -> dict:
    """confirm: the reading is right; correct: replace by text; ignore: remove the marker without verification.
    confirm/correct also store a confirmed sample for the personal profile (with the original crop)."""
    it = db.one("SELECT * FROM hw_items WHERE id=?", (iid,))
    if not it:
        raise ValueError("Eintrag nicht gefunden")
    from ..db import jloads
    meta = jloads(it["meta"], {})
    doc = S.get(db, it["doc_id"])
    tex = S.read_source(paths, doc)
    marker = meta.get("marker") or ""
    kind = it["kind"]
    found = bool(marker) and marker in tex
    if action not in ("confirm", "correct", "ignore", "reclassify"):
        raise ValueError("Unbekannte Aktion")
    if action == "reclassify":
        return _reclassify_item(db, paths, it, meta, doc, tex, marker, found, text, new_kind, recompile)
    if action == "correct" and not (text or "").strip():
        raise ValueError("Bitte die richtige Lesung eingeben")
    if meta.get("source") == "uncovered":
        # ink no line covered: "Korrigieren" adds the typed content at the end of that page (marked as added later);
        # confirm / ignore close the item. No profile sample (there is no machine reading to learn from).
        changed = False
        if action == "correct":
            add = "\\pruefen{Nachgetragen aus nicht zugeordneter Tinte}" + LF.sanitize((text or "").strip())
            nxt = tex.find(f"% ===== Originalseite {int(it['page'] or 1) + 1} =====")
            pos = nxt if nxt >= 0 else tex.find("\\listofunsicher")
            if pos >= 0:
                S.write_source(paths, doc, tex[:pos] + add + "\n\n" + tex[pos:], reason=f"review-{iid}")
                changed = True
        db.exec("UPDATE hw_items SET status=?, corrected=?, updated_at=? WHERE id=?",
                ("corrected" if action == "correct" else "dismissed", text, now_iso(), iid))
        S.refresh_counts(db, it["doc_id"])
        out = {"ok": True, "source_changed": changed, "marker_found": False, "sample_id": None}
        if recompile and changed:
            out["compile"] = save_and_compile(db, paths, it["doc_id"], None)
        return out
    if kind == "figure":
        db.exec("UPDATE hw_items SET status=?, corrected=?, updated_at=? WHERE id=?",
                ("confirmed" if action == "confirm" else "dismissed", text, now_iso(), iid))
        S.refresh_counts(db, it["doc_id"])
        return {"ok": True, "source_changed": False}
    reading = it["reading"] or ""
    # the original recognition (before learned examples changed it) is what a new example learns from
    learned_ = meta.get("learned") or {}
    orig_reading = learned_.get("before") if learned_.get("decision") == "apply" and learned_.get("before") else reading
    new_text = None
    if found:
        if kind == "word":
            word = reading if action in ("confirm", "ignore") else LF.sanitize(text or "")
            new_text = tex.replace(marker, word, 1)
        elif kind == "inline_math":
            inner = reading if action in ("confirm", "ignore") else "$" + (text or "").strip().strip("$") + "$"
            new_text = tex.replace(marker, inner, 1)
        elif kind == "region":
            body = reading if action in ("confirm", "ignore") else LF.sanitize(text or "")
            new_text = tex.replace(marker, body, 1)
        elif kind == "display_math":
            seg = re.sub(r"^\\pruefen\{[^{}]*\}", "", marker)
            if action == "correct":
                body = (text or "").strip().strip("$")
                body = re.sub(r"^\\\[|\\\]$", "", body).strip()
                seg = "\\[\n" + body + "\n\\]"
            new_text = tex.replace(marker, seg, 1)
    if new_text is not None and new_text != tex:
        S.write_source(paths, doc, new_text, reason=f"review-{iid}")
    status = {"confirm": "confirmed", "correct": "corrected", "ignore": "dismissed"}[action]
    db.exec("UPDATE hw_items SET status=?, corrected=?, updated_at=? WHERE id=?", (status, text, now_iso(), iid))
    sample = None
    if action in ("confirm", "correct") and it["crop"]:
        crop = S.resolve_file(paths, doc, it["crop"])
        if crop:
            final = reading if action == "confirm" else (text or "").strip()
            if kind == "inline_math":
                final = final.strip("$")
            if kind == "display_math":
                final = re.sub(r"^\\\[|\\\]$", "", final.strip()).strip()
            # category of the sample: words, formulas and whole lines are learned separately (a corrected text line
            # used to be stored as an "equation")
            if kind == "word":
                skind = "word"
            elif kind in ("inline_math", "display_math"):
                skind = "equation"
            else:
                skind = "equation" if LN.formula_only(final) is not None else "line"
            rec_ = S.load_recognition(paths, doc) or {}
            rid = meta.get("rid")
            band = next((b for pg in rec_.get("pages", []) for b in pg.get("bands", []) if rid and b.get("rid") == rid), {})
            region = next((r for pg in rec_.get("pages", []) for r in pg.get("regions", []) if rid and r.get("rid") == rid), {})
            config = {"profile_mode": rec_.get("profile_mode"), "readers": rec_.get("readers"), "reading": rec_.get("reading"),
                      "segmentation": db.get_setting("hw.segmentation") or "v3", "formula_pass": bool(db.get_setting("hw.formula_pass", False)),
                      "recognition": db.get_setting("hw.recognition") or "adaptive"}
            sample = PS.add_sample(db, paths.hw_profile, kind=skind, image=crop,
                                   machine=_plain(orig_reading).strip("$") if kind != "display_math" else
                                   re.sub(r"^\\\[|\\\]$", "", orig_reading.strip()).strip(),
                                   text=final, status="confirmed",
                                   origin="confirmation" if action == "confirm" else "correction",
                                   source=f"{doc['title']}, S. {it['page']}", doc_id=doc["id"],
                                   confidence=band.get("mean_p"),
                                   meta={"item": iid, "alternatives": jloads(it["alternatives"], []), "rid": rid,
                                         "item_kind": kind, "region_status": region.get("status"),
                                         "region_box": region.get("box"), "recognition_config": config,
                                         "corrected_at": now_iso(),
                                         "context": _context(tex, marker), "why": meta.get("why"),
                                         "flag_source": meta.get("source"), "action": action})
            # V6: learning fields (descriptor of the original crop, structured patterns, category)
            LE.record_example(db, sample, crop, machine=_plain(orig_reading).strip("$") if kind != "display_math" else
                              re.sub(r"^\\\[|\\\]$", "", orig_reading.strip()).strip(), text=final, sample_kind=skind,
                              item_kind=kind, page=it["page"], item_box=jloads(it["bbox"], None) if it["bbox"] else None,
                              profile_dir=paths.hw_profile, doc_id=doc["id"], flag_source=meta.get("source"))
    if meta.get("learned") and action in ("confirm", "correct"):
        learned = meta["learned"].get("text") or ""
        given = reading if action == "confirm" else (text or "")
        same = LE.atoms_to_tex(LE.tex_atoms(given)) == LE.atoms_to_tex(LE.tex_atoms(learned)) if kind != "word" \
            else given.strip() == learned.strip()
        LE.record_outcome(db, iid, kept=same)
    S.refresh_counts(db, it["doc_id"])
    out = {"ok": True, "source_changed": new_text is not None and new_text != tex, "marker_found": found, "sample_id": sample}
    if recompile and out["source_changed"]:
        out["compile"] = save_and_compile(db, paths, it["doc_id"], None)
    return out


async def redo_figure(db: Database, llm, paths, did: int, n: int) -> dict:
    doc = S.get(db, did)
    ddir = S.doc_dir(paths, doc)
    rel = f"figures/fig-{n}-original.jpg"
    if not (ddir / rel).exists():
        raise ValueError("Zeichnung nicht gefunden")
    crop = P.load(ddir / rel)
    res = await TZ.reconstruct(llm, crop, ddir / "figures", f"fig-{n}-redo{int(time.time())}", subject=doc["subject"] or "",
                               lang=doc["lang"])
    return {"status": res["status"], "score": res.get("score"), "problems": res.get("problems"), "tikz": res.get("tikz"),
            "preview": ("figures/" + Path(res["preview"]).name) if res.get("preview") else None,
            "latex": DR.figure_latex(res, f"fig:{n}", rel, doc["lang"])}


# ---- integration with the notebook (search, subjects, knowledge graph) ------------------------------------------------

def strip_command(s: str, name: str) -> str:
    """Remove every \\name{...} with balanced braces (any nesting depth; an unclosed one runs to the end)."""
    key = "\\" + name + "{"
    out, i = [], 0
    while True:
        j = s.find(key, i)
        if j < 0:
            out.append(s[i:])
            return "".join(out)
        out.append(s[i:j])
        k, depth = j + len(key), 1
        while k < len(s) and depth:
            if s[k] == "\\" and k + 1 < len(s):
                k += 2
                continue
            depth += {"{": 1, "}": -1}.get(s[k], 0)
            k += 1
        i = k


def detex(tex: str) -> str:
    """Plain text of the document body (for search and organisation), maths kept as LaTeX."""
    m = re.search(r"\\begin\{document\}(.*)\\end\{document\}", tex, re.S)
    body = m.group(1) if m else tex
    body = re.sub(r"(?m)^%.*$", "", body)
    from .latexfix import text_umlauts
    body = text_umlauts(body)
    body = re.sub(r"\\begin\{(tikzpicture|figure|originalskizze)\}.*?\\end\{\1\}", " ", body, flags=re.S)
    body = re.sub(r"\\(maketitle|listofunsicher|tableofcontents|originalseite\{\d+\}|thispagestyle\{[^}]*\})", " ", body)
    body = re.sub(r"\\n(?:sub){0,2}section\{([^{}]*)\}\{([^{}]*)\}", r"\n\1 \2\n", body)
    body = strip_command(body, "pruefen")      # review notes (any brace depth: a noted formula can nest {{ }})
    body = re.sub(r"\\textit\{\[(Dieser Abschnitt ließ sich nicht übersetzen|This passage did not compile)[^\]]*\]\}", " ", body)
    body = re.sub(r"\\originalzeile\{[^{}]*\}", " ", body)
    body = re.sub(r"\\(unleserlich|par|noindent|smallskip|medskip|bigskip|newline)\b", " ", body)
    body = body.replace("\\textendash\\ ", "– ").replace("\\textendash", "–")
    body = re.sub(r"\\(unsicher)(\[[^\]]*\])?\{((?:[^{}]|\{[^{}]*\})*)\}", r"\3", body)
    body = re.sub(r"\\(term|textbf|emph|textit)\{([^{}]*)\}", r"\2", body)
    body = re.sub(r"\\begin\{(definition|theorem|lemma|corollary|example|remark|note)\}(\[[^\]]*\])?", lambda m: "\n" + {
        "definition": "Definition", "theorem": "Satz", "lemma": "Lemma", "corollary": "Folgerung", "example": "Beispiel",
        "remark": "Bemerkung", "note": "Merke"}[m.group(1)] + " " + (m.group(2) or "").strip("[]") + ": ", body)
    body = re.sub(r"\\(begin|end)\{[^}]*\}", " ", body)
    body = re.sub(r"\\item\b", "\n- ", body)
    body = re.sub(r"[ \t]+", " ", body)
    return re.sub(r"\n\s*\n+", "\n\n", body).strip()


def _sync_note(db: Database, paths, did: int) -> None:
    """Keep a notebook entry with the plain text so search, subjects and the knowledge graph include the document.
    The LaTeX source stays the document; the note is only its index entry."""
    doc = S.get(db, did)
    tex = S.read_source(paths, doc)
    if not tex:
        return
    text = detex(tex)
    try:
        from ..notebook import notes as N
        if doc.get("note_id") and db.one("SELECT id FROM notes WHERE id=?", (doc["note_id"],)):
            N.update(db, doc["note_id"], {"body": text, "title": doc["title"]})
        else:
            nid = N.create_typed(db, title=doc["title"], body=text, subject=doc.get("subject"))
            db.exec("UPDATE notes SET doc_type='handwritten' WHERE id=?", (nid,))
            S.set_status(db, did, note_id=nid)
    except Exception:  # noqa: BLE001 - the index entry is a convenience; the document itself is complete
        pass
