import sqlite3
from dataclasses import dataclass

from memcp.storage.models import Session
from memcp.storage.repository import row_to_session

# The trigram tokenizer indexes overlapping 3-character windows, so it can
# never match a query token shorter than this — such tokens are applied as a
# LIKE filter instead (see _search).
_MIN_TRIGRAM_LEN = 3

# Escapes SQLite LIKE wildcards in a token before wrapping it in %...% —
# without this, a token containing a literal "_" or "%" would match anything
# in that position instead of the literal character.
_LIKE_ESCAPE_CHAR = "\\"

# Standard NLTK English stopword list, plus a common Japanese function-word
# list (particles, auxiliary verbs, demonstratives — modeled on SlothLib's
# Japanese stopword list). Filtering these out before building the FTS query
# keeps filler words in conversational queries ("why did we...", "〜だっけ")
# from being required match terms — see _strip_stopwords.
_STOPWORDS_EN = frozenset(
    """
    i me my myself we our ours ourselves you you're you've you'll you'd your
    yours yourself yourselves he him his himself she she's her hers herself
    it it's its itself they them their theirs themselves what which who whom
    this that that'll these those am is are was were be been being have has
    had having do does did doing a an the and but if or because as until
    while of at by for with about against between into through during before
    after above below to from up down in out on off over under again further
    then once here there when where why how all any both each few more most
    other some such no nor not only own same so than too very s t can will
    just don don't should should've now d ll m o re ve y ain aren aren't
    couldn couldn't didn didn't doesn doesn't hadn hadn't hasn hasn't haven
    haven't isn isn't ma mightn mightn't mustn mustn't needn needn't shan
    shan't shouldn shouldn't wasn wasn't weren weren't won won't wouldn
    wouldn't
    """.split()
)

_STOPWORDS_JA = frozenset(
    """
    これ それ あれ この その あの ここ そこ あそこ こちら どこ だれ 誰
    なに 何 私 貴方 あなた 我々 私達 あなた方 彼女 彼 です ます した して
    いる います ある あります なる なります できる できます という
    といった という事 という事は など なので なんで だっけ だろう
    でしょう かもしれない けど けれど けれども しかし また および
    または もしくは ただし なお さて ところで ちなみに つまり すなわち
    たとえば もの こと とき ため よう これら それら は が を に で と
    も の か や へ より まで から な だ である ない ん なら たら ば ても
    でも し なり つつ ながら
    """.split()
)

_STOPWORDS = _STOPWORDS_EN | _STOPWORDS_JA


@dataclass
class SearchResult:
    session: Session
    snippet: str
    rank: float


def search(conn: sqlite3.Connection, query: str, limit: int = 5) -> list[SearchResult]:
    """Full-text search over session content. Returns sessions ranked by relevance.

    Tokens of 3+ characters are matched via the FTS5 trigram index (ranked,
    with a real snippet). Shorter tokens — common for 1-2 character
    Japanese/Chinese words, which trigram can never match — are applied as
    additional LIKE filters instead. If every token is short, there's no
    long token left to anchor an indexed FTS query, so the whole search
    falls back to an unranked LIKE scan ordered by recency.
    """
    tokens = _strip_stopwords(_tokenize(query))
    if not tokens:
        return []

    long_tokens = [t for t in tokens if len(t) >= _MIN_TRIGRAM_LEN]
    short_tokens = [t for t in tokens if len(t) < _MIN_TRIGRAM_LEN]

    if long_tokens:
        return _search_fts(conn, long_tokens, short_tokens, limit)
    return _search_like(conn, tokens, limit)


def _tokenize(query: str) -> list[str]:
    """Split on whitespace and strip stray double-quotes from each token.

    Stripping quotes keeps user input from breaking FTS5 phrase syntax
    (e.g. hello"world → helloworld) once each token is quoted below.
    """
    return [clean for token in query.split() if (clean := token.replace('"', ""))]


def _strip_stopwords(tokens: list[str]) -> list[str]:
    """Drop filler words (see _STOPWORDS) so they don't become required match
    terms in a conversational query. Falls back to the unfiltered tokens if
    every token is a stopword, so a query has something to anchor on."""
    filtered = [t for t in tokens if t.lower() not in _STOPWORDS]
    return filtered if filtered else tokens


def _escape_like(token: str) -> str:
    return (
        token.replace(_LIKE_ESCAPE_CHAR, _LIKE_ESCAPE_CHAR * 2)
        .replace("%", f"{_LIKE_ESCAPE_CHAR}%")
        .replace("_", f"{_LIKE_ESCAPE_CHAR}_")
    )


def _search_fts(
    conn: sqlite3.Connection, long_tokens: list[str], short_tokens: list[str], limit: int
) -> list[SearchResult]:
    # OR rather than AND: a conversational query shouldn't need every long
    # token to literally appear in the same session. bm25 ranking (fts.rank
    # below) already scores sessions matching more/rarer terms higher, so
    # partial matches still surface — instead of the whole search going empty
    # because one word in the sentence isn't a literal match.
    match_query = " OR ".join(f'"{t}"' for t in long_tokens)
    like_clause = "".join(
        f" AND fts.body LIKE ? ESCAPE '{_LIKE_ESCAPE_CHAR}'" for _ in short_tokens
    )
    params: list[object] = [match_query]
    params += [f"%{_escape_like(t)}%" for t in short_tokens]
    params.append(limit)

    rows = conn.execute(
        f"""
        SELECT s.*, fts.rank,
               snippet(sessions_fts, 1, '', '', '...', 20) AS snippet
        FROM sessions_fts fts
        JOIN sessions s ON s.id = fts.session_id
        WHERE sessions_fts MATCH ? {like_clause}
        ORDER BY fts.rank
        LIMIT ?
        """,
        params,
    ).fetchall()

    return [
        SearchResult(
            session=row_to_session(row),
            snippet=row["snippet"],
            rank=row["rank"],
        )
        for row in rows
    ]


def _search_like(conn: sqlite3.Connection, tokens: list[str], limit: int) -> list[SearchResult]:
    """Fallback for queries where every token is shorter than the trigram
    minimum (3 chars) — no long token exists to anchor an indexed FTS
    query, so this scans sessions_fts's stored body text directly with
    LIKE instead. There's no FTS relevance score here, so results are
    ordered by session recency instead.
    """
    where = " AND ".join([f"fts.body LIKE ? ESCAPE '{_LIKE_ESCAPE_CHAR}'"] * len(tokens))
    params: list[object] = [f"%{_escape_like(t)}%" for t in tokens]
    rows = conn.execute(
        f"""
        SELECT s.*, fts.body
        FROM sessions_fts fts
        JOIN sessions s ON s.id = fts.session_id
        WHERE {where}
        ORDER BY s.started_at DESC
        LIMIT ?
        """,
        (*params, limit),
    ).fetchall()

    return [
        SearchResult(
            session=row_to_session(row),
            snippet=_manual_snippet(row["body"], tokens),
            rank=0.0,
        )
        for row in rows
    ]


def _manual_snippet(body: str, tokens: list[str], window: int = 60) -> str:
    """Best-effort snippet around the first matching token — no snippet()
    SQL function is available outside an FTS5 MATCH query."""
    for token in tokens:
        idx = body.find(token)
        if idx != -1:
            start = max(0, idx - window)
            end = min(len(body), idx + len(token) + window)
            return body[start:end]
    return body[:window]
