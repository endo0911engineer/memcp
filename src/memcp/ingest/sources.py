"""Source registry — maps agent log directories to their parsers.

To add a new agent (e.g. Cursor):
1. Create src/memcp/ingest/parsers/cursor.py implementing ParseFn.
2. Add a "cursor" block to config.yaml under ``sources:``.
3. Register it in ``get_sources()`` below.
"""

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from memcp.config import Config
from memcp.ingest.parsers.base import ParseFn


@dataclass
class Source:
    name: str
    scan_dir: Path
    parse_fn: ParseFn
    enabled: bool = True
    since: datetime | None = None


def get_sources(cfg: Config) -> list[Source]:
    """Return enabled sources from *cfg*, each carrying the right parser."""
    sources: list[Source] = []
    raw = cfg.sources

    # ── Claude Code ───────────────────────────────────────────────────────────
    cc = raw.get("claude_code", {})
    if isinstance(cc, dict) and cc.get("enabled", True):
        from memcp.ingest.parsers.claude import parse as claude_parse

        scan_dir = Path(str(cc.get("scan_dir", "~/.claude/projects"))).expanduser()
        since_raw = cc.get("since")
        since = datetime.fromisoformat(str(since_raw)) if since_raw else None
        sources.append(
            Source(name="claude_code", scan_dir=scan_dir, parse_fn=claude_parse, since=since)
        )

    # ── Codex CLI ─────────────────────────────────────────────────────────────
    codex = raw.get("codex", {})
    if isinstance(codex, dict) and codex.get("enabled", True):
        from memcp.ingest.parsers.codex import parse as codex_parse

        scan_dir = Path(str(codex.get("scan_dir", "~/.codex/sessions"))).expanduser()
        since_raw = codex.get("since")
        since = datetime.fromisoformat(str(since_raw)) if since_raw else None
        sources.append(Source(name="codex", scan_dir=scan_dir, parse_fn=codex_parse, since=since))

    # ── Future agents ─────────────────────────────────────────────────────────
    # cursor = raw.get("cursor", {})
    # if isinstance(cursor, dict) and cursor.get("enabled", False):
    #     from memcp.ingest.parsers.cursor import parse as cursor_parse
    #     scan_dir = Path(str(cursor.get("scan_dir", "~/.cursor/logs"))).expanduser()
    #     sources.append(Source(name="cursor", scan_dir=scan_dir, parse_fn=cursor_parse))

    return sources


def resolve_source(cfg: Config, path: Path) -> Source | None:
    """Return the configured Source whose scan_dir contains *path*, if any.

    Used by manual single-file ingestion entry points (the `ingest` CLI
    command, the `ingest_session` MCP tool) to pick the right parser instead
    of guessing — unlike `ingest-new`, which already knows a log's source
    because it found it by walking that source's scan_dir directly.
    """
    resolved = _normalize(path)
    for source in get_sources(cfg):
        try:
            resolved.relative_to(_normalize(source.scan_dir))
        except ValueError:
            continue
        return source
    return None


def _normalize(path: Path) -> Path:
    """Absolute, lexically-normalized path — deliberately does not resolve symlinks.

    `Path.resolve()` follows symlinks, which can make a path nested under a
    scan_dir (via a symlinked subdirectory, or a symlinked ancestor like
    macOS's /tmp -> /private/tmp) appear to live somewhere else entirely once
    dereferenced, even though it's genuinely inside the scan_dir as written.
    Paths reaching `resolve_source` come from `rglob`-style directory walks
    or are copied from one, so comparing them as written (after only
    expanding `~` and collapsing `..`/`.`) matches how they were actually
    discovered.
    """
    return Path(os.path.abspath(path.expanduser()))
