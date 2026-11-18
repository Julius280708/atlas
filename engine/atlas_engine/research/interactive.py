"""Interactive resources: PhET simulations (catalogue API) and web-found tools."""
from __future__ import annotations

from .http import FetchError, fetch_json
from .pages import fetch_page
from .search import domain_of, web_search

TRUSTED_INTERACTIVE = {
    "phet.colorado.edu": "PhET Interactive Simulations (University of Colorado Boulder)",
    "falstad.com": "Paul Falstad's physics and math applets",
    "geogebra.org": "GeoGebra",
    "desmos.com": "Desmos",
    "setosa.io": "Setosa — explained visually",
    "seeing-theory.brown.edu": "Seeing Theory (Brown University)",
    "ncase.me": "Nicky Case's explorable explanations",
    "quantum.country": "Quantum Country (mnemonic essay)",
    "openprocessing.org": "OpenProcessing",
    "chemcollective.org": "ChemCollective virtual labs (Carnegie Mellon)",
    "molview.org": "MolView",
    "worldmapper.org": "Worldmapper",
    "ourworldindata.org": "Our World in Data (interactive charts)",
    "fred.stlouisfed.org": "FRED (Federal Reserve Bank of St. Louis)",
    "stellarium-web.org": "Stellarium Web",
    "tensorflow.org": "TensorFlow Playground",
    "distill.pub": "Distill (interactive research articles)",
    "pudding.cool": "The Pudding",
}


async def phet_catalogue() -> list[dict]:
    try:
        d = await fetch_json("https://phet.colorado.edu/services/metadata/1.3/simulations",
                             {"format": "json", "type": "html", "locale": "en", "summary": ""}, ttl=30 * 86400)
    except FetchError:
        return []
    sims = []
    for proj in d.get("projects", []):
        for s in proj.get("simulations", []):
            loc = s.get("localizedSimulations", {}).get("en", {})
            if loc.get("title"):
                sims.append({"name": s["name"], "title": loc["title"],
                             "url": f"https://phet.colorado.edu/en/simulations/{s['name']}"})
    return sims


PICK_SCHEMA = {"type": "object", "properties": {"titles": {"type": "array", "items": {"type": "string"}, "maxItems": 5}},
               "required": ["titles"]}


async def find_interactive(llm, topic: str, terms_en: list[str]) -> list[dict]:
    out: list[dict] = []
    sims = await phet_catalogue()
    if sims:
        picked = await llm.chat_json("research", [
            {"role": "system", "content": "Select simulations that directly help a learner understand the topic. Return exact titles from the list, or an empty list if none fit."},
            {"role": "user", "content": f"Topic: {topic}\nAvailable PhET simulations:\n" + "\n".join(s["title"] for s in sims)},
        ], PICK_SCHEMA, priority="low")
        wanted = {t.strip().lower() for t in picked.get("titles", [])}
        for s in sims:
            if s["title"].lower() in wanted:
                out.append({"kind": "interactive", "title": f"PhET: {s['title']}", "url": s["url"], "source": "phet",
                            "institution": "University of Colorado Boulder", "access": "open",
                            "metadata": {"tool": "PhET Interactive Simulations"},
                            "verification": {"method": "PhET catalogue API", "source": "phet.colorado.edu"}})
    q = (terms_en[0] if terms_en else topic) + " interactive simulation OR visualization"
    for r in await web_search(q, 10, region="us-en"):
        host = domain_of(r["url"])
        site = next((name for d, name in TRUSTED_INTERACTIVE.items() if host == d or host.endswith("." + d)), None)
        if not site or "phet" in host:
            continue
        page = await fetch_page(r["url"], limit=3000)
        if not page.get("ok"):
            continue
        out.append({"kind": "interactive", "title": page.get("title") or r["title"], "url": page.get("url") or r["url"],
                    "source": "web", "institution": site, "access": "open", "description": r.get("snippet"),
                    "accessed_at": page.get("fetched_at"),
                    "metadata": {"tool": site},
                    "verification": {"method": "page fetched", "http_status": page.get("status"), "source": host}})
        if len(out) >= 7:
            break
    return out
