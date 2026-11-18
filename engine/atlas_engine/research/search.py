"""Key-free web search with engine rotation.

DuckDuckGo's HTML endpoint is primary (it honours `site:`); Brave Search's
HTML results are the fallback. Both throttle automated use, so: generous
per-host spacing, bot-challenge detection with a cooldown, and a one-week
result cache. Results are only candidate URLs — every one is fetched and
checked before it is shown to the learner.
"""
from __future__ import annotations

import html as htmllib
import re
import time
from urllib.parse import parse_qs, unquote, urlparse

from .http import FetchError, fetch

_cooldown: dict[str, float] = {}
COOLDOWN_S = 600


def _strip(s: str) -> str:
    return htmllib.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def _parse_ddg(text: str) -> list[dict]:
    out = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)', text, re.S):
        url = htmllib.unescape(m.group(1))
        if url.startswith("//duckduckgo.com/l/") or "uddg=" in url:
            q = parse_qs(urlparse(url).query)
            url = unquote(q.get("uddg", [url])[0])
        snip = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', m.group(3), re.S)
        out.append({"url": url, "title": _strip(m.group(2)), "snippet": _strip(snip.group(1)) if snip else ""})
    return out


def _parse_brave(text: str) -> list[dict]:
    out = []
    for block in re.split(r'<div class="snippet ', text)[1:]:
        if 'data-type="web"' not in block[:200]:
            continue
        a = re.search(r'<a href="(https?://[^"]+)"', block)
        t = re.search(r'class="title search-snippet-title[^"]*"[^>]*title="([^"]*)"', block) or \
            re.search(r'class="title[^"]*"[^>]*>(.*?)</div>', block, re.S)
        s = re.search(r'class="content[^"]*"[^>]*>(.*?)</div>', block, re.S)
        if a:
            out.append({"url": htmllib.unescape(a.group(1)), "title": _strip(t.group(1)) if t else "",
                        "snippet": _strip(s.group(1)) if s else ""})
    return out


def _challenged(text: str) -> bool:
    low = text[:20000].lower()
    return "anomaly" in low and "result__a" not in low or "captcha" in low and "snippet" not in low


async def web_search(query: str, max_results: int = 10, *, region: str = "de-de") -> list[dict]:
    """Return [{url, title, snippet, engine}] — empty list if every engine is unavailable."""
    engines = [
        ("ddg", "https://html.duckduckgo.com/html/", {"q": query, "kl": region}, _parse_ddg),
        ("brave", "https://search.brave.com/search", {"q": query, "source": "web"}, _parse_brave),
    ]
    for name, url, params, parser in engines:
        if _cooldown.get(name, 0) > time.time():
            continue
        try:
            r = await fetch(url, params, ttl=7 * 86400, browser=True)
        except FetchError:
            continue
        if r["status"] >= 400 or _challenged(r["text"]):
            _cooldown[name] = time.time() + COOLDOWN_S
            _drop_cache(url, params)
            continue
        results = parser(r["text"])
        if results:
            seen, uniq = set(), []
            for x in results:
                if x["url"] in seen or not x["url"].startswith("http"):
                    continue
                seen.add(x["url"])
                uniq.append({**x, "engine": name})
            return uniq[:max_results]
    return []


def _drop_cache(url: str, params: dict) -> None:
    """Never cache a challenge page as if it were a result."""
    from urllib.parse import urlencode

    from .http import _cache_path

    full = url + "?" + urlencode(params, doseq=True)
    _cache_path(f"GET {full} ").unlink(missing_ok=True)


def domain_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host
