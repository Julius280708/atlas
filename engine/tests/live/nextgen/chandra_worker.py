"""Chandra OCR 2 worker process (runs in the isolated MLX venv ~/ATLAS-Dev/venv-mlx, started by models.py).

One process = one model in memory. When the process ends, the operating system takes back every byte, so "unload"
is exact. Protocol: one JSON object per line on stdin, one per line on stdout.
    {"cmd": "read", "image": "/abs/page.png", "max_side": 2000, "max_tokens": 4096}
        → {"ok": true, "text": "<html blocks>", "seconds": 41.2, "tokens": 1315, "peak_gb": 6.9, "size": [w, h]}
    {"cmd": "quit"} → process exits
The model is loaded on the first read (load only when needed). Model path: $CHANDRA_MODEL (own MLX conversion).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time

PROMPT = "Convert this image to markdown."          # the prompt on the Chandra OCR 2 model card (as in Phase 2)


def main() -> None:
    import mlx.core as mx
    limit = float(os.environ.get("CHANDRA_MEM_LIMIT_GB", "9"))
    mx.set_memory_limit(int(limit * 2**30))           # MLX allocations above this fail instead of swapping the Mac
    mx.set_cache_limit(int(1 * 2**30))
    model = processor = config = None
    out = sys.stdout
    sys.stdout = sys.stderr                           # library prints must not corrupt the protocol
    for line in sys.stdin:
        req = json.loads(line)
        if req.get("cmd") == "quit":
            break
        try:
            from PIL import Image
            if model is None:
                from mlx_vlm import load
                from mlx_vlm.utils import load_config
                t0 = time.time()
                model, processor = load(os.environ["CHANDRA_MODEL"])
                config = load_config(os.environ["CHANDRA_MODEL"])
                print(json.dumps({"event": "loaded", "seconds": round(time.time() - t0, 1),
                                  "active_gb": round(mx.get_active_memory() / 2**30, 2)}), file=out, flush=True)
            from mlx_vlm import generate
            from mlx_vlm.prompt_utils import apply_chat_template
            im = Image.open(req["image"]).convert("RGB")
            ms = int(req.get("max_side", 2000))
            if max(im.size) > ms:
                s = ms / max(im.size)
                im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
            with tempfile.NamedTemporaryFile(suffix=".png") as f:
                im.save(f.name)
                prompt = apply_chat_template(processor, config, PROMPT, num_images=1)
                mx.reset_peak_memory()
                t0 = time.time()
                r = generate(model, processor, prompt, image=[f.name], max_tokens=int(req.get("max_tokens", 4096)),
                             temperature=0.0, verbose=False)
            res = {"ok": True, "text": (r.text if hasattr(r, "text") else str(r)).strip(),
                   "seconds": round(time.time() - t0, 2), "tokens": getattr(r, "generation_tokens", None),
                   "peak_gb": round(mx.get_peak_memory() / 2**30, 2), "size": list(im.size)}
            mx.clear_cache()
        except Exception as e:                        # noqa: BLE001 — reported to the manager, which decides
            res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        print(json.dumps(res, ensure_ascii=False), file=out, flush=True)


if __name__ == "__main__":
    main()
