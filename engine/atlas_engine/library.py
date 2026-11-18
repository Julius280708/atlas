"""Personal library: every resource ATLAS found plus what the learner adds.

Adding a URL verifies it: YouTube via oEmbed, DOIs via OpenAlex, other pages by
fetching them (title and description come from the page, not from the model).
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from .db import Database, jdumps, jloads, now_iso
from .research import papers, youtube
from .research.pages import fetch_page
from .research.search import domain_of


def _decorate(db: Database, rows: list[dict]) -> list[dict]:
    if not rows:
        return rows
    ids = [r["id"] for r in rows]
    marks = ",".join("?" * len(ids))
    tags: dict[int, list[str]] = {}
    for t in db.q(f"SELECT rt.resource_id, t.name FROM resource_tags rt JOIN tags t ON t.id=rt.tag_id WHERE rt.resource_id IN ({marks})", ids):
        tags.setdefault(t["resource_id"], []).append(t["name"])
    cols: dict[int, list[dict]] = {}
    for c in db.q(f"SELECT ci.resource_id, c.id, c.name FROM collection_items ci JOIN collections c ON c.id=ci.collection_id WHERE ci.resource_id IN ({marks})", ids):
        cols.setdefault(c["resource_id"], []).append({"id": c["id"], "name": c["name"]})
    progs: dict[int, list[dict]] = {}
    for p in db.q(f"SELECT pr.resource_id, p.id, p.title FROM programme_resources pr JOIN programmes p ON p.id=pr.programme_id WHERE pr.resource_id IN ({marks})", ids):
        progs.setdefault(p["resource_id"], []).append({"id": p["id"], "title": p["title"]})
    concepts: dict[int, list[dict]] = {}
    for c in db.q(f"SELECT rc.resource_id, c.id, c.name FROM resource_concepts rc JOIN concepts c ON c.id=rc.concept_id WHERE rc.resource_id IN ({marks})", ids):
        concepts.setdefault(c["resource_id"], []).append({"id": c["id"], "name": c["name"]})
    notes = {r["resource_id"]: r["n"] for r in db.q(f"SELECT resource_id, count(*) n FROM annotations WHERE resource_id IN ({marks}) GROUP BY resource_id", ids)}
    for r in rows:
        r["metadata"] = jloads(r.get("metadata"), {}) if isinstance(r.get("metadata"), str) else r.get("metadata") or {}
        r["verification"] = jloads(r.get("verification"), {}) if isinstance(r.get("verification"), str) else r.get("verification") or {}
        r["tags"] = tags.get(r["id"], [])
        r["collections"] = cols.get(r["id"], [])
        r["programmes"] = progs.get(r["id"], [])
        r["concepts"] = concepts.get(r["id"], [])
        r["annotation_count"] = notes.get(r["id"], 0)
    return rows


def list_resources(db: Database, *, kind: str | None = None, q: str | None = None, favourite: bool = False,
                   status: str | None = None, collection: int | None = None, tag: str | None = None, limit: int = 500) -> list[dict]:
    where, params = ["1=1"], []
    if kind:
        kinds = {"video": ("video", "playlist"), "course": ("course", "lecture")}.get(kind, (kind,))
        where.append(f"r.kind IN ({','.join('?' * len(kinds))})")
        params += list(kinds)
    if q:
        where.append("(r.title LIKE ? OR r.authors LIKE ? OR r.institution LIKE ? OR r.description LIKE ?)")
        params += [f"%{q}%"] * 4
    if favourite:
        where.append("r.favourite=1")
    if status:
        where.append("r.reading_status=?")
        params.append(status)
    if collection:
        where.append("r.id IN (SELECT resource_id FROM collection_items WHERE collection_id=?)")
        params.append(collection)
    if tag:
        where.append("r.id IN (SELECT rt.resource_id FROM resource_tags rt JOIN tags t ON t.id=rt.tag_id WHERE t.name=?)")
        params.append(tag)
    rows = db.q(f"SELECT r.* FROM resources r WHERE {' AND '.join(where)} ORDER BY r.favourite DESC, r.created_at DESC LIMIT ?",
                (*params, limit))
    return _decorate(db, rows)


def get_resource(db: Database, rid: int) -> dict:
    r = db.one("SELECT * FROM resources WHERE id=?", (rid,))
    if not r:
        raise LookupError("resource not found")
    r = _decorate(db, [r])[0]
    r["annotations"] = db.q("SELECT * FROM annotations WHERE resource_id=? ORDER BY coalesce(page, 0), id", (rid,))
    return r


async def add_url(db: Database, url: str, kind: str | None = None) -> dict:
    url = url.strip()
    if not re.match(r"https?://", url):
        if re.match(r"10\.\d{4,}/", url):
            url = "https://doi.org/" + url
        else:
            raise ValueError("Gib eine vollständige Webadresse (https://…) oder eine DOI ein.")
    rec: dict
    if "youtube.com" in url or "youtu.be" in url:
        o = await youtube.oembed(url)
        if not o:
            raise ValueError("YouTube hat dieses Video bzw. diese Playlist nicht bestätigt.")
        rec = {"kind": "playlist" if "list=" in url and "watch" not in url else "video", "title": o["title"], "url": url,
               "source": "youtube", "access": "free_online", "metadata": {"channel": o.get("author_name")},
               "verification": {"method": "YouTube oEmbed", "source": "youtube.com"}}
    elif "doi.org/" in url:
        doi = url.split("doi.org/", 1)[1]
        found = await papers.openalex(f"doi:{doi}", limit=1)
        if not found:
            from .research.http import fetch_json
            try:
                w = await fetch_json(f"https://api.openalex.org/works/https://doi.org/{doi}")
                found = [{"kind": "paper", "title": w["display_name"], "url": url, "year": w.get("publication_year"),
                          "authors": ", ".join(a["author"]["display_name"] for a in w.get("authorships", [])[:6]),
                          "source": "openalex", "metadata": papers.classify(w), "access": "open" if (w.get("open_access") or {}).get("is_oa") else "paid",
                          "verification": {"method": "OpenAlex record", "source": "api.openalex.org"}}]
            except Exception:  # noqa: BLE001
                found = []
        if not found:
            raise ValueError("Diese DOI wurde in OpenAlex nicht gefunden.")
        rec = found[0]
        rec["url"] = url
    else:
        page = await fetch_page(url, limit=4000)
        if not page.get("ok"):
            raise ValueError(f"Die Seite konnte nicht geladen werden (HTTP {page.get('status') or 'Fehler'}).")
        rec = {"kind": kind or ("pdf" if page.get("kind") == "pdf" else "website"), "title": page.get("title") or domain_of(url),
               "url": page.get("url") or url, "description": page.get("description"), "source": "user",
               "institution": domain_of(url), "accessed_at": page.get("fetched_at"),
               "verification": {"method": "page fetched", "http_status": page.get("status"), "source": domain_of(url)}}
    from .research.resource_engine import _upsert_resource
    rid = _upsert_resource(db, rec)
    return get_resource(db, rid)


def import_file(db: Database, paths, src: Path, title: str | None = None) -> dict:
    dest_dir = paths.root / "library"
    dest_dir.mkdir(exist_ok=True)
    dest = dest_dir / f"{now_iso()[:10]}-{src.name}"
    shutil.copy2(src, dest)
    meta: dict = {"file": dest.name}
    if src.suffix.lower() == ".pdf":
        import pymupdf as fitz

        with fitz.open(dest) as doc:
            meta["pages"] = doc.page_count
            title = title or (doc.metadata or {}).get("title") or src.stem
            meta["author"] = (doc.metadata or {}).get("author")
    rid = db.exec("INSERT INTO resources(kind, title, authors, source, local_path, metadata, verification, created_at, access) "
                  "VALUES(?,?,?,?,?,?,?,?,?)",
                  ("pdf", title or src.stem, meta.get("author"), "local", str(dest), jdumps(meta),
                   jdumps({"method": "local file"}), now_iso(), "open"))
    return get_resource(db, rid)


def set_tags(db: Database, rid: int, names: list[str]) -> list[str]:
    with db.tx() as c:
        c.execute("DELETE FROM resource_tags WHERE resource_id=?", (rid,))
        for n in {x.strip() for x in names if x.strip()}:
            c.execute("INSERT OR IGNORE INTO tags(name) VALUES(?)", (n,))
            tid = c.execute("SELECT id FROM tags WHERE name=?", (n,)).fetchone()[0]
            c.execute("INSERT OR IGNORE INTO resource_tags(resource_id, tag_id) VALUES(?,?)", (rid, tid))
    return sorted({x.strip() for x in names if x.strip()})


def collections(db: Database) -> list[dict]:
    return db.q("SELECT c.*, (SELECT count(*) FROM collection_items i WHERE i.collection_id=c.id) AS count FROM collections c ORDER BY name")


def all_tags(db: Database) -> list[dict]:
    return db.q("SELECT t.name, count(*) AS count FROM tags t JOIN resource_tags rt ON rt.tag_id=t.id GROUP BY t.id ORDER BY t.name")
