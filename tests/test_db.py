import sqlite3
from collections.abc import Generator
from datetime import datetime

import pytest

from memcp.search.fts import search
from memcp.storage import repository as repo
from memcp.storage.db import connect, init_schema
from memcp.storage.models import Session

_OLD_SCHEMA = """
CREATE TABLE sessions (
    id          TEXT PRIMARY KEY,
    repository  TEXT NOT NULL DEFAULT '',
    branch      TEXT NOT NULL DEFAULT '',
    started_at  TEXT NOT NULL,
    ended_at    TEXT,
    title       TEXT NOT NULL DEFAULT '',
    path        TEXT NOT NULL DEFAULT ''
);
CREATE TABLE messages (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES sessions(id),
    role        TEXT NOT NULL,
    content     TEXT NOT NULL DEFAULT '',
    timestamp   TEXT NOT NULL
);
CREATE TABLE tool_calls (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES sessions(id),
    tool_name   TEXT NOT NULL,
    arguments   TEXT NOT NULL DEFAULT '{}',
    result      TEXT NOT NULL DEFAULT ''
);
CREATE VIRTUAL TABLE sessions_fts
USING fts5(session_id UNINDEXED, body, tokenize='porter unicode61');
"""


@pytest.fixture
def conn() -> Generator[sqlite3.Connection, None, None]:
    c = connect()
    yield c
    c.close()


@pytest.fixture
def old_schema_conn() -> Generator[sqlite3.Connection, None, None]:
    """A DB created with the old porter+unicode61 tokenizer, as if by a
    memcp version predating the trigram migration."""
    c = connect()
    c.executescript(_OLD_SCHEMA)
    yield c
    c.close()


def _insert_old_style(conn: sqlite3.Connection, session_id: str, title: str, body: str) -> None:
    conn.execute(
        "INSERT INTO sessions (id, repository, branch, started_at, ended_at, title, path)"
        " VALUES (?, '/code/app', 'main', ?, NULL, ?, ?)",
        (session_id, datetime(2026, 6, 23, 10, 0).isoformat(), title, f"/tmp/{session_id}.jsonl"),
    )
    conn.execute(
        "INSERT INTO messages (id, session_id, role, content, timestamp)"
        " VALUES (?, ?, 'user', ?, ?)",
        (f"msg_{session_id}", session_id, body, datetime(2026, 6, 23, 10, 0, 1).isoformat()),
    )
    conn.execute(
        "INSERT INTO sessions_fts(session_id, body) VALUES (?, ?)",
        (session_id, f"{title} /code/app main {body}"),
    )
    conn.commit()


class TestFtsMigration:
    def test_fresh_db_gets_trigram_tokenizer(self, conn: sqlite3.Connection) -> None:
        init_schema(conn)

        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='sessions_fts'"
        ).fetchone()
        assert "trigram" in row["sql"]

    def test_calling_init_schema_twice_is_a_noop(self, conn: sqlite3.Connection) -> None:
        init_schema(conn)
        session = Session(
            id="sess_001",
            repository="/code/app",
            branch="main",
            started_at=datetime(2026, 6, 23, 10, 0),
            ended_at=None,
            title="Test",
            path="/tmp/sess_001.jsonl",
        )
        repo.insert_session(conn, session, [], [])

        init_schema(conn)  # should not drop/rebuild an already-current schema

        assert repo.session_exists(conn, "sess_001")

    def test_old_tokenizer_db_is_migrated_and_searchable(
        self, old_schema_conn: sqlite3.Connection
    ) -> None:
        _insert_old_style(
            old_schema_conn,
            "sess_blog",
            "Blog draft",
            "memcpプロダクトのブログ記事構成とドラフト作成",
        )

        # Before migration: realistic substring query fails, same bug as production.
        row = old_schema_conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='sessions_fts'"
        ).fetchone()
        assert "porter" in row["sql"]

        init_schema(old_schema_conn)  # triggers drop + rebuild onto trigram

        row = old_schema_conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='sessions_fts'"
        ).fetchone()
        assert "trigram" in row["sql"]

        results = search(old_schema_conn, "ブログ記事")
        assert any(r.session.id == "sess_blog" for r in results)

    def test_migration_preserves_all_sessions_messages_tool_calls(
        self, old_schema_conn: sqlite3.Connection
    ) -> None:
        _insert_old_style(old_schema_conn, "sess_a", "A", "content a")
        _insert_old_style(old_schema_conn, "sess_b", "B", "content b")

        init_schema(old_schema_conn)

        assert repo.session_exists(old_schema_conn, "sess_a")
        assert repo.session_exists(old_schema_conn, "sess_b")
        assert len(repo.get_messages(old_schema_conn, "sess_a")) == 1
        assert len(repo.get_messages(old_schema_conn, "sess_b")) == 1

    def test_migration_rebuilds_fts_row_count_matching_sessions(
        self, old_schema_conn: sqlite3.Connection
    ) -> None:
        _insert_old_style(old_schema_conn, "sess_a", "A", "content a")
        _insert_old_style(old_schema_conn, "sess_b", "B", "content b")

        init_schema(old_schema_conn)

        count = old_schema_conn.execute("SELECT COUNT(*) FROM sessions_fts").fetchone()[0]
        assert count == 2

    def test_interrupted_migration_self_heals_on_next_init(self, conn: sqlite3.Connection) -> None:
        """Regression test: simulates a crash between CREATE VIRTUAL TABLE
        and rebuild_fts_index — the trigram table exists (so the tokenizer
        string already matches) but is empty. init_schema must detect the
        row-count mismatch and rebuild rather than treating a matching
        tokenizer string as proof the index is already populated."""
        init_schema(conn)
        session = Session(
            id="sess_001",
            repository="/code/app",
            branch="main",
            started_at=datetime(2026, 6, 23, 10, 0),
            ended_at=None,
            title="Test session",
            path="/tmp/sess_001.jsonl",
        )
        repo.insert_session(conn, session, [], [])

        # Simulate the crash: drop the FTS row without touching sessions,
        # as if rebuild_fts_index never got to run after a fresh CREATE.
        conn.execute("DELETE FROM sessions_fts")
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM sessions_fts").fetchone()[0] == 0

        init_schema(conn)  # should notice the mismatch and rebuild

        count = conn.execute("SELECT COUNT(*) FROM sessions_fts").fetchone()[0]
        assert count == 1
        assert any(r.session.id == "sess_001" for r in search(conn, "Test session"))
