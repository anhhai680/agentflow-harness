"""Whole runs of `vuln --all-alerts`: one run walks triage, the patch, the reviews and ship, ends in one pull request,
and every listed alert at or above the floor is either patched there or named as left open."""
from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

import test_vuln_batch_start as batch_start
import test_vuln_lane as vl
import test_vuln_major as major
from agentflow import approval_ramp, hitl, pipeline, vuln_batch
from agentflow.autonomy import AUTO_BY
from agentflow.state import Run
from conftest import deep_merge, run_git
from test_approval_ramp import agreeing, freeze
from test_vuln_batch_start import GHSA, GHSA_B, _alert

GHSA_C, GHSA_D = "GHSA-rrqq-2345-vwxj", "GHSA-wwxx-2345-vwxj"
TRIAGE, PATCH, VERIFY, REVIEW = "define/triage", "build/patch", "verify/verify", "review/vuln_review"
FLASK_MANIFEST = "web/requirements.txt"
FLASK_FIXED = "flask==2.1.0\n"
# Every phase after `define` goes on by itself; the triage approval is the one each run waits for.
WALK = {"gate_sets": {"setup": []}, "policy": {"enforce": "block"},
        "phases": {"build": {"needs_approval": False}, "verify": {"needs_approval": False},
                   "review": {"needs_approval": False}}}
ALERT_A = batch_start.ALERT_A
# `flask` is fixed by a minor bump here, so the run keeps the one-session patch.
ALERT_B = _alert(50, package="flask", manifest=FLASK_MANIFEST, ghsa=GHSA_B, patched="2.1.0")


def _minor_flask(monkeypatch) -> None:
    monkeypatch.setattr(batch_start, "AUDIT2", batch_start.AUDIT2.replace("(3, 0, 0)", "(2, 1, 0)"))


def _entry(package: str, manifest: str, current: str, target: str, **extra) -> dict:
    return {"package": package, "manifest": manifest, "relationship": "direct", "current_version": current,
            "target_version": target, "bump": "minor", "method": "bump", **extra}


def _triage(requests: dict | None = None, flask: dict | None = None, *others: dict) -> dict:
    entries = [_entry("requests", "requirements.txt", "2.31.0", "2.32.0", **(requests or {})),
               _entry("flask", FLASK_MANIFEST, "2.0.0", "2.1.0", **(flask or {})), *others]
    return {"result": {"status": "done", "summary": "triaged", "signals": {"triage": entries}}}


def _script(flow_repo, triage: dict, files: dict[str, str]) -> None:
    flow_repo.script({TRIAGE: [triage], PATCH: [{"write": files, **vl._done("patched")}],
                      VERIFY: [vl._done("verified")], REVIEW: [vl._done("fine")]})


def _go(flow_repo, run: Run) -> str:
    return pipeline.advance(run, flow_repo.cfg, pipeline.RunOptions())


def _walk(flow_repo, run: Run) -> str:
    """Advance, approving each phase that waits, as a person would."""
    state = _go(flow_repo, run)
    while state == "awaiting_approval":
        hitl.approve(run, flow_repo.events(run, "phase_approval_raised")[-1]["phase"], by="me")
        state = _go(flow_repo, run)
    return state


def _section(run: Run) -> list[str]:
    return vl._section((run.dir / "pr.md").read_text(encoding="utf-8"))


def _agent_steps(flow_repo) -> list[str]:
    return [c["step"] for c in flow_repo.calls()]


def _committed_files(run: Run, sha: str) -> list[str]:
    return run_git(Path(run.state["worktree"]), "show", "--name-only", "--format=", sha).split()


def test_two_packages_one_run_one_pr(flow_repo, gh_alerts, monkeypatch):
    _minor_flask(monkeypatch)
    batch_start._commit_app(flow_repo, WALK)
    gh_alerts.write([ALERT_A, ALERT_B])
    run = batch_start._start(flow_repo)
    _script(flow_repo, _triage(), {"requirements.txt": vl.FIXED, FLASK_MANIFEST: FLASK_FIXED})
    assert _go(flow_repo, run) == "awaiting_approval"
    hitl.approve(run, "define", by="me")
    assert _go(flow_repo, run) == "done"
    assert _agent_steps(flow_repo) == [TRIAGE, PATCH, VERIFY, REVIEW]
    present, cleared = flow_repo.events(run, "expectation_checked")
    assert (present["expect"], present["matched"], present["ok"]) == ("advisory_present", [GHSA, GHSA_B], True)
    assert (cleared["expect"], cleared["matched"], cleared["ok"]) == ("advisory_cleared", [], True)
    [patch] = [e for e in flow_repo.events(run, "step_committed") if e["key"] == PATCH]
    assert _committed_files(run, patch["sha"]) == ["requirements.txt", FLASK_MANIFEST]
    assert len(vl._created(gh_alerts)) == 1 and vl._pushed(flow_repo, run)
    lines = _section(run)
    assert [line.split("`")[1] for line in lines if line.startswith("- ")] == ["requests", "flask"]
    assert "Left open:" not in lines and f"Probe: present ({GHSA}, {GHSA_B}) → cleared" in lines
    assert "missing" not in vl._audit(flow_repo, run).values()
    assert flow_repo.events(run, "conformance_checked")[-1]["passed"] is True


def test_one_target_not_reproduced_still_ships(flow_repo, gh_alerts, monkeypatch):
    monkeypatch.setattr(batch_start, "AUDIT2", vl.AUDIT)  # it reads requirements.txt only
    batch_start._commit_app(flow_repo, WALK)
    gh_alerts.write([ALERT_A, ALERT_B])
    run = batch_start._start(flow_repo)
    _script(flow_repo, _triage(), {"requirements.txt": vl.FIXED})
    assert _walk(flow_repo, run) == "done"
    assert [e["package"] for e in flow_repo.events(run, "target_dropped")] == ["flask"]
    lines = _section(run)
    at = lines.index("Left open:")
    assert "requests" in "\n".join(lines[:at]) and "flask" not in "\n".join(lines[:at])
    assert lines[at + 1].startswith(f"- `flask` (pip) in `web/requirements.txt`: {vuln_batch.NOT_REPRODUCED}")
    assert len(vl._created(gh_alerts)) == 1


def test_a_skip_under_an_auto_ramp_waits_for_a_person(flow_repo, gh_alerts, monkeypatch):
    _minor_flask(monkeypatch)
    batch_start._commit_app(flow_repo, deep_merge(WALK, {"autonomy": {"approvals": {"define": "auto"}}}))
    agreeing(flow_repo.cfg, flow_repo.root, lane="vuln")  # the ramp has every sample it needs
    freeze(flow_repo.root)
    gh_alerts.write([ALERT_A, ALERT_B])
    run = batch_start._start(flow_repo)
    run.emit("route_profile", profile="S", applied=False, proposed_by="rule")
    _script(flow_repo, _triage(flask={"skip": "no safe path"}), {"requirements.txt": vl.FIXED})
    assert _go(flow_repo, run) == "awaiting_approval"
    [ramp] = flow_repo.events(run, "would_auto_approve")
    # the skip is the only reason the runner does not approve it: every check holds and the samples are enough
    assert (ramp["held"], ramp["missing"]) == (list(approval_ramp.CHECKS), [approval_ramp.SKIP_CHECK])
    assert approval_ramp.eligible(flow_repo.root, flow_repo.cfg, "vuln", "S", "define", datetime.now(UTC))[0] is True
    assert flow_repo.events(run, "phase_approved") == []
    hitl.approve(run, "define", by="me")
    assert _go(flow_repo, run) == "done"
    assert [e["by"] for e in flow_repo.events(run, "phase_approved") if e["phase"] == "define"] == ["me"] != [AUTO_BY]
    lines = _section(run)
    at = lines.index("Left open:")
    assert "flask" not in "\n".join(lines[:at])
    assert lines[at + 1].startswith("- `flask` (pip) in `web/requirements.txt`: skipped at triage: `no safe path`")
    worktree = Path(run.state["worktree"])
    assert (worktree / "requirements.txt").read_text(encoding="utf-8") == vl.FIXED
    assert (worktree / FLASK_MANIFEST).read_text(encoding="utf-8") == "flask==2.0.0\n"


def test_one_major_target_takes_the_plan_path(flow_repo, gh_alerts, monkeypatch, tmp_path):
    monkeypatch.setattr(batch_start, "AUDIT2", vl.AUDIT)  # it reads requirements.txt only: `flask` is dropped
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_PASS)
    batch_start._commit_app(flow_repo)
    gh_alerts.write([ALERT_A, ALERT_B])
    run = batch_start._start(flow_repo)
    patch = deep_merge(deep_merge(vl.VULN_PATCH, major.MAJOR),
                       deep_merge(vl.CI_PATCH, {"ci": {"auto_merge": ["vuln"]}}))
    flow_repo.configure(patch=patch, autopilot=True, edit=major._unbatched)
    plan = f"{flow_repo.cfg.project.docs['plans']}/{major.date.today().isoformat()}-vuln-batch-{GHSA.lower()}.md"
    first, second = major.IMPLEMENT.format(n=1), major.IMPLEMENT.format(n=2)
    tasks = [key.rsplit("/", 1)[0] for key in (first, second)]  # a task's commit is under its own key
    flow_repo.script({
        TRIAGE: [_triage(requests={"bump": "major"})],
        major.PLAN: [{"write": {plan: major.PLAN_TEXT}, **vl._done("planned")}],
        major.PLAN_REVIEW: [vl._done("no findings")],
        first: [{"write": {"requirements.txt": vl.FIXED}, **vl._done("bumped requests")}],
        second: [vl._done("flask is left out, nothing to change")],
        major.TASK_REVIEW.format(n=1): [vl._done("fine")],
        major.TASK_REVIEW.format(n=2): [vl._done("fine")],
        VERIFY: [vl._done("verified")],
        major.BRANCH_REVIEW: [vl._done("fine")],
        REVIEW: [vl._done("fine")]})
    assert _walk(flow_repo, run) == "done"
    called = _agent_steps(flow_repo)
    assert major.PLAN in called and first in called and second in called and PATCH not in called
    assert [e["package"] for e in flow_repo.events(run, "target_dropped")] == ["flask"]
    committed = [e["key"] for e in flow_repo.events(run, "step_committed")]
    shas = {e["key"]: e["sha"] for e in flow_repo.events(run, "step_committed")}
    assert set(tasks) <= set(committed)
    assert _committed_files(run, shas[tasks[0]]) == [plan, "requirements.txt"]
    assert _committed_files(run, shas[tasks[1]]) == [plan]  # only the runner's tick of the plan: no code of its own
    assert len(vl._created(gh_alerts)) == 1
    [skip] = major.skips(flow_repo, run)
    assert skip["reason"] == "vuln_major_bump"
    assert not [c for c in vl._gh_calls(gh_alerts) if c[:2] == ["pr", "merge"]]


def test_every_listed_alert_is_accounted_for(flow_repo, gh_alerts, monkeypatch):
    _minor_flask(monkeypatch)
    below = _alert(70, package="idna", ghsa=GHSA_D)
    below["security_advisory"]["severity"] = below["security_vulnerability"]["severity"] = "low"
    listing = [ALERT_A, _alert(43, ghsa=GHSA_C),                          # patched
               ALERT_B,                                                   # skipped at triage
               _alert(51, package="jinja2", ghsa=GHSA_D),                 # the probe never names it
               _alert(60, package="urllib3", patched=None),               # no patched version
               _alert(61, package="x; rm -rf ~"),                         # unreadable: counted, not named
               _alert(62, package="certifi", manifest="gone/requirements.txt"),
               below]
    batch_start._commit_app(flow_repo, deep_merge(WALK, {"vuln": {"min_severity": "high"}}))
    gh_alerts.write(listing)
    run = batch_start._start(flow_repo)
    jinja = _entry("jinja2", "requirements.txt", "3.0.0", "3.0.1")  # with no entry it would count as a major bump
    _script(flow_repo, _triage(None, {"skip": "no safe path"}, jinja), {"requirements.txt": vl.FIXED})
    state = _walk(flow_repo, run)
    assert state == "done", [(e["kind"], e["key"], e["summary"]) for e in flow_repo.events(run, "hitl_raised")]
    lines = _section(run)
    numbers = [int(n) for line in lines for n in re.findall(r"/security/dependabot/(\d+)", line)]
    assert sorted(numbers) == [42, 43, 50, 51, 60, 62]
    assert "- 1 alert: the alert could not be read" in lines
    at = lines.index("Left open:")
    assert [int(n) for line in lines[:at] for n in re.findall(r"/dependabot/(\d+)", line)] == [42, 43]
