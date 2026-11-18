import json

from atlas_engine.notebook import notes as N


def test_confirm_equation_replaces_text_and_updates_review(fake_engine):
    db = fake_engine.db
    nid = N.create_typed(db, title='t', body='x')
    text = "Text\n\n$$ S2(R)=cP(R) $$\n[?alt: \\Omega(R)=cP(e)?]\n\n$$ L_{10}=(C/P)^{p} $$\n[?alt: L_{10}=(c/p)^{p}?]\n"
    checks = [{"segment": 0, "page_reading": "\\Omega(R)=cP(e)", "chosen": "S2(R)=cP(R)", "status": "needs_correction"},
              {"segment": 1, "page_reading": "L_{10}=(c/P)^{p}", "chosen": "L_{10}=(C/P)^{p}", "status": "uncertain"}]
    pid = db.exec("INSERT INTO note_pages(note_id, page_no, transcription, needs_review, review_reasons, math_checks) "
                  "VALUES(?,?,?,?,?,?)", (nid, 1, text, 1, "[]", json.dumps(checks)))
    res = N.confirm_equation(db, pid, 0, "\\Omega(R)=cP(R)")
    p = db.one("SELECT * FROM note_pages WHERE id=?", (pid,))
    assert "$$ \\Omega(R)=cP(R) $$" in p["corrected"] and "S2(R)" not in p["corrected"]
    assert "[?alt: \\Omega(R)=cP(e)?]" not in p["corrected"]          # its alternatives are resolved
    assert "[?alt: L_{10}=(c/p)^{p}?]" in p["corrected"]              # the other equation is untouched
    c = json.loads(p["math_checks"])
    assert c[0]["status"] == "confirmed" and c[0]["machine_status"] == "needs_correction"
    assert res["remaining"] == 1 and p["needs_review"] == 1
    N.confirm_equation(db, pid, 1, "L_{10}=(C/P)^{p}")
    assert db.scalar("SELECT needs_review FROM note_pages WHERE id=?", (pid,)) == 0
