# memcp — Agent Memory

memcp gives AI coding agents persistent memory across sessions. When a coding session ends, its log is ingested into a local SQLite database. Agents can then search and retrieve past work via the `agent-memory` MCP server (tools: `search_memory`, `read_session`, `list_recent_sessions`, `ingest_session`).

The core loop:
1. Session ends → its log gets ingested (`memcp ingest-new`) into the local database
2. New session → agent calls `search_memory("JWT auth")` → retrieves relevant past sessions
3. Agent calls `read_session(session_id, query="JWT")` → gets filtered messages from that session

**Memory usage:** At the start of each session, or whenever the user references prior work ("last time", "earlier", "we decided", "what was that X again"), proactively call `search_memory` with relevant keywords before responding.

All data stays local. No cloud, no external services.

---

This file covers agent behavior shared across tools. Claude Code-specific development commands, module boundaries, and contribution constraints live in `CLAUDE.md`.
