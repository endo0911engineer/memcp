import json
from pathlib import Path

from memcp.ingest.parsers.codex import parse


def write_log(tmp_path: Path, records: list[dict], session_id: str = "rollout-abc-123") -> Path:
    path = tmp_path / f"{session_id}.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records))
    return path


def session_meta_record(
    cwd: str = "/home/user/project",
    branch: str = "main",
    timestamp: str = "2026-06-23T10:00:00.000Z",
) -> dict:
    return {
        "timestamp": timestamp,
        "type": "session_meta",
        "payload": {
            "session_id": "abc-123",
            "id": "abc-123",
            "timestamp": timestamp,
            "cwd": cwd,
            "originator": "codex_cli_rs",
            "cli_version": "0.1.0",
            "git": {"commit_hash": "deadbeef", "branch": branch, "repository_url": None},
        },
    }


def user_message_event(text: str, timestamp: str = "2026-06-23T10:00:01.000Z") -> dict:
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {
            "type": "user_message",
            "message": text,
            "images": [],
            "local_images": [],
            "text_elements": [],
        },
    }


def agent_message_event(
    text: str, phase: str = "final_answer", timestamp: str = "2026-06-23T10:00:02.000Z"
) -> dict:
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {
            "type": "agent_message",
            "message": text,
            "phase": phase,
            "memory_citation": None,
        },
    }


def boilerplate_user_response_item(timestamp: str = "2026-06-23T09:59:59.000Z") -> dict:
    """Mirrors the environment-context/plugin-list injection Codex adds as a
    role=user response_item ahead of the real user turn — must NOT surface as a
    message (see codex.py module docstring)."""
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {
            "type": "message",
            "role": "user",
            "content": [
                {"type": "input_text", "text": "<environment_context>...</environment_context>"}
            ],
        },
    }


def function_call_record(
    call_id: str, name: str, arguments: str, timestamp: str = "2026-06-23T10:00:02.000Z"
) -> dict:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {
            "type": "function_call",
            "name": name,
            "arguments": arguments,
            "call_id": call_id,
        },
    }


def function_call_output_record(
    call_id: str, output: object, timestamp: str = "2026-06-23T10:00:03.000Z"
) -> dict:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {"type": "function_call_output", "call_id": call_id, "output": output},
    }


def custom_tool_call_record(
    call_id: str, name: str, input_: str, timestamp: str = "2026-06-23T10:00:02.000Z"
) -> dict:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {
            "type": "custom_tool_call",
            "status": "completed",
            "call_id": call_id,
            "name": name,
            "input": input_,
        },
    }


def custom_tool_call_output_record(
    call_id: str, output: object, timestamp: str = "2026-06-23T10:00:03.000Z"
) -> dict:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {"type": "custom_tool_call_output", "call_id": call_id, "output": output},
    }


def local_shell_call_record(
    call_id: str, action: dict, timestamp: str = "2026-06-23T10:00:02.000Z"
) -> dict:
    return {
        "timestamp": timestamp,
        "type": "response_item",
        "payload": {
            "type": "local_shell_call",
            "call_id": call_id,
            "status": "completed",
            "action": action,
        },
    }


class TestSessionExtraction:
    def test_session_id_from_filename(self, tmp_path: Path) -> None:
        path = write_log(tmp_path, [session_meta_record()], session_id="rollout-my-uuid")
        session, _, _ = parse(path)
        assert session.id == "rollout-my-uuid"

    def test_cwd_and_branch_from_session_meta(self, tmp_path: Path) -> None:
        path = write_log(tmp_path, [session_meta_record(cwd="/code/myapp", branch="feat/auth")])
        session, _, _ = parse(path)
        assert session.repository == "/code/myapp"
        assert session.branch == "feat/auth"

    def test_started_at_from_first_record_timestamp(self, tmp_path: Path) -> None:
        records = [
            session_meta_record(timestamp="2026-06-23T09:00:00.000Z"),
            user_message_event("hi", timestamp="2026-06-23T09:05:00.000Z"),
        ]
        path = write_log(tmp_path, records)
        session, _, _ = parse(path)
        assert session.started_at.hour == 9
        assert session.started_at.minute == 0

    def test_ended_at_from_last_record_timestamp(self, tmp_path: Path) -> None:
        records = [
            session_meta_record(timestamp="2026-06-23T09:00:00.000Z"),
            user_message_event("hi", timestamp="2026-06-23T10:30:00.000Z"),
        ]
        path = write_log(tmp_path, records)
        session, _, _ = parse(path)
        assert session.ended_at is not None
        assert session.ended_at.hour == 10
        assert session.ended_at.minute == 30

    def test_title_fallback_to_first_user_message(self, tmp_path: Path) -> None:
        path = write_log(
            tmp_path, [session_meta_record(), user_message_event("What is the issue?")]
        )
        session, _, _ = parse(path)
        assert session.title == "What is the issue?"

    def test_title_ignores_boilerplate_response_item_and_uses_event_msg(
        self, tmp_path: Path
    ) -> None:
        """Regression test: real Codex logs inject environment-context/plugin-list
        boilerplate as a role=user response_item ahead of the real user turn. The
        title must come from the clean event_msg/user_message, not that noise."""
        path = write_log(
            tmp_path,
            [
                session_meta_record(),
                boilerplate_user_response_item(),
                user_message_event("Read hello.py and summarize it"),
            ],
        )
        session, _, _ = parse(path)
        assert session.title == "Read hello.py and summarize it"

    def test_title_truncated_to_80_chars(self, tmp_path: Path) -> None:
        long_text = "A" * 100
        path = write_log(tmp_path, [session_meta_record(), user_message_event(long_text)])
        session, _, _ = parse(path)
        assert len(session.title) == 80

    def test_title_falls_back_to_session_id_when_no_user_message(self, tmp_path: Path) -> None:
        path = write_log(tmp_path, [session_meta_record()], session_id="rollout-empty")
        session, _, _ = parse(path)
        assert session.title == "rollout-empty"

    def test_path_stored_as_string(self, tmp_path: Path) -> None:
        path = write_log(tmp_path, [session_meta_record()])
        session, _, _ = parse(path)
        assert session.path == str(path)

    def test_missing_session_meta_falls_back_to_empty_repo_and_branch(self, tmp_path: Path) -> None:
        path = write_log(tmp_path, [user_message_event("hi")])
        session, _, _ = parse(path)
        assert session.repository == ""
        assert session.branch == ""


class TestMessageExtraction:
    def test_user_message_from_event_msg(self, tmp_path: Path) -> None:
        path = write_log(tmp_path, [session_meta_record(), user_message_event("Hello world")])
        _, messages, _ = parse(path)
        assert any(m.role == "user" and m.content == "Hello world" for m in messages)

    def test_assistant_message_from_event_msg(self, tmp_path: Path) -> None:
        path = write_log(tmp_path, [session_meta_record(), agent_message_event("Here is the fix")])
        _, messages, _ = parse(path)
        assert any(m.role == "assistant" and m.content == "Here is the fix" for m in messages)

    def test_boilerplate_response_item_messages_are_not_surfaced(self, tmp_path: Path) -> None:
        """response_item/message (role=user or developer) carries Codex's injected
        environment context/plugin lists/system instructions, not real chat turns."""
        path = write_log(tmp_path, [session_meta_record(), boilerplate_user_response_item()])
        _, messages, _ = parse(path)
        assert messages == []

    def test_reasoning_response_items_are_ignored(self, tmp_path: Path) -> None:
        reasoning_record = {
            "timestamp": "2026-06-23T10:00:01.000Z",
            "type": "response_item",
            "payload": {"type": "reasoning", "summary": [], "content": None},
        }
        path = write_log(tmp_path, [session_meta_record(), reasoning_record])
        _, messages, _ = parse(path)
        assert messages == []

    def test_commentary_and_final_answer_agent_messages_both_kept(self, tmp_path: Path) -> None:
        path = write_log(
            tmp_path,
            [
                session_meta_record(),
                agent_message_event("Working on it...", phase="commentary"),
                agent_message_event("Done.", phase="final_answer"),
            ],
        )
        _, messages, _ = parse(path)
        assert [m.content for m in messages if m.role == "assistant"] == [
            "Working on it...",
            "Done.",
        ]

    def test_messages_have_session_id(self, tmp_path: Path) -> None:
        path = write_log(
            tmp_path,
            [session_meta_record(), user_message_event("hi")],
            session_id="rollout-sess-xyz",
        )
        _, messages, _ = parse(path)
        assert all(m.session_id == "rollout-sess-xyz" for m in messages)


class TestToolCallExtraction:
    def test_function_call_creates_tool_call(self, tmp_path: Path) -> None:
        path = write_log(
            tmp_path,
            [
                session_meta_record(),
                function_call_record("call-1", "shell", '{"command":["ls"]}'),
            ],
        )
        _, _, tool_calls = parse(path)
        assert len(tool_calls) == 1
        assert tool_calls[0].tool_name == "shell"
        assert tool_calls[0].arguments == '{"command":["ls"]}'

    def test_function_call_output_matched_as_plain_string(self, tmp_path: Path) -> None:
        records = [
            session_meta_record(),
            function_call_record("call-1", "shell", '{"command":["ls"]}'),
            function_call_output_record("call-1", "file1.py\nfile2.py"),
        ]
        path = write_log(tmp_path, records)
        _, _, tool_calls = parse(path)
        assert tool_calls[0].result == "file1.py\nfile2.py"

    def test_function_call_output_matched_as_content_items(self, tmp_path: Path) -> None:
        records = [
            session_meta_record(),
            function_call_record("call-1", "shell", '{"command":["ls"]}'),
            function_call_output_record("call-1", [{"type": "input_text", "text": "file1.py"}]),
        ]
        path = write_log(tmp_path, records)
        _, _, tool_calls = parse(path)
        assert tool_calls[0].result == "file1.py"

    def test_custom_tool_call_creates_tool_call(self, tmp_path: Path) -> None:
        """Real codex-cli 0.144.6 exec sessions use custom_tool_call/name=exec with
        a JS snippet as `input`, not the classic function_call/shell shape."""
        path = write_log(
            tmp_path,
            [
                session_meta_record(),
                custom_tool_call_record("call-1", "exec", 'tools.exec_command({"cmd":"ls"})'),
            ],
        )
        _, _, tool_calls = parse(path)
        assert len(tool_calls) == 1
        assert tool_calls[0].tool_name == "exec"
        assert "exec_command" in tool_calls[0].arguments

    def test_custom_tool_call_output_matched_as_content_items(self, tmp_path: Path) -> None:
        records = [
            session_meta_record(),
            custom_tool_call_record("call-1", "exec", "tools.exec_command(...)"),
            custom_tool_call_output_record(
                "call-1",
                [
                    {"type": "input_text", "text": "Script completed"},
                    {"type": "input_text", "text": "print('hello')"},
                ],
            ),
        ]
        path = write_log(tmp_path, records)
        _, _, tool_calls = parse(path)
        assert tool_calls[0].result == "Script completed\nprint('hello')"

    def test_local_shell_call_creates_tool_call(self, tmp_path: Path) -> None:
        path = write_log(
            tmp_path,
            [
                session_meta_record(),
                local_shell_call_record("call-1", {"command": ["ls", "-la"]}),
            ],
        )
        _, _, tool_calls = parse(path)
        assert len(tool_calls) == 1
        assert tool_calls[0].tool_name == "local_shell"
        assert "ls" in tool_calls[0].arguments

    def test_tool_calls_have_session_id(self, tmp_path: Path) -> None:
        path = write_log(
            tmp_path,
            [session_meta_record(), function_call_record("call-1", "shell", "{}")],
            session_id="rollout-sess-xyz",
        )
        _, _, tool_calls = parse(path)
        assert all(tc.session_id == "rollout-sess-xyz" for tc in tool_calls)
