"""Personal handwriting dataset: folder analysis, sample preparation, evaluation of the profile.

Fine-tuning vs. personalisation (stated honestly in the UI and the docs):
  * The vision-language model (qwen3.5:9b, ~9 GB in memory) cannot be fine-tuned on a 16 GB Mac, and no weights are
    changed by ATLAS. Personalisation works through confirmed examples, vocabulary and misreading lists (personal.py).
  * The equation reader TexTeller (~300 M parameters) could be fine-tuned locally, but that needs a few hundred
    confirmed equation crops of this writer; the folder ~/Downloads/handwritting has no transcriptions at all, so there is
    nothing to train on until the learner has confirmed enough equations. finetune_status() reports the count.
Only learner-confirmed samples are training data. Machine readings stay 'pending' until the learner confirms them.
"""
from __future__ import annotations

import asyncio
import random
import re
from collections import Counter
from pathlib import Path

import numpy as np

from ..db import Database, jdumps, jloads, now_iso
from . import pages as P
from . import personal as PS
from .reader import strip_reply
from ..textutil import de_count

FINETUNE_MIN_EQUATIONS = 300
LINE_PROMPT = ("Transcribe this single line of handwriting exactly as written (keep the writer's spelling and abbreviations). "
               "Mathematics in LaTeX between $...$. Output only the transcription.")


# ---- metrics ----------------------------------------------------------------------------------------------------------------

def levenshtein(a, b) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def norm_text(s: str) -> str:
    s = re.sub(r"\\\[.*?\\\]|\\begin\{(align|gather|equation)\*?\}.*?\\end\{\1\*?\}", " ", s or "", flags=re.S)
    s = re.sub(r"(?<!\\)\$(?:[^$\\]|\\.)*?(?<!\\)\$", " ", s)   # maths is scored separately
    # the template prints environment names in full ("Bsp." → Beispiel); that is typesetting, not a misreading
    s = re.sub(r"\b(Bsp\.?:?|Beispiele?:?)(?=\s|$)", "Beispiel", s)
    s = re.sub(r"\\[A-Za-z]+\*?(\[[^\]]*\])?", " ", s)
    s = re.sub(r"[{}\\]", " ", s)
    s = s.replace("„", '"').replace("“", '"').replace("”", '"').replace("’", "'")
    return re.sub(r"\s+", " ", s).strip()


def cer(pred: str, ref: str) -> float:
    p, r = norm_text(pred), norm_text(ref)
    return levenshtein(p, r) / max(1, len(r))


def wer(pred: str, ref: str) -> float:
    p, r = norm_text(pred).split(), norm_text(ref).split()
    return levenshtein(p, r) / max(1, len(r))


# ---- folder analysis --------------------------------------------------------------------------------------------------

SUBJECT_WORDS = {"mathe": "Mathematik", "math": "Mathematik", "vk": "Mathematik (Vertiefungskurs)", "physik": "Physik",
                 "religion": "Religion", "chemie": "Chemie", "bio": "Biologie", "deutsch": "Deutsch", "englisch": "Englisch",
                 "geschichte": "Geschichte", "mechanik": "Mechanik", "werkstoff": "Werkstoffkunde"}


def _hue_name(h: float, s: float) -> str:
    if s < 45:
        return "schwarz/grau"
    if h < 20 or h > 235:
        return "rot"
    if h < 40:
        return "orange"
    if h < 70:
        return "gelb"
    if h < 120:
        return "grün"
    if h < 200:
        return "blau"
    return "violett"


def page_features(img) -> dict:
    """Ink colour and stroke width of a page (to see whether pages share one writing style / pen)."""
    mask, sc = P.ink_mask(img, side=1400)
    small = img.resize((mask.shape[1], mask.shape[0]))
    hsv = np.asarray(small.convert("HSV"), dtype=np.float32)
    ink = mask
    if ink.sum() < 50:
        return {"ink_fraction": 0.0}
    hues = Counter(_hue_name(h * 360 / 255, s) for h, s in zip(hsv[..., 0][ink][::7], hsv[..., 1][ink][::7]))
    # stroke width ≈ 2 × area / perimeter
    edge = ink & ~(np.roll(ink, 1, 0) & np.roll(ink, -1, 0) & np.roll(ink, 1, 1) & np.roll(ink, -1, 1))
    width = 2 * ink.sum() / max(1, edge.sum()) * sc
    total = sum(hues.values())
    return {"ink_fraction": round(float(ink.mean()), 4), "stroke_width_px": round(float(width), 2),
            "colours": {k: round(v / total, 2) for k, v in hues.most_common(4)}}


def analyse_folder(folder: Path) -> dict:
    """What is in the dataset folder (read-only)."""
    import pymupdf
    if not folder.is_dir():
        raise ValueError(f"Ordner nicht gefunden: {folder}")
    files = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))
    out_files, transcripts = [], []
    formats = Counter()
    pages_total, scanned, text_pages = 0, 0, 0
    widths = []
    for f in files:
        ext = f.suffix.lower()
        formats[ext or "(ohne)"] += 1
        if ext in (".txt", ".tex", ".md", ".json", ".csv"):
            transcripts.append(f.name)
            continue
        info = {"name": f.name, "size": f.stat().st_size, "format": ext.strip(".")}
        low = f.stem.lower()
        info["subject"] = next((v for k, v in SUBJECT_WORDS.items() if re.search(rf"\b{k}\b", low)), None)
        from .template import date_from_name
        info["date"] = date_from_name(f.stem)
        if ext == ".pdf":
            try:
                d = pymupdf.open(str(f))
                info["pages"] = d.page_count
                info["producer"] = d.metadata.get("producer") or None
                has_text = any(pg.get_text().strip() for pg in d)
                info["text_layer"] = has_text
                info["scanned"] = all(len(pg.get_images()) >= 1 for pg in d) and not has_text
                pages_total += d.page_count
                scanned += d.page_count if info["scanned"] else 0
                text_pages += d.page_count if has_text else 0
                pg = d[0]
                imgs = pg.get_images()
                if imgs:
                    x = d.extract_image(imgs[0][0])
                    info["image_px"] = [x.get("width"), x.get("height")]
                d.close()
            except Exception as e:  # noqa: BLE001
                info["error"] = str(e)
        elif ext in P.IMAGE_EXT:
            info["pages"] = 1
            pages_total += 1
            scanned += 1
        out_files.append(info)
    # visual features on a sample of pages (first page of up to 12 files)
    feats = []
    for info in [i for i in out_files if i.get("pages")][:12]:
        try:
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                pg = P.import_pages([folder / info["name"]], Path(td))[0]
                feats.append({"file": info["name"], **page_features(P.load(pg))})
        except Exception:  # noqa: BLE001
            continue
    sw = [f["stroke_width_px"] for f in feats if f.get("stroke_width_px")]
    consistent = bool(sw) and bool(np.std(sw) / max(1e-6, np.mean(sw)) < 0.35)
    subj = Counter(i["subject"] or "unbekannt" for i in out_files)
    return {"folder": str(folder), "files": out_files, "formats": dict(formats), "pages": pages_total,
            "scanned_pages": scanned, "text_layer_pages": text_pages, "transcriptions": transcripts,
            "has_transcriptions": bool(transcripts), "subjects": dict(subj), "page_features": feats,
            "stroke_width_mean": round(float(np.mean(sw)), 2) if sw else None,
            "stroke_width_cv": round(float(np.std(sw) / max(1e-6, np.mean(sw))), 3) if sw else None,
            "single_style_likely": consistent,
            "math_files": sum(1 for i in out_files if (i.get("subject") or "").startswith("Mathematik")),
            "text_files": sum(1 for i in out_files if i.get("subject") and not i["subject"].startswith("Mathematik"))}


# ---- preparing samples for confirmation ------------------------------------------------------------------------------------

async def read_line(llm, crop) -> dict:
    msgs = [{"role": "user", "content": LINE_PROMPT, "images": [P.to_b64(crop, max_side=1400)]}]
    r = await llm.chat_detailed("vision", msgs, options={"temperature": 0.0, "num_ctx": 4096, "num_predict": 300})
    words = [t for t in r["tokens"] if t[0].strip()]
    return {"text": strip_reply(r["text"]), "mean_p": (sum(t[1] for t in words) / len(words)) if words else None}


def _line_boxes(img_path: Path) -> list[dict]:
    from ..notebook.recognize import vision_ocr
    ocr = vision_ocr(img_path)
    return [l for l in (ocr or {}).get("lines", []) if l["box"][2] > 0.06 and l["box"][3] > 0.008]


async def prepare_samples(db: Database, llm, paths, folder: Path, progress, max_lines: int = 120, seed: int = 7) -> dict:
    """Cut lines from the folder's pages (Apple Vision line boxes), read each with the vision model and store them as
    PENDING samples for the learner to confirm or correct. The folder is only read."""
    import tempfile
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in {".pdf", *P.IMAGE_EXT})
    rnd = random.Random(seed)
    existing = {(r["source"], r["meta"]) for r in db.q("SELECT source, meta FROM hw_samples WHERE origin='training_review'")}
    candidates = []
    with tempfile.TemporaryDirectory() as td:
        for fi, f in enumerate(files):
            progress(0.02 + 0.2 * fi / max(1, len(files)), "Zeilen finden", fi + 1, len(files))
            try:
                pgs = P.import_pages([f], Path(td) / f"f{fi}")
            except Exception:  # noqa: BLE001
                continue
            for pi, pg in enumerate(pgs, 1):
                boxes = await asyncio.to_thread(_line_boxes, pg)
                img = P.load(pg)
                for b in boxes:
                    x, y, w, h = b["box"]
                    meta = jdumps({"box": [round(v, 4) for v in b["box"]]})
                    src = f"{f.name}, S. {pi}"
                    if (src, meta) in existing:
                        continue
                    W, H = img.size
                    crop = img.crop((max(0, int((x - 0.01) * W)), max(0, int((y - h * 0.35) * H)),
                                     min(W, int((x + w + 0.01) * W)), min(H, int((y + h * 1.35) * H))))
                    candidates.append((src, meta, crop))
        rnd.shuffle(candidates)
        # spread over files: round-robin by source file
        by_file: dict[str, list] = {}
        for c in candidates:
            by_file.setdefault(c[0].split(",")[0], []).append(c)
        chosen = []
        while len(chosen) < max_lines and any(by_file.values()):
            for k in list(by_file):
                if by_file[k] and len(chosen) < max_lines:
                    chosen.append(by_file[k].pop())
        made = 0
        for i, (src, meta, crop) in enumerate(chosen):
            progress(0.25 + 0.75 * i / max(1, len(chosen)), "Zeilen vorlesen (zur Bestätigung)", i + 1, len(chosen))
            r = await read_line(llm, crop)
            if not r["text"]:
                continue
            PS.add_sample(db, paths.hw_profile, kind="line", image=crop, machine=r["text"], text=None, status="pending",
                          origin="training_review", source=src, confidence=r["mean_p"], meta=jloads(meta, {}))
            made += 1
    return {"lines_found": len(candidates), "samples_created": made}


# ---- evaluation ----------------------------------------------------------------------------------------------------------------

def evaluations(db: Database) -> list[dict]:
    return db.get_setting("hw.evaluations", []) or []


def validation_status(db: Database) -> dict:
    """Is the effect of personalisation measured? UNVALIDATED until a leave-one-document-out evaluation ran on at least
    6 confirmed corrections/confirmations from at least 2 documents (never claimed from fewer)."""
    rows = db.q("SELECT id, doc_id, source FROM hw_samples WHERE status='confirmed' AND origin IN ('correction','confirmation')")
    docs = {_doc_key(dict(r)) for r in rows}
    evs = [e for e in evaluations(db) if (e.get("summary") or {}).get("error_base") is not None]
    ready = len(rows) >= 6 and len(docs) >= 2
    if evs:
        sm = evs[-1]["summary"]
        return {"status": "MEASURED", "samples": len(rows), "documents": len(docs), "ready": ready,
                "latest": {k: sm.get(k) for k in ("error_base", "error_all", "error_relevant", "n", "documents") if k in sm}}
    return {"status": "UNVALIDATED", "samples": len(rows), "documents": len(docs), "ready": ready,
            "needed": {"samples": 6, "documents": 2},
            "note": ("Wirkung nicht gemessen: Messung auf ungesehenen Dokumenten braucht mindestens 6 bestätigte "
                     "Korrekturen aus 2 Dokumenten." if not ready else
                     "Genug Korrekturen vorhanden – Messung im Profil starten.")}


def _doc_key(r: dict) -> str:
    return f"doc:{r['doc_id']}" if r.get("doc_id") is not None else f"src:{r.get('source') or r['id']}"


async def evaluate_profile(db: Database, llm, paths, progress, limit: int = 120, exclude_ids: set[int] | None = None) -> dict:
    """Does personalisation help on documents it has not seen? Only samples the writer confirmed or corrected count.

    Leave one document out: every confirmed sample of document d is read three times with the product's main reader —
      base       no personalisation
      all        profile from the corrections of all OTHER documents (default mode: facts, no image examples)
      relevant   profile from the other documents' corrections of the same category only (words/lines vs formulas)
    and compared with the writer's own text (CER for words/lines, normalised edit distance for formulas). A sample
    never helps to read itself or anything else from its own document. Needs ≥ 2 documents and ≥ 6 samples."""
    from PIL import Image

    from . import lines as LN
    from ..notebook.recognize import tex_distance
    rows = db.q("SELECT id, image, text, kind, source, doc_id, origin FROM hw_samples WHERE status='confirmed' "
                "AND kind IN ('line','word','equation') ORDER BY id")
    rows = [r for r in rows if not exclude_ids or r["id"] not in exclude_ids][:limit]
    docs = sorted({_doc_key(r) for r in rows})
    if len(rows) < 6 or len(docs) < 2:
        raise ValueError(f"Zu wenige bestätigte Korrekturen für eine Messung auf ungesehenen Dokumenten: {len(rows)} "
                         + de_count(f"Beispiele aus {len(docs)} Dokument(en) (mindestens 6 aus 2 Dokumenten)."))
    model = llm.handwriting_model() if hasattr(llm, "handwriting_model") else None
    cat = lambda k: "math" if k == "equation" else "text"  # noqa: E731
    res = {a: [] for a in ("base", "all", "relevant")}
    per = []
    for i, r in enumerate(rows):
        progress(i / len(rows), "Vergleich ohne / mit Korrekturen anderer Dokumente", i + 1, len(rows))
        d = _doc_key(r)
        others = {x["id"] for x in rows if _doc_key(x) != d}
        same = {x["id"] for x in rows if _doc_key(x) != d and cat(x["kind"]) == cat(r["kind"])}
        img = Image.open(paths.hw_profile / r["image"]).convert("RGB")
        row = {"id": r["id"], "doc": d, "kind": r["kind"]}
        for arm, ids in (("base", None), ("all", others), ("relevant", same)):
            prof = None if ids is None else PS.load(db, paths.hw_profile, limit_ids=ids, mode="text_math")
            out = await LN.read_primary(llm, model, img, profile=prof, lang="de")
            pred = (out.get("plain") or "").strip()
            if r["kind"] == "equation":
                err = tex_distance(LN.formula_only(pred) or pred, r["text"])
            else:
                from .pipeline import detex
                err = cer(detex("\\begin{document}" + pred + "\\end{document}"), r["text"])
            res[arm].append(err)
            row[arm] = round(err, 4)
        per.append(row)
    summary = {"at": now_iso(), "n": len(rows), "documents": len(docs), "split": "leave-one-document-out",
               **{f"error_{a}": round(float(np.mean(v)), 4) for a, v in res.items()},
               "by_kind": {k: {f"error_{a}": round(float(np.mean([p[a] for p in per if p["kind"] == k])), 4)
                               for a in res} for k in sorted({p["kind"] for p in per})},
               # kept for the existing screen: CER without / with (all corrections)
               "cer_without": round(float(np.mean(res["base"])), 4), "cer_with": round(float(np.mean(res["all"])), 4),
               "wer_without": None, "wer_with": None}
    hist = evaluations(db)
    hist.insert(0, {k: v for k, v in summary.items()})
    db.set_setting("hw.evaluations", hist[:20])
    summary["samples"] = per
    return summary


def finetune_status(db: Database) -> dict:
    n = db.scalar("SELECT COUNT(*) FROM hw_samples WHERE status='confirmed' AND kind='equation'") or 0
    return {"confirmed_equations": n, "needed": FINETUNE_MIN_EQUATIONS, "possible": n >= FINETUNE_MIN_EQUATIONS}
