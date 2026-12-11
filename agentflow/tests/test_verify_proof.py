"""Reading a verify step's Bash calls from its transcripts, and judging a claimed command against them."""

from __future__ import annotations

import io
import json

from agentflow import verify_proof as vp


def _line(obj) -> bytes:
    return json.dumps(obj).encode() + b"\n"


def use(tool_id: str, name: str, tool_input: dict, parent=None) -> bytes:
    block = {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}
    return _line({"type": "assistant", "message": {"role": "assistant", "content": [block]},
                  "parent_tool_use_id": parent})


def result(tool_id: str, is_error: bool | None = None) -> bytes:
    block = {"type": "tool_result", "tool_use_id": tool_id, "content": "ok"}
    if is_error is not None:
        block["is_error"] = is_error
    return _line({"type": "user", "message": {"role": "user", "content": [block]}, "parent_tool_use_id": None})


def bash(tool_id: str, command: str, is_error: bool | None = None, parent=None) -> bytes:
    return use(tool_id, "Bash", {"command": command}, parent) + result(tool_id, is_error)


def read(*streams: bytes) -> vp.Commands:
    return vp.read_commands([io.BytesIO(s) for s in streams])


def test_bash_call_matched_after_whitespace_normalisation():
    commands = read(bash("t1", "pytest  -q\tx"))
    assert vp.judge_command(" pytest -q x ", True, commands) == (vp.BACKED, "")


def test_command_not_run():
    commands = read(bash("t1", "pytest -q x"))
    assert vp.judge_command("make test", True, commands) == (vp.UNPROVEN, vp.NO_SUCH_COMMAND)
    assert vp.judge_command("x -q pytest", True, commands) == (vp.UNPROVEN, vp.NO_SUCH_COMMAND)


def test_error_result():
    commands = read(bash("t1", "make test", is_error=True))
    assert vp.judge_command("make test", True, commands) == (vp.UNPROVEN, vp.RESULT_DIFFERS)
    assert vp.judge_command("make test", False, commands) == (vp.BACKED, "")


def test_mixed_results_any_match_backs():
    commands = read(bash("t1", "make test", is_error=True) + bash("t2", "make test"))
    assert vp.judge_command("make test", True, commands) == (vp.BACKED, "")
    assert vp.judge_command("make test", False, commands) == (vp.BACKED, "")


def test_edit_after_command():
    after = read(bash("t1", "make test") + use("t2", "Edit", {"file_path": "a.py"}) + result("t2"))
    assert vp.judge_command("make test", True, after) == (vp.UNPROVEN, vp.EDITED_AFTER)
    before = read(use("t1", "Edit", {"file_path": "a.py"}) + result("t1") + bash("t2", "make test"))
    assert vp.judge_command("make test", True, before) == (vp.BACKED, "")
    # the order runs across streams: an edit in stream 2 stales a call in stream 1
    across = read(bash("t1", "make test"), use("t2", "Write", {"file_path": "a.py"}) + result("t2"))
    assert across.last_edit == 2
    assert vp.judge_command("make test", True, across) == (vp.UNPROVEN, vp.EDITED_AFTER)


def test_every_edit_tool_stales_a_command():
    for tool in sorted(vp.EDIT_TOOLS):
        commands = read(bash("t1", "make test"), use("t2", tool, {}))
        assert vp.judge_command("make test", True, commands) == (vp.UNPROVEN, vp.EDITED_AFTER), tool
    assert read(bash("t1", "make test")).last_edit == -1


def test_subagent_call_counts():
    commands = read(bash("t1", "make test", parent="toolu_parent"))
    assert vp.judge_command("make test", True, commands) == (vp.BACKED, "")


def test_no_result_is_not_backed():
    commands = read(use("t1", "Bash", {"command": "make test"}))
    assert commands.calls[0].ok is None
    assert vp.judge_command("make test", True, commands) == (vp.UNPROVEN, vp.RESULT_DIFFERS)
    assert vp.judge_command("make test", False, commands) == (vp.UNPROVEN, vp.RESULT_DIFFERS)


def test_malformed_lines_skipped():
    stream = (b"not json at all\n" + _line([1, 2]) + use("t0", "Bash", {"command": 7}) + b"\xff\xfe\n"
              + bash("t1", "make test"))
    commands = read(stream)
    assert [c.command for c in commands.calls] == ["make test"]
    assert vp.judge_command("make test", True, commands) == (vp.BACKED, "")


def test_oversized_line_skipped_whole():
    tail = use("big", "Bash", {"command": "make huge"})
    oversized = b" " * (vp.LINE_MAX + 1) + tail  # the cut falls exactly where a valid object starts
    commands = read(oversized + bash("t1", "make test"))
    assert [c.command for c in commands.calls] == ["make test"]
    assert vp.judge_command("make huge", True, commands) == (vp.UNPROVEN, vp.NO_SUCH_COMMAND)
    assert commands.truncated is False


def test_transcript_cap(monkeypatch):
    first = bash("t1", "make test")
    monkeypatch.setattr(vp, "TRANSCRIPT_MAX", len(first) + 10)
    commands = read(first + bash("t2", "make lint"))
    assert commands.truncated is True
    assert vp.judge_command("make test", True, commands) == (vp.BACKED, "")
    assert vp.judge_command("make lint", True, commands) == (vp.UNPROVEN, vp.TRANSCRIPT_TOO_LARGE)


def test_step_sessions():
    def started(step, agent, **extra):
        return {"type": "agent_started", "step": step, "agent": agent, **extra}

    events = [
        started("verify/verify", "claude"),
        started("verify/verify", "claude"),
        {"type": "step_started", "key": "verify/verify"},
        started("verify/verify", "claude", sizer=True),
        started("other/step", "codex"),
        started("verify/verify", "claude"),
        started("verify/verify", "codex"),
    ]
    assert vp.step_sessions(events, "verify/verify") == [(3, "claude"), (4, "codex")]
    assert vp.step_sessions(events, "nothing/here") == []
