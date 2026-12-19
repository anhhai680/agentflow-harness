"""Reading a verify step's Bash calls from its transcripts, and judging a claimed command against them."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from agentflow import verify_proof as vp
from agentflow.verification import Criterion, Gap, GateLine, Story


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


def test_write_of_the_result_file_does_not_stale_a_command(tmp_path):
    """Issue #234: verify's mandatory Write of its result file (in the runner's agent_dir, outside the worktree)
    must not count as an edit of the verified tree, while a Write inside the worktree still does."""
    from types import SimpleNamespace

    from agentflow.proof_lane import ProofLane

    agent_dir = tmp_path / "workspaces" / "run1"
    worktree = tmp_path / "worktrees" / "run1"
    transcript = tmp_path / "transcript.jsonl"
    sr = SimpleNamespace(key="verify")
    run = SimpleNamespace(agent_dir=agent_dir, transcript_path=lambda key, attempt: transcript)
    lane = SimpleNamespace(run=run)
    sessions = [(1, vp.CLAUDE_AGENT)]

    def judge(*edits: tuple[str, str]) -> tuple[str, str]:
        stream = bash("t1", "make test")
        for n, (tool, path) in enumerate(edits):
            stream += use(f"e{n}", tool, {"file_path": path}) + result(f"e{n}")
        transcript.write_bytes(stream)
        commands = ProofLane._commands(lane, sr, sessions)
        return vp.judge_command("make test", True, commands)

    assert judge(("Write", str(agent_dir / "out" / "verify__verify.json"))) == (vp.BACKED, "")
    assert judge(("Write", str(agent_dir / "progress.md"))) == (vp.BACKED, "")
    assert judge(("Edit", str(worktree / "a.py"))) == (vp.UNPROVEN, vp.EDITED_AFTER)
    # a sibling folder that only shares the prefix, and a '..' escape, are not the agent_dir
    assert judge(("Write", str(agent_dir) + "-x/a.py")) == (vp.UNPROVEN, vp.EDITED_AFTER)
    assert judge(("Write", str(agent_dir / ".." / "run1-x" / "a.py"))) == (vp.UNPROVEN, vp.EDITED_AFTER)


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


def test_oversized_line_that_ends_in_its_newline_does_not_hide_the_next_line():
    # LINE_MAX content bytes plus the newline: the first read returns exactly LINE_MAX + 1 bytes, ending the line
    oversized = b" " * vp.LINE_MAX + b"\n"
    assert len(oversized) == vp.LINE_MAX + 1
    commands = read(oversized + bash("t1", "make test") + use("t2", "Edit", {"file_path": "a.py"}) + result("t2"))
    assert [c.command for c in commands.calls] == ["make test"]
    assert commands.last_edit == 2
    assert vp.judge_command("make test", True, commands) == (vp.UNPROVEN, vp.EDITED_AFTER)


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


# ---- Task 3: verdicts, accounting, reminder, event fields ----

SPEC = Path(__file__).resolve().parents[2] / "docs" / "specs" / "agentflow-verify-proof.md"


def crit(**kw) -> Criterion:
    base = {"criterion": "c", "evidence": "e", "ran": True, "passed": True}
    base.update(kw)
    return Criterion(**base)


def story(gates=(), criteria=(), gaps=()) -> Story:
    return Story(tuple(gates), tuple(criteria), tuple(gaps), 0)


def cmds(*commands: str, ok=True) -> vp.Commands:
    calls = tuple(vp.BashCall(i + 1, c, ok) for i, c in enumerate(commands))
    return vp.Commands(calls, -1, False)


def verdicts(proof: vp.Proof) -> list[tuple[str, int, str, str]]:
    return [(v.list, v.index, v.verdict, v.reason) for v in proof.claims]


def test_verified_tree():
    events = [
        {"type": "gate_result", "key": "verify/verify", "tree": "old", "seq": 1},
        {"type": "step_started", "key": "verify/verify"},
        {"type": "gate_result", "key": "build/gates", "tree": "other"},
        {"type": "gate_result", "key": "verify/verify", "tree": "t1"},
        {"type": "gates_reused", "key": "verify/verify", "tree": "t2", "gates": ["tests"]},
        {"type": "gate_result", "key": "build/gates", "tree": "later-other"},
    ]
    assert vp.verified_tree(events, "verify/verify") == "t2"
    assert vp.verified_tree(events[:4], "verify/verify") == "t1"
    assert vp.verified_tree(events[:3], "verify/verify") is None
    assert vp.verified_tree([], "verify/verify") is None


def test_gate_outcomes():
    events = [
        {"type": "gate_result", "seq": 1, "key": "a", "gate": "tests", "passed": False, "tree": "t"},
        {"type": "gate_result", "seq": 2, "key": "b", "gate": "tests", "passed": True, "tree": "t"},
        {"type": "gate_result", "seq": 3, "key": "b", "gate": "lint", "passed": True, "skipped": True, "tree": "t"},
        {"type": "gate_result", "seq": 4, "key": "b", "gate": "types", "passed": False, "tier": "affected",
         "tree": "t"},
        {"type": "gates_reused", "seq": 5, "key": "c", "gates": ["lint"], "tree": "t"},
        {"type": "gate_result", "seq": 6, "key": "b", "gate": "tests", "passed": False, "tree": "elsewhere"},
    ]
    assert vp.gate_outcomes(events, "t") == {"tests": vp.PASSED, "lint": vp.PASSED, "types": vp.FAILED}
    assert vp.gate_outcomes(events[:3], "t") == {"tests": vp.PASSED, "lint": vp.SKIPPED}
    assert vp.gate_outcomes(events, "none-such") == {}
    assert vp.gate_outcomes(events, None) == {}


@pytest.mark.parametrize("passed,outcome,want", [
    (True, vp.PASSED, (vp.BACKED, "")),
    (True, vp.FAILED, (vp.UNPROVEN, vp.GATE_FAILED)),
    (False, vp.PASSED, (vp.UNPROVEN, vp.GATE_PASSED)),
    (False, vp.FAILED, (vp.BACKED, "")),
    (True, vp.SKIPPED, (vp.UNPROVEN, vp.NO_GATE_RESULT)),
    (False, vp.SKIPPED, (vp.UNPROVEN, vp.NO_GATE_RESULT)),
    (True, None, (vp.UNPROVEN, vp.NO_GATE_RESULT)),
])
@pytest.mark.parametrize("commands", [cmds(), None])
def test_gate_line_verdicts(passed, outcome, want, commands):
    outcomes = {} if outcome is None else {"tests": outcome}
    s = story(gates=[GateLine("tests", "pytest", "ok", passed)])
    proof = vp.check(s, outcomes, commands, 0, ())
    assert verdicts(proof) == [("gates", 0, *want)]


def test_gate_criterion():
    s = story(criteria=[
        crit(gate="tests", passed=True, number=1),
        crit(gate="tests", passed=False, number=2),
        crit(gate="lint", passed=True, number=3),
    ])
    proof = vp.check(s, {"tests": vp.PASSED, "lint": vp.SKIPPED}, cmds(), 3, ())
    assert verdicts(proof) == [
        ("criteria", 0, vp.BACKED, ""),
        ("criteria", 1, vp.UNPROVEN, vp.GATE_PASSED),
        ("criteria", 2, vp.UNPROVEN, vp.NO_GATE_RESULT),
    ]
    failed = vp.check(story(criteria=[crit(gate="tests", passed=False, number=1)]), {"tests": vp.FAILED}, None, 1, ())
    assert verdicts(failed) == [("criteria", 0, vp.BACKED, "")]
    assert failed.missing_numbers == (1,)  # backed, but a failure doesn't account for its number


def test_cmd_criterion():
    s = story(criteria=[crit(cmd="make test"), crit(cmd="make lint"), crit(cmd="", cmd_too_long=True)])
    proof = vp.check(s, {}, cmds("make  test"), 0, ())
    assert verdicts(proof) == [
        ("criteria", 0, vp.BACKED, ""),
        ("criteria", 1, vp.UNPROVEN, vp.NO_SUCH_COMMAND),
        ("criteria", 2, vp.UNPROVEN, vp.CMD_TOO_LONG),
    ]
    unread = vp.check(story(criteria=[crit(cmd="make test")]), {}, None, 0, ())
    assert verdicts(unread) == [("criteria", 0, vp.UNCHECKED, vp.NOT_READ)]


def test_unbound_and_not_ran():
    s = story(criteria=[crit(), crit(ran=False, passed=False, cmd="make test"), crit(cmd="make test")])
    proof = vp.check(s, {}, cmds("make test"), 0, ())
    assert verdicts(proof) == [
        ("criteria", 0, vp.UNPROVEN, vp.NO_GATE_OR_CMD),
        ("criteria", 2, vp.BACKED, ""),
    ]


SPEC_SHAPE = "intro\n\n## Success criteria\n\n1. a\n2. b\n\n## Out of scope\n\n1. x\n2. y\n"


@pytest.mark.parametrize("text,want", [
    (SPEC_SHAPE, 2),
    (SPEC_SHAPE.replace("Success criteria", "SUCCESS CRITERIA"), 2),
    (SPEC_SHAPE.replace("## Success", "### Success"), 0),
    ("## Success criteria\n\n   1. indented\n1. real\n", 1),
    ("## Success criteria\n\n```\n1. in a fence\n## heading in a fence\n```\n1. real\n2. real\n", 2),
    ("## Success criteria\n\n1. a\n# Top\n2. not counted\n", 1),
    ("## Success criteria\n\n1.nospace\n1. real\n10. real\n", 2),
    ("no heading\n1. a\n2. b\n", 0),
    ("", 0),
])
def test_numbered_criteria(text, want):
    assert vp.numbered_criteria(text) == want


def test_numbered_criteria_is_capped_at_the_highest_number_a_story_keeps():
    text = "## Success criteria\n" + "".join(f"{n}. x\n" for n in range(1, 1501))
    assert vp.numbered_criteria(text) == 999
    proof = vp.check(None, {}, None, 1500, ())
    assert proof.numbered == 999
    assert proof.missing_numbers == tuple(range(1, 1000))


def test_numbered_criteria_of_the_spec():
    assert vp.numbered_criteria(SPEC.read_text(encoding="utf-8")) == 11


def test_accounting():
    four = [crit(cmd="make test", number=n) for n in (1, 2, 3, 4)]
    commands = cmds("make test")
    proof = vp.check(story(criteria=four), {}, commands, 5, ())
    assert proof.numbered == 5
    assert proof.missing_numbers == (5,)
    gap = Gap(what="SC5", why="needs a browser", number=5)
    assert vp.check(story(criteria=four, gaps=[gap]), {}, commands, 5, ()).missing_numbers == ()
    no_why = Gap(what="SC5", why="", number=5)
    assert vp.check(story(criteria=four, gaps=[no_why]), {}, commands, 5, ()).missing_numbers == (5,)
    nine = [*four, crit(cmd="make test", number=9)]
    assert vp.check(story(criteria=nine), {}, commands, 5, ()).missing_numbers == (5,)
    unchecked = [*four, crit(cmd="make test", number=5)]
    assert vp.check(story(criteria=unchecked), {}, None, 5, ()).missing_numbers == ()
    unproven = [*four, crit(cmd="make nothing", number=5)]
    assert vp.check(story(criteria=unproven), {}, commands, 5, ()).missing_numbers == (5,)
    failing = [*four, crit(cmd="make fail", number=5, passed=False)]
    ran = vp.Commands((*commands.calls, vp.BashCall(2, "make fail", False)), -1, False)
    proof = vp.check(story(criteria=failing), {}, ran, 5, ())
    assert verdicts(proof)[-1] == ("criteria", 4, vp.BACKED, "")
    assert proof.missing_numbers == (5,)  # a backed failure accounts for no number


def test_accounting_of_features():
    commands = cmds("make test")
    s = story(criteria=[crit(cmd="make test", feature="board"), crit(cmd="make test", feature="other")])
    proof = vp.check(s, {}, commands, 0, ("board", "inbox"))
    assert proof.touched == ("board", "inbox")
    assert proof.missing_features == ("inbox",)
    gap = Gap(what="inbox", why="no UI here", feature="inbox")
    assert vp.check(story(criteria=s.criteria, gaps=[gap]), {}, commands, 0, ("board", "inbox")).missing_features == ()
    only_other = story(criteria=[crit(cmd="make test", feature="other")])
    assert vp.check(only_other, {}, commands, 0, ("board",)).missing_features == ("board",)
    unproven = story(criteria=[crit(cmd="make nothing", feature="board")])
    assert vp.check(unproven, {}, commands, 0, ("board",)).missing_features == ("board",)


def test_story_none():
    proof = vp.check(None, {}, cmds(), 3, ("board",))
    assert proof.claims == ()
    assert proof.missing_numbers == (1, 2, 3)
    assert proof.missing_features == ("board",)
    assert vp.unbacked(proof)


def test_reminder_carries_no_model_text():
    s = story(
        gates=[GateLine("ZZMODEL-gate", "ZZMODEL", "ZZMODEL", True)],
        criteria=[crit(criterion="ZZMODEL", evidence="ZZMODEL", cmd="ZZMODEL cmd")],
    )
    proof = vp.check(s, {}, cmds(), 7, ("board",))
    text = vp.reminder(proof)
    assert "ZZMODEL" not in text
    assert "- gates[0]: " + vp.NO_GATE_RESULT in text
    assert "- criteria[0]: " + vp.NO_SUCH_COMMAND in text
    assert "not accounted for: 1, 2, 3, 4, 5, 6, 7." in text
    assert "not accounted for: `board`." in text
    assert text.endswith("Then write the result file again.")


def test_reminder_exact():
    proof = vp.Proof(
        (vp.Verdict("criteria", 0, vp.UNPROVEN, vp.NO_SUCH_COMMAND), vp.Verdict("criteria", 1, vp.BACKED, "")),
        8, (4, 7), ("board", "inbox"), ("board", "inbox"))
    assert vp.reminder(proof) == (
        "The runner checked your verification against this run's gate results and this step's own commands, "
        "and could not back these claims:\n"
        "- criteria[0]: no Bash call in this step ran this command\n"
        "These numbered success criteria of the spec are not accounted for: 4, 7.\n"
        "These features the branch touches are not accounted for: `board`, `inbox`.\n"
        "For each one, run the command now and keep the claim, or move it to `not_verified` with its `number` "
        "or `feature` and the reason. Then write the result file again.")
    only_numbers = vp.Proof((), 3, (2,), (), ())
    assert vp.reminder(only_numbers) == (
        "These numbered success criteria of the spec are not accounted for: 2.\n"
        "For each one, run the command now and keep the claim, or move it to `not_verified` with its `number` "
        "or `feature` and the reason. Then write the result file again.")


def test_event_fields():
    proof = vp.Proof((vp.Verdict("criteria", 0, vp.UNPROVEN, vp.NO_SUCH_COMMAND),), 5, (5,), ("board",), ())
    assert vp.event_fields(proof, tree="t", agent="claude", reminded=True) == {
        "tree": "t",
        "agent": "claude",
        "claims": [{"list": "criteria", "index": 0, "verdict": "unproven", "reason": vp.NO_SUCH_COMMAND}],
        "criteria": {"numbered": 5, "missing": [5]},
        "features": {"touched": ["board"], "missing": []},
        "reminded": True,
    }


def test_unbacked():
    def proof(claims=(), missing=(), features=()):
        return vp.Proof(tuple(claims), 5, tuple(missing), ("board",), tuple(features))

    assert vp.unbacked(proof([vp.Verdict("criteria", 0, vp.UNPROVEN, vp.NOT_READ)]))
    assert vp.unbacked(proof(missing=(2,)))
    assert vp.unbacked(proof(features=("board",)))
    assert not vp.unbacked(proof([vp.Verdict("criteria", 0, vp.UNCHECKED, vp.NOT_READ),
                                  vp.Verdict("gates", 0, vp.BACKED, "")]))
    assert not vp.unbacked(proof())
