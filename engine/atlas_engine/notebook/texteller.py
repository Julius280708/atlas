"""TexTeller 3.0 — dedicated formula recogniser (Apache-2.0, OleehyO/TexTeller).

ViT encoder + TrOCR-style decoder trained on 80M image–formula pairs including
handwriting. Run locally with onnxruntime (no PyTorch, no network once installed).

Model: https://huggingface.co/OleehyO/TexTeller, revision 7b96df06b9d81cdb129c3bef68b7250bc3e2b0ea
(ONNX export: encoder_model.onnx 344 MB + decoder_model_merged.onnx 909 MB).

Memory: ≈1.3 GB resident while loaded. It is loaded on first use and unloaded after
UNLOAD_AFTER_S idle seconds, so it never sits next to the 6 GB vision model longer
than needed on a 16 GB Mac.

Preprocessing mirrors texteller/utils/image.py (trim border by corner colour,
grayscale, bicubic resize to short side 447 / long side ≤ 448, normalise with
mean 0.9545467 / std 0.15394445, zero-pad to 448×448 at bottom/right). Decoding is
greedy, like the reference `img2latex(num_beams=1)`.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops

MODEL_NAME = "texteller-3.0"
REVISION = "7b96df06b9d81cdb129c3bef68b7250bc3e2b0ea"
SOURCE = f"https://huggingface.co/OleehyO/TexTeller/resolve/{REVISION}/"
FILES = ["config.json", "generation_config.json", "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json",
         "added_tokens.json", "vocab.json", "merges.txt", "encoder_model.onnx", "decoder_model_merged.onnx"]
SIZE_MB = 1260
LICENSE = "Apache-2.0"

FIXED = 448
MEAN, STD = 0.9545467, 0.15394445
MAX_TOKENS = 1024
UNLOAD_AFTER_S = 300
LAYERS, HEADS, HEAD_DIM = 12, 16, 64


def model_dir() -> Path:
    return Path.home() / "Library" / "Application Support" / "ATLAS" / "models" / MODEL_NAME


def available() -> bool:
    d = model_dir()
    return all((d / f).exists() and (d / f).stat().st_size > 0 for f in FILES)


def trim_white_border(img: Image.Image) -> Image.Image:
    """Crop to the content: background = most common corner colour, tolerance 15 (as in TexTeller)."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    corners = [rgb.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    bg = Image.new("RGB", rgb.size, Counter(corners).most_common(1)[0][0])
    diff = ImageChops.difference(rgb, bg).convert("L").point(lambda v: 255 if v > 15 else 0)
    box = diff.getbbox()
    return rgb.crop(box) if box else rgb


def preprocess(img: Image.Image) -> np.ndarray:
    g = trim_white_border(img).convert("L")
    w, h = g.size
    short, long_ = min(w, h), max(w, h)
    # torchvision Resize(size=447, max_size=448): short side → 447 unless the long side would exceed 448
    ns, nl = FIXED - 1, int((FIXED - 1) * long_ / short)
    if nl > FIXED:
        nl, ns = FIXED, int(FIXED * short / long_)
    nw, nh = (nl, ns) if w >= h else (ns, nl)
    g = g.resize((max(1, nw), max(1, nh)), Image.BICUBIC)
    arr = (np.asarray(g, dtype=np.float32) / 255.0 - MEAN) / STD
    out = np.zeros((FIXED, FIXED), dtype=np.float32)          # padding value 0 after normalisation
    out[: arr.shape[0], : arr.shape[1]] = arr
    return out[None, None]


class TexTeller:
    _instance: "TexTeller | None" = None
    _lock = threading.Lock()
    _last_used = 0.0

    def __init__(self, path: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4              # leave cores for the UI and the rest of the Mac
        opts.enable_mem_pattern = False
        prov = ["CPUExecutionProvider"]
        self.enc = ort.InferenceSession(str(path / "encoder_model.onnx"), opts, providers=prov)
        self.dec = ort.InferenceSession(str(path / "decoder_model_merged.onnx"), opts, providers=prov)
        self.tok = Tokenizer.from_file(str(path / "tokenizer.json"))
        gen = json.loads((path / "generation_config.json").read_text())
        cfg = json.loads((path / "config.json").read_text())
        self.eos = gen.get("eos_token_id", 2)
        # Hugging Face generate() for this VisionEncoderDecoder falls back to the BOS token (0) because neither the
        # top-level config nor generation_config sets decoder_start_token_id. The decoder sub-config's value (2) is
        # NOT used by the reference — starting with 2 garbles the first tokens ("overline{t}}" for "t\in\mathbb{K}").
        top = cfg.get("decoder_start_token_id")
        self.start = top if top is not None else gen.get("decoder_start_token_id", gen.get("bos_token_id", 0))
        self.dec_inputs = {i.name for i in self.dec.get_inputs()}

    # -- lifecycle ---------------------------------------------------------------------------------
    @classmethod
    def get(cls) -> "TexTeller | None":
        if not available():
            return None
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls(model_dir())
            cls._last_used = time.time()
            return cls._instance

    @classmethod
    def loaded(cls) -> bool:
        return cls._instance is not None

    @classmethod
    def unload(cls) -> None:
        with cls._lock:
            cls._instance = None
        import gc
        gc.collect()

    @classmethod
    def unload_if_idle(cls) -> bool:
        if cls._instance is not None and time.time() - cls._last_used > UNLOAD_AFTER_S:
            cls.unload()
            return True
        return False

    # -- inference ---------------------------------------------------------------------------------
    def recognize(self, image: Image.Image | Path, max_tokens: int = MAX_TOKENS) -> dict:
        img = Image.open(image) if isinstance(image, (str, Path)) else image
        t0 = time.time()
        hidden = self.enc.run(None, {"pixel_values": preprocess(img)})[0]
        past = {}
        for l in range(LAYERS):
            for kind in ("decoder", "encoder"):
                for kv in ("key", "value"):
                    past[f"past_key_values.{l}.{kind}.{kv}"] = np.zeros((1, HEADS, 0, HEAD_DIM), dtype=np.float32)
        ids, probs = [self.start], []
        out_names = [o.name for o in self.dec.get_outputs()]
        for step in range(max_tokens):
            feed = {"input_ids": np.array([[ids[-1]]], dtype=np.int64), "encoder_hidden_states": hidden, **past}
            if "use_cache_branch" in self.dec_inputs:
                feed["use_cache_branch"] = np.array([step > 0])
            outs = dict(zip(out_names, self.dec.run(None, feed)))
            logits = outs["logits"][0, -1]
            logits = logits - logits.max()
            p = np.exp(logits)
            p /= p.sum()
            nxt = int(p.argmax())
            for l in range(LAYERS):
                past[f"past_key_values.{l}.decoder.key"] = outs[f"present.{l}.decoder.key"]
                past[f"past_key_values.{l}.decoder.value"] = outs[f"present.{l}.decoder.value"]
                if step == 0:      # encoder cross-attention keys/values are computed once
                    past[f"past_key_values.{l}.encoder.key"] = outs[f"present.{l}.encoder.key"]
                    past[f"past_key_values.{l}.encoder.value"] = outs[f"present.{l}.encoder.value"]
            if nxt == self.eos:
                break
            ids.append(nxt)
            probs.append(float(p[nxt]))
        text = self.tok.decode(ids[1:], skip_special_tokens=True)
        TexTeller._last_used = time.time()
        conf = float(np.exp(np.mean(np.log(np.array(probs) + 1e-12)))) if probs else 0.0
        return {"latex": clean(text), "confidence": round(conf, 4), "min_token_p": round(min(probs), 3) if probs else 0.0,
                "tokens": len(probs), "truncated": len(probs) >= max_tokens, "seconds": round(time.time() - t0, 2)}


def clean(tex: str) -> str:
    """Normalise TexTeller output for direct use in a LaTeX document (Overleaf)."""
    t = tex.strip()
    t = re.sub(r"^\\\[\s*|\s*\\\]$", "", t)           # outer display delimiters
    t = re.sub(r"^\$\$?\s*|\s*\$\$?$", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


async def idle_unloader() -> None:
    """Background task in the engine: free TexTeller's memory when it has not been used for a while."""
    while True:
        await asyncio.sleep(60)
        TexTeller.unload_if_idle()


async def download(progress) -> dict:
    """Fetch the pinned revision (≈1.26 GB) with real byte progress; resumable via .part files."""
    import httpx

    d = model_dir()
    d.mkdir(parents=True, exist_ok=True)
    total = 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(900, connect=20), follow_redirects=True) as c:
        for f in FILES:
            if (d / f).exists() and (d / f).stat().st_size > 0:
                continue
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
            total += got
    TexTeller.unload()
    (d / "SOURCE.json").write_text(json.dumps({"model": "OleehyO/TexTeller", "version": "3.0", "revision": REVISION,
                                               "license": LICENSE, "files": FILES}, indent=1))
    return {"installed": available(), "bytes": total}
