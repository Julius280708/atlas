"""Page recognition: PDF text layers, Apple Vision OCR, and vision-model transcription.

Ordinary OCR cannot read handwritten mathematics reliably, so each page is read
twice: Apple Vision (fast, per-line confidence, good at handwriting text) and
the local vision-language model (understands layout and writes LaTeX). The two
readings are cross-checked; low agreement, low Vision confidence or uncertainty
markers from the model put the page into review, where the learner corrects it.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageOps

from ..config import vision_helper_path

MAX_SIDE = 1800          # long side sent to the vision model
UNCERTAIN = re.compile(r"\[\?(?!alt:)([^\]]*)\?\]")
ILLEGIBLE = re.compile(r"\[(?:illegible|unleserlich)\]", re.I)

TRANSCRIBE_PROMPT = """Transcribe this page of notes exactly into Markdown.

Rules:
- Reproduce the writer's words and mathematics faithfully. Do NOT correct, complete, summarise or add anything.
- Keep the structure: headings as #/##/###, bullet and numbered lists, tables as Markdown tables.
- All mathematics in LaTeX: inline as $...$, displayed equations on their own line as $$...$$. Use standard LaTeX
  (\\frac, \\int, \\sum, \\sqrt, \\partial, \\vec, \\hat, \\langle \\rangle, aligned for multi-line derivations).
- Crossed-out text is omitted.
- If a word or symbol is uncertain, write your best reading as [?reading?]. If it is unreadable, write [illegible].
- Describe drawings briefly as: [Diagram: what it shows].
- Output only the transcription, no comments.
{hint}"""


def preprocess(src: Path, dest: Path) -> Path:
    """Orientation from EXIF, flatten transparency, gentle contrast normalisation, size cap."""
    img = Image.open(src)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        bg = Image.new("RGB", img.size, "white")
        bg.paste(img.convert("RGBA"), mask=img.convert("RGBA").split()[-1])
        img = bg
    img = img.convert("RGB")
    img = ImageOps.autocontrast(img, cutoff=1)
    if max(img.size) > 2400:
        img.thumbnail((2400, 2400), Image.LANCZOS)
    img.save(dest, "PNG", optimize=True)
    return dest


def convert_heic(src: Path, dest: Path) -> Path:
    subprocess.run(["sips", "-s", "format", "png", str(src), "--out", str(dest)], check=True, capture_output=True, timeout=60)
    return dest


def vision_ocr(image: Path, langs: str = "de-DE,en-US") -> dict | None:
    helper = vision_helper_path()
    if not helper:
        return None
    try:
        r = subprocess.run([str(helper), "ocr", str(image), "--langs", langs], capture_output=True, text=True, timeout=120)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def vision_stats(ocr: dict | None) -> dict:
    if not ocr or not ocr.get("lines"):
        return {"lines": 0, "mean_confidence": None, "low_fraction": None, "text": ""}
    confs = [l["confidence"] for l in ocr["lines"]]
    return {
        "lines": len(confs),
        "mean_confidence": round(sum(confs) / len(confs), 3),
        "low_fraction": round(sum(1 for c in confs if c < 0.5) / len(confs), 3),
        "text": "\n".join(l["text"] for l in ocr["lines"]),
    }


def _b64(image: Path) -> str:
    img = Image.open(image)
    if max(img.size) > MAX_SIDE:
        img = img.copy()
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


async def vlm_transcribe(llm, image: Path, ocr_text: str = "", language_hint: str = "") -> str:
    hint = ""
    if ocr_text.strip():
        hint = ("\nA separate text recogniser read these lines (it is unreliable for mathematics and may contain errors; "
                "use it only as a hint for ordinary words):\n\"\"\"\n" + ocr_text[:3000] + "\n\"\"\"")
    if language_hint:
        hint += f"\nThe notes are probably written in {language_hint}."
    out = await llm.chat("vision", [{"role": "user", "content": TRANSCRIBE_PROMPT.format(hint=hint)}],
                         images=[_b64(image)], options={"temperature": 0.0, "num_ctx": 8192})
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
    out = re.sub(r"^```(?:markdown|md)?\s*|\s*```$", "", out).strip()
    return out


def _words(s: str) -> list[str]:
    s = re.sub(r"\$\$.*?\$\$|\$[^$]*\$", " ", s, flags=re.S)       # drop maths
    s = re.sub(r"\\[a-zA-Z]+", " ", s)
    return [w for w in re.findall(r"[a-zA-ZäöüßÄÖÜ]{3,}", s.lower())]


def agreement(vlm_text: str, ocr_text: str) -> float | None:
    """Share of the model's ordinary words that Apple Vision also read (math excluded)."""
    a, b = _words(vlm_text), set(_words(ocr_text))
    if len(a) < 5 or not b:
        return None
    return round(sum(1 for w in a if w in b) / len(a), 3)


def assess(vlm_text: str, stats: dict, agree: float | None, source: str) -> tuple[bool, list[str], float]:
    """Decide whether the page needs human review. Returns (needs_review, reasons, confidence 0..1)."""
    reasons = []
    if source == "pdf_text":
        return False, [], 0.98
    unc = len(UNCERTAIN.findall(vlm_text))
    ill = len(ILLEGIBLE.findall(vlm_text))
    conf_parts = []
    if stats.get("mean_confidence") is not None:
        conf_parts.append(stats["mean_confidence"])
        if stats["mean_confidence"] < 0.45:
            reasons.append(f"Low handwriting-recognition confidence ({stats['mean_confidence']:.0%}).")
    if agree is not None:
        conf_parts.append(agree)
        if agree < 0.55:
            reasons.append(f"The two recognisers disagree on {1 - agree:.0%} of the words.")
    if unc:
        reasons.append(f"{unc} uncertain reading{'s' if unc != 1 else ''} marked [?…?].")
    if ill:
        reasons.append(f"{ill} illegible passage{'s' if ill != 1 else ''}.")
    if not vlm_text.strip():
        reasons.append("Nothing could be read on this page.")
    math_blocks = len(re.findall(r"\$\$.*?\$\$", vlm_text, re.S)) + len(re.findall(r"(?<!\$)\$[^$\n]+\$(?!\$)", vlm_text))
    confidence = sum(conf_parts) / len(conf_parts) if conf_parts else 0.7
    confidence -= 0.05 * unc + 0.1 * ill
    if math_blocks and source != "pdf_text":
        # handwritten maths is never fully trusted automatically: keep confidence capped
        confidence = min(confidence, 0.85)
    confidence = max(0.0, min(1.0, confidence))
    return bool(reasons), reasons, round(confidence, 3)


# ---------------------------------------------------------------------------
# Second look at every handwritten expression

MATH_SYMBOLS = set("=+-*/^_()[]{}<>|∑∫√∂∇≤≥≈≠±×·→∞∈∉⊂⊆∪∩⊕⊗∀∃αβγδελμπσφψωΩΔΣ")
_DISPLAY = re.compile(r"\$\$(.+?)\$\$", re.S)
_INLINE_LINE = re.compile(r"^\s*\$([^$\n]+)\$\s*$", re.M)
ALT_MARK = re.compile(r"\[\?alt:\s*(.*?)\?\]", re.S)
AGREE = 0.05        # token distance below which two readings count as the same expression

EXPRESSION_PROMPT = ("This image shows one handwritten mathematical expression (it may be cut off slightly at the edges). "
                     "Write exactly what is written as LaTeX, without $ signs, explanations or corrections. If a symbol is "
                     "ambiguous, choose the most likely reading.")


def is_math_line(text: str) -> bool:
    t = text.strip()
    if not t:
        return False
    words = re.findall(r"[A-Za-zäöüßÄÖÜ]{4,}", t)
    sym = sum(1 for c in t if c in MATH_SYMBOLS or c.isdigit())
    return len(words) <= 2 and sym >= 1 and (sym / len(t) >= 0.12 or len(t) <= 14)


def crop_box(image: Path, box: list[float], dest: Path, pad: float = 0.35) -> Path:
    img = Image.open(image)
    W, H = img.size
    x, y, w, h = box
    px, py = w * 0.08 + 0.01, h * pad
    left, top = max(0, (x - px) * W), max(0, (y - py) * H)
    right, bottom = min(W, (x + w + px) * W), min(H, (y + h + py) * H)
    c = img.crop((int(left), int(top), int(right), int(bottom)))
    if c.height < 160:
        f = 160 / max(1, c.height)
        c = c.resize((int(c.width * f), 160), Image.LANCZOS)
    c.save(dest)
    return dest


async def read_expression(llm, crop: Path) -> str:
    out = await llm.chat("vision", [{"role": "user", "content": EXPRESSION_PROMPT}], images=[_b64(crop)],
                         options={"temperature": 0.0, "num_ctx": 4096})
    out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
    out = re.sub(r"^```(?:latex)?\s*|\s*```$", "", out).strip()
    return out.strip().strip("$").strip()


def norm_tex(s: str) -> str:
    s = re.sub(r"\\(left|right|displaystyle|,|;|!|quad|qquad)", "", s.strip().strip("$"))
    s = s.replace("\\cdot", "*").replace("\\times", "*").replace("\\operatorname", "").replace("\\mathrm", "")
    s = re.sub(r"\\(text|mathit|mathrm)\{([^}]*)\}", r"\2", s)
    return re.sub(r"[{}\s]", "", s)


def tex_distance(a: str, b: str) -> float:
    import difflib

    a, b = norm_tex(a), norm_tex(b)
    if not a and not b:
        return 0.0
    sm = difflib.SequenceMatcher(None, a, b)
    edits = sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in sm.get_opcodes() if op != "equal")
    return min(1.0, edits / max(len(a), len(b), 1))


def math_segments(md: str) -> list[tuple[int, int, str]]:
    segs = [(m.start(), m.end(), m.group(1).strip()) for m in _DISPLAY.finditer(md)]
    taken = [(a, b) for a, b, _ in segs]
    for m in _INLINE_LINE.finditer(md):
        if not any(a <= m.start() < b for a, b in taken):
            segs.append((m.start(), m.end(), m.group(1).strip()))
    return sorted(segs)


# Measured on 68 newly composed handwritten expressions (tests/live/bench_texteller.py; not in any reader's
# training labels): TexTeller exact 10 %, symbol 0.76, structure 46 %, 1.0 s; qwen3.5 crop 9 % / 0.61 / 35 %, 4.0 s;
# Pix2Text 1.5 % / 0.61 / 34 %. TexTeller+qwen agreement was right 4 of 8 times; TexTeller+Pix2Text 1 of 5.
# TexTeller readings with confidence < 0.9 were never exactly right (n = 11). Matrices / multi-line: 0 % exact.
CONFIDENT = 0.95
LOW = 0.90


def _structural(tex: str) -> bool:
    return bool(re.search(r"\\begin\{[pbvBV]?matrix\}|\\begin\{(array|aligned|cases|gathered)\}|\\\\", tex or ""))


def _balanced(tex: str) -> bool:
    depth = 0
    for ch in re.sub(r"\\[{}]", "", tex or ""):
        depth += ch == "{"
        depth -= ch == "}"
        if depth < 0:
            return False
    return depth == 0 and (tex or "").count("\\begin{") == (tex or "").count("\\end{")


def formula_reader():
    """TexTeller when installed (measured best); Pix2Text only as a fallback when it is not."""
    from .texteller import TexTeller
    tt = TexTeller.get()
    if tt is not None:
        return "texteller-3.0", tt
    from .formula_ocr import FormulaRecognizer
    mfr = FormulaRecognizer.get()
    return ("pix2text-mfr-1.5", mfr) if mfr is not None else (None, None)


async def cross_check_math(llm, image: Path, ocr: dict | None, text: str, workdir: Path) -> tuple[str, list[dict]]:
    """Read each handwritten expression again from an enlarged crop with two independent readers
    (the formula recogniser and the vision model), keep the crop for the learner, and classify:
      consistent        both readers agree (evidence, not proof)
      uncertain         they disagree, but the formula reader is confident and its LaTeX is well-formed
      needs_correction  low confidence, malformed LaTeX, or a matrix / multi-line expression
    Nothing is ever marked verified here — only the learner can confirm an equation."""
    if not ocr or not ocr.get("lines"):
        return text, []
    lines = [l for l in ocr["lines"] if is_math_line(l["text"])]
    segs = math_segments(text)
    if not lines or not segs:
        return text, []
    workdir.mkdir(parents=True, exist_ok=True)
    reader_name, reader = formula_reader()
    crops, seconds, formula = [], [], []
    for i, l in enumerate(lines[:14]):
        crop = crop_box(image, l["box"], workdir / f"{image.stem}-expr-{i}.png")
        crops.append(crop)
        seconds.append(await read_expression(llm, crop))
    for crop in crops:                    # after the vision model's turn: the two never compete for the CPU/GPU at once
        if reader is None:
            formula.append(None)
            continue
        try:
            formula.append(await asyncio.to_thread(reader.recognize, crop))
        except Exception:  # noqa: BLE001
            formula.append(None)
    checks = []
    used = set()
    for si, (_, _, tex) in enumerate(segs):
        best, bd = None, 9.0
        for j, alt in enumerate(seconds):
            if j in used:
                continue
            cand = [alt] + ([formula[j]["latex"]] if formula[j] else [])
            d = min(tex_distance(tex, c) for c in cand) + 0.02 * abs(j - si)
            if d < bd:
                best, bd = j, d
        if best is None or bd > 0.75:
            continue          # no matching crop (e.g. inline maths inside a text line)
        used.add(best)
        f = formula[best]
        vlm = seconds[best]
        if f is None:
            status = "consistent_vlm_only" if tex_distance(tex, vlm) <= AGREE else "uncertain"
            chosen, conf = tex, None
        else:
            chosen, conf = f["latex"], f.get("confidence")
            agree = tex_distance(chosen, vlm) <= AGREE or tex_distance(chosen, tex) <= AGREE
            hard = _structural(chosen) or _structural(tex) or not _balanced(chosen) or (conf is not None and conf < LOW)
            if agree and not hard:
                status = "consistent"
            elif hard:
                status = "needs_correction"
            elif conf is not None and conf >= CONFIDENT:
                status = "uncertain"
            else:
                status = "needs_correction"
        checks.append({"segment": si, "page_reading": tex, "second_reading": vlm,
                       "formula_ocr": f["latex"] if f else None, "formula_reader": reader_name,
                       "formula_confidence": conf, "distance": round(tex_distance(tex, vlm), 3), "status": status,
                       "machine_status": status, "chosen": chosen, "crop": str(crops[best])})
    out = text
    for c in sorted(checks, key=lambda c: -c["segment"]):
        a, b, _ = segs[c["segment"]]
        alts = [x for x in dict.fromkeys([c["page_reading"], c["second_reading"]]) if x and tex_distance(x, c["chosen"]) > 0]
        if c["chosen"] != c["page_reading"]:
            out = out[:a] + f"$$ {c['chosen']} $$" + out[b:]
            b = a + len(f"$$ {c['chosen']} $$")
        if c["status"] in ("uncertain", "needs_correction"):
            out = out[:b] + "".join(f"\n[?alt: {x}?]" for x in alts) + out[b:]
    return out, checks


async def recognize_image(llm, image: Path, language_hint: str = "", workdir: Path | None = None) -> dict:
    ocr = await asyncio.to_thread(vision_ocr, image)
    stats = vision_stats(ocr)
    text = await vlm_transcribe(llm, image, stats["text"], language_hint)
    checks: list[dict] = []
    try:
        text, checks = await cross_check_math(llm, image, ocr, text, workdir or image.parent / "crops")
    except Exception:  # noqa: BLE001 - the second look is a refinement
        checks = []
    agree = agreement(text, stats["text"])
    needs, reasons, conf = assess(text, stats, agree, "vlm")
    uncertain = [c for c in checks if c["status"] == "uncertain"]
    fix = [c for c in checks if c["status"] == "needs_correction"]
    if fix:
        needs = True
        reasons.append(f"{len(fix)} of {len(checks)} equations need your correction — compare each with its original crop.")
        conf = min(conf, 0.6)
    if uncertain:
        needs = True
        reasons.append(f"{len(uncertain)} of {len(checks)} equations: the readers disagree — check them against the crop.")
        conf = min(conf, 0.7)
    elif checks:
        # readings agree; this is evidence, not proof — the page is still marked as machine-read
        conf = min(0.9, conf + 0.05)
    return {"transcription": text, "source": "vlm", "ocr": ocr, "stats": stats, "agreement": agree,
            "needs_review": needs, "reasons": reasons, "confidence": round(conf, 3), "math_checks": checks}
