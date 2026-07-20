# memcp — Agent Memory

Persistent memory for Claude Code. Sessions are automatically stored in a local SQLite database and exposed via MCP, so Claude can search its own history across sessions.

![memcp demo](./test-memcp.gif)

---

## The problem

Claude Code starts every session from scratch. Ask it about a bug you fixed last week, an architectural decision you made last month, or a library you evaluated last quarter — it has no idea. Every session is an island.

memcp fixes that. When a session ends, the log is automatically ingested. In the next session, Claude can search and retrieve anything from past work.

```
User: How did we handle JWT refresh token rotation in the auth service?
Claude: [calls search_memory("JWT refresh token rotation")]
        Found session from 2026-06-10 — "Auth service hardening"
        You used a sliding window with Redis for token revocation...
```

---

## How it works

```
Claude Code session ends
        │
        ▼
SessionEnd hook fires automatically
        │
        ▼
memcp ingest-new   scans configured log directories for new .jsonl files
        │
        ▼
SQLite (FTS5) stores sessions, messages, and tool calls
        │
        ▼
Next session: Claude calls search_memory / read_session via MCP
```

All data stays on your machine. No cloud, no telemetry.

---

## Requirements

- macOS or Linux
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Claude Code

---

## Quick start

```bash
git clone https://github.com/nnyannya-tech/memcp.git
cd memcp
uv tool install .
memcp setup
```

`memcp setup` will ask:

```
Ingest your existing Claude Code history too? (No = only sessions from now on) [Y/n]
```

- **Yes** — the next `ingest-new` run (on your first SessionEnd) backfills every past session log found under `scan_dir`, across all your projects.
- **No** — only sessions that end *after* this moment are ever ingested. Everything older is left alone.

Then **restart Claude Code**. That's it.

`memcp setup` does five things in one command:

1. Creates `~/.agent-memory/` and initialises the SQLite database
2. Writes a default `~/.agent-memory/config.yaml` you can edit (recording the backfill cutoff above, if you declined it)
3. Registers the MCP server in `~/.claude.json`
4. Adds a SessionEnd hook to `~/.claude/settings.json` for automatic ingestion
5. (Future sessions are now ingested automatically on end)

### Codex CLI

If `codex` is found on your `PATH`, `memcp setup` also wires up Codex CLI:

- Registers the MCP server via `codex mcp add` (stored in `~/.codex/config.toml`) — this part works today: Codex can call `search_memory`, `read_session`, etc. immediately.
- Writes a `SessionEnd` hook to `~/.codex/hooks.json` that would run `memcp ingest-new` automatically when a Codex session ends.

**The `SessionEnd` hook does not currently do anything.** As of Codex CLI 0.144.6, `SessionEnd` isn't a recognized hook event yet — it doesn't appear in the CLI's own `/hooks` listing, and we verified empirically that hooks in `~/.codex/hooks.json` aren't invoked (tested with the supported `Stop` event too; it didn't fire under `codex exec`, whereas the equivalent SessionEnd hook works for Claude Code). We still write the entry because it's harmless and forward-compatible: once Codex ships real support for the event, it'll start working with no changes needed on memcp's side.

Until then, Codex sessions aren't ingested automatically. Two practical options:
- Run `memcp ingest-new` manually whenever you want Codex sessions picked up.
- If you also use Claude Code, its `SessionEnd` hook already scans *all* configured sources on every run — so ending a Claude Code session also picks up any new Codex logs.

---

## MCP tools

Defined in `src/memcp/mcp/server.py`. Claude calls these automatically when relevant; you can also invoke them explicitly in chat.

| Tool | Description |
|------|-------------|
| `search_memory(query, limit)` | Full-text search across all past sessions |
| `read_session(session_id, query, max_messages)` | Read a session transcript; `query` filters to matching messages only |
| `list_recent_sessions(limit)` | List sessions in reverse chronological order |
| `ingest_session(path)` | Manually ingest a specific `.jsonl` file (must be under a configured source's `scan_dir`) |

`search_memory` and `read_session` are the primary tools. Claude uses them when the user references past work, asks about previous decisions, or needs historical context.

**Registering the MCP server is not enough on its own.** An agent only calls `search_memory` proactively (without being explicitly told to) if it has been instructed to — this repo's `CLAUDE.md` and `AGENTS.md` both carry a "proactively call `search_memory`" instruction, which is why it works out of the box here. In any *other* project where you want an agent to search memcp on its own, add the same instruction to that project's `CLAUDE.md` (Claude Code) or `AGENTS.md` (Codex CLI and other AGENTS.md-reading tools) — otherwise the tool is registered and callable, but the agent will only use it if you ask explicitly in chat.

---

## CLI

```bash
# First-time setup
memcp setup

# Ingest any new sessions not yet in the database (runs automatically via hook)
memcp ingest-new

# Ingest a specific log file
memcp ingest ~/.claude/projects/<project>/<session-id>.jsonl
```

---

## Configuration

`~/.agent-memory/config.yaml` is created by `memcp setup`. Edit it to customise behaviour:

```yaml
sources:
  claude_code:
    scan_dir: ~/.claude/projects   # where Claude Code stores session logs
    enabled: true
    since: "2026-07-01T13:45:00+00:00"   # optional; only ingest logs modified after this time

  codex:
    scan_dir: ~/.codex/sessions    # where Codex CLI stores rollout session logs
    enabled: true
    since: "2026-07-01T13:45:00+00:00"   # optional; only ingest logs modified after this time
```

`since` is written automatically if you decline the backfill prompt during `memcp setup` — you don't need to set it by hand. It's an ISO-8601 timestamp; any `.jsonl` log file whose last-modified time is older than it is skipped by `ingest-new`. Remove the line (or edit it) to change what's considered "new."

The config is optional — defaults work out of the box.

---

## Contributing

```bash
git clone https://github.com/nnyannya-tech/memcp.git
cd memcp
uv tool install .   # put memcp in PATH
uv sync --dev       # install dev dependencies (pytest, ruff, mypy)
memcp setup         # register MCP server and hook with Claude Code

uv run pytest              # run tests
uv run ruff check . --fix  # lint
uv run ruff format .       # format
uv run mypy src/           # type check
```

All PRs must pass CI (ruff + mypy + pytest). Open a PR against `main`.

### Adding a parser for another agent

memcp is designed to support multiple agents. Each agent needs:

1. A parser — `src/memcp/ingest/parsers/<agent>.py` implementing `ParseFn`:
   ```python
   ParseFn = Callable[[Path], tuple[Session, list[Message], list[ToolCall]]]
   ```
2. Registration in `src/memcp/ingest/sources.py:get_sources()`
3. A config key in `DEFAULT_CONFIG_YAML` in `src/memcp/config.py`

---

## Roadmap

### Near-term
- [ ] `memcp status` — show ingestion stats (sessions stored, last ingested, DB size)
- [x] Codex CLI support — parse Codex CLI rollout session logs
- [ ] Cursor support — parse Cursor session logs (needs format investigation)
- [ ] Windsurf / Cline support — same approach as Cursor

### Medium-term
- [ ] Semantic search — hybrid FTS + embedding vectors for better recall on paraphrased queries
- [ ] Memory extraction — distil key facts and decisions from sessions into a compact memory store
- [ ] `memcp search <query>` — CLI search without opening Claude Code

### Out of scope for now
- Windows support
- Cloud sync
- GUI / web dashboard

---

## License

MIT — see [LICENSE](LICENSE)
