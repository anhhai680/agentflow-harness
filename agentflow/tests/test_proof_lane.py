"""The verify step's proof check in a real run: `{features}` in the prompt, one reminder for claims nothing backs, and the
`verify_proof` event. A bug run is driven to its verify step with the fake agent, as `test_ci` drives one to ship."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest
from conftest import run_git

from agentflow import verify_proof
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, advance, start

BIN = Path(__file__).resolve().parent / "bin"
URL = "https://github.com/acme/repo/pull/42"
PIPE = {"gate_sets": {"build": ["ok"], "verify": ["ok"], "setup": []},
        "ci": {"poll_s": 0, "appear_min": 0, "timeout_min": 0}}
PASS = {"checks": [{"name": "backend", "state": "SUCCESS", "bucket": "pass", "link": URL}]}
RED = "build/regression_test"
VERIFY = "verify/verify"
GOOD_TEST = {"result": {"status": "done", "summary": "red", "signals": {"test_command": "test -f fixed.txt"}}}
FIXED = {"write": {"fixed.txt": "ok\n"}, "result": {"status": "done", "summary": "fixed"}}
CMD = "python -m pytest -q"
MAP = "docs/feature-map.md"
FEATURE_MAP = """# Feature map

## Features

### `alpha-board`: The alpha board
- **See it work:** open the alpha board and drag a card
- **Code:** [alpha](../src/alpha.py)

### `beta-queue`: The beta queue
- **See it work:** start the beta queue and watch it drain
- **Code:** [beta](../src/beta.py)
"""


@pytest.fixture(autouse=True)
def gh(monkeypatch, tmp_path):
    checks = tmp_path / "checks.json"
    checks.write_text(json.dumps([PASS]), encoding="utf-8")
    (tmp_path / "gh.jsonl").touch()
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.jsonl"))
    monkeypatch.setenv("FAKE_GH_URL", URL)
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))


def story(*criteria: dict, gates: tuple[dict, ...] = (), gaps: tuple[dict, ...] = ()) -> dict:
    return {"result": {"status": "done", "summary": "verified", "signals": {"verification": {
        "gates": list(gates), "criteria": list(criteria), "not_verified": list(gaps)}}}}


def claim(cmd: str = CMD, **more) -> dict:
    return {"criterion": "the suite passes", "evidence": "all green", "ran": True, "passed": True, "cmd": cmd, **more}


def ran(act: dict, cmd: str = CMD) -> dict:
    return {**act, "tool_calls": [{"name": "Bash", "input": {"command": cmd}}]}


def drive(flow, verify_acts, patch=None, build=None, params=None) -> object:
    """A bug run through define, build and verify to its end; the verify step plays `verify_acts`."""
    flow.configure({**PIPE, **(patch or {})}, autopilot=True)
    flow.script({RED: [GOOD_TEST], "build/fix": [build or FIXED], VERIFY: verify_acts})
    run = start(flow.cfg, flow.root, "bug", {"task": "đăng nhập lỗi", **(params or {})}, RunOptions())
    assert advance(run, flow.cfg, RunOptions()) == "awaiting_approval"
    approve(run, "define", by="me")
    assert advance(run, flow.cfg, RunOptions()) == "done"
    return run


def proof_reminders(flow, run) -> list[dict]:
    return [e for e in flow.events(run, "result_reminded") if e.get("kind") == "proof"]


def verify_prompts(flow) -> list[str]:
    return [c["argv"][-1] for c in flow.calls() if c["step"] == VERIFY]


def test_unbacked_command_gets_one_reminder_then_backed(flow_repo):
    run = drive(flow_repo, [story(claim()), ran(story(claim()))])
    reminders = proof_reminders(flow_repo, run)
    assert len(reminders) == 1
    assert reminders[0]["error"] == "verify's evidence has unbacked claims"
    first, second = verify_prompts(flow_repo)
    assert "criteria[0]" not in first
    assert "criteria[0]" in second and verify_proof.NO_SUCH_COMMAND in second and CMD not in second
    (event,) = flow_repo.events(run, "verify_proof")
    assert event["claims"] == [{"list": "criteria", "index": 0, "verdict": "backed", "reason": ""}]
    assert event["reminded"] is True and event["agent"] == "claude"


def test_still_unbacked_after_reminder_finishes_done(flow_repo):
    run = drive(flow_repo, [story(claim()), story(claim())])
    assert len(proof_reminders(flow_repo, run)) == 1
    assert len(verify_prompts(flow_repo)) == 2  # one reminder, never a second
    (event,) = flow_repo.events(run, "verify_proof")
    assert event["claims"] == [{"list": "criteria", "index": 0, "verdict": "unproven",
                                "reason": verify_proof.NO_SUCH_COMMAND}]
    assert event["reminded"] is True
    finished = [e for e in flow_repo.events(run, "step_finished") if e["key"] == VERIFY]
    assert finished[-1]["status"] == "done"


def test_clean_story_no_reminder(flow_repo):
    gate = {"gate": "ok", "cmd": "echo fine", "result": "fine", "passed": True}
    bound = {"criterion": "the gate passes", "evidence": "ok gate", "ran": True, "passed": True, "gate": "ok"}
    run = drive(flow_repo, [story(bound, gates=(gate,))])
    assert not proof_reminders(flow_repo, run)
    (event,) = flow_repo.events(run, "verify_proof")
    assert event["reminded"] is False
    assert [c["verdict"] for c in event["claims"]] == ["backed", "backed"]


def test_codex_step_unchecked(flow_repo, monkeypatch):
    monkeypatch.setattr(verify_proof, "step_sessions", lambda events, key: [(1, "codex")])
    run = drive(flow_repo, [story(claim())])
    assert not proof_reminders(flow_repo, run)
    (event,) = flow_repo.events(run, "verify_proof")
    assert event["agent"] == "codex"
    assert event["claims"] == [{"list": "criteria", "index": 0, "verdict": "unchecked",
                                "reason": verify_proof.NOT_READ}]


def alpha_edit() -> dict:
    return {"write": {"fixed.txt": "ok\n", "src/alpha.py": "x = 1\n"}, "result": {"status": "done", "summary": "alpha"}}


def commit_map(flow, text: str = FEATURE_MAP) -> None:
    """The feature map, committed on the branch the run forks from before the run starts."""
    (flow.root / "docs").mkdir(exist_ok=True)
    (flow.root / MAP).write_text(text, encoding="utf-8")
    run_git(flow.root, "add", MAP)
    run_git(flow.root, "commit", "-q", "-m", "feature map")
    run_git(flow.root, "push", "-q", "origin", flow.cfg.project.fork_from)


def test_features_in_prompt(flow_repo):
    commit_map(flow_repo)
    run = drive(flow_repo, [ran(story(claim()))], patch={"verify": {"feature_map": MAP}}, build=alpha_edit())
    prompt, reminder = verify_prompts(flow_repo)  # the touched feature has no account: one reminder
    assert "`alpha-board`" in prompt and "open the alpha board and drag a card" in prompt
    assert "beta-queue" not in prompt and "start the beta queue" not in prompt
    assert "`alpha-board`" in reminder and "beta-queue" not in reminder
    (event,) = flow_repo.events(run, "verify_proof")
    assert event["features"] == {"touched": ["alpha-board"], "missing": ["alpha-board"]}
    assert len(proof_reminders(flow_repo, run)) == 1  # the touched feature has no account: one reminder
    assert not flow_repo.events(run, "feature_map_unread")


def test_feature_map_unset_no_block(flow_repo):
    run = drive(flow_repo, [ran(story(claim()))], build=alpha_edit())
    (prompt,) = verify_prompts(flow_repo)
    assert "feature map" not in prompt.lower()
    (event,) = flow_repo.events(run, "verify_proof")
    assert event["features"] == {"touched": [], "missing": []}
    assert not flow_repo.events(run, "feature_map_unread")


def test_unreadable_map_event(flow_repo):
    run = drive(flow_repo, [ran(story(claim()))], patch={"verify": {"feature_map": MAP}}, build=alpha_edit())
    (unread,) = flow_repo.events(run, "feature_map_unread")
    assert unread["key"] == VERIFY and unread["path"] == MAP and unread["reason"] == "not a file at the fork commit"
    (prompt,) = verify_prompts(flow_repo)
    assert "feature map" not in prompt.lower()
    (event,) = flow_repo.events(run, "verify_proof")
    assert event["features"] == {"touched": [], "missing": []}


def test_map_without_a_feature_is_unread(flow_repo):
    commit_map(flow_repo, "# Feature map\n\nNothing yet.\n")
    run = drive(flow_repo, [ran(story(claim()))], patch={"verify": {"feature_map": MAP}}, build=alpha_edit())
    (unread,) = flow_repo.events(run, "feature_map_unread")
    assert unread["reason"] == "no feature in it"


SPEC = """# Alpha

## Success criteria

1. the first thing works
2. the second thing works
3. the third thing works
4. the fourth thing works
5. the fifth thing works

## Other
"""


def test_spec_numbers_read_from_the_committed_spec(flow_repo):
    (flow_repo.root / "docs" / "specs").mkdir(parents=True, exist_ok=True)
    (flow_repo.root / "docs" / "specs" / "SPEC-alpha.md").write_text(SPEC, encoding="utf-8")
    run_git(flow_repo.root, "add", "docs/specs/SPEC-alpha.md")
    run_git(flow_repo.root, "commit", "-q", "-m", "spec")
    run_git(flow_repo.root, "push", "-q", "origin", flow_repo.cfg.project.fork_from)
    numbered = [claim(number=n) for n in (1, 2, 3, 4)]
    run = drive(flow_repo, [ran(story(*numbered)), ran(story(*numbered))], params={"module": "alpha"})
    (reminder,) = proof_reminders(flow_repo, run)
    assert reminder["kind"] == "proof"
    assert "not accounted for: 5." in verify_prompts(flow_repo)[1]
    (event,) = flow_repo.events(run, "verify_proof")
    assert event["criteria"] == {"numbered": 5, "missing": [5]}


def test_not_run_in_dry_run(flow_repo):
    flow_repo.configure({**PIPE, "verify": {"feature_map": MAP}}, autopilot=True)
    run = flow_repo.new_run()
    executor = flow_repo.executor(run, dry_run=True, out=io.StringIO())
    step = next(s for p in flow_repo.cfg.phases.values() for s in p.steps if s.id == "verify")
    phase = next(p for p in flow_repo.cfg.phases.values() if step in p.steps)
    assert executor.run_agent_step(phase, step, VERIFY) == "skipped"
    assert not flow_repo.events(run, "verify_proof") and not flow_repo.events(run, "feature_map_unread")
