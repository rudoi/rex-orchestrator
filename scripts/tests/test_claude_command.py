"""claude_command.py against made-up transcripts. Run: uv run --with pytest pytest scripts/tests -q"""
import json
import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import claude_command  # noqa: E402

COMMAND = "<command-message>workflow</command-message>\n<command-name>/workflow</command-name>\n<command-args>{}</command-args>"
BRIEF = "/x/briefs/12-a.md"
SINCE = 1_767_225_600  # 2026-01-01T00:00:00Z


@pytest.fixture
def write(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    (tmp_path / "projects" / "p").mkdir(parents=True)

    def write(content, at="2026-01-01T00:00:05.000Z", kind="user"):
        path = tmp_path / "projects" / "p" / "s.jsonl"
        path.write_text(json.dumps({"type": kind, "timestamp": at, "message": {"content": content}}) + "\n", encoding="utf-8")
        os.utime(path, (SINCE + 10, SINCE + 10))
    return write


def test_command_counts(write):
    write(COMMAND.format(f"12 Orchestrator dispatch. Read {BRIEF} first."))
    assert claude_command.ran("workflow", BRIEF, SINCE)


def test_command_in_text_parts_counts(write):
    write([{"type": "text", "text": COMMAND.format(BRIEF)}])
    assert claude_command.ran("workflow", BRIEF, SINCE)


@pytest.mark.parametrize("content", [
    f'<pasted_content id="1">\n/workflow 12 Read {BRIEF} first.\n</pasted_content>',
    f"/workflow 12 Read {BRIEF} first.",
    COMMAND.format("12 Read /other/briefs/12-a.md first."),  # the same number in another project
    COMMAND.format(BRIEF).replace("/workflow", "/other"),
    "The transcript says " + COMMAND.format(BRIEF),
])
def test_other_messages_do_not_count(write, content):
    write(content)
    assert not claude_command.ran("workflow", BRIEF, SINCE)


def test_older_or_assistant_records_do_not_count(write):
    write(COMMAND.format(BRIEF), at="2025-12-31T23:59:00.000Z")
    assert not claude_command.ran("workflow", BRIEF, SINCE)
    write(COMMAND.format(BRIEF), kind="assistant")
    assert not claude_command.ran("workflow", BRIEF, SINCE)
