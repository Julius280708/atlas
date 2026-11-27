"""SQLite storage: connection management, migrations, backup, integrity, recovery.

Schema versioning uses PRAGMA user_version. Each migration is applied inside a
transaction; a failure leaves the database at the previous version.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from .config import Paths

MIGRATIONS: list[str] = [
    # ---- v1: core schema -------------------------------------------------
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

    CREATE TABLE programmes (
        id INTEGER PRIMARY KEY,
        title TEXT NOT NULL,
        subject TEXT NOT NULL,
        category TEXT,
        depth TEXT NOT NULL DEFAULT 'foundation',      -- foundation | intermediate | advanced
        goal TEXT,                                     -- the user's original request
        summary TEXT,
        status TEXT NOT NULL DEFAULT 'active',         -- active | paused | completed | archived
        language TEXT NOT NULL DEFAULT 'en',
        current_module_id INTEGER,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        last_opened_at TEXT
    );

    CREATE TABLE modules (
        id INTEGER PRIMARY KEY,
        programme_id INTEGER NOT NULL REFERENCES programmes(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        title TEXT NOT NULL,
        summary TEXT,
        depth TEXT,
        objectives TEXT NOT NULL DEFAULT '[]',
        prerequisites TEXT NOT NULL DEFAULT '[]',
        concepts TEXT NOT NULL DEFAULT '[]',
        readings TEXT NOT NULL DEFAULT '[]',
        exercises TEXT NOT NULL DEFAULT '[]',
        applications TEXT NOT NULL DEFAULT '[]',
        estimated_hours REAL,
        status TEXT NOT NULL DEFAULT 'available',      -- available | in_progress | completed | skipped
        placement_score REAL,
        support_level INTEGER NOT NULL DEFAULT 0,      -- >0 when learner struggled: extra material
        started_at TEXT,
        completed_at TEXT
    );
    CREATE INDEX idx_modules_programme ON modules(programme_id, position);

    CREATE TABLE concepts (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        key TEXT NOT NULL UNIQUE,                      -- normalised name
        subject TEXT,
        description TEXT,
        programme_id INTEGER REFERENCES programmes(id) ON DELETE SET NULL,
        module_id INTEGER REFERENCES modules(id) ON DELETE SET NULL,
        created_at TEXT NOT NULL
    );

    CREATE TABLE concept_edges (
        src INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
        dst INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
        relation TEXT NOT NULL DEFAULT 'related',      -- prerequisite | part_of | related | applies_to
        weight REAL NOT NULL DEFAULT 1.0,
        PRIMARY KEY (src, dst, relation)
    );

    CREATE TABLE resources (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,           -- book | video | playlist | course | paper | interactive | website | pdf | lecture
        title TEXT NOT NULL,
        authors TEXT,
        url TEXT,
        source TEXT,                  -- connector that found it (openlibrary, youtube, openalex, tum, ...)
        institution TEXT,
        year INTEGER,
        publisher TEXT,
        description TEXT,
        difficulty TEXT,
        access TEXT,                  -- open | free_online | public_lecture | mooc | registration | enrolment | paid | unknown
        language TEXT,
        metadata TEXT NOT NULL DEFAULT '{}',
        verification TEXT NOT NULL DEFAULT '{}',   -- what was checked, when, with what result
        accessed_at TEXT,
        favourite INTEGER NOT NULL DEFAULT 0,
        reading_status TEXT NOT NULL DEFAULT 'none',   -- none | planned | reading | finished
        local_path TEXT,
        created_at TEXT NOT NULL,
        UNIQUE (kind, url)
    );

    CREATE TABLE programme_resources (
        programme_id INTEGER NOT NULL REFERENCES programmes(id) ON DELETE CASCADE,
        module_id INTEGER REFERENCES modules(id) ON DELETE CASCADE,
        resource_id INTEGER NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
        rank_score REAL,
        rationale TEXT,
        signals TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (programme_id, resource_id)
    );

    CREATE TABLE resource_concepts (
        resource_id INTEGER NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
        concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
        PRIMARY KEY (resource_id, concept_id)
    );

    CREATE TABLE collections (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL
    );
    CREATE TABLE collection_items (
        collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
        resource_id INTEGER NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
        PRIMARY KEY (collection_id, resource_id)
    );
    CREATE TABLE tags (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE
    );
    CREATE TABLE resource_tags (
        resource_id INTEGER NOT NULL REFERENCES resources(id) ON DELETE CASCADE,
        tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
        PRIMARY KEY (resource_id, tag_id)
    );
    CREATE TABLE annotations (
        id INTEGER PRIMARY KEY,
        resource_id INTEGER REFERENCES resources(id) ON DELETE CASCADE,
        note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,
        page INTEGER,
        body TEXT NOT NULL,
        created_at TEXT NOT NULL
    );

    CREATE TABLE notes (
        id INTEGER PRIMARY KEY,
        title TEXT NOT NULL,
        subject TEXT,
        chapter TEXT,
        programme_id INTEGER REFERENCES programmes(id) ON DELETE SET NULL,
        module_id INTEGER REFERENCES modules(id) ON DELETE SET NULL,
        origin TEXT NOT NULL DEFAULT 'typed',     -- typed | import
        status TEXT NOT NULL DEFAULT 'ready',     -- ready | processing | needs_review | failed
        body TEXT NOT NULL DEFAULT '',            -- structured document (ATLAS markdown dialect)
        document TEXT,                            -- structured JSON document (blocks with provenance)
        latex TEXT,
        latex_status TEXT,                        -- null | ok | error
        latex_log TEXT,
        language TEXT,
        processing_error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE note_tags (
        note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
        PRIMARY KEY (note_id, tag_id)
    );
    CREATE TABLE note_pages (
        id INTEGER PRIMARY KEY,
        note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        page_no INTEGER NOT NULL,
        source_file TEXT,
        image_path TEXT,
        kind TEXT,                       -- pdf_text | pdf_scan | image
        text_layer TEXT,                 -- embedded PDF text, if any
        ocr_lines TEXT,                  -- JSON: Vision lines with confidence + boxes
        ocr_confidence REAL,
        transcription TEXT,              -- best transcription (markdown + LaTeX math)
        transcription_source TEXT,       -- pdf_text | vision | vlm | user
        corrected TEXT,                  -- user correction (wins over transcription)
        needs_review INTEGER NOT NULL DEFAULT 0,
        review_reasons TEXT NOT NULL DEFAULT '[]'
    );
    CREATE INDEX idx_note_pages ON note_pages(note_id, page_no);

    CREATE TABLE chunks (
        id INTEGER PRIMARY KEY,
        note_id INTEGER REFERENCES notes(id) ON DELETE CASCADE,
        resource_id INTEGER REFERENCES resources(id) ON DELETE CASCADE,
        page_no INTEGER,
        section TEXT,
        position INTEGER NOT NULL,
        text TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'text',   -- text | definition | equation | theorem | example
        embedding BLOB,
        embedding_model TEXT
    );
    CREATE INDEX idx_chunks_note ON chunks(note_id);
    CREATE VIRTUAL TABLE chunks_fts USING fts5(text, section, content='chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
    CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
        INSERT INTO chunks_fts(rowid, text, section) VALUES (new.id, new.text, coalesce(new.section,''));
    END;
    CREATE TRIGGER chunks_ad AFTER DELETE ON chunks BEGIN
        INSERT INTO chunks_fts(chunks_fts, rowid, text, section) VALUES ('delete', old.id, old.text, coalesce(old.section,''));
    END;
    CREATE TRIGGER chunks_au AFTER UPDATE OF text, section ON chunks BEGIN
        INSERT INTO chunks_fts(chunks_fts, rowid, text, section) VALUES ('delete', old.id, old.text, coalesce(old.section,''));
        INSERT INTO chunks_fts(rowid, text, section) VALUES (new.id, new.text, coalesce(new.section,''));
    END;

    CREATE VIRTUAL TABLE notes_fts USING fts5(title, body, content='notes', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
    CREATE TRIGGER notes_ai AFTER INSERT ON notes BEGIN
        INSERT INTO notes_fts(rowid, title, body) VALUES (new.id, new.title, new.body);
    END;
    CREATE TRIGGER notes_ad AFTER DELETE ON notes BEGIN
        INSERT INTO notes_fts(notes_fts, rowid, title, body) VALUES ('delete', old.id, old.title, old.body);
    END;
    CREATE TRIGGER notes_au AFTER UPDATE OF title, body ON notes BEGIN
        INSERT INTO notes_fts(notes_fts, rowid, title, body) VALUES ('delete', old.id, old.title, old.body);
        INSERT INTO notes_fts(rowid, title, body) VALUES (new.id, new.title, new.body);
    END;

    CREATE TABLE note_concepts (
        note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
        PRIMARY KEY (note_id, concept_id)
    );

    CREATE TABLE tutor_sessions (
        id INTEGER PRIMARY KEY,
        programme_id INTEGER REFERENCES programmes(id) ON DELETE SET NULL,
        module_id INTEGER REFERENCES modules(id) ON DELETE SET NULL,
        concept_id INTEGER REFERENCES concepts(id) ON DELETE SET NULL,
        mode TEXT NOT NULL DEFAULT 'tutor',     -- tutor | feynman
        title TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE tutor_messages (
        id INTEGER PRIMARY KEY,
        session_id INTEGER NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
        role TEXT NOT NULL,                     -- user | assistant | evaluation
        content TEXT NOT NULL,
        meta TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    );

    CREATE TABLE exams (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,          -- quick | chapter | subject | university | difficult | revision | placement
        title TEXT NOT NULL,
        programme_id INTEGER REFERENCES programmes(id) ON DELETE SET NULL,
        module_id INTEGER REFERENCES modules(id) ON DELETE SET NULL,
        note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'open',   -- generating | open | submitted | graded
        result TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        submitted_at TEXT,
        graded_at TEXT
    );
    CREATE TABLE questions (
        id INTEGER PRIMARY KEY,
        exam_id INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        qtype TEXT NOT NULL,        -- mcq | open | definition | math | explain | compare | apply
        prompt TEXT NOT NULL,
        options TEXT NOT NULL DEFAULT '[]',
        answer_key TEXT,
        rubric TEXT,
        concept_id INTEGER REFERENCES concepts(id) ON DELETE SET NULL,
        concept_name TEXT,
        difficulty TEXT,
        source_ref TEXT NOT NULL DEFAULT '{}'   -- {note_id, page_no, chunk_id, excerpt}
    );
    CREATE TABLE answers (
        id INTEGER PRIMARY KEY,
        question_id INTEGER NOT NULL UNIQUE REFERENCES questions(id) ON DELETE CASCADE,
        response TEXT NOT NULL,
        confidence INTEGER,          -- learner's self-reported 1..4
        scores TEXT NOT NULL DEFAULT '{}',   -- accuracy, completeness, reasoning, understanding, application (0..1)
        score REAL,
        feedback TEXT,
        misconceptions TEXT NOT NULL DEFAULT '[]',
        evaluated_at TEXT
    );

    CREATE TABLE concept_evidence (
        id INTEGER PRIMARY KEY,
        concept_id INTEGER NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
        at TEXT NOT NULL,
        source TEXT NOT NULL,        -- exam | feynman | review | placement
        source_id INTEGER,
        score REAL NOT NULL,         -- 0..1
        dimensions TEXT NOT NULL DEFAULT '{}',
        confidence INTEGER
    );
    CREATE INDEX idx_evidence_concept ON concept_evidence(concept_id, at);

    CREATE TABLE srs_cards (
        id INTEGER PRIMARY KEY,
        concept_id INTEGER NOT NULL UNIQUE REFERENCES concepts(id) ON DELETE CASCADE,
        state TEXT NOT NULL DEFAULT 'new',   -- new | learning | review | relearning
        stability REAL,
        difficulty REAL,
        due TEXT NOT NULL,
        last_review TEXT,
        reps INTEGER NOT NULL DEFAULT 0,
        lapses INTEGER NOT NULL DEFAULT 0,
        learned_at TEXT NOT NULL
    );
    CREATE TABLE srs_reviews (
        id INTEGER PRIMARY KEY,
        card_id INTEGER NOT NULL REFERENCES srs_cards(id) ON DELETE CASCADE,
        at TEXT NOT NULL,
        rating INTEGER NOT NULL,     -- 1 again, 2 hard, 3 good, 4 easy
        source TEXT NOT NULL DEFAULT 'review',
        elapsed_days REAL,
        scheduled_days REAL,
        stability REAL,
        difficulty REAL
    );

    CREATE TABLE discoveries (
        id INTEGER PRIMARY KEY,
        day TEXT NOT NULL,
        topic TEXT NOT NULL,
        key TEXT NOT NULL,
        category TEXT,
        introduction TEXT,
        why_interesting TEXT,
        what_you_learn TEXT,
        applications TEXT,
        estimated_hours REAL,
        difficulty TEXT,
        starting_resource TEXT NOT NULL DEFAULT '{}',
        evidence TEXT NOT NULL DEFAULT '{}',
        reason TEXT,
        status TEXT NOT NULL DEFAULT 'suggested',   -- suggested | started | dismissed
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_discoveries_day ON discoveries(day);

    CREATE TABLE research_reports (
        id INTEGER PRIMARY KEY,
        query TEXT NOT NULL,
        programme_id INTEGER REFERENCES programmes(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'running',
        report TEXT,
        sources TEXT NOT NULL DEFAULT '[]',
        error TEXT,
        created_at TEXT NOT NULL,
        finished_at TEXT
    );

    CREATE TABLE study_log (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        activity TEXT NOT NULL,      -- tutor | feynman | exam | review | reading | notebook
        minutes REAL NOT NULL,
        programme_id INTEGER REFERENCES programmes(id) ON DELETE SET NULL,
        module_id INTEGER REFERENCES modules(id) ON DELETE SET NULL
    );

    CREATE TABLE jobs (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued',   -- queued | running | done | failed
        progress REAL NOT NULL DEFAULT 0,
        message TEXT,
        ref_type TEXT,
        ref_id INTEGER,
        result TEXT NOT NULL DEFAULT '{}',
        error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    # ---- v2: grounded review of generated modules ----------------------------
    """
    ALTER TABLE modules ADD COLUMN review TEXT;
    """,
    # ---- v3: research report metadata ------------------------------------------
    """
    ALTER TABLE research_reports ADD COLUMN meta TEXT;
    """,
    # ---- v4: honest progress — real step counts instead of invented fractions ----
    """
    ALTER TABLE jobs ADD COLUMN step INTEGER;
    ALTER TABLE jobs ADD COLUMN steps INTEGER;
    ALTER TABLE jobs ADD COLUMN stage_started_at TEXT;
    """,
    # ---- v5: per-equation recognition results ---------------------------------------
    """
    ALTER TABLE note_pages ADD COLUMN math_checks TEXT;
    """,
    # ---- v6: relevance-ranked discovery; subject-based note organisation ---------------
    """
    ALTER TABLE discoveries ADD COLUMN query TEXT;
    ALTER TABLE discoveries ADD COLUMN topic_en TEXT;
    ALTER TABLE discoveries ADD COLUMN relation TEXT;
    -- sehr_hoch | hoch | ergaenzend
    ALTER TABLE discoveries ADD COLUMN relevance TEXT;
    -- JSON: criteria, similarity, reasons
    ALTER TABLE discoveries ADD COLUMN assessment TEXT;
    -- JSON: verified sources (title, url, institution, kind)
    ALTER TABLE discoveries ADD COLUMN sources TEXT;

    CREATE TABLE subjects (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        parent_id INTEGER REFERENCES subjects(id) ON DELETE CASCADE,
        key TEXT NOT NULL,
        origin TEXT NOT NULL DEFAULT 'auto',                    -- auto | user
        created_at TEXT NOT NULL,
        UNIQUE (parent_id, key)
    );
    CREATE TABLE note_subjects (
        note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
        role TEXT NOT NULL DEFAULT 'primary',                   -- primary | secondary
        confidence REAL,
        state TEXT NOT NULL DEFAULT 'auto',                     -- auto | suggested | user
        reason TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (note_id, subject_id)
    );
    CREATE INDEX idx_note_subjects_subject ON note_subjects(subject_id);
    -- JSON: last automatic analysis
    ALTER TABLE notes ADD COLUMN classification TEXT;
    ALTER TABLE notes ADD COLUMN content_hash TEXT;
    ALTER TABLE notes ADD COLUMN duplicate_of INTEGER;
    -- handwritten | pdf | typed | research | document
    ALTER TABLE notes ADD COLUMN doc_type TEXT;
    """,
    # ---- v7: note → concept links carry the passage that justifies them ----------------------------
    """
    ALTER TABLE note_concepts ADD COLUMN evidence TEXT;
    """,
    # ---- v8: handwritten notes → LaTeX studio; personal handwriting profile ------------------------------
    """
    CREATE TABLE hw_documents (
        id INTEGER PRIMARY KEY,
        title TEXT NOT NULL,
        name TEXT NOT NULL,                       -- file stem of <name>.tex / <name>.pdf
        subject TEXT,
        lang TEXT NOT NULL DEFAULT 'de',
        doc_date TEXT,
        dir TEXT NOT NULL,                        -- folder relative to the data directory
        source_files TEXT NOT NULL DEFAULT '[]',  -- JSON: original file names (the originals are never modified)
        page_count INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'imported',  -- imported | processing | ready | failed | interrupted
        stage TEXT,
        confidence REAL,
        review_open INTEGER NOT NULL DEFAULT 0,
        figure_count INTEGER NOT NULL DEFAULT 0,
        figures_reconstructed INTEGER NOT NULL DEFAULT 0,
        compile_ok INTEGER,
        compile_errors TEXT,                      -- JSON list of the last failed compilation
        compiled_at TEXT,
        source_edited_at TEXT,
        note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
        meta TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE hw_items (
        id INTEGER PRIMARY KEY,
        doc_id INTEGER NOT NULL REFERENCES hw_documents(id) ON DELETE CASCADE,
        page INTEGER,
        kind TEXT NOT NULL,                       -- word | inline_math | display_math | figure
        reading TEXT,
        alternatives TEXT NOT NULL DEFAULT '[]',
        crop TEXT,
        bbox TEXT,
        status TEXT NOT NULL DEFAULT 'open',      -- open | confirmed | corrected | dismissed
        corrected TEXT,
        meta TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        updated_at TEXT
    );
    CREATE INDEX idx_hw_items_doc ON hw_items(doc_id, status);
    CREATE TABLE hw_samples (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,                       -- line | word | equation | symbol
        image TEXT NOT NULL,                      -- crop, relative to the profile folder
        machine TEXT,                             -- what the recogniser read
        text TEXT,                                -- transcription confirmed by the learner (NULL while pending)
        status TEXT NOT NULL DEFAULT 'pending',   -- pending | confirmed | rejected
        origin TEXT NOT NULL,                     -- correction | confirmation | training_review
        source TEXT,                              -- original file and page
        doc_id INTEGER REFERENCES hw_documents(id) ON DELETE SET NULL,
        confidence REAL,
        meta TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL,
        confirmed_at TEXT
    );
    CREATE INDEX idx_hw_samples_status ON hw_samples(status, kind);
    """,
    # V6 — learning from corrections: hw_samples is the learning store (one row per verified example); a version log
    # (every add / disable / enable / rollback) and a usage log (every time an example influenced a recognition)
    """
    ALTER TABLE hw_samples ADD COLUMN category TEXT;
    ALTER TABLE hw_samples ADD COLUMN page INTEGER;
    ALTER TABLE hw_samples ADD COLUMN item_box TEXT;
    ALTER TABLE hw_samples ADD COLUMN corrected_kind TEXT;
    ALTER TABLE hw_samples ADD COLUMN patterns TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE hw_samples ADD COLUMN descriptor BLOB;
    ALTER TABLE hw_samples ADD COLUMN active INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE hw_samples ADD COLUMN uses INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE hw_samples ADD COLUMN helped INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE hw_samples ADD COLUMN hurt INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE hw_learning_log (
        id INTEGER PRIMARY KEY,
        sample_id INTEGER,
        action TEXT NOT NULL,                     -- add | disable | enable | rollback | reclassify
        note TEXT,
        at TEXT NOT NULL
    );
    CREATE TABLE hw_learning_uses (
        id INTEGER PRIMARY KEY,
        sample_id INTEGER NOT NULL,
        doc_id INTEGER,
        item_id INTEGER,
        rid TEXT,
        decision TEXT NOT NULL,                   -- applied | suggested | rejected_context
        similarity REAL,
        before TEXT,
        after TEXT,
        outcome TEXT,                             -- NULL until the user reviews: kept | reverted
        at TEXT NOT NULL
    );
    CREATE INDEX idx_hw_learning_uses_sample ON hw_learning_uses(sample_id);
    """,

    # V7 — personal handwriting dictionary (single characters / symbols, only where their boundaries were certain) and
    # evaluation snapshots (learning progress over time)
    """
    CREATE TABLE hw_char_examples (
        id INTEGER PRIMARY KEY,
        sample_id INTEGER NOT NULL,
        doc_id INTEGER,
        family TEXT NOT NULL,                     -- text | math
        char TEXT NOT NULL,                       -- a letter / digit / punctuation or a maths atom (\\nu, ^{2})
        left_ctx TEXT, right_ctx TEXT,
        box TEXT NOT NULL,                        -- glyph box inside the sample crop
        image TEXT NOT NULL,                      -- glyph image, relative to the profile folder
        descriptor BLOB,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_hw_char_examples ON hw_char_examples(family, char);
    CREATE TABLE hw_learning_evals (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        corrections INTEGER, documents INTEGER, status TEXT,
        result TEXT NOT NULL                      -- JSON of learning.evaluate()
    );
    """,
    # ---- v11 (ATLAS V8): one unified Notizbuch — every document is a note; organisation with topics, genres,
    #      relationships, classification learning and rollback. Additive only: nothing is dropped or rewritten.
    """
    ALTER TABLE notes ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0;
    -- explanation | theory | exercises | solution | formulas | summary | reminder | reference | mixed
    ALTER TABLE notes ADD COLUMN genre TEXT;
    -- pdf | image | markdown | text | typed | latex
    ALTER TABLE notes ADD COLUMN source_format TEXT;
    -- where the original came from (file name(s) as imported; the original is never modified)
    ALTER TABLE notes ADD COLUMN source_path TEXT;
    ALTER TABLE notes ADD COLUMN hw_doc_id INTEGER;
    -- none | processing | partial | complete | failed
    ALTER TABLE notes ADD COLUMN recognition_status TEXT;
    ALTER TABLE notes ADD COLUMN analysed_hash TEXT;
    ALTER TABLE notes ADD COLUMN analysed_at TEXT;
    ALTER TABLE notes ADD COLUMN class_confidence REAL;
    -- topics: several per document, with the pages they occur on
    ALTER TABLE note_subjects ADD COLUMN pages TEXT;
    ALTER TABLE note_subjects ADD COLUMN evidence TEXT;
    CREATE TABLE subject_aliases (
        key TEXT PRIMARY KEY,                     -- concept_key of a name that means this category
        subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
        origin TEXT NOT NULL DEFAULT 'auto',      -- auto (synonym match) | rename | merge | user
        created_at TEXT NOT NULL
    );
    CREATE TABLE note_links (
        a INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        b INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        -- same_concept | theory_exercises | summary_of | continuation | shared_formula | prerequisite | similar_content
        kind TEXT NOT NULL,
        evidence TEXT NOT NULL,                   -- JSON: why (quotes, formula, topic, numbers)
        score REAL,
        origin TEXT NOT NULL DEFAULT 'auto',
        created_at TEXT NOT NULL,
        PRIMARY KEY (a, b, kind)
    );
    CREATE INDEX idx_note_links_b ON note_links(b);
    -- classification learning (how the user organises knowledge) — separate from handwriting learning (hw_*)
    CREATE TABLE org_feedback (
        id INTEGER PRIMARY KEY,
        note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
        action TEXT NOT NULL,                     -- assign | accept | reject | rename | merge | move | delete
        before TEXT, after TEXT,                  -- JSON
        created_at TEXT NOT NULL
    );
    CREATE TABLE org_log (
        id INTEGER PRIMARY KEY,
        note_id INTEGER,
        kind TEXT NOT NULL,                       -- analysed | applied | skipped | user | category
        data TEXT,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_org_log_note ON org_log(note_id);
    CREATE TABLE org_snapshots (
        id INTEGER PRIMARY KEY,
        label TEXT NOT NULL,
        data TEXT NOT NULL,                       -- JSON: subjects, note_subjects, aliases, links, note organisation fields
        created_at TEXT NOT NULL
    );
    """,
    # ---- v12: one stored vector per document (mean of its chunk embeddings) — duplicate and relationship checks
    #      compare documents without loading every chunk of every document
    """
    ALTER TABLE notes ADD COLUMN vector BLOB;
    ALTER TABLE notes ADD COLUMN vector_model TEXT;
    """,
    # ---- v13 (V8.1): duplicate detection from several signals, and version groups (several recognitions of one
    #      original under one canonical notebook entry; nothing is deleted, versions stay readable and restorable)
    """
    CREATE TABLE doc_fingerprints (
        note_id INTEGER PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
        file_hashes TEXT NOT NULL DEFAULT '[]',   -- JSON: sha256 of every stored original file
        file_names TEXT NOT NULL DEFAULT '[]',    -- JSON: original file names (lower case)
        page_count INTEGER,
        pdf_meta TEXT,                            -- JSON: creation date, producer, creator, title of the original PDF
        page_hashes TEXT NOT NULL DEFAULT '[]',   -- JSON: 64-bit difference hash of every page image (hex)
        computed_at TEXT NOT NULL
    );
    CREATE TABLE doc_groups (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL,                       -- exact_import | recognition_runs | rescan
        canonical_note_id INTEGER REFERENCES notes(id) ON DELETE SET NULL,
        state TEXT NOT NULL DEFAULT 'proposed',   -- proposed | confirmed | dismissed
        evidence TEXT,                            -- JSON: signals per member
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE doc_group_members (
        group_id INTEGER NOT NULL REFERENCES doc_groups(id) ON DELETE CASCADE,
        note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
        prior_status TEXT,                        -- the note's status before it became a version (restored on split)
        PRIMARY KEY (group_id, note_id)
    );
    CREATE INDEX idx_doc_group_members_note ON doc_group_members(note_id);
    """,
]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Database:
    """Thread-safe-ish wrapper: one connection per thread, WAL mode."""

    def __init__(self, paths: Paths):
        self.paths = paths
        self.path = paths.db
        self._local = threading.local()
        self._write_lock = threading.RLock()
        self.recovered_from: str | None = None
        self._open_checked()

    # -- connection management ---------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = self._connect()
            self._local.conn = c
        return c

    def close(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            c.close()
            self._local.conn = None

    def _open_checked(self) -> None:
        """Open, verify integrity, recover from the newest good backup if corrupt, migrate."""
        if self.path.exists():
            ok, detail = self._integrity_ok(self.path)
            if not ok:
                self.recovered_from = self._recover(detail)
        self.migrate()

    @staticmethod
    def _integrity_ok(path: Path) -> tuple[bool, str]:
        try:
            c = sqlite3.connect(path)
            try:
                row = c.execute("PRAGMA integrity_check").fetchone()
                fk = c.execute("PRAGMA foreign_key_check").fetchall()
            finally:
                c.close()
            if row and row[0] == "ok" and not fk:
                return True, "ok"
            return False, f"integrity={row[0] if row else '?'} fk_violations={len(fk)}"
        except sqlite3.DatabaseError as e:
            return False, str(e)

    def _recover(self, detail: str) -> str | None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        quarantine = self.paths.backups / f"corrupt-{stamp}.db"
        shutil.move(str(self.path), quarantine)
        for ext in ("-wal", "-shm"):
            side = Path(str(self.path) + ext)
            if side.exists():
                shutil.move(str(side), str(quarantine) + ext)
        for b in self.list_backups():
            ok, _ = self._integrity_ok(Path(b["path"]))
            if ok:
                shutil.copy2(b["path"], self.path)
                (self.paths.logs / "recovery.log").open("a").write(
                    f"{now_iso()} corrupt db quarantined to {quarantine.name} ({detail}); restored {b['name']}\n"
                )
                return b["name"]
        (self.paths.logs / "recovery.log").open("a").write(
            f"{now_iso()} corrupt db quarantined to {quarantine.name} ({detail}); no valid backup, started fresh\n"
        )
        return None

    def migrate(self) -> int:
        with self._write_lock:
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            if 0 < version < len(MIGRATIONS):
                try:                      # a schema change of an existing database: keep the state before it
                    self.backup(f"pre-migration-{version + 1}")
                except Exception:  # noqa: BLE001 - the migration itself is transactional
                    pass
            for i, script in enumerate(MIGRATIONS[version:], start=version + 1):
                self.conn.execute("BEGIN")
                try:
                    for stmt in _split_sql(script):
                        self.conn.execute(stmt)
                    self.conn.execute(f"PRAGMA user_version = {i}")
                    self.conn.execute("COMMIT")
                except Exception:
                    self.conn.execute("ROLLBACK")
                    raise
            return self.conn.execute("PRAGMA user_version").fetchone()[0]

    # -- query helpers --------------------------------------------------------
    def q(self, sql: str, params: Iterable[Any] | dict = ()) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: Iterable[Any] | dict = ()) -> dict | None:
        r = self.conn.execute(sql, params).fetchone()
        return dict(r) if r else None

    def scalar(self, sql: str, params: Iterable[Any] | dict = ()) -> Any:
        r = self.conn.execute(sql, params).fetchone()
        return r[0] if r else None

    def exec(self, sql: str, params: Iterable[Any] | dict = ()) -> int:
        with self._write_lock:
            cur = self.conn.execute(sql, params)
            return cur.lastrowid if cur.lastrowid else cur.rowcount

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    # -- settings -------------------------------------------------------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        v = self.scalar("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(v) if v is not None else default

    def set_setting(self, key: str, value: Any) -> None:
        self.exec(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )

    # -- backups --------------------------------------------------------------
    def backup(self, label: str = "auto", keep: int = 14) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = self.paths.backups / f"atlas-{stamp}-{label}.db"
        src = self._connect()
        try:
            dst = sqlite3.connect(dest)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        self._prune(keep)
        return dest

    def _prune(self, keep: int) -> None:
        backups = [b for b in self.list_backups() if "pre-migration" not in b["name"]]   # kept until deleted by hand
        for b in backups[keep:]:
            Path(b["path"]).unlink(missing_ok=True)

    def list_backups(self) -> list[dict]:
        out = []
        for p in sorted(self.paths.backups.glob("atlas-*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
            out.append({"name": p.name, "path": str(p), "size": p.stat().st_size, "mtime": p.stat().st_mtime})
        return out

    def maybe_daily_backup(self) -> Path | None:
        backups = self.list_backups()
        if backups and time.time() - backups[0]["mtime"] < 20 * 3600:
            return None
        if self.scalar("SELECT count(*) FROM programmes") == 0 and self.scalar("SELECT count(*) FROM notes") == 0:
            return None
        return self.backup("daily")

    def restore(self, name: str) -> None:
        src = self.paths.backups / name
        if not src.exists() or "/" in name:
            raise FileNotFoundError(name)
        ok, detail = self._integrity_ok(src)
        if not ok:
            raise ValueError(f"backup failed integrity check: {detail}")
        self.backup("pre-restore")
        with self._write_lock:
            self.close()
            for ext in ("-wal", "-shm"):
                Path(str(self.path) + ext).unlink(missing_ok=True)
            shutil.copy2(src, self.path)
            self.migrate()

    def integrity_report(self) -> dict:
        ok, detail = self._integrity_ok(self.path)
        return {"ok": ok, "detail": detail, "schema_version": self.scalar("PRAGMA user_version")}


def _split_sql(script: str) -> list[str]:
    """Split a migration into statements, keeping trigger bodies intact."""
    stmts, buf, depth = [], [], 0
    for line in script.splitlines():
        s = line.strip()
        if not s or s.startswith("--"):
            continue
        buf.append(line)
        up = s.upper()
        if up.startswith("CREATE TRIGGER"):
            depth += 1
        if depth and up.startswith("END;"):
            depth -= 1
            stmts.append("\n".join(buf))
            buf = []
            continue
        if not depth and s.endswith(";"):
            stmts.append("\n".join(buf))
            buf = []
    if buf and "".join(buf).strip():
        stmts.append("\n".join(buf))
    return stmts


def jloads(s: str | None, default: Any = None) -> Any:
    if s is None or s == "":
        return default
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default


def jdumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)
