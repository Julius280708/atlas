"""Dedicated handwritten/printed formula recognition (Pix2Text MFR 1.5, MIT licence).

A 120 MB TrOCR-style encoder–decoder exported to ONNX, run with onnxruntime on the
CPU (no PyTorch). Used as an independent second reader for every equation crop:
its reading is compared with the vision-language model's, and disagreements are
flagged for the learner instead of being silently accepted.

The model files live in ~/Library/Application Support/ATLAS/models/pix2text-mfr-1.5
and can be downloaded from Settings (Models → Formula recognition).
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import numpy as np
from PIL import Image

MODEL_NAME = "pix2text-mfr-1.5"
FILES = ["config.json", "decoder_model.onnx", "encoder_model.onnx", "generation_config.json",
         "preprocessor_config.json", "special_tokens_map.json", "tokenizer.json", "tokenizer_config.json"]
SOURCE = "https://huggingface.co/breezedeus/pix2text-mfr-1.5/resolve/main/"
SIZE_MB = 120


def model_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "ATLAS" / "models" / MODEL_NAME


def available() -> bool:
    d = model_dir()
    return all((d / f).exists() for f in FILES)


class FormulaRecognizer:
    _instance: "FormulaRecognizer | None" = None
    _lock = threading.Lock()

    def __init__(self, path: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        self.enc = ort.InferenceSession(str(path / "encoder_model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.dec = ort.InferenceSession(str(path / "decoder_model.onnx"), opts, providers=["CPUExecutionProvider"])
        self.tok = Tokenizer.from_file(str(path / "tokenizer.json"))
        pre = json.loads((path / "preprocessor_config.json").read_text())
        gen = json.loads((path / "generation_config.json").read_text())
        self.size = (pre["size"]["width"], pre["size"]["height"])
        self.mean = np.array(pre["image_mean"], dtype=np.float32).reshape(3, 1, 1)
        self.std = np.array(pre["image_std"], dtype=np.float32).reshape(3, 1, 1)
        self.start = gen.get("decoder_start_token_id", 1)
        self.eos = gen.get("eos_token_id", 2)

    @classmethod
    def get(cls) -> "FormulaRecognizer | None":
        if not available():
            return None
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(model_dir())
            return cls._instance

    def _pixels(self, img: Image.Image) -> np.ndarray:
        # The model was trained with a plain 384×384 resize (TrOCR/DeiT processor); measured on the
        # MathWriting benchmark this beats aspect-preserving padding (mean token distance 0.32 vs 0.54).
        img = img.convert("RGB").resize(self.size, Image.BICUBIC)
        arr = np.asarray(img, dtype=np.float32).transpose(2, 0, 1) / 255.0
        return ((arr - self.mean) / self.std)[None]

    def recognize(self, image: Image.Image | Path, max_tokens: int = 256) -> dict:
        img = Image.open(image) if isinstance(image, (str, Path)) else image
        hidden = self.enc.run(None, {"pixel_values": self._pixels(img)})[0]
        ids = [self.start]
        logprob = 0.0
        min_p = 1.0
        for _ in range(max_tokens):
            logits = self.dec.run(None, {"input_ids": np.array([ids], dtype=np.int64), "encoder_hidden_states": hidden})[0][0, -1]
            logits = logits - logits.max()
            p = np.exp(logits) / np.exp(logits).sum()
            nxt = int(p.argmax())
            if nxt == self.eos:
                break
            ids.append(nxt)
            logprob += float(np.log(p[nxt] + 1e-12))
            min_p = min(min_p, float(p[nxt]))
        text = self.tok.decode(ids[1:], skip_special_tokens=True)
        n = max(1, len(ids) - 1)
        return {"latex": clean(text), "confidence": float(np.exp(logprob / n)), "min_token_p": round(min_p, 3)}


def clean(tex: str) -> str:
    t = tex.strip()
    t = re.sub(r"\s+", " ", t)
    return t


async def download(progress) -> dict:
    """Fetch the model files (≈120 MB) from Hugging Face with real byte progress."""
    import httpx

    d = model_dir()
    d.mkdir(parents=True, exist_ok=True)
    total_done = 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=15), follow_redirects=True) as c:
        for i, f in enumerate(FILES):
            tmp = d / (f + ".part")
            async with c.stream("GET", SOURCE + f) as r:
                r.raise_for_status()
                size = int(r.headers.get("content-length") or 0)
                got = 0
                with open(tmp, "wb") as fh:
                    async for chunk in r.aiter_bytes(1 << 20):
                        fh.write(chunk)
                        got += len(chunk)
                        if size > 5_000_000:
                            progress(0, f"Lade {f} herunter", step=got // 1_000_000, steps=max(1, size // 1_000_000))
            tmp.replace(d / f)
            total_done += got
    FormulaRecognizer._instance = None
    return {"installed": available(), "bytes": total_done}
