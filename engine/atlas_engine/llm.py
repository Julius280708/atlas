"""Local inference through Ollama.

Four independent roles (tutor, research, evaluator, document) plus vision and
embedding. Each role has its own model, temperature, context size and
thinking switch, stored in settings and editable from the app.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import subprocess
from dataclasses import asdict, dataclass, field
from typing import Any, AsyncIterator

import httpx

from .config import OLLAMA_URL

ROLES = ("tutor", "research", "evaluator", "document", "vision", "embedding")

PREFERRED_CHAT = ["qwen3.5:9b", "gemma4:12b", "qwen3.5:4b", "qwen2.5:latest", "qwen2.5:7b", "llama3.1:latest", "gemma3:4b"]
PREFERRED_VISION = ["qwen3.5:9b", "qwen3-vl:8b-instruct", "gemma4:e4b", "qwen3-vl:4b", "gemma3:4b"]
# dedicated handwriting reader (handwriting studio V2); falls back to the vision role model when not installed
PREFERRED_HANDWRITING = ["qwen3-vl:8b-instruct"]
PREFERRED_EMBED = ["qwen3-embedding:0.6b", "embeddinggemma:300m", "bge-m3:latest", "nomic-embed-text:latest"]

# Models users can download from Settings. Sizes are the Ollama Q4 download sizes.
CATALOG = [
    {"name": "qwen3.5:9b", "size_gb": 6.6, "kind": "chat+vision", "ram_gb": 9,
     "note": "Recommended for 16 GB Macs. Strong reasoning, German and English, image input, reliable JSON."},
    {"name": "qwen3.5:4b", "size_gb": 3.3, "kind": "chat+vision", "ram_gb": 5,
     "note": "Faster and lighter; noticeably weaker on long derivations."},
    {"name": "gemma4:12b", "size_gb": 7.7, "kind": "chat+vision", "ram_gb": 11,
     "note": "Excellent explanations; tight on 16 GB with other apps open."},
    {"name": "gemma4:e4b", "size_gb": 6.6, "kind": "chat+vision", "ram_gb": 7,
     "note": "Efficient multimodal Gemma variant."},
    {"name": "qwen3-vl:8b-instruct", "size_gb": 6.2, "kind": "vision", "ram_gb": 8,
     "note": "Handwriting reader: most accurate on handwritten notes (measured: text CER 0.16 vs 0.24). The plain "
             "qwen3-vl:8b tag is the thinking variant and ignores think=false."},
    {"name": "deepseek-r1:8b", "size_gb": 5.2, "kind": "chat", "ram_gb": 7,
     "note": "Reasoning-focused; slow (long thinking traces)."},
    {"name": "qwen3-embedding:0.6b", "size_gb": 0.6, "kind": "embedding", "ram_gb": 1,
     "note": "Multilingual embeddings for note retrieval (recommended)."},
    {"name": "embeddinggemma:300m", "size_gb": 0.6, "kind": "embedding", "ram_gb": 1,
     "note": "Alternative multilingual embedding model."},
]


@dataclass
class RoleConfig:
    model: str
    temperature: float = 0.4
    num_ctx: int = 8192
    think: bool = False
    keep_alive: str = "10m"


DEFAULT_ROLE_PARAMS: dict[str, dict] = {
    "tutor": {"temperature": 0.5, "num_ctx": 8192, "think": False},
    "research": {"temperature": 0.2, "num_ctx": 16384, "think": False},
    "evaluator": {"temperature": 0.1, "num_ctx": 8192, "think": False},
    "document": {"temperature": 0.1, "num_ctx": 8192, "think": False},
    "vision": {"temperature": 0.0, "num_ctx": 8192, "think": False},
    # the embedding model is used in short bursts (indexing, Discover, organisation); keeping it loaded 10 minutes next
    # to the 6.6 GB main model pushed a 16 GB Mac into swap (measured: main runner partly swapped out, one research
    # evaluation step took 90 min). Reloading it costs ~2 s.
    "embedding": {"temperature": 0.0, "num_ctx": 2048, "think": False, "keep_alive": "1m"},
}


class LLMError(RuntimeError):
    pass


class OllamaUnavailable(LLMError):
    pass


class ModelStalled(LLMError):
    pass


FIRST_TOKEN_S = 240     # cold model load (~10 s) + prompt processing of a long context
STALL_S = 90            # gap between tokens that means the runner has hung


def _pick(installed: list[str], preferred: list[str]) -> str | None:
    norm = {n: n for n in installed}
    for p in preferred:
        if p in norm:
            return p
        if ":" not in p and f"{p}:latest" in norm:
            return f"{p}:latest"
    return None


class LLM:
    def __init__(self, db, base_url: str = OLLAMA_URL):
        self.db = db
        self.base_url = base_url
        self._active: dict[str, int] = {}
        self.stalls = 0
        # Ollama serves one request at a time on this hardware. Interactive work
        # (tutor replies, grading the learner is waiting for) goes first;
        # low-priority background generation waits until nothing interactive is pending.
        self._interactive = 0
        self._idle = asyncio.Event()
        self._idle.set()

    # -- configuration -------------------------------------------------------
    def role_config(self, role: str) -> RoleConfig:
        saved = self.db.get_setting(f"role.{role}") or {}
        params = {**DEFAULT_ROLE_PARAMS[role], **saved}
        if not params.get("model"):
            params["model"] = self._default_model(role)
        return RoleConfig(**{k: v for k, v in params.items() if k in RoleConfig.__dataclass_fields__})

    def set_role_config(self, role: str, **kw) -> RoleConfig:
        if role not in ROLES:
            raise ValueError(role)
        saved = self.db.get_setting(f"role.{role}") or {}
        saved.update({k: v for k, v in kw.items() if k in RoleConfig.__dataclass_fields__ and v is not None})
        self.db.set_setting(f"role.{role}", saved)
        return self.role_config(role)

    def all_roles(self) -> dict[str, dict]:
        out = {}
        for r in ROLES:
            d = asdict(self.role_config(r))
            d["effective_ctx"] = self.effective_ctx(d["model"]) if r != "embedding" else d["num_ctx"]
            out[r] = d
        return out

    def _default_model(self, role: str) -> str:
        installed = self._installed_cache()
        if role == "embedding":
            return _pick(installed, PREFERRED_EMBED) or PREFERRED_EMBED[0]
        if role == "vision":
            return _pick(installed, PREFERRED_VISION) or PREFERRED_VISION[0]
        return _pick(installed, PREFERRED_CHAT) or PREFERRED_CHAT[0]

    def handwriting_model(self) -> str | None:
        """The dedicated handwriting reader if installed (setting hw.reader_model overrides), else None."""
        saved = (self.db.get_setting("hw.reader_model") or "") if hasattr(self.db, "get_setting") else ""
        installed = self._installed_cache()
        if saved and saved in installed:
            return saved
        return _pick(installed, PREFERRED_HANDWRITING)

    def _installed_cache(self) -> list[str]:
        import time
        cached = getattr(self, "_tags_cache", None)
        if cached and time.time() - cached[0] < 30:
            return cached[1]
        try:
            r = httpx.get(f"{self.base_url}/api/tags", timeout=3)
            names = [m["name"] for m in r.json().get("models", [])]
        except Exception:
            names = []
        self._tags_cache = (time.time(), names)
        return names

    # -- status & management ----------------------------------------------------
    async def status(self) -> dict:
        out: dict[str, Any] = {"ollama": False, "models": [], "loaded": [], "hardware": hardware_info()}
        try:
            async with httpx.AsyncClient(timeout=4) as c:
                v = await c.get(f"{self.base_url}/api/version")
                out["ollama"] = True
                out["ollama_version"] = v.json().get("version")
                tags = (await c.get(f"{self.base_url}/api/tags")).json().get("models", [])
                ps = (await c.get(f"{self.base_url}/api/ps")).json().get("models", [])
        except Exception as e:
            out["error"] = f"Ollama ist unter {self.base_url} nicht erreichbar ({type(e).__name__})."
            return out
        out["models"] = [
            {
                "name": m["name"],
                "size": m.get("size"),
                "family": m.get("details", {}).get("family"),
                "parameters": m.get("details", {}).get("parameter_size"),
                "quantization": m.get("details", {}).get("quantization_level"),
                "modified_at": m.get("modified_at"),
            }
            for m in tags
        ]
        out["loaded"] = [
            {"name": m["name"], "size_vram": m.get("size_vram"), "size": m.get("size"),
             "expires_at": m.get("expires_at"), "context_length": m.get("context_length")}
            for m in ps
        ]
        out["active_requests"] = dict(self._active)
        out["roles"] = self.all_roles()
        out["catalog"] = CATALOG
        return out

    async def pull(self, name: str) -> AsyncIterator[dict]:
        async with httpx.AsyncClient(timeout=None) as c:
            async with c.stream("POST", f"{self.base_url}/api/pull", json={"model": name, "stream": True}) as r:
                async for line in r.aiter_lines():
                    if line.strip():
                        yield json.loads(line)

    async def delete_model(self, name: str) -> None:
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.request("DELETE", f"{self.base_url}/api/delete", json={"model": name})
            r.raise_for_status()

    async def load(self, model: str) -> None:
        async with httpx.AsyncClient(timeout=300) as c:
            await c.post(f"{self.base_url}/api/generate", json={"model": model, "keep_alive": "10m"})

    async def unload(self, model: str) -> None:
        async with httpx.AsyncClient(timeout=30) as c:
            await c.post(f"{self.base_url}/api/generate", json={"model": model, "keep_alive": 0})

    # -- inference -------------------------------------------------------------
    def effective_ctx(self, model: str) -> int:
        """One context size per model. Ollama restarts the runner (a multi-second reload of a 6 GB model)
        whenever num_ctx changes between requests, so all roles sharing a model use the largest of their
        configured sizes (measured cost on this Mac: ≈0.3 GB more GPU memory at 16k than at 8k)."""
        sizes = [self.role_config(r).num_ctx for r in ROLES if r != "embedding" and self.role_config(r).model == model]
        return max(sizes) if sizes else 8192

    def _options(self, cfg: RoleConfig, extra: dict | None = None) -> dict:
        opts = {"temperature": cfg.temperature}
        if extra:
            opts.update({k: v for k, v in extra.items() if k != "num_ctx"})
        opts["num_ctx"] = self.effective_ctx(cfg.model)
        return opts

    async def chat(
        self,
        role: str,
        messages: list[dict],
        *,
        schema: dict | None = None,
        images: list[str] | None = None,
        options: dict | None = None,
        timeout: float = 600,
        priority: str = "normal",
    ) -> str:
        if priority == "low":
            await self._idle.wait()
        else:
            self._enter_interactive()
        try:
            return await self._chat(role, messages, schema=schema, images=images, options=options, timeout=timeout)
        finally:
            if priority != "low":
                self._leave_interactive()

    def _enter_interactive(self) -> None:
        self._interactive += 1
        self._idle.clear()

    def _leave_interactive(self) -> None:
        self._interactive = max(0, self._interactive - 1)
        if self._interactive == 0:
            self._idle.set()

    async def chat_detailed(self, role: str, messages: list[dict], *, options: dict | None = None, timeout: float = 900,
                            top_logprobs: int = 4, model: str | None = None) -> dict:
        """Like chat(), but returns {"text", "tokens"} where tokens are (token, probability, [(alternative, p), ...]).
        Images go on the messages themselves ("images": [b64, ...]), so earlier example turns can carry their own
        image (used for personal handwriting examples). Used by the handwriting reader for per-word confidence."""
        self._enter_interactive()
        try:
            cfg = self.role_config(role)
            opts = self._options(cfg, options)
            if model and model != cfg.model:
                # another model than the role's (handwriting: a dedicated reader) — its own context size
                opts["num_ctx"] = int((options or {}).get("num_ctx") or 8192)
            opts.setdefault("num_predict", 3072)
            body: dict[str, Any] = {"model": model or cfg.model, "messages": messages, "stream": True, "options": opts,
                                    "keep_alive": cfg.keep_alive, "think": cfg.think,
                                    "logprobs": True, "top_logprobs": top_logprobs}
            self._active[role] = self._active.get(role, 0) + 1
            try:
                for attempt in range(2):
                    collect: dict = {"tokens": []}
                    try:
                        text = await self._stream_collect(body, timeout, collect)
                        return {"text": text, "tokens": collect["tokens"]}
                    except ModelStalled:
                        self.stalls += 1
                raise LLMError("Das lokale Modell hat zweimal nicht mehr geantwortet. Ollama muss eventuell neu gestartet werden.")
            finally:
                self._active[role] -= 1
        finally:
            self._leave_interactive()

    async def _chat(self, role, messages, *, schema, images, options, timeout) -> str:
        """Non-streaming API for callers, implemented with streaming so stalls are detectable:
        no first token within FIRST_TOKEN_S (model load + prompt) or no token for STALL_S → retry once, then error."""
        cfg = self.role_config(role)
        opts = self._options(cfg, options)
        opts.setdefault("num_predict", 4096 if schema is not None else 3072)   # a looping model cannot run forever
        body: dict[str, Any] = {
            "model": cfg.model,
            "messages": _attach_images(messages, images),
            "stream": True,
            "options": opts,
            "keep_alive": cfg.keep_alive,
            "think": cfg.think,
        }
        if schema is not None:
            body["format"] = schema
        self._active[role] = self._active.get(role, 0) + 1
        try:
            last_exc: Exception | None = None
            for attempt in range(2):
                try:
                    return await self._stream_collect(body, timeout)
                except ModelStalled as e:
                    last_exc = e
                    self.stalls += 1
                    continue
            raise LLMError(f"Das lokale Modell hat zweimal nicht mehr geantwortet ({last_exc}). Ollama muss eventuell neu gestartet werden "
                           "(quit and reopen the Ollama app, or restart `ollama serve`).")
        finally:
            self._active[role] -= 1

    async def _stream_collect(self, body: dict, timeout: float, collect: dict | None = None) -> str:
        parts: list[str] = []
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=5, read=FIRST_TOKEN_S)) as c:
            try:
                async with c.stream("POST", f"{self.base_url}/api/chat", json=body) as r:
                    if r.status_code == 400 and "think" in (await r.aread()).decode(errors="ignore"):
                        body = {k: v for k, v in body.items() if k != "think"}
                        return await self._stream_collect(body, timeout, collect)
                    if r.status_code == 404:
                        raise LLMError(f"Das Modell '{body['model']}' ist nicht installiert. Lade es unter Einstellungen → Lokale KI herunter.")
                    if r.status_code >= 400:
                        raise LLMError(f"Ollama error {r.status_code}: {(await r.aread())[:300]!r}")
                    it = r.aiter_lines().__aiter__()
                    first = True
                    while True:
                        try:
                            line = await asyncio.wait_for(it.__anext__(), FIRST_TOKEN_S if first else STALL_S)
                        except StopAsyncIteration:
                            break
                        except asyncio.TimeoutError as e:
                            raise ModelStalled("no output for %ds" % (FIRST_TOKEN_S if first else STALL_S)) from e
                        if not line.strip():
                            continue
                        d = json.loads(line)
                        if d.get("error"):
                            raise LLMError(d["error"])
                        msg = d.get("message", {})
                        piece = msg.get("content", "")
                        if piece or msg.get("thinking"):
                            first = False        # reasoning tokens are progress too
                        if piece:
                            parts.append(piece)
                        if collect is not None:
                            for lp in d.get("logprobs") or []:
                                collect["tokens"].append((lp.get("token", ""), math.exp(lp.get("logprob", 0.0)),
                                                          [(a.get("token", ""), math.exp(a.get("logprob", -99.0)))
                                                           for a in lp.get("top_logprobs") or []]))
                        if d.get("done"):
                            break
            except httpx.ConnectError as e:
                raise OllamaUnavailable("Ollama läuft nicht. Starte es mit `ollama serve` oder öffne die Ollama-App.") from e
            except httpx.ReadTimeout as e:
                raise ModelStalled("no response") from e
        return "".join(parts)

    async def chat_json(self, role: str, messages: list[dict], schema: dict, *, images=None, retries: int = 2, options=None,
                        priority: str = "normal") -> Any:
        last_err: Exception | None = None
        for attempt in range(retries + 1):
            raw = await self.chat(role, messages, schema=schema, images=images, options=options, priority=priority)
            try:
                out = conform(parse_json(raw), schema)
            except ValueError as e:
                last_err = e
            else:
                # the model occasionally switches into Chinese mid-sentence ("…zwischen变化的 fields"); ask once
                # more instead of storing that, unless the request itself contains such script
                if attempt < retries and foreign_script(raw) and not any(foreign_script(str(m.get("content", ""))) for m in messages):
                    messages = messages + [
                        {"role": "assistant", "content": raw[:2000]},
                        {"role": "user", "content": "Deine Antwort enthält chinesische/japanische/koreanische Zeichen. Schreibe "
                                                    "dasselbe JSON-Objekt noch einmal, vollständig in der verlangten Sprache."}]
                    continue
                return out
                messages = messages + [
                    {"role": "assistant", "content": raw[:2000]},
                    {"role": "user", "content": f"That was not valid JSON for the schema ({e}). Reply with only the corrected "
                                                "JSON object."},
                ]
        raise LLMError(f"Das lokale Modell hat nach {retries + 1} Versuchen keine Antwort im erwarteten Format geliefert ({last_err})")

    async def stream(self, role: str, messages: list[dict], *, options=None) -> AsyncIterator[str]:
        cfg = self.role_config(role)
        body = {
            "model": cfg.model,
            "messages": messages,
            "stream": True,
            "options": {"num_predict": 4096, **self._options(cfg, options)},
            "keep_alive": cfg.keep_alive,
            "think": cfg.think,
        }
        self._active[role] = self._active.get(role, 0) + 1
        self._enter_interactive()
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=5, read=FIRST_TOKEN_S)) as c:
                try:
                    async with c.stream("POST", f"{self.base_url}/api/chat", json=body) as r:
                        if r.status_code == 404:
                            raise LLMError(f"Das Modell '{cfg.model}' ist nicht installiert. Lade es unter Einstellungen → Lokale KI herunter.")
                        if r.status_code >= 400:
                            raise LLMError(f"Ollama error {r.status_code}: {(await r.aread())[:300]!r}")
                        it = r.aiter_lines().__aiter__()
                        first = True
                        while True:
                            try:
                                line = await asyncio.wait_for(it.__anext__(), FIRST_TOKEN_S if first else STALL_S)
                            except StopAsyncIteration:
                                break
                            except asyncio.TimeoutError as e:
                                self.stalls += 1
                                raise LLMError("Das lokale Modell antwortet nicht mehr. Ollama muss eventuell neu gestartet werden.") from e
                            if not line.strip():
                                continue
                            d = json.loads(line)
                            if d.get("error"):
                                raise LLMError(d["error"])
                            msg = d.get("message", {})
                            piece = msg.get("content", "")
                            if piece or msg.get("thinking"):
                                first = False
                            if piece:
                                yield piece
                            if d.get("done"):
                                break
                except httpx.ConnectError as e:
                    raise OllamaUnavailable("Ollama läuft nicht. Starte es mit `ollama serve` oder öffne die Ollama-App.") from e
        finally:
            self._active[role] -= 1
            self._leave_interactive()

    async def embed(self, texts: list[str], batch: int = 16) -> tuple[list[list[float]], str]:
        cfg = self.role_config("embedding")
        out: list[list[float]] = []
        async with httpx.AsyncClient(timeout=300) as c:
            for i in range(0, len(texts), batch):
                try:
                    r = await c.post(
                        f"{self.base_url}/api/embed",
                        # the configured context (2048) and a 512-token batch — with Ollama's defaults (4096 / 2048) the
                        # 0.6B embedding model occupied 2.37 GB next to the 6.6 GB main model; measured 1.18 GB and no
                        # slower (16 chunks: 0.75 s) on the M1 Pro 16 GB (chunks are ≤ 900 characters)
                        json={"model": cfg.model, "input": texts[i : i + batch], "keep_alive": cfg.keep_alive,
                              "truncate": True, "options": {"num_ctx": cfg.num_ctx, "num_batch": 512}},
                    )
                except httpx.ConnectError as e:
                    raise OllamaUnavailable("Ollama läuft nicht.") from e
                if r.status_code == 404:
                    raise LLMError(f"Das Embedding-Modell '{cfg.model}' ist nicht installiert.")
                r.raise_for_status()
                out.extend(r.json()["embeddings"])
        return out, cfg.model


def _attach_images(messages: list[dict], images: list[str] | None) -> list[dict]:
    if not images:
        return messages
    msgs = [dict(m) for m in messages]
    for m in reversed(msgs):
        if m["role"] == "user":
            m["images"] = images
            break
    return msgs


_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.M)

# LaTeX commands whose first letter collides with a JSON escape (\n \t \r \b \f \u).
_LATEX_N = ("nabla", "neq", "nu", "not", "ni", "nonumber", "newline", "ne", "nexists", "ngeq", "nleq", "notin",
            "nolimits", "nmid", "nparallel", "nsubseteq", "natural", "neg", "nearrow", "nwarrow", "noindent")
_LATEX_T = ("theta", "tau", "text", "textbf", "textit", "times", "tilde", "to", "top", "triangle", "tfrac", "tan",
            "tanh", "therefore", "textrm", "texttt", "tag", "Theta")
_LATEX_R = ("rho", "rangle", "right", "rightarrow", "Rightarrow", "rceil", "rfloor", "rvert", "rVert", "rbrace", "Re", "rm")
_LATEX_U = ("underline", "uparrow", "upsilon", "underbrace", "unlhd", "uplus", "Uparrow")


def fix_latex_escapes(raw: str) -> str:
    """Repair JSON produced by a model that wrote LaTeX backslashes unescaped.

    Walks escape sequences left to right (so an escaped backslash is consumed as a unit) and
    doubles the backslash when the escape is really the start of a LaTeX command."""
    out = []
    i, n = 0, len(raw)
    in_str = False
    while i < n:
        ch = raw[i]
        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
            i += 1
            continue
        if ch == '"':
            in_str = False
            out.append(ch)
            i += 1
            continue
        if ch != "\\" or i + 1 >= n:
            out.append(ch)
            i += 1
            continue
        nxt = raw[i + 1]
        rest = raw[i + 1 : i + 16]
        word = re.match(r"[A-Za-z]+", rest)
        w = word.group(0) if word else ""
        latex = False
        if nxt in "bf" and len(w) >= 2:
            latex = True                       # \beta \frac \big \forall …
        elif nxt == "n" and w in _LATEX_N:
            latex = True
        elif nxt == "t" and w in _LATEX_T:
            latex = True
        elif nxt == "r" and w in _LATEX_R:
            latex = True
        elif nxt == "u" and not re.match(r"u[0-9a-fA-F]{4}", rest):
            latex = True
        elif nxt not in '"\\/bfnrtu':
            latex = True                       # invalid JSON escape such as \alpha, \sum, \(
        if latex:
            out.append("\\\\")
            i += 1
            continue
        out.append(ch + nxt)
        i += 2
    return "".join(out)


def _clean(obj: Any) -> Any:
    if isinstance(obj, str):
        s = obj
        if any(0xD800 <= ord(c) <= 0xDFFF for c in s):
            s = s.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        # over-escaped LaTeX: "\\rangle" → "\rangle" (a real line break "\\" is followed by space/newline)
        s = re.sub(r"\\\\(?=[A-Za-z])", r"\\", s)
        return s
    if isinstance(obj, list):
        return [_clean(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    return obj


def conform(obj: Any, schema: dict | None) -> Any:
    """Check the top-level shape of a model answer against the JSON schema (type, required keys, array/object
    types of required fields). A 1-element list wrapping a valid object is unwrapped. Raises ValueError.
    (A research plan once came back as a bare list and crashed later with an unreadable TypeError.)"""
    if not schema:
        return obj
    want = schema.get("type")
    if want == "object":
        if isinstance(obj, list) and len(obj) == 1 and isinstance(obj[0], dict):
            obj = obj[0]
        if not isinstance(obj, dict):
            raise ValueError(f"expected a JSON object, got {type(obj).__name__}")
        missing = [k for k in schema.get("required", []) if k not in obj]
        if missing:
            raise ValueError(f"missing required field(s): {', '.join(missing)}")
        for k, sub in (schema.get("properties") or {}).items():
            if k in obj and isinstance(sub, dict) and obj[k] is not None:
                t = sub.get("type")
                if t == "array" and not isinstance(obj[k], list):
                    if isinstance(obj[k], (str, dict)) and k in schema.get("required", []):
                        obj[k] = [obj[k]]          # a single value where a list was expected
                    else:
                        raise ValueError(f"field '{k}' should be a list")
                elif t == "object" and not isinstance(obj[k], dict):
                    raise ValueError(f"field '{k}' should be an object")
    elif want == "array" and not isinstance(obj, list):
        raise ValueError(f"expected a JSON list, got {type(obj).__name__}")
    return obj


_FOREIGN = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")


def foreign_script(text: str) -> bool:
    return bool(_FOREIGN.search(text or ""))


def parse_json(raw: str) -> Any:
    s = raw.strip()
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.S).strip()
    if s.startswith("```"):
        s = _FENCE.sub("", s).strip()
    s = fix_latex_escapes(s)
    try:
        return _clean(json.loads(s))
    except json.JSONDecodeError:
        pass
    # take the outermost {...} or [...]
    for open_c, close_c in (("{", "}"), ("[", "]")):
        a, b = s.find(open_c), s.rfind(close_c)
        if a != -1 and b > a:
            try:
                return _clean(json.loads(s[a : b + 1]))
            except json.JSONDecodeError:
                continue
    raise ValueError("no JSON object found")


def hardware_info() -> dict:
    def sysctl(name: str) -> str:
        try:
            return subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=2).stdout.strip()
        except Exception:
            return ""

    total = int(sysctl("hw.memsize") or 0)
    free_bytes = None
    try:
        # Same figure Activity Monitor's memory pressure is based on.
        mp = subprocess.run(["memory_pressure", "-Q"], capture_output=True, text=True, timeout=3).stdout
        m = re.search(r"free percentage:\s*(\d+)%", mp)
        if m and total:
            free_bytes = int(total * int(m.group(1)) / 100)
    except Exception:
        pass
    return {
        "chip": sysctl("machdep.cpu.brand_string"),
        "cores": int(sysctl("hw.ncpu") or 0),
        "memory_total": total,
        "memory_available": free_bytes,
        "metal": True if sysctl("hw.optional.arm64") == "1" else False,
    }
