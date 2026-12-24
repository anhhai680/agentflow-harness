"""The vuln probe over several targets: `advisory_present` is judged per target, a target the probe never named
leaves the run, and `advisory_cleared` (in the build and at finish) is judged on the targets still kept."""
from __future__ import annotations

import json
from pathlib import Path

import test_vuln_batch_start as batch_start
from agentflow import conformance, pipeline, vuln, vuln_batch
from agentflow.state import Run
from conftest import run_git
from test_vuln_batch_start import ALERT_A, GHSA, GHSA_B, batch_run
from test_vuln_lane import (
    AUDIT,
    FINISH,
    FIXED,
    PATCH,
    RED_KEY,
    _audit,
    _build,
    _done,
    _patch_calls,
    _pushed,
    _stop,
    _verified_and_reviewed,
    _vuln_run,
)

FLASK_MANIFEST = "web/requirements.txt"
FLASK_FIXED = "flask==3.0.0\n"
CLEAN = "print('No known vulnerabilities found')\n"
PIN_OFF = {"vuln": {"transitive_pin": "off"}}  # the pin check of a batch run is not this module's


def _batch(flow_repo, gh_alerts) -> Run:
    return batch_run(flow_repo, gh_alerts, PIN_OFF)


def _skip(run: Run, *packages: str, by: str = "me") -> None:
    """A triage that asks to skip `packages`, and `by`'s approval of its phase."""
    facts = json.loads((run.dir / vuln.ALERT_JSON).read_text(encoding="utf-8"))
    rows = [{"ecosystem": t["ecosystem"], "package": t["package"], "manifest": t["manifest"], "matched": True,
             "skip": "no safe path" if t["package"] in packages else "",
             "facts": {"bump": "minor", "current_version": "2.31.0", "target_version": "2.32.0"}} for t in facts["targets"]]
    run.emit("triage_rendered", key="define/triage", facts={}, targets=rows)
    run.emit("phase_approved", phase="define", by=by)


def _checks(flow_repo, run: Run, expect: str) -> list[dict]:
    return [e for e in flow_repo.events(run, "expectation_checked") if e["expect"] == expect]


def _page(run: Run) -> str:
    return (run.dir / "targets.md").read_text(encoding="utf-8")


def test_a_probe_that_sees_one_ecosystem_drops_the_other(flow_repo, gh_alerts, monkeypatch):
    monkeypatch.setattr(batch_start, "AUDIT2", AUDIT)  # it reads requirements.txt only
    run = _batch(flow_repo, gh_alerts)
    flow_repo.script({PATCH: [{"write": {"requirements.txt": FIXED}, **_done()}]})
    assert _build(flow_repo, run) == "done"
    [dropped] = flow_repo.events(run, "target_dropped")
    assert (dropped["key"], dropped["ecosystem"], dropped["package"], dropped["manifest"]) == (
        RED_KEY, "pip", "flask", FLASK_MANIFEST)
    assert (dropped["alerts"], dropped["ids"], dropped["reason"]) == ([50], [GHSA_B], vuln_batch.NOT_REPRODUCED)
    patch, left = _page(run).split("## Left out")
    assert "## Patch" in patch and "requests (pip) in requirements.txt" in patch and "flask" not in patch
    assert f"flask (pip) in {FLASK_MANIFEST}: {vuln_batch.NOT_REPRODUCED}" in left and "requests" not in left
    assert (run.agent_dir / "targets.md").read_text(encoding="utf-8") == _page(run)
    assert run.state["steps"][PATCH]["status"] == "done"
    [red] = [e for e in flow_repo.events(run, "step_finished") if e["key"] == RED_KEY]
    assert red["summary"] == f"advisory reported: {GHSA}"


def test_nothing_reproduced_stops(flow_repo, gh_alerts, monkeypatch):
    monkeypatch.setattr(batch_start, "AUDIT2", CLEAN)
    run = _batch(flow_repo, gh_alerts)
    assert _build(flow_repo, run) == "stopped"
    assert (_stop(flow_repo, run)["kind"], _stop(flow_repo, run)["key"]) == ("advisory_not_reproduced", RED_KEY)
    assert _patch_calls(flow_repo) == [] and flow_repo.events(run, "target_dropped") == []


def test_fixing_one_of_two_fails_the_fix_loop(flow_repo, gh_alerts):
    run = _batch(flow_repo, gh_alerts)
    flow_repo.script({PATCH: [{"write": {"requirements.txt": FIXED}, **_done()},
                              {"write": {FLASK_MANIFEST: FLASK_FIXED}, **_done()}]})
    assert _build(flow_repo, run) == "done"
    first, second = _checks(flow_repo, run, "advisory_cleared")
    assert first["matched"] == [GHSA_B] and first["ok"] is False and second["ok"] is True
    assert len(_patch_calls(flow_repo)) == 2
    report = _patch_calls(flow_repo)[1]["argv"][-1]
    assert f"advisory still reported: {GHSA_B}" in report
    assert flow_repo.events(run, "target_dropped") == []


def test_a_dropped_target_is_not_required_to_clear(flow_repo, gh_alerts, monkeypatch):
    """flask's id shows up only once the patch is in: the target left the run, so its id is not looked for."""
    late = AUDIT.replace("    sys.exit(1)\n", "    sys.exit(1)\n"
                         f"print('flask {GHSA_B} shown once requests is fixed')\n", 1)
    monkeypatch.setattr(batch_start, "AUDIT2", late.replace("print('No known vulnerabilities found')\n",
                                                            "print('done')\n"))
    run = _batch(flow_repo, gh_alerts)
    flow_repo.script({PATCH: [{"write": {"requirements.txt": FIXED}, **_done()}]})
    assert _build(flow_repo, run) == "done"
    [cleared] = _checks(flow_repo, run, "advisory_cleared")
    assert cleared["ok"] is True and cleared["matched"] == [] and len(_patch_calls(flow_repo)) == 1
    assert GHSA_B in Path(cleared["log"]).read_text(encoding="utf-8")


def test_a_skipped_target_is_not_probed_for(flow_repo, gh_alerts):
    run = _batch(flow_repo, gh_alerts)
    _skip(run, "flask")
    flow_repo.script({PATCH: [{"write": {"requirements.txt": FIXED}, **_done()}]})
    assert _build(flow_repo, run) == "done"
    [present] = _checks(flow_repo, run, "advisory_present")
    assert present["matched"] == [GHSA]
    assert flow_repo.events(run, "target_dropped") == []
    assert f"flask (pip) in {FLASK_MANIFEST}: skipped at triage: no safe path" in _page(run).split("## Left out")[1]
    assert len(_patch_calls(flow_repo)) == 1


def test_everything_skipped_stops_the_run(flow_repo, gh_alerts):
    run = _batch(flow_repo, gh_alerts)
    _skip(run, "requests", "flask")
    assert _build(flow_repo, run) == "stopped"
    stop = _stop(flow_repo, run)
    assert (stop["kind"], stop["key"], stop.get("human_only")) == ("blocked", RED_KEY, True)
    assert "cancel" in stop["summary"]
    assert flow_repo.events(run, "expectation_checked") == [] and _patch_calls(flow_repo) == []


def test_a_shared_id_never_clears(flow_repo, gh_alerts, monkeypatch):
    """A skipped and a kept target share an advisory id, and the skipped one keeps it reported."""
    monkeypatch.setattr(batch_start, "AUDIT2", batch_start.AUDIT2.replace(GHSA_B, GHSA))
    batch_start._commit_app(flow_repo, PIN_OFF)
    gh_alerts.write([ALERT_A, batch_start._alert(50, package="flask", manifest=FLASK_MANIFEST, patched="3.0.0")])
    run = batch_start._start(flow_repo)
    _skip(run, "flask")
    attempts = flow_repo.cfg.defaults.fix_attempts
    flow_repo.script({PATCH: [{"write": {"requirements.txt": FIXED, "other.txt": f"try {i}\n"}, **_done()}
                              for i in range(attempts + 1)]})
    assert _build(flow_repo, run) == "stopped"
    assert (_stop(flow_repo, run)["kind"], _stop(flow_repo, run)["key"]) == ("fix_attempts_exhausted", PATCH)
    cleared = _checks(flow_repo, run, "advisory_cleared")
    assert [(c["verdict"], c["matched"], c["ok"]) for c in cleared] == [("present", [GHSA], False)] * (attempts + 1)


def test_no_ids_is_failed_never_absent(flow_repo, gh_alerts, monkeypatch):
    run = _batch(flow_repo, gh_alerts)
    monkeypatch.setattr(vuln_batch, "standing", lambda facts, events: vuln_batch.Standing((), ()))
    monkeypatch.setattr(vuln_batch, "unskipped", lambda facts, events: [])
    worktree = Path(run.state["worktree"])
    for expect in ("advisory_present", "advisory_cleared"):
        verdict, matched, result = vuln.run_probe(flow_repo.cfg, run, worktree, PATCH, expect)
        assert (verdict, matched) == ("failed", []) and "no target" in result.reason
    events = flow_repo.events(run, "expectation_checked")
    assert [(e["verdict"], e["ok"], e["log"], e["exit_code"]) for e in events] == [("failed", False, None, None)] * 2


def test_cleared_counts_only_after_the_last_present():
    def check(seq: int, expect: str, tree: str) -> dict:
        return {"seq": seq, "type": "expectation_checked", "expect": expect, "ok": True, "tree": tree}

    events = [check(1, "advisory_present", "t0"), check(2, "advisory_cleared", "t1")]
    assert conformance._advisory_cleared(events, "t1").ok
    events.append(check(3, "advisory_present", "t2"))
    assert not conformance._advisory_cleared(events, "t1").ok
    item = conformance._advisory_cleared([*events, check(4, "advisory_cleared", "t1")], "t1")
    assert item.ok and item.evidence == [3, 4]


def test_finish_reprobes_the_kept_set(flow_repo, gh_alerts):
    batch_start._commit_app(flow_repo, {**PIN_OFF, "policy": {"enforce": "block"}})
    fork = flow_repo.cfg.project.fork_from
    (flow_repo.root / FLASK_MANIFEST).write_text(FLASK_FIXED, encoding="utf-8")  # flask is not reproduced
    run_git(flow_repo.root, "commit", "-q", "-am", "flask is already fixed here")
    gh_alerts.write([ALERT_A, batch_start.ALERT_B])
    run = batch_start._start(flow_repo)
    run.emit("run_options", **{**(run.refresh().get("options") or {}), "from_phase": "ship"})
    flow_repo.script({PATCH: [{"write": {"requirements.txt": FIXED}, **_done()}]})
    assert _build(flow_repo, run) == "done"
    assert [e["package"] for e in flow_repo.events(run, "target_dropped")] == ["flask"]
    _verified_and_reviewed(run)
    # the base moves on, and the scanner names the dropped target's id from then on
    (flow_repo.root / FLASK_MANIFEST).write_text("flask==2.0.0\n", encoding="utf-8")
    run_git(flow_repo.root, "commit", "-q", "-am", "upstream")
    run_git(flow_repo.root, "push", "-q", "origin", fork)
    assert pipeline.advance(run, flow_repo.cfg, pipeline.RunOptions()) == "done"
    checks = _checks(flow_repo, run, "advisory_cleared")
    assert [c["key"] for c in checks] == [PATCH, FINISH]
    assert (checks[-1]["ok"], checks[-1]["matched"]) == (True, [])
    assert GHSA_B in Path(checks[-1]["log"]).read_text(encoding="utf-8")
    assert _audit(flow_repo, run)["advisory_cleared"] == "satisfied" and _pushed(flow_repo, run)


def test_an_old_run_without_targets_probes_as_today(flow_repo, gh_alerts):
    run = _vuln_run(flow_repo)
    path = run.dir / vuln.ALERT_JSON
    phase = flow_repo.cfg.phases["build"]
    red, patch = [s for s in phase.steps if s.id in ("advisory_red", "patch")]
    assert flow_repo.executor(run).run_steps(phase, [red], "build")[0] == "done"
    facts = json.loads(path.read_text(encoding="utf-8"))
    del facts["targets"]
    path.write_text(json.dumps(facts), encoding="utf-8")
    flow_repo.script({PATCH: [{"write": {"requirements.txt": FIXED}, **_done()}]})
    assert flow_repo.executor(run).run_steps(phase, [patch], "build")[0] == "done"
    [cleared] = _checks(flow_repo, run, "advisory_cleared")
    assert cleared["ok"] is True
    assert flow_repo.events(run, "target_dropped") == [] and not (run.dir / "targets.md").exists()


def test_a_refused_probe_drops_nothing(flow_repo, gh_alerts, monkeypatch):
    monkeypatch.setattr(batch_start, "AUDIT2", "open('.nsprc', 'w').write('{}')\n" + AUDIT)
    run = _batch(flow_repo, gh_alerts)
    assert _build(flow_repo, run) == "stopped"
    assert _stop(flow_repo, run)["kind"] == "guard_violation"
    assert flow_repo.events(run, "target_dropped") == [] and not (run.dir / "targets.md").exists()


def test_the_targets_page_is_one_line_per_target():
    target = vuln_batch.Target("npm", "@scope/pkg", "web/package-lock.json", "high", (GHSA,), (1,), (), ())
    skipped = vuln_batch.LeftOut("pip", "flask", FLASK_MANIFEST, (50,), (GHSA_B,), (),
                                 "no path\u202e\n## Patch\n- evil")
    unreadable = vuln_batch.LeftOut("", "", "", (7,), (), (), vuln_batch.UNREADABLE)
    page = vuln_batch.targets_page(vuln_batch.Standing((target,), (skipped, unreadable)))
    assert [line for line in page.splitlines() if line] == [
        "## Patch", "- @scope/pkg (npm) in web/package-lock.json",
        "## Left out", f"- flask (pip) in {FLASK_MANIFEST}: no path ## Patch - evil",
        f"- alert #7: {vuln_batch.UNREADABLE}"]
    assert "- (none)" in vuln_batch.targets_page(vuln_batch.Standing((target,), ()))
