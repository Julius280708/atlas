import sqlite3

from atlas_engine.db import MIGRATIONS, Database, _split_sql, now_iso


def test_migrate_fresh(paths):
    db = Database(paths)
    assert db.scalar("PRAGMA user_version") == len(MIGRATIONS)
    tables = {r["name"] for r in db.q("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in ["programmes", "modules", "concepts", "resources", "notes", "note_pages", "chunks",
              "exams", "questions", "answers", "srs_cards", "srs_reviews", "discoveries", "jobs"]:
        assert t in tables


def test_split_sql_keeps_triggers():
    stmts = _split_sql(MIGRATIONS[0])
    trig = [s for s in stmts if "CREATE TRIGGER" in s]
    assert all(s.rstrip().endswith("END;") for s in trig)
    assert len(trig) == 6


def test_fts_triggers(paths):
    db = Database(paths)
    ts = now_iso()
    nid = db.exec("INSERT INTO notes(title, body, created_at, updated_at) VALUES(?,?,?,?)",
                  ("Schrödinger-Gleichung", "Die Wellenfunktion beschreibt den Zustand.", ts, ts))
    hits = db.q("SELECT rowid FROM notes_fts WHERE notes_fts MATCH ?", ("wellenfunktion",))
    assert [h["rowid"] for h in hits] == [nid]
    # diacritics folding
    assert db.q("SELECT rowid FROM notes_fts WHERE notes_fts MATCH ?", ("schrodinger",))
    db.exec("UPDATE notes SET body=? WHERE id=?", ("Eigenwerte und Operatoren", nid))
    assert not db.q("SELECT rowid FROM notes_fts WHERE notes_fts MATCH ?", ("wellenfunktion",))
    assert db.q("SELECT rowid FROM notes_fts WHERE notes_fts MATCH ?", ("eigenwerte",))


def test_settings_roundtrip(paths):
    db = Database(paths)
    db.set_setting("x", {"a": [1, 2]})
    assert db.get_setting("x") == {"a": [1, 2]}
    assert db.get_setting("missing", 5) == 5


def test_backup_restore(paths):
    db = Database(paths)
    ts = now_iso()
    db.exec("INSERT INTO programmes(title,subject,created_at,updated_at) VALUES('A','a',?,?)", (ts, ts))
    b = db.backup("test")
    db.exec("INSERT INTO programmes(title,subject,created_at,updated_at) VALUES('B','b',?,?)", (ts, ts))
    assert db.scalar("SELECT count(*) FROM programmes") == 2
    db.restore(b.name)
    assert db.scalar("SELECT count(*) FROM programmes") == 1
    # a pre-restore backup was taken
    assert any("pre-restore" in x["name"] for x in db.list_backups())


def test_corruption_recovery(paths):
    db = Database(paths)
    ts = now_iso()
    db.exec("INSERT INTO programmes(title,subject,created_at,updated_at) VALUES('Keep','k',?,?)", (ts, ts))
    db.backup("good")
    db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.close()
    raw = paths.db.read_bytes()
    # trash the middle of the file (page 2 onwards), keep the header
    paths.db.write_bytes(raw[:100] + b"\x00garbage" * 4000)
    db2 = Database(paths)
    assert db2.recovered_from is not None
    assert db2.scalar("SELECT title FROM programmes") == "Keep"
    assert list(paths.backups.glob("corrupt-*.db"))


def test_backup_prune(paths):
    db = Database(paths)
    for i in range(5):
        db.backup(f"b{i}", keep=3)
    assert len(db.list_backups()) == 3
