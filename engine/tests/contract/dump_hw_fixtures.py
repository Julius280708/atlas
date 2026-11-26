"""Real engine JSON of the handwritten-notes screens for the Swift contract tests.

    cd engine && PYTHONPATH=.:tests .venv/bin/python tests/contract/dump_hw_fixtures.py ../app/Tests/ATLASTests/Fixtures
Uses the fake vision model of tests/test_handwriting.py and the real pdflatex."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from fastapi.testclient import TestClient  # noqa: E402

from atlas_engine.config import Paths  # noqa: E402
from atlas_engine.db import Database  # noqa: E402
from atlas_engine.engine import Engine, Jobs  # noqa: E402
from atlas_engine.handwriting import pipeline as PL  # noqa: E402
from atlas_engine.handwriting import store as S  # noqa: E402
from atlas_engine.server import create_app  # noqa: E402
import test_handwriting as TH  # noqa: E402


def main(out: Path) -> None:
    td = Path(tempfile.mkdtemp())
    paths = Paths(td / "data").ensure()
    eng = Engine.__new__(Engine)
    eng.paths, eng.db = paths, Database(paths)
    eng.llm = TH.FakeVision(eng.db)
    eng.jobs = Jobs(eng.db)
    eng.http_override = None
    eng.db.set_setting("hw.texteller_check", False)
    eng.db.set_setting("hw.reading", "strips")          # first document: V1 reading (fake model scripted for strips)
    did = S.create(eng.db, paths, [TH._page(td / "Kraefte 01-10-2026.png")], title="Kräfte 01-10-2026", subject="Physik")
    asyncio.run(PL.process(eng.db, eng.llm, paths, did, lambda *a, **k: None))
    item = next(i for i in S.items(eng.db, did, "open") if i["kind"] == "word")
    PL.resolve_item(eng.db, paths, item["id"], "correct", "konkret")
    app = create_app(eng)
    with TestClient(app) as c:
        dump = {
            "hw_documents": c.get("/hw/documents").json(),
            "hw_document": c.get(f"/hw/documents/{did}").json(),
            "hw_compile_failed": c.post(f"/hw/documents/{did}/compile",
                                        json={"text": S.read_source(paths, S.get(eng.db, did)).replace("\\end{document}", "\\oops\n\\end{document}")}).json(),
            "hw_profile": c.get("/hw/profile").json(),
            "hw_samples": c.get("/hw/samples", params={"status": "confirmed"}).json(),
        }
        c.post(f"/hw/documents/{did}/compile", json={"text": S.read_source(paths, S.get(eng.db, did)).replace("\\oops\n", "")})
    # V2 document (regions, two readers, consensus, completeness, traced drawing)
    eng.llm = TH.FakeV2(eng.db)
    eng.db.set_setting("hw.reading", "regions")
    did2 = S.create(eng.db, paths, [TH._page4(td / "Kraefte 02-10-2026.png")], title="Kräfte V2", subject="Physik")
    asyncio.run(PL.process(eng.db, eng.llm, paths, did2, lambda *a, **k: None))
    w = next(i for i in S.items(eng.db, did2, "open") if i["kind"] == "word")
    PL.resolve_item(eng.db, paths, w["id"], "correct", "konkret")
    with TestClient(create_app(eng)) as c:
        dump["hw_document_v2"] = c.get(f"/hw/documents/{did2}").json()
        dump["hw_profile_v2"] = c.get("/hw/profile").json()
    # V5 document: framed theorem + graph → page layout overlay (GET /hw/documents/{id}/layout)
    import test_handwriting_v5 as T5
    eng.llm = T5.FakeReader(eng.db)
    eng.db.set_setting("hw.segmentation", "v5")
    did3 = S.create(eng.db, paths, [T5._v5_page(td / "Mathe 03-10-2026.png")], title="Mathe V5", subject="Mathematik")
    asyncio.run(PL.process(eng.db, eng.llm, paths, did3, lambda *a, **k: None))
    with TestClient(create_app(eng)) as c:
        dump["hw_layout_v5"] = c.get(f"/hw/documents/{did3}/layout").json()
        dump["hw_learning"] = c.get("/hw/learning").json()
    for k, v in dump.items():
        (out / f"{k}.json").write_text(json.dumps(v, ensure_ascii=False, indent=1))
        print("wrote", k)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
