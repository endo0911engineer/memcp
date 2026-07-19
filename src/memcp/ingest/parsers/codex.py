"""Parser for Codex CLI rollout session logs.

Codex CLI persists each session as a JSONL file under
``~/.codex/sessions/YYYY/MM/DD/rollout-<timestamp>-<uuid>.jsonl``. Each line is a
``RolloutLine``: ``{"timestamp": ..., "ordinal": ..., "type": ..., "payload": ...}``.

Relevant ``type`` values (Rust enum variants, serialized ``snake_case``):
- ``session_meta``: session-level metadata (cwd, git branch, ...), always first.
- ``event_msg``: UI-replay events. ``payload.type`` includes ``user_message``
  (clean, verbatim user input) and ``agent_message`` (clean assistant text) —
  these are what we surface as conversation turns.
- ``response_item``: raw model/tool traffic used for tool calls only.
  ``payload.type`` includes ``function_call``/``function_call_output``,
  ``custom_tool_call``/``custom_tool_call_output``, ``local_shell_call``, plus
  variants we don't surface (``reasoning``, ``message``, ``tool_search_call``, ...).
- ``turn_context``, ``compacted``, ``world_state``, ``inter_agent_communication*``:
  not needed for memory search, ignored.

Deliberately NOT sourced from ``response_item``/``message``: Codex re-injects
environment context, plugin lists, and system instructions as extra "user" and
"developer" role messages on the model-visible transcript. Using those would
pollute search/title extraction with boilerplate instead of what the user
actually typed. ``event_msg``/``user_message`` and ``event_msg``/``agent_message``
carry the same conversation content without that noise.

Source: https://github.com/openai/codex codex-rs/protocol/src/{protocol,models}.rs
Verified against real output of codex-cli 0.144.6 (`codex exec`).
"""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from memcp.storage.models import Message, Session, ToolCall

Record = dict[str, object]


def parse(path: Path) -> tuple[Session, list[Message], list[ToolCall]]:
    records: list[Record] = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                records.append(json.loads(line))

    session_id = path.stem
    cwd, branch = _extract_cwd_branch(records)
    started_at, ended_at = _extract_timestamps(records, path)
    messages = _extract_messages(records, session_id)
    tool_calls = _extract_tool_calls(records, session_id)
    title = _extract_title(messages, session_id)

    session = Session(
        id=session_id,
        repository=cwd,
        branch=branch,
        started_at=started_at,
        ended_at=ended_at,
        title=title,
        path=str(path),
    )
    return session, messages, tool_calls


def _extract_cwd_branch(records: list[Record]) -> tuple[str, str]:
    for record in records:
        if record.get("type") == "session_meta":
            payload = record.get("payload", {})
            if not isinstance(payload, dict):
                continue
            cwd = payload.get("cwd", "")
            git = payload.get("git", {})
            branch = git.get("branch") if isinstance(git, dict) else None
            return str(cwd), str(branch or "")
    return "", ""


def _extract_timestamps(records: list[Record], path: Path) -> tuple[datetime, datetime | None]:
    timestamps: list[datetime] = []
    for record in records:
        ts = _parse_timestamp(record.get("timestamp"))
        if ts is not None:
            timestamps.append(ts)

    if timestamps:
        return timestamps[0], timestamps[-1]

    mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    return mtime, None


def _parse_timestamp(ts: object) -> datetime | None:
    if not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _extract_title(messages: list[Message], session_id: str) -> str:
    for msg in messages:
        if msg.role == "user" and msg.content.strip():
            return msg.content[:80].replace("\n", " ")
    return session_id


def _extract_messages(records: list[Record], session_id: str) -> list[Message]:
    messages: list[Message] = []
    msg_counter = 0

    for record in records:
        if record.get("type") != "event_msg":
            continue
        payload = record.get("payload", {})
        if not isinstance(payload, dict):
            continue
        event_type = payload.get("type")

        if event_type == "user_message":
            role = "user"
        elif event_type == "agent_message":
            role = "assistant"
        else:
            continue

        text = payload.get("message", "")
        if not isinstance(text, str) or not text.strip():
            continue

        ts = _parse_timestamp(record.get("timestamp")) or datetime.now(UTC)
        messages.append(
            Message(
                id=f"msg_{session_id}_{msg_counter}",
                session_id=session_id,
                role=role,
                content=text,
                timestamp=ts,
            )
        )
        msg_counter += 1

    return messages


def _extract_tool_calls(records: list[Record], session_id: str) -> list[ToolCall]:
    tool_calls: list[ToolCall] = []
    tool_call_map: dict[str, ToolCall] = {}

    for record in records:
        if record.get("type") != "response_item":
            continue
        payload = record.get("payload", {})
        if not isinstance(payload, dict):
            continue
        item_type = payload.get("type")

        if item_type in ("function_call", "local_shell_call", "custom_tool_call"):
            tc = _build_tool_call(payload, str(item_type), session_id)
            tool_calls.append(tc)
            call_id = str(payload.get("call_id", ""))
            if call_id:
                tool_call_map[call_id] = tc

        elif item_type in ("function_call_output", "custom_tool_call_output"):
            call_id = str(payload.get("call_id", ""))
            if call_id in tool_call_map:
                tool_call_map[call_id].result = _extract_output_text(payload.get("output"))

    return tool_calls


def _build_tool_call(payload: Record, item_type: str, session_id: str) -> ToolCall:
    if item_type == "function_call":
        name = str(payload.get("name", ""))
        arguments = str(payload.get("arguments", ""))
    elif item_type == "custom_tool_call":
        name = str(payload.get("name", ""))
        arguments = str(payload.get("input", ""))
    else:  # local_shell_call: no "name" field, action holds the shell command
        name = "local_shell"
        arguments = json.dumps(payload.get("action", {}))

    call_id = payload.get("call_id")
    return ToolCall(
        id=str(call_id or uuid.uuid4()),
        session_id=session_id,
        tool_name=name,
        arguments=arguments,
        result="",
    )


def _extract_output_text(output: object) -> str:
    """Tool call output is either a plain string or a list of content items."""
    if isinstance(output, str):
        return output
    if isinstance(output, list):
        parts = []
        for item in output:
            if isinstance(item, dict) and item.get("type") == "input_text":
                text = item.get("text", "")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    return ""
