from pathlib import Path

from memcp.config import Config
from memcp.ingest.sources import resolve_source


def _cfg(claude_dir: Path, codex_dir: Path) -> Config:
    return Config(
        {
            "storage": {"path": "~/.agent-memory/database.sqlite"},
            "sources": {
                "claude_code": {"scan_dir": str(claude_dir), "enabled": True},
                "codex": {"scan_dir": str(codex_dir), "enabled": True},
            },
        }
    )


class TestResolveSource:
    def test_matches_claude_scan_dir(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / "claude"
        codex_dir = tmp_path / "codex"
        claude_dir.mkdir()
        codex_dir.mkdir()
        log = claude_dir / "project" / "abc.jsonl"
        log.parent.mkdir()
        log.write_text("{}")

        source = resolve_source(_cfg(claude_dir, codex_dir), log)

        assert source is not None
        assert source.name == "claude_code"

    def test_matches_codex_scan_dir(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / "claude"
        codex_dir = tmp_path / "codex"
        claude_dir.mkdir()
        codex_dir.mkdir()
        log = codex_dir / "2026" / "07" / "19" / "rollout-abc.jsonl"
        log.parent.mkdir(parents=True)
        log.write_text("{}")

        source = resolve_source(_cfg(claude_dir, codex_dir), log)

        assert source is not None
        assert source.name == "codex"

    def test_returns_none_when_path_outside_all_scan_dirs(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / "claude"
        codex_dir = tmp_path / "codex"
        other_dir = tmp_path / "elsewhere"
        claude_dir.mkdir()
        codex_dir.mkdir()
        other_dir.mkdir()
        log = other_dir / "abc.jsonl"
        log.write_text("{}")

        source = resolve_source(_cfg(claude_dir, codex_dir), log)

        assert source is None

    def test_disabled_source_is_not_matched(self, tmp_path: Path) -> None:
        claude_dir = tmp_path / "claude"
        codex_dir = tmp_path / "codex"
        claude_dir.mkdir()
        codex_dir.mkdir()
        log = codex_dir / "rollout-abc.jsonl"
        log.write_text("{}")

        cfg = Config(
            {
                "storage": {"path": "~/.agent-memory/database.sqlite"},
                "sources": {
                    "claude_code": {"scan_dir": str(claude_dir), "enabled": True},
                    "codex": {"scan_dir": str(codex_dir), "enabled": False},
                },
            }
        )

        assert resolve_source(cfg, log) is None

    def test_matches_path_through_a_symlinked_subdirectory(self, tmp_path: Path) -> None:
        """Regression test: resolve_source must not follow symlinks when checking
        containment. A symlinked project directory whose real target lives
        outside the scan_dir must still match, since the path as written
        (and as it would be discovered via rglob) is genuinely under scan_dir."""
        claude_dir = tmp_path / "claude"
        codex_dir = tmp_path / "codex"
        real_target = tmp_path / "real_target"
        claude_dir.mkdir()
        codex_dir.mkdir()
        real_target.mkdir()

        symlinked_project = claude_dir / "project"
        symlinked_project.symlink_to(real_target)
        (real_target / "session.jsonl").write_text("{}")
        log = symlinked_project / "session.jsonl"

        source = resolve_source(_cfg(claude_dir, codex_dir), log)

        assert source is not None
        assert source.name == "claude_code"
