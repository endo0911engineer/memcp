import sqlite3
from datetime import datetime

from .models import Message, Session, ToolCall


def _fmt(dt: datetime) -> str:
    return dt.isoformat()


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


def row_to_session(row: sqlite3.Row) -> Session:
    return Session(
        id=row["id"],
        repository=row["repository"],
        branch=row["branch"],
        started_at=_parse(row["started_at"]),
        ended_at=_parse(row["ended_at"]) if row["ended_at"] else None,
        title=row["title"],
        path=row["path"],
    )


def session_exists(conn: sqlite3.Connection, session_id: str) -> bool:
    row = conn.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return row is not None


def _build_body(
    title: str,
    repository: str,
    branch: str,
    message_contents: list[str],
    tool_call_texts: list[str],
) -> str:
    parts = [title, repository, branch] + message_contents + tool_call_texts
    return " ".join(filter(None, parts))


def insert_session(
    conn: sqlite3.Connection,
    session: Session,
    messages: list[Message],
    tool_calls: list[ToolCall],
) -> None:
    with conn:
        conn.execute(
            """
            INSERT INTO sessions (id, repository, branch, started_at, ended_at, title, path)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session.id,
                session.repository,
                session.branch,
                _fmt(session.started_at),
                _fmt(session.ended_at) if session.ended_at else None,
                session.title,
                session.path,
            ),
        )
        conn.executemany(
            "INSERT INTO messages (id, session_id, role, content, timestamp)"
            " VALUES (?, ?, ?, ?, ?)",
            [(m.id, m.session_id, m.role, m.content, _fmt(m.timestamp)) for m in messages],
        )
        conn.executemany(
            "INSERT INTO tool_calls (id, session_id, tool_name, arguments, result)"
            " VALUES (?, ?, ?, ?, ?)",
            [(tc.id, tc.session_id, tc.tool_name, tc.arguments, tc.result) for tc in tool_calls],
        )

        body = _build_body(
            session.title,
            session.repository,
            session.branch,
            [m.content for m in messages],
            [f"{tc.tool_name} {tc.arguments}" for tc in tool_calls],
        )
        conn.execute(
            "INSERT INTO sessions_fts(session_id, body) VALUES (?, ?)",
            (session.id, body),
        )


def rebuild_fts_index(conn: sqlite3.Connection) -> None:
    """Repopulate sessions_fts from sessions/messages/tool_calls.

    Used when sessions_fts is dropped and recreated with a different
    tokenizer (see storage/db.py's _ensure_fts_schema) — the FTS index is
    derived data, so it can always be rebuilt from the tables that hold the
    actual source of truth.
    """
    with conn:
        conn.execute("DELETE FROM sessions_fts")
        for session_row in conn.execute("SELECT id, title, repository, branch FROM sessions"):
            session_id = session_row["id"]
            messages = conn.execute(
                "SELECT content FROM messages WHERE session_id = ?", (session_id,)
            ).fetchall()
            tool_calls = conn.execute(
                "SELECT tool_name, arguments FROM tool_calls WHERE session_id = ?",
                (session_id,),
            ).fetchall()
            body = _build_body(
                session_row["title"],
                session_row["repository"],
                session_row["branch"],
                [m["content"] for m in messages],
                [f"{tc['tool_name']} {tc['arguments']}" for tc in tool_calls],
            )
            conn.execute(
                "INSERT INTO sessions_fts(session_id, body) VALUES (?, ?)",
                (session_id, body),
            )


def get_session(conn: sqlite3.Connection, session_id: str) -> Session | None:
    row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return row_to_session(row) if row else None


def get_messages(conn: sqlite3.Connection, session_id: str) -> list[Message]:
    rows = conn.execute(
        "SELECT * FROM messages WHERE session_id = ? ORDER BY timestamp", (session_id,)
    ).fetchall()
    return [
        Message(
            id=row["id"],
            session_id=row["session_id"],
            role=row["role"],
            content=row["content"],
            timestamp=_parse(row["timestamp"]),
        )
        for row in rows
    ]


def get_messages_matching(
    conn: sqlite3.Connection,
    session_id: str,
    query: str,
    limit: int = 20,
) -> list[Message]:
    """Return messages within a session whose content contains any query term."""
    all_messages = get_messages(conn, session_id)
    terms = [t.lower() for t in query.split() if t]
    matched = [m for m in all_messages if any(term in m.content.lower() for term in terms)]
    return matched[:limit]


def get_tool_calls(conn: sqlite3.Connection, session_id: str) -> list[ToolCall]:
    rows = conn.execute("SELECT * FROM tool_calls WHERE session_id = ?", (session_id,)).fetchall()
    return [
        ToolCall(
            id=row["id"],
            session_id=row["session_id"],
            tool_name=row["tool_name"],
            arguments=row["arguments"],
            result=row["result"],
        )
        for row in rows
    ]


def list_recent(conn: sqlite3.Connection, limit: int = 10) -> list[Session]:
    rows = conn.execute(
        "SELECT * FROM sessions ORDER BY started_at DESC LIMIT ?", (limit,)
    ).fetchall()
    return [row_to_session(row) for row in rows]
