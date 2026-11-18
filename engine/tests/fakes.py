"""A deterministic stand-in for the local model, keyed on the requested JSON schema."""
from __future__ import annotations

import json

from atlas_engine.llm import LLM


def _fill(schema: dict, hint: str = "x"):
    t = schema.get("type")
    if "enum" in schema:
        return schema["enum"][0]
    if t == "object":
        return {k: _fill(v, k) for k, v in schema.get("properties", {}).items()}
    if t == "array":
        n = max(schema.get("minItems", 2), 2)
        n = min(n, schema.get("maxItems", n))
        return [_fill(schema["items"], f"{hint}{i}") for i in range(n)]
    if t == "number":
        return 0.8
    if t == "integer":
        return 1
    if t == "boolean":
        return True
    return f"{hint} text"


class FakeLLM(LLM):
    def __init__(self, db, responses: dict | None = None):
        super().__init__(db, base_url="http://127.0.0.1:9")
        self.responses = responses or {}
        self.calls: list[dict] = []

    def _default_model(self, role):
        return "fake-model"

    async def chat(self, role, messages, *, schema=None, images=None, options=None, timeout=600, priority="normal"):
        self.calls.append({"role": role, "messages": messages, "schema": schema, "images": images})
        for key, val in self.responses.items():
            if key in messages[-1]["content"] or (schema and key in json.dumps(schema)):
                return json.dumps(val(messages) if callable(val) else val) if not isinstance(val, str) else val
        if schema:
            return json.dumps(_fill(schema))
        return "A fake answer with $E=mc^2$."

    async def stream(self, role, messages, *, options=None):
        self.calls.append({"role": role, "messages": messages, "stream": True})
        for piece in ["Fake ", "streamed ", "answer."]:
            yield piece

    async def embed(self, texts, batch=16):
        import hashlib
        out = []
        for t in texts:
            h = hashlib.sha256(t.lower().encode()).digest()
            # bag-of-words-ish vector so similar texts are close
            v = [0.0] * 64
            for w in t.lower().split():
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0
            out.append(v)
        return out, "fake-embed"
