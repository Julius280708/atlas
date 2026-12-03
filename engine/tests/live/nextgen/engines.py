"""Recognition engines behind one interface (prototype of the Phase-3 engine contract; study code, not production).

Every engine:  name · kinds (text / formula / page) · load() · read(image, task) -> Reading · unload()
A Reading is plain data: text (LaTeX body: prose plain, maths in $…$ / \\[…\\]), optional per-token confidence and
alternatives, seconds. No engine knows anything about ATLAS documents, the database or the notebook.

Dependencies are imported lazily so the same file runs in the engine venv (Ollama engines) and in the isolated MLX venv
(~/ATLAS-Dev/venv-mlx: mlx-vlm, onnxruntime).
"""
from __future__ import annotations

import base64
import io
import json
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

MODELS = Path.home() / "ATLAS-Dev" / "models"


@dataclass
class Reading:
    text: str
    seconds: float
    confidence: float | None = None
    alternatives: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)


class Engine:
    name = "base"
    kinds: tuple[str, ...] = ()

    def load(self) -> None: ...

    def unload(self) -> None: ...

    def read(self, img: Image.Image, task: str = "text") -> Reading:
        raise NotImplementedError


# ---- DE·HTR v2: CTC line recogniser for modern German handwriting (Apache-2.0, 10 MB ONNX) ----------------------------

def split_lines(img: Image.Image) -> list[Image.Image]:
    """A crop that still holds several written lines → one crop per line (row-profile valleys). The CTC model reads
    exactly one line; the V3 line segmentation sometimes keeps two lines together."""
    g = np.asarray(img.convert("L"), dtype=np.float32)
    ink = (g < min(170, np.percentile(g, 50) - 40)).astype(np.float32)
    prof = ink.sum(1)
    if prof.max() <= 0:
        return [img]
    rows = np.where(prof > 0.08 * prof.max())[0]
    if rows.size == 0:
        return [img]
    # runs of inked rows separated by gaps
    runs, start, prev = [], rows[0], rows[0]
    for r in rows[1:]:
        if r - prev > 3:
            runs.append((start, prev))
            start = r
        prev = r
    runs.append((start, prev))
    hs = sorted(b - a for a, b in runs if b - a > 8)
    lh = hs[len(hs) // 2] if hs else img.height
    out = []
    for a, b in runs:
        if b - a < 0.35 * lh:            # dots, underline remnants
            continue
        pad = int(0.25 * lh)
        out.append(img.crop((0, max(0, a - pad), img.width, min(img.height, b + pad))))
    return out or [img]


class DeHTR(Engine):
    name = "de-htr-v2"
    kinds = ("text",)

    def load(self):
        import onnxruntime as ort
        d = MODELS / "de-htr-web-v2"
        self.cfg = json.loads((d / "config.json").read_text())
        self.sess = ort.InferenceSession(str(d / "model-fp32.onnx"), providers=["CPUExecutionProvider"])
        self.alpha = self.cfg["alphabet"]

    def unload(self):
        self.sess = None

    def _line(self, img: Image.Image) -> tuple[str, float]:
        g = img.convert("L")
        w = max(8, int(g.width * 64 / g.height))
        g = g.resize((w, 64), Image.BICUBIC)
        if w > 1024:                                   # model limit: scale the whole line down
            g = g.resize((1024, 64), Image.BICUBIC)
            w = 1024
        W = (w + 3) // 4 * 4
        a = np.ones((64, W), dtype=np.float32)
        a[:, :w] = np.asarray(g, dtype=np.float32) / 255.0
        logits = self.sess.run(None, {self.cfg["input_name"]: a[None, None]})[0][0]
        p = np.exp(logits - logits.max(1, keepdims=True))
        p /= p.sum(1, keepdims=True)
        idx = p.argmax(1)
        chars, confs, last = [], [], -1
        for t, k in enumerate(idx):
            if k != last and k != self.cfg["blank_index"]:
                chars.append(self.alpha[k - 1])
                confs.append(float(p[t, k]))
            last = k
        return "".join(chars).strip(), (float(np.mean(confs)) if confs else 0.0)

    def read(self, img, task="text"):
        t0 = time.time()
        parts = [self._line(l) for l in split_lines(img)]
        text = "\n".join(t for t, _ in parts if t)
        conf = float(np.mean([c for _, c in parts])) if parts else None
        return Reading(text, time.time() - t0, conf, meta={"lines": len(parts)})


# ---- MLX vision-language engines (PaddleOCR-VL, Uni-MuMER, …) via mlx-vlm --------------------------------------------

class MLXVLM(Engine):
    def __init__(self, name: str, path: Path, prompts: dict[str, str], max_tokens: int = 1024, max_side: int = 1600):
        self.name, self.path, self.prompts, self.max_tokens, self.max_side = name, path, prompts, max_tokens, max_side
        self.kinds = tuple(prompts)

    def load(self):
        from mlx_vlm import load
        from mlx_vlm.prompt_utils import apply_chat_template
        from mlx_vlm.utils import load_config
        self.model, self.processor = load(str(self.path))
        self.config = load_config(str(self.path))
        self._tmpl = apply_chat_template

    def unload(self):
        import gc
        import mlx.core as mx
        self.model = self.processor = None
        gc.collect()
        mx.clear_cache()

    def read(self, img, task="text"):
        from mlx_vlm import generate
        import tempfile
        im = img.convert("RGB")
        if max(im.size) > self.max_side:
            s = self.max_side / max(im.size)
            im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
        with tempfile.NamedTemporaryFile(suffix=".png") as f:
            im.save(f.name)
            prompt = self._tmpl(self.processor, self.config, self.prompts[task], num_images=1)
            t0 = time.time()
            r = generate(self.model, self.processor, prompt, image=[f.name], max_tokens=self.max_tokens,
                         temperature=0.0, verbose=False)
        text = r.text if hasattr(r, "text") else str(r)
        return Reading(text.strip(), time.time() - t0, meta={"tokens": getattr(r, "generation_tokens", None),
                                                             "peak_gb": getattr(r, "peak_memory", None)})


def paddle_vl() -> MLXVLM:
    return MLXVLM("paddleocr-vl-1.6", MODELS / "PaddleOCR-VL-1.6",
                  {"text": "OCR:", "formula": "Formula Recognition:", "table": "Table Recognition:"})


def uni_mumer() -> MLXVLM:
    # prompt as in the Uni-MuMER repository's evaluation (single expression → LaTeX)
    return MLXVLM("uni-mumer-qwen3vl-2b", MODELS / "Uni-MuMER-Qwen3-VL-2B",
                  {"formula": "I have an image of a handwritten mathematical expression. Please write out the expression "
                              "of the formula in the image using LaTeX format."}, max_tokens=512)


def chandra() -> MLXVLM:
    # Chandra OCR 2 (Datalab, modified OpenRAIL-M: personal use allowed), 8-bit MLX community conversion; card prompt
    return MLXVLM("chandra-ocr-2 (8-bit)", MODELS / "chandra-ocr-2-8bit-mlx",
                  {"text": "Convert this image to markdown.", "formula": "Convert this image to markdown."}, max_tokens=1500)


OLMOCR_PROMPT = ("Attached is one cut-out of a handwritten page. Just return the plain text representation of it as if you "
                 "were reading it naturally. Convert equations to LaTeX ($...$ inline, \\[...\\] display). Do not "
                 "hallucinate; output only the transcription.")


def olmocr() -> MLXVLM:
    # olmOCR-2-7B-1025 (AllenAI, Apache-2.0; Qwen2.5-VL-7B fine-tune), 4-bit MLX community conversion
    return MLXVLM("olmocr-2-7b (4-bit)", MODELS / "olmOCR-2-7B-4bit", {"text": OLMOCR_PROMPT, "formula": OLMOCR_PROMPT},
                  max_tokens=1500)


# ---- Ollama engines (production readers, GLM-OCR) ---------------------------------------------------------------------

class Ollama(Engine):
    def __init__(self, name: str, model: str, prompts: dict[str, str], max_side: int = 1400, num_predict: int = 900):
        self.name, self.model, self.prompts, self.max_side, self.num_predict = name, model, prompts, max_side, num_predict
        self.kinds = tuple(prompts)

    def _post(self, path, body, timeout=900):
        req = urllib.request.Request("http://127.0.0.1:11434" + path, json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def unload(self):
        self._post("/api/generate", {"model": self.model, "keep_alive": 0})

    def read(self, img, task="text"):
        im = img.convert("RGB")
        if max(im.size) > self.max_side:
            s = self.max_side / max(im.size)
            im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
        t0 = time.time()
        r = self._post("/api/chat", {"model": self.model, "stream": False, "think": False,
                                     "messages": [{"role": "user", "content": self.prompts[task],
                                                   "images": [base64.b64encode(buf.getvalue()).decode()]}],
                                     "options": {"temperature": 0.0, "num_ctx": 8192, "num_predict": self.num_predict}})
        return Reading((r.get("message") or {}).get("content", "").strip(), time.time() - t0)


def qwen3vl_production() -> Ollama:
    """The production main reader with the production prompt (no profile: 0 real corrections exist)."""
    from atlas_engine.handwriting.lines import PRIMARY_PROMPT
    p = PRIMARY_PROMPT.format(subject="", language="German", profile="")
    from atlas_engine.handwriting.lines import FORMULA_PROMPT
    return Ollama("qwen3-vl-8b (production prompt)", "qwen3-vl:8b-instruct", {"text": p, "formula": FORMULA_PROMPT})


def glm_ocr() -> Ollama:
    return Ollama("glm-ocr-0.9b", "glm-ocr:q8_0", {"text": "Text Recognition:", "formula": "Formula Recognition:"})


class TexTellerEngine(Engine):
    """The installed production formula reader (TexTeller 3.0 ONNX, ~/Library/Application Support/ATLAS/models — read only)."""
    name = "texteller-3.0"
    kinds = ("formula",)

    def load(self):
        from atlas_engine.notebook.texteller import TexTeller
        self.tt = TexTeller.get()

    def unload(self):
        from atlas_engine.notebook.texteller import TexTeller
        TexTeller.unload()

    def read(self, img, task="formula"):
        t0 = time.time()
        r = self.tt.recognize(img.convert("RGB"))
        return Reading(r.get("latex") or "", time.time() - t0, r.get("confidence"))


def chandra_page() -> MLXVLM:
    e = chandra()
    e.name, e.max_side, e.max_tokens = "chandra-ocr-2 (8-bit, whole page)", 2000, 4096
    return e


ENGINES = {"chandra_page": chandra_page, "texteller": TexTellerEngine, "chandra": chandra, "olmocr": olmocr, "dehtr": DeHTR, "paddle": paddle_vl, "unimumer": uni_mumer, "qwen3vl": qwen3vl_production, "glmocr": glm_ocr}
