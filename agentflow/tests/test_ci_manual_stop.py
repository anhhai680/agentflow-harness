"""The `ci_manual_job` stop, which only a person settles, and the two events of GitLab's manual and allowed jobs."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentflow import autonomy, hitl
from agentflow.config import load_config
from agentflow.config_validate import validate
from agentflow.events import EventError

REPO = Path(__file__).resolve().parents[2]
KIND = "ci_manual_job"
KEY = "ship/ci"
JOB = {"id": 7, "name": "deploy-review", "required": True, "trigger": ""}
MANUAL_SEEN = {"key": KEY, "pipeline": 41, "jobs": [JOB]}
ALLOWED = {"key": KEY, "sha": "a" * 40, "jobs": ["lint"]}


@pytest.mark.parametrize("etype, fields", [("ci_manual_seen", MANUAL_SEEN), ("ci_allowed_failures", ALLOWED)])
def test_the_events_need_their_fields(flow_repo, etype, fields):
    run = flow_repo.new_run()
    for missing in fields:
        with pytest.raises(EventError, match=missing):
            run.emit(etype, **{name: value for name, value in fields.items() if name != missing})
    assert not flow_repo.events(run, etype)
    run.emit(etype, **fields)
    (event,) = flow_repo.events(run, etype)
    assert {name: event[name] for name in fields} == fields


def test_no_allowed_failure_left_is_written(flow_repo):
    run = flow_repo.new_run()
    run.emit("ci_allowed_failures", **{**ALLOWED, "jobs": []})
    assert [e["jobs"] for e in flow_repo.events(run, "ci_allowed_failures")] == [[]]


def test_the_way_on(flow_repo):
    run = flow_repo.new_run()
    text = hitl._way_on(run, KIND, KEY, False, flow_repo.cfg)
    assert text.startswith("Start the manual job in GitLab first")
    assert f"`agentflow approve {run.id} {KEY}`" in text
    assert f"`agentflow cancel {run.id}`" in text
    assert "agentflow retry" not in text


def test_the_vuln_texts_did_not_change(flow_repo):
    run = flow_repo.new_run()
    assert hitl._way_on(run, "new_advisory", KEY, False, flow_repo.cfg) == (
        "The pushed head adds a dependency with an advisory at or above `vuln.min_severity`. "
        f"`agentflow approve {run.id} ship/ci` accepts this head and marks the PR ready (its body names the "
        f"advisories), `agentflow cancel {run.id}` ends the run so the dependency can be fixed by hand, or "
        f"`agentflow retry {run.id} ship/ci` asks GitHub again about the same head.")
    assert hitl._way_on(run, "dependency_review_failed", KEY, False, flow_repo.cfg) == (
        "GitHub's dependency review could not be read for the pushed head (a 403 is a private repository "
        "without GitHub Advanced Security, or a fork; an empty or partial compare means the dependency graph "
        f"has not caught up). `agentflow retry {run.id} ship/ci` asks GitHub again about the same head, "
        f"`agentflow approve {run.id} ship/ci` accepts this head unchecked and marks the PR ready, or set "
        "`vuln.dependency_review: false`.")


def test_the_runner_never_settles_it(flow_repo, monkeypatch):
    monkeypatch.setattr("agentflow.hitl.notify", lambda cfg, title, message, run=None: None)
    cfg = flow_repo.cfg  # changed after loading, so `validate`, which refuses the kind here, isn't asked
    cfg.phases["ship"].resolve = True
    cfg.autonomy.update(answer_recommended=True, resolve_kinds={KIND: 2, "blocked": 2})
    run = flow_repo.new_run()
    hitl.raise_hitl(cfg, run, KIND, KEY, "The pipeline waits for the manual job `deploy-review`.", human_only=True)
    assert autonomy.runner_settles(cfg, run, KIND, KEY, []) is False
    (stop,) = flow_repo.events(run, "hitl_raised")
    assert stop["notified"] is True  # a person is told at once
    # Only the mark keeps it from the runner: the same config settles the same stop raised without it.
    hitl.raise_hitl(cfg, run, KIND, KEY, "Raised without the mark.")
    assert autonomy.runner_settles(cfg, run, KIND, KEY, []) is True


def test_validate_refuses_it_in_resolve_kinds(tmp_cfg):
    cfg = load_config(tmp_cfg(lambda data: data["autonomy"]["resolve_kinds"].update({KIND: 1})))
    assert [(i.level, i.message) for i in validate(cfg, REPO) if i.path == f"autonomy.resolve_kinds.{KIND}"] == [
        ("error", "a ci_manual_job stop is always a human's")]
