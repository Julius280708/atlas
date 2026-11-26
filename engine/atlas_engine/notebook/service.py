"""V8: continuous organisation — one entry point used by every place that creates or changes a document."""
from __future__ import annotations


def organise_later(eng, note_id: int | None, *, force: bool = False) -> int | None:
    """Background (re)organisation of one document. A document already being organised is not queued twice; the run
    itself skips unchanged content and keeps the classification after small edits (incremental)."""
    if not note_id:
        return None
    running = next((j for j in eng.jobs.active() if j["kind"] == "note_organise" and j["ref_id"] == note_id), None)
    if running:
        return running["id"]
    from . import organize as ORG
    return eng.jobs.start("note_organise", lambda pr: ORG.organise(eng.db, eng.llm, note_id, pr, force=force), "note", note_id)
