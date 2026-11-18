"""Official MOOC catalogues of Munich universities (Coursera partner pages, edX school page)."""
from __future__ import annotations

import html as htmllib
import re

from .http import FetchError, fetch

CATALOGUES = [
    ("https://www.coursera.org/lmu", "LMU Munich on Coursera", "Ludwig-Maximilians-Universität München (LMU)", "coursera"),
    ("https://www.coursera.org/tum", "TUM on Coursera", "Technical University of Munich (TUM)", "coursera"),
    ("https://www.edx.org/school/tumx", "TUMx on edX", "Technical University of Munich (TUM)", "edx"),
]


def _title_from_slug(slug: str) -> str:
    s = slug.rsplit("/", 1)[-1]
    s = re.sub(r"^technische-universitat-munchen-", "", s)
    return s.replace("-", " ").strip().capitalize()


async def catalogue() -> list[dict]:
    out = []
    for url, label, inst, platform in CATALOGUES:
        try:
            r = await fetch(url, ttl=14 * 86400, browser=True)
        except FetchError:
            continue
        if r["status"] >= 400:
            continue
        text = r["text"]
        seen = set()
        for m in re.finditer(r'<a[^>]+href="(/learn/[^"#?]+)"[^>]*>(.*?)</a>', text, re.S):
            path = m.group(1)
            if path in seen:
                continue
            seen.add(path)
            inner = htmllib.unescape(re.sub(r"<[^>]+>", " ", m.group(2)))
            inner = re.sub(r"\s+", " ", inner).strip()
            title = inner if 6 < len(inner) < 140 else _title_from_slug(path)
            base = "https://www.coursera.org" if platform == "coursera" else "https://www.edx.org"
            out.append({"title": title, "url": base + path, "platform": label, "institution": inst})
    return out
