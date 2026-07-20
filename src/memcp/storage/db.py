import sqlite3
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id          TEXT PRIMARY KEY,
    repository  TEXT NOT NULL DEFAULT '',
    branch      TEXT NOT NULL DEFAULT '',
    started_at  TEXT NOT NULL,
    ended_at    TEXT,
    title       TEXT NOT NULL DEFAULT '',
    path        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS messages (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES sessions(id),
    role        TEXT NOT NULL,
    content     TEXT NOT NULL DEFAULT '',
    timestamp   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tool_calls (
    id          TEXT PRIMARY KEY,
    session_id  TEXT NOT NULL REFERENCES sessions(id),
    tool_name   TEXT NOT NULL,
    arguments   TEXT NOT NULL DEFAULT '{}',
    result      TEXT NOT NULL DEFAULT ''
);
"""

# `porter unicode61` never segments CJK text (whole runs of Japanese/Chinese
# characters index as a single token), so keyword search silently fails for
# those languages. `trigram` does true substring matching instead. This is
# fixed at CREATE time, so bumping it requires dropping and rebuilding
# sessions_fts for existing databases — see _ensure_fts_schema below.
_FTS_TOKENIZER = "trigram"


def connect(path: str | Path = ":memory:") -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    _ensure_fts_schema(conn)


def _ensure_fts_schema(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='sessions_fts'"
    ).fetchone()
    table_existed = row is not None
    up_to_date = table_existed and f"tokenize='{_FTS_TOKENIZER}'" in row[0]

    # A matching tokenizer string alone doesn't prove the index was ever
    # fully populated: if a previous run crashed between CREATE and
    # rebuild_fts_index, the table exists and looks current but is empty.
    # Checking row counts catches that and self-heals instead of silently
    # leaving every pre-existing session unsearchable forever.
    if up_to_date and _fts_index_is_complete(conn):
        return

    if table_existed and not up_to_date:
        conn.execute("DROP TABLE sessions_fts")

    if not up_to_date:
        try:
            conn.execute(
                "CREATE VIRTUAL TABLE sessions_fts "
                f"USING fts5(session_id UNINDEXED, body, tokenize='{_FTS_TOKENIZER}')"
            )
        except sqlite3.OperationalError as exc:
            raise RuntimeError(
                f"This SQLite build does not support the FTS5 '{_FTS_TOKENIZER}' tokenizer "
                "(requires SQLite 3.34 or newer). Upgrade your Python/SQLite installation "
                "to use memcp."
            ) from exc

    from memcp.storage.repository import rebuild_fts_index

    rebuild_fts_index(conn)


def _fts_index_is_complete(conn: sqlite3.Connection) -> bool:
    session_count: int = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    fts_count: int = conn.execute("SELECT COUNT(*) FROM sessions_fts").fetchone()[0]
    return fts_count >= session_count
