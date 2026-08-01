import sqlite3
from collections.abc import Generator
from datetime import datetime

import pytest

from memcp.search.fts import search
from memcp.storage import repository as repo
from memcp.storage.db import connect, init_schema
from memcp.storage.models import Message, Session, ToolCall


@pytest.fixture
def conn() -> Generator[sqlite3.Connection, None, None]:
    c = connect()
    init_schema(c)
    yield c
    c.close()


def _insert(
    conn: sqlite3.Connection,
    id: str,
    title: str,
    messages: list[str],
    tool_calls: list[tuple[str, str]] | None = None,
    repository: str = "github.com/acme/backend",
) -> None:
    session = Session(
        id=id,
        repository=repository,
        branch="main",
        started_at=datetime(2026, 6, 23, 10, 0),
        ended_at=None,
        title=title,
        path=f"/tmp/{id}.jsonl",
    )
    msgs = [
        Message(
            id=f"msg_{id}_{i}",
            session_id=id,
            role="user" if i % 2 == 0 else "assistant",
            content=content,
            timestamp=datetime(2026, 6, 23, 10, i),
        )
        for i, content in enumerate(messages)
    ]
    tcs = [
        ToolCall(
            id=f"tc_{id}_{i}",
            session_id=id,
            tool_name=name,
            arguments=args,
            result="",
        )
        for i, (name, args) in enumerate(tool_calls or [])
    ]
    repo.insert_session(conn, session, msgs, tcs)


class TestSearch:
    def test_finds_session_by_message_content(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_jwt", "Auth work", ["Implement JWT authentication with RS256"])
        _insert(conn, "sess_other", "Other work", ["Fix the database connection timeout"])

        results = search(conn, "JWT")
        assert len(results) == 1
        assert results[0].session.id == "sess_jwt"

    def test_finds_session_by_title(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_redis", "Redis Lock Investigation", ["checking deadlock"])
        _insert(conn, "sess_db", "DB migration", ["alter table users"])

        results = search(conn, "Redis")
        assert len(results) == 1
        assert results[0].session.id == "sess_redis"

    def test_finds_session_by_tool_call(self, conn: sqlite3.Connection) -> None:
        _insert(
            conn,
            "sess_read",
            "File editing",
            ["let me read the file"],
            tool_calls=[("read_file", '{"path": "src/auth.py"}')],
        )
        _insert(conn, "sess_other", "Other", ["unrelated content"])

        results = search(conn, "auth.py")
        assert len(results) == 1
        assert results[0].session.id == "sess_read"

    def test_finds_session_by_repository(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_a", "Work A", ["hello"], repository="github.com/acme/payments")
        _insert(conn, "sess_b", "Work B", ["hello"], repository="github.com/acme/backend")

        results = search(conn, "payments")
        assert len(results) == 1
        assert results[0].session.id == "sess_a"

    def test_returns_empty_for_no_match(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_a", "Some session", ["nothing relevant"])

        assert search(conn, "xyzzy") == []

    def test_respects_limit(self, conn: sqlite3.Connection) -> None:
        for i in range(5):
            _insert(conn, f"sess_{i}", f"Session {i}", ["JWT token authentication"])

        results = search(conn, "JWT", limit=3)
        assert len(results) == 3

    def test_multi_word_query(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_race", "Race fix", ["race condition in payment processor"])
        _insert(conn, "sess_other", "Other", ["race unrelated"])

        results = search(conn, "race condition")
        assert any(r.session.id == "sess_race" for r in results)

    def test_result_has_snippet(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_jwt", "Auth", ["Implement JWT authentication"])

        results = search(conn, "JWT")
        assert results[0].snippet != ""

    def test_empty_db_returns_empty(self, conn: sqlite3.Connection) -> None:
        assert search(conn, "anything") == []


class TestCJKSearch:
    """Regression coverage for the porter+unicode61 tokenizer bug: whole runs
    of Japanese/Chinese text used to index as a single token, so realistic
    substring queries never matched. trigram fixes 3+ char queries; a LIKE
    fallback covers common 1-2 char Japanese words that trigram can't."""

    def test_japanese_substring_match(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_blog", "Blog draft", ["memcpプロダクトのブログ記事構成とドラフト作成"])
        _insert(conn, "sess_other", "Other", ["unrelated english content"])

        results = search(conn, "ブログ記事")
        assert any(r.session.id == "sess_blog" for r in results)

    def test_english_word_adjacent_to_japanese_still_matches(
        self, conn: sqlite3.Connection
    ) -> None:
        _insert(conn, "sess_readme", "README work", ["READMEを書いた"])

        results = search(conn, "README")
        assert any(r.session.id == "sess_readme" for r in results)

    def test_short_japanese_query_falls_back_to_like(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_article", "Blog", ["今週は記事を書いた"])
        _insert(conn, "sess_other", "Other", ["何も関係ない内容"])

        results = search(conn, "記事")
        assert any(r.session.id == "sess_article" for r in results)

    def test_short_query_result_still_has_snippet(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_article", "Blog", ["今週は記事を書いた"])

        results = search(conn, "記事")
        assert results[0].snippet != ""

    def test_mixed_length_query_requires_both_long_and_short_tokens(
        self, conn: sqlite3.Connection
    ) -> None:
        _insert(conn, "sess_readme", "README", ["READMEを書いた記事"])
        _insert(conn, "sess_readme_only", "README only", ["READMEだけ更新した"])

        results = search(conn, "README 記事")
        result_ids = {r.session.id for r in results}
        assert "sess_readme" in result_ids
        assert "sess_readme_only" not in result_ids

    def test_mixed_length_query_keeps_fts_ranking(self, conn: sqlite3.Connection) -> None:
        """A short CJK token alongside a long token must not downgrade the
        whole query to the unranked LIKE-only fallback — the long token
        should still anchor a ranked FTS match."""
        _insert(conn, "sess_match", "README", ["READMEを書いた記事"])

        results = search(conn, "README 記事")
        assert results[0].rank != 0.0

    def test_all_short_tokens_uses_pure_like_fallback(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_a", "A", ["今週は記事を書いた"])
        _insert(conn, "sess_b", "B", ["記事はまだ無い作業中"])

        results = search(conn, "記事 作業")
        result_ids = {r.session.id for r in results}
        assert "sess_b" in result_ids
        assert "sess_a" not in result_ids

    def test_like_query_with_underscore_does_not_match_wildcard(
        self, conn: sqlite3.Connection
    ) -> None:
        """Regression test: a literal underscore in a short (<3 char, LIKE
        fallback) query must not act as a SQL LIKE single-character
        wildcard matching any other character."""
        _insert(conn, "sess_literal", "Has underscore", ["変数名はa_bです"])
        _insert(conn, "sess_wildcard_victim", "No underscore", ["変数名はaXbです"])

        results = search(conn, "a_")  # 2 chars -> LIKE fallback, not FTS MATCH
        result_ids = {r.session.id for r in results}
        assert "sess_literal" in result_ids
        assert "sess_wildcard_victim" not in result_ids


class TestConversationalQuery:
    """A query typed as a natural sentence ('why did we pick X again?')
    shouldn't need every filler word to literally appear in the session —
    see _STOPWORDS and the OR-based match in _search_fts."""

    def test_natural_sentence_finds_session_despite_filler_words(
        self, conn: sqlite3.Connection
    ) -> None:
        _insert(
            conn,
            "sess_db",
            "DB library choice",
            ["We discussed picking SQLAlchemy for the internal tool's DB library"],
        )
        _insert(
            conn,
            "sess_unrelated",
            "Deploy notes",
            ["Notes about the deploy pipeline and internal tool release process"],
        )

        results = search(conn, "why did we pick that DB library for the internal tool again")
        result_ids = {r.session.id for r in results}
        assert "sess_db" in result_ids

    def test_japanese_natural_sentence_finds_session_despite_filler_words(
        self, conn: sqlite3.Connection
    ) -> None:
        _insert(
            conn,
            "sess_db",
            "DBライブラリ選定",
            ["社内ツールのDBライブラリはSQLAlchemyとAlembicに決定した"],
        )
        _insert(conn, "sess_other", "Other", ["関係ない別の作業メモ"])

        results = search(conn, "社内ツール DB なんで選定したんだっけ")
        result_ids = {r.session.id for r in results}
        assert "sess_db" in result_ids

    def test_all_stopword_query_does_not_crash(self, conn: sqlite3.Connection) -> None:
        _insert(conn, "sess_a", "A", ["the quick fox jumped"])

        results = search(conn, "the of and")
        assert isinstance(results, list)

    def test_multi_word_query_no_longer_requires_every_word(self, conn: sqlite3.Connection) -> None:
        """Same fixture as test_multi_word_query above, but pinning down the
        OR semantics explicitly: a session matching only one of two long
        tokens should still be returned (just ranked below a full match)."""
        _insert(conn, "sess_race", "Race fix", ["race condition in payment processor"])
        _insert(conn, "sess_race_only", "Other", ["a totally unrelated race report"])

        results = search(conn, "race condition")
        result_ids = {r.session.id for r in results}
        assert "sess_race" in result_ids
        assert "sess_race_only" in result_ids
