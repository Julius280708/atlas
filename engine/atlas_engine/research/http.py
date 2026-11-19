"""Shared HTTP for research connectors: polite headers, per-host rate limit, disk cache.

Requests contain only search terms. No user identity is sent (generic User-Agent).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from ..config import get_paths

UA = "ATLAS/0.1 (personal learning application; +https://github.com/) httpx"
BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"

_last_hit: dict[str, float] = {}
_host_locks: dict[str, asyncio.Lock] = {}
MIN_INTERVAL = {
    "export.arxiv.org": 3.0,
    "html.duckduckgo.com": 1.5,
    "lite.duckduckgo.com": 1.5,
    "www.youtube.com": 0.5,
    "openlibrary.org": 0.3,
}


class FetchError(RuntimeError):
    def __init__(self, url: str, status: int | None, msg: str):
        super().__init__(f"{msg} ({status}) for {url}")
        self.url = url
        self.status = status


def _cache_path(key: str) -> Path:
    d = get_paths().cache / "http"
    d.mkdir(parents=True, exist_ok=True)
    return d / (hashlib.sha256(key.encode()).hexdigest()[:32] + ".json")


def blocked(host: str) -> bool:
    """Test hook for outage simulation: ATLAS_BLOCK_HOSTS="host1,host2" or "*" (never set in normal use)."""
    import os
    spec = os.environ.get("ATLAS_BLOCK_HOSTS", "").strip()
    if not spec:
        return False
    hosts = {h.strip() for h in spec.split(",") if h.strip()}
    return "*" in hosts or host in hosts or host.split(":")[0] in hosts


async def _throttle(host: str) -> None:
    lock = _host_locks.setdefault(host, asyncio.Lock())
    async with lock:
        gap = MIN_INTERVAL.get(host, 0.15)
        wait = _last_hit.get(host, 0) + gap - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        _last_hit[host] = time.monotonic()


async def fetch(url: str, params: dict | None = None, *, ttl: float = 86400, browser: bool = False,
                headers: dict | None = None, timeout: float = 25, method: str = "GET", data: dict | None = None,
                json_body: dict | None = None) -> dict:
    """Return {"status", "url", "text", "headers", "fetched_at"} — cached on disk for `ttl` seconds."""
    full = url + ("?" + urlencode(params, doseq=True) if params else "")
    if json_body is not None:
        method = "POST"
    key = f"{method} {full} {json.dumps(data or json_body, sort_keys=True) if (data or json_body) else ''}"
    if blocked(urlparse(full).netloc):
        raise FetchError(full, None, "network error: simulated outage (ATLAS_BLOCK_HOSTS)")
    cp = _cache_path(key)
    if ttl > 0 and cp.exists() and time.time() - cp.stat().st_mtime < ttl:
        try:
            return json.loads(cp.read_text())
        except ValueError:
            pass
    host = urlparse(full).netloc
    await _throttle(host)
    h = {"User-Agent": BROWSER_UA if browser else UA, "Accept-Language": "en,de;q=0.8"}
    if headers:
        h.update(headers)
    last_exc: Exception | None = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers=h) as c:
                # hard total deadline: httpx's timeout is per operation, so a server that trickles bytes could keep a
                # request open forever (observed: a research job hung 30 minutes while reading BSB records)
                if json_body is not None:
                    req = c.post(full, json=json_body)
                else:
                    req = c.post(full, data=data) if method == "POST" else c.get(full)
                r = await asyncio.wait_for(req, timeout=timeout * 2 + 10)
            if r.status_code in (429, 503) and attempt < 2:
                await asyncio.sleep(2 * (attempt + 1))
                continue
            out = {"status": r.status_code, "url": str(r.url), "text": r.text,
                   "headers": {k.lower(): v for k, v in r.headers.items() if k.lower() in ("content-type", "last-modified")},
                   "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            if ttl > 0 and r.status_code < 400:
                cp.write_text(json.dumps(out))
            return out
        except (httpx.TransportError, httpx.TimeoutException, asyncio.TimeoutError) as e:
            last_exc = e
            await asyncio.sleep(1 + attempt)
    raise FetchError(full, None, f"network error: {type(last_exc).__name__}")


async def fetch_json(url: str, params: dict | None = None, **kw) -> Any:
    r = await fetch(url, params, **kw)
    if r["status"] >= 400:
        raise FetchError(r["url"], r["status"], "HTTP error")
    return json.loads(r["text"])


async def head_ok(url: str, timeout: float = 12) -> tuple[bool, int | None, str]:
    """Check that a URL resolves. Some servers reject HEAD, so fall back to a small GET."""
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={"User-Agent": BROWSER_UA}) as c:
            r = await c.head(url)
            if r.status_code in (403, 405, 400, 404) or r.status_code >= 500:
                r = await c.get(url, headers={"Range": "bytes=0-2048"})
            return r.status_code < 400, r.status_code, str(r.url)
    except (httpx.TransportError, httpx.TimeoutException) as e:
        return False, None, type(e).__name__


async def online() -> bool:
    try:
        async with httpx.AsyncClient(timeout=4) as c:
            r = await c.head("https://en.wikipedia.org/")
        return r.status_code < 500
    except Exception:
        return False
