"""Terminology validation decisions, with the network replaced by a small fixed 'termbase'."""
import pytest

from atlas_engine.learning import terminology as T

DWDS = {"Hauptrefinanzierungssatz": 1180, "Einlagefazilität": 751, "Eigenwert": 8714, "Bilanzverlängerung": 739, "Effekt": 1495312,
        "Hauptleitung": 10273, "Zinssatz": 237190, "Zweistufiges": 49422, "Bankensystem": 36373, "Privatspar": 12, "Geld": 12542503,
        "Geldschöpfungsmultiplikator": 40, "Geldmehr": 32, "Facher": 4030}
WIKIDATA = {"hauptrefinanzierungssatz": {"id": "Q1589592", "de": ["Hauptrefinanzierungssatz"], "en": ["main refinancing operations rate"]},
            "einlagefazilität": {"id": "Q1", "de": ["Einlagefazilität"], "en": ["deposit facility"]},
            "geldschöpfungsmultiplikator": {"id": "Q2", "de": ["Geldschöpfungsmultiplikator"], "en": ["money multiplier"]}}
REVERSE = {"money multiplier": ["Geldschöpfungsmultiplikator"]}


@pytest.fixture(autouse=True)
def fake_sources(monkeypatch):
    async def dwds(term):
        return DWDS.get(term, DWDS.get(term.capitalize(), 0))
    async def wd(term, lang="de"):
        e = WIKIDATA.get(term.lower())
        return [e] if e and lang == "de" else []
    async def zero(*a, **k):
        return 0
    async def none(*a, **k):
        return []
    async def rev(english):
        return REVERSE.get(english.lower(), [])
    monkeypatch.setattr(T, "dwds_hits", dwds)
    monkeypatch.setattr(T, "wikidata", wd)
    monkeypatch.setattr(T, "iate", none)
    monkeypatch.setattr(T, "openalex_de", zero)
    monkeypatch.setattr(T, "dewiki_phrase_hits", zero)
    monkeypatch.setattr(T, "reverse_candidates", rev)


async def _run(fake_engine, text, terms, candidates=None):
    fake_engine.llm.responses["Text:\n"] = {"terms": terms}
    fake_engine.llm.responses["Term as written"] = {"candidates": candidates or []}
    return {f["term"]: f for f in await T.validate(None, fake_engine.llm, text, "Economics")}


async def test_wrong_term_corrected_only_with_same_concept_alternative(fake_engine):
    text = "Der Hauptleitungszinssatz und der Geldmehrfacher steuern die Geldmenge; die Einlagefazilität setzt die Untergrenze."
    out = await _run(fake_engine, text, [
        {"term": "Hauptleitungszinssatz", "english": "main refinancing rate"},
        {"term": "Geldmehrfacher", "english": "money multiplier"},
        {"term": "Einlagefazilität", "english": "deposit facility"}], candidates=["Hauptrefinanzierungssatz"])
    assert out["Einlagefazilität"]["status"] == "valid"
    assert out["Geldmehrfacher"]["status"] == "incorrect"            # official reverse lookup: same concept by construction
    assert out["Geldmehrfacher"]["suggestion"] == "Geldschöpfungsmultiplikator"
    assert out["Hauptleitungszinssatz"]["status"] == "incorrect"     # well-formed compound, but a termbase names this concept
    assert out["Hauptleitungszinssatz"]["suggestion"] == "Hauptrefinanzierungssatz"
    fixed, n = T.apply_corrections({"t": text}, list(out.values()))
    assert n == 2 and "Hauptrefinanzierungssatz" in fixed["t"] and "Geldschöpfungsmultiplikator" in fixed["t"]


async def test_legitimate_compound_is_unusual_not_wrong(fake_engine):
    text = "Der Bilanzverlängerungseffekt entsteht bei der Kreditvergabe."
    out = await _run(fake_engine, text, [{"term": "Bilanzverlängerungseffekt", "english": "balance sheet expansion effect"}],
                     candidates=["Bilanzverlängerung"])
    assert out["Bilanzverlängerungseffekt"]["status"] == "unusual"
    _, n = T.apply_corrections({"t": text}, list(out.values()))
    assert n == 0                                                    # never silently rewritten


async def test_unattested_term_without_verified_alternative_is_flagged(fake_engine):
    text = "Privatspargeld ist Geld privater Haushalte."
    out = await _run(fake_engine, text, [{"term": "Privatspargeld", "english": "private savings money"}])
    assert out["Privatspargeld"]["status"] == "unverified"


async def test_terms_not_in_text_are_ignored(fake_engine):
    out = await _run(fake_engine, "Eigenwerte", [{"term": "Eigenvektor", "english": "eigenvector"}])
    assert out == {}


async def test_live_run_regressions(fake_engine, monkeypatch):
    """Cases from the live German EZB run (2026-11-18)."""
    WIKIDATA["wirtschafts- und währungsunion"] = {"id": "Q3", "de": ["Wirtschafts- und Währungsunion"], "en": ["Economic and Monetary Union"]}
    WIKIDATA["bilanzverlängerung"] = {"id": "Q4", "de": ["Bilanzverlängerung"], "en": ["balance sheet expansion"]}
    WIKIDATA["offenmarktoperation"] = {"id": "Q5", "de": ["Offenmarktoperation"], "en": ["open market operation"]}
    async def rev(english):
        return ["Wirtschafts- und Währungsunion"] if "monetary policy framework" in english.lower() else []
    monkeypatch.setattr(T, "reverse_candidates", rev)
    text = ("Der geldpolitische Rahmen der EZB. Der Bilanzverlängerungseffekt der Kreditvergabe. Offenmarktoperation (OMO) "
            "steuern die Liquidität. Gegeben ist ein Zinskorridor mit einem Refinanzierungszins von 4 %.")
    out = await _run(fake_engine, text, [
        {"term": "geldpolitische Rahmen", "english": "monetary policy framework"},
        {"term": "Bilanzverlängerungseffekt", "english": "balance sheet expansion effect"},
        {"term": "Offenmarktoperation (OMO)", "english": "open market operation (OMO)"},
        {"term": "Gegeben ist ein Zinskorridor mit einem Refinanzierungszins von 4 %", "english": "context"}],
        candidates=["Bilanzverlängerung"])
    assert out["geldpolitische Rahmen"]["status"] != "incorrect"       # alias of a different concept is never applied
    assert out["Bilanzverlängerungseffekt"]["status"] != "incorrect"   # truncation would drop meaning
    assert out["Offenmarktoperation (OMO)"]["status"] == "valid"       # abbreviation in parentheses ignored for lookup
    assert not any(k.startswith("Gegeben") for k in out)                # sentences are not terminology
    _, n = T.apply_corrections({"t": text}, list(out.values()))
    assert n == 0


async def test_ordinary_phrase_not_replaced_by_related_term(fake_engine):
    """'nicht verzinste Reserven' (non-interest-bearing reserves) must not become 'Mindestreserven'."""
    DWDS.update({"Nicht": 5_000_000, "Verzinste": 3000, "Reserven": 90000, "Mindestreserven": 4000})
    WIKIDATA["mindestreserven"] = {"id": "Q6", "de": ["Mindestreserven"], "en": ["minimum reserves"]}
    text = "Die Bank hält nicht verzinste Reserven."
    out = await _run(fake_engine, text, [{"term": "nicht verzinste Reserven", "english": "non-interest-bearing reserves"}],
                     candidates=["Mindestreserven"])
    assert out["nicht verzinste Reserven"]["status"] != "incorrect"
