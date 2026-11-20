"""Processing one handwritten document end to end, compiling, and the correction workflow."""
from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

from ..db import Database, jdumps, now_iso
from . import compiler as C
from . import latexfix as LF
from . import pages as P
from . import personal as PS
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
        for b in pg["bands"]:
            text = b["tex"]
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


def _comment_out(fragment: str, lang: str) -> str:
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
            f["latex"] = TZ.figure_latex(f["result"], f["label"], f["original_rel"], lang)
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
        if n <= 3 and rel is not None and 0 <= rel < len(lines) and not lines[rel].lstrip().startswith("%"):
            lines[rel] = _comment_out(lines[rel], lang)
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
        band["tex"] = _comment_out(band["tex"], lang)
        band["failed"] = True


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
    rec = {"model": llm.role_config("vision").model, "profile_confirmed_samples": prof.confirmed,
           "profile_examples": [e["id"] for e in prof.examples], "pages": [], "started": now_iso()}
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
    # drawings → TikZ
    figures: dict[int, dict] = {}
    width_page = None
    for i, f in enumerate(all_figs, 1):
        progress(0.68 + 0.25 * (i - 1) / max(1, len(all_figs)), "Zeichnungen als TikZ rekonstruieren", i - 1, len(all_figs))
        crop = P.load(ddir / f["original_rel"])
        page_w = P.load(imgs[f["page"] - 1]).width if width_page is None else width_page
        width_cm = max(5.0, min(12.5, 16.0 * (f["box"][2] - f["box"][0]) / page_w))
        res = await TZ.reconstruct(llm, crop, figdir, f"fig-{f['n']}", subject=doc["subject"] or "", lang=doc["lang"],
                                   width_cm=width_cm)
        label = f"fig:{f['n']}"
        latex = TZ.figure_latex(res, label, f["original_rel"], doc["lang"], width_cm)
        extra = TZ.outside_text_latex(res, doc["lang"])
        figures[f["n"]] = {"result": res, "label": label, "original_rel": f["original_rel"],
                           "latex": latex + ("\n\n" + extra if extra else "")}
        rec.setdefault("figures", []).append({"n": f["n"], "page": f["page"], "status": res["status"], "score": res.get("score"),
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
        db.exec("INSERT INTO hw_items(doc_id,page,kind,reading,alternatives,crop,bbox,status,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (did, it["page"], it["kind"], it["reading"], jdumps(it.get("alternatives") or []), it.get("crop"),
                 jdumps(it.get("bbox")) if it.get("bbox") else None, "open" if it.get("marker", "") in tex else "dismissed",
                 jdumps({"marker": it.get("marker"), "source": it.get("source", "reader")}), ts))
    for nfig, f in figures.items():
        r_ = f["result"]
        if r_["status"] != "ok":
            db.exec("INSERT INTO hw_items(doc_id,page,kind,reading,alternatives,crop,status,meta,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (did, next(x["page"] for x in all_figs if x["n"] == nfig), "figure", r_.get("caption"), "[]", f["original_rel"],
                     "open", jdumps({"figure": nfig, "status": r_["status"], "problems": r_.get("problems"),
                                     "preview": ("figures/" + Path(r_["preview"]).name) if r_.get("preview") else None}), ts))
    S.refresh_counts(db, did)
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


def resolve_item(db: Database, paths, iid: int, action: str, text: str | None = None, *, recompile: bool = True) -> dict:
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
    if action not in ("confirm", "correct", "ignore"):
        raise ValueError("Unbekannte Aktion")
    if action == "correct" and not (text or "").strip():
        raise ValueError("Bitte die richtige Lesung eingeben")
    if kind == "figure":
        db.exec("UPDATE hw_items SET status=?, corrected=?, updated_at=? WHERE id=?",
                ("confirmed" if action == "confirm" else "dismissed", text, now_iso(), iid))
        S.refresh_counts(db, it["doc_id"])
        return {"ok": True, "source_changed": False}
    reading = it["reading"] or ""
    new_text = None
    if found:
        if kind == "word":
            word = reading if action in ("confirm", "ignore") else LF.sanitize(text or "")
            new_text = tex.replace(marker, word, 1)
        elif kind == "inline_math":
            inner = reading if action in ("confirm", "ignore") else "$" + (text or "").strip().strip("$") + "$"
            new_text = tex.replace(marker, inner, 1)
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
            sample = PS.add_sample(db, paths.hw_profile, kind="word" if kind == "word" else "equation", image=crop,
                                   machine=_plain(reading).strip("$") if kind != "display_math" else
                                   re.sub(r"^\\\[|\\\]$", "", reading.strip()).strip(),
                                   text=final, status="confirmed",
                                   origin="confirmation" if action == "confirm" else "correction",
                                   source=f"{doc['title']}, S. {it['page']}", doc_id=doc["id"],
                                   meta={"item": iid, "alternatives": jloads(it["alternatives"], [])})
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
            "latex": TZ.figure_latex(res, f"fig:{n}", rel, doc["lang"])}


# ---- integration with the notebook (search, subjects, knowledge graph) ------------------------------------------------

def detex(tex: str) -> str:
    """Plain text of the document body (for search and organisation), maths kept as LaTeX."""
    m = re.search(r"\\begin\{document\}(.*)\\end\{document\}", tex, re.S)
    body = m.group(1) if m else tex
    body = re.sub(r"(?m)^%.*$", "", body)
    body = re.sub(r"\\begin\{(tikzpicture|figure|originalskizze)\}.*?\\end\{\1\}", " ", body, flags=re.S)
    body = re.sub(r"\\(maketitle|listofunsicher|tableofcontents|originalseite\{\d+\}|thispagestyle\{[^}]*\})", " ", body)
    body = re.sub(r"\\n(?:sub){0,2}section\{([^{}]*)\}\{([^{}]*)\}", r"\n\1 \2\n", body)
    body = re.sub(r"\\pruefen\{[^{}]*\}", "", body)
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
