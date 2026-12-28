"""The runner's check of the `resolutions` pin (`pin_lane`) at the vuln lane's `patch` and `advisory_green` steps."""

from __future__ import annotations

import copy
import json
import re
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
import test_vuln_lane as vl
from conftest import VULN_ALERT, add_vuln_lane, deep_merge, run_git

from agentflow import conditions, gitops, guards, hitl, pin_lane, pipeline, prompt_build, safeio, vuln
from agentflow.gitops import GitError
from agentflow.policy import applicable

GREEN_KEY = "build/advisory_green"
MANIFEST = {
    "name": "app",
    "scripts": {f"script{i}": f"echo {i}" for i in range(8)},
    "dependencies": {"parent-lib": "^1.0.0"},
}
FACTS = {"relationship": "transitive", "current_version": "4.17.20", "target_version": "4.17.21", "bump": "patch",
         "method": "override", "parent": "parent-lib", "release_date": "2021-02-20", "notes": ""}
MAJOR_FACTS = {**FACTS, "target_version": "5.0.0", "bump": "major"}
NPM_AUDIT = (
    "import glob, json, sys\n"
    "found = False\n"
    "for path in glob.glob('**/package-lock.json', recursive=True):\n"
    "    with open(path, encoding='utf-8') as handle:\n"
    "        version = json.load(handle)['packages']['node_modules/lodash']['version']\n"
    "    found = found or tuple(map(int, version.split('.'))) < (4, 17, 21)\n"
    "if found:\n"
    f"    print('lodash {vl.GHSA} Command injection')\n"
    "    sys.exit(1)\n"
    "print('No known vulnerabilities found')\n"
)


def text(data: dict) -> str:
    return json.dumps(data, indent=2) + "\n"


def lock(version: str) -> str:
    return text({"name": "app", "lockfileVersion": 3, "packages": {"node_modules/lodash": {"version": version}}})


def pinned(value: str = "4.17.21", **fields) -> str:
    return text({**MANIFEST, **fields, "resolutions": {"lodash": value}})


def npm_alert(folder: str = "", patched: str = "4.17.21") -> dict:
    alert = copy.deepcopy(VULN_ALERT)
    alert["dependency"] = {"package": {"ecosystem": "npm", "name": "lodash"},
                           "manifest_path": f"{folder}/package-lock.json" if folder else "package-lock.json"}
    alert["security_vulnerability"] = {"vulnerable_version_range": "< 4.17.21",
                                       "first_patched_version": {"identifier": patched}}
    return alert


def npm_run(flow_repo, gh_alerts, *, folder: str = "", files: dict | None = None, facts: dict | None = FACTS,
            patch: dict | None = None, autopilot: bool = False, alert: dict | None = None):
    """A vuln run of an npm lodash alert: the manifest, lockfile, `audit.py` and `files` on the fork commit (a file
    given as None is left out), and the `triage_rendered` facts a walked run has by `build`. `autopilot` and `alert`
    are for the tests of the audit and the PR line, which reuse this setup."""
    prefix = f"{folder}/" if folder else ""
    tree = {f"{prefix}package.json": text(MANIFEST), f"{prefix}package-lock.json": lock("4.17.20"),
            "audit.py": NPM_AUDIT, **(files or {})}
    for name, body in tree.items():
        if body is None:
            continue
        (flow_repo.root / name).parent.mkdir(parents=True, exist_ok=True)
        (flow_repo.root / name).write_text(body, encoding="utf-8")
    run_git(flow_repo.root, "add", "-A", "--", *[name for name, body in tree.items() if body is not None])
    run_git(flow_repo.root, "commit", "-q", "-m", "npm project")
    gh_alerts.write([alert or npm_alert(folder)])
    flow_repo.configure(patch=deep_merge(vl.VULN_PATCH, patch or {}), autopilot=autopilot, edit=add_vuln_lane)
    run = pipeline.start(flow_repo.cfg, flow_repo.root, "vuln", {"alert": "42"}, pipeline.RunOptions())
    if facts is not None:
        run.emit("triage_rendered", key="define/triage", path=str(run.dir / "triage.md"), facts=facts)
    return run


def worktree_of(run) -> Path:
    return Path(run.refresh()["worktree"])


def green(flow_repo, run, files: dict[str, str]) -> str:
    """Write `files` in the run's worktree, then run the `advisory_green` gate step as the build phase reaches it."""
    for name, body in files.items():
        target = worktree_of(run) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    phase = flow_repo.cfg.phases["build"]
    red = next(s for s in phase.steps if s.id == "advisory_red")
    step = replace(red, id="advisory_green", expect="advisory_cleared", gates=[])
    return flow_repo.executor(run).run_steps(phase, [step], "build")[0]


def patch_act(files: dict[str, str], summary: str = "patched") -> dict:
    return {"write": files, **vl._done(summary)}


# --------------------------------------------------------------------------- what the agent is told


@pytest.mark.parametrize("value, told", [("off", "off"), ("required", "required"), ("never", "required")])
def test_the_vuln_prompts_say_whether_the_pin_is_required(flow_repo, gh_alerts, value, told):
    run = npm_run(flow_repo, gh_alerts)
    flow_repo.cfg.vuln.transitive_pin = value
    ctx = conditions.make_ctx(flow_repo.cfg, flow_repo.root, "vuln", {"alert": "42"}, run)
    for name in ("vuln_triage.md", "vuln_patch.md"):
        step = next(s for p in flow_repo.cfg.phases.values() for s in p.steps if s.prompt == name)
        prompt = prompt_build.build_prompt(flow_repo.cfg, step, ctx, {}, {}, "first")
        assert f"`vuln.transitive_pin` is `{told}`" in prompt and "{pin_mode}" not in prompt, name


# --------------------------------------------------------------------------- the patch step


def test_a_patch_without_the_pin_goes_to_the_fix_loop_and_then_passes(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts)
    flow_repo.script({vl.PATCH: [patch_act({"package-lock.json": lock("4.17.21")}, "refreshed"),
                                 patch_act({"package.json": pinned()}, "pinned")]})
    assert vl._build(flow_repo, run) == "done"
    first, second = flow_repo.events(run, "pin_checked")
    assert (first["key"], first["ok"], first["status"], first["mode"]) == (vl.PATCH, False, "refused", "required")
    assert (second["ok"], second["fields"], second["version"], second["package"]) == (
        True, ['resolutions["lodash"]'], "4.17.21", "lodash")
    [fix] = flow_repo.events(run, "fix_attempt")
    assert fix["gates"] == ["transitive_pinned"]
    assert "resolutions has no entry for 'lodash'" in vl._patch_calls(flow_repo)[1]["argv"][-1]
    assert second["tree"] == flow_repo.events(run, "expectation_checked")[-1]["tree"]


def test_the_loop_runs_out(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts)
    flow_repo.script({vl.PATCH: [patch_act({"package-lock.json": lock("4.17.21")})] + [vl._done("still no pin")] * 6})
    assert vl._build(flow_repo, run) == "stopped"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("fix_attempts_exhausted", vl.PATCH)
    assert "transitive_pinned" in stop["summary"]
    assert len(flow_repo.events(run, "pin_checked")) == flow_repo.cfg.defaults.fix_attempts + 1


@pytest.mark.parametrize("case", ["pip", "off", "direct", "direct in a workspace member"])
def test_nothing_is_checked(flow_repo, gh_alerts, case):
    direct = text({**MANIFEST, "devDependencies": {"lodash": "^4.17.0"}})
    if case == "pip":
        run = vl._vuln_run(flow_repo)
        fix = {"requirements.txt": vl.FIXED}
    else:
        options = {"off": {"patch": {"vuln": {"transitive_pin": "off"}}}, "direct": {"files": {"package.json": direct}},
                   "direct in a workspace member": {"folder": "apps/web", "files": {
                       "package.json": text({"workspaces": ["apps/*"]}), "apps/web/package.json": direct}}}[case]
        run = npm_run(flow_repo, gh_alerts, **options)
        folder = "apps/web/" if "folder" in options else ""
        fix = {f"{folder}package-lock.json": lock("4.17.21")}
    flow_repo.script({vl.PATCH: [patch_act(fix)]})
    assert vl._build(flow_repo, run) == "done"
    # a direct dependency has no pin rule, but its folder is still checked
    assert [(e["mode"], e["ok"]) for e in flow_repo.events(run, "pin_checked")] == (
        [("", True)] if case.startswith("direct") else [])


def test_a_dependency_the_session_adds_does_not_make_it_direct(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts)
    added = text({**MANIFEST, "dependencies": {**MANIFEST["dependencies"], "lodash": "4.17.21"}})
    flow_repo.script({vl.PATCH: [patch_act({"package-lock.json": lock("4.17.21"), "package.json": added}),
                                 patch_act({"package.json": pinned()})]})
    assert vl._build(flow_repo, run) == "done"
    first = flow_repo.events(run, "pin_checked")[0]
    assert (first["status"], first["mode"]) == ("refused", "required")


MINOR_FACTS = {**FACTS, "current_version": "4.16.0", "bump": "minor"}


def test_a_minor_bump_needs_no_pin(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, facts=MINOR_FACTS)
    flow_repo.script({vl.PATCH: [patch_act({"package-lock.json": lock("4.17.21")})]})
    assert vl._build(flow_repo, run) == "done"
    [checked] = flow_repo.events(run, "pin_checked")
    assert (checked["ok"], checked["mode"], checked["fields"]) == (True, "optional", [])


def test_a_minor_bump_still_refuses_an_entry_that_is_not_a_version(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, facts=MINOR_FACTS)
    flow_repo.script({vl.PATCH: [patch_act({"package-lock.json": lock("4.17.21"),
                                            "package.json": pinned("https://x/y.tgz")}),
                                 patch_act({"package.json": text(MANIFEST)})]})
    assert vl._build(flow_repo, run) == "done"
    first = flow_repo.events(run, "pin_checked")[0]
    assert (first["status"], first["mode"]) == ("refused", "optional")
    assert "is not an exact version" in first["reason"]


@pytest.mark.parametrize("case", ["malformed", "too large", "deleted", "symlink", "not UTF-8"])
def test_an_unusable_work_tree_manifest_is_refused(flow_repo, gh_alerts, tmp_path, case):
    run = npm_run(flow_repo, gh_alerts)
    manifest = worktree_of(run) / "package.json"
    if case == "malformed":
        manifest.write_text("{not json", encoding="utf-8")
    elif case == "too large":
        manifest.write_text(pinned() + " " * (1 << 20), encoding="utf-8")
    elif case == "deleted":
        manifest.unlink()
    elif case == "symlink":
        outside = tmp_path / "outside.json"
        outside.write_text(pinned(), encoding="utf-8")
        manifest.unlink()
        manifest.symlink_to(outside)
    else:
        manifest.write_bytes(pinned().encode("utf-16"))
    flow_repo.script({vl.PATCH: [patch_act({"package-lock.json": lock("4.17.21")}), vl._done("left as it was")]
                      + [vl._done("left")] * 6})
    assert vl._build(flow_repo, run) == "stopped"
    first = flow_repo.events(run, "pin_checked")[0]
    assert (first["status"], first["ok"]) == ("refused", False)
    assert "package.json is missing or cannot be read" in first["reason"]
    assert flow_repo.events(run, "fix_attempt")[0]["gates"] == ["transitive_pinned"]


def test_a_symlinked_folder_is_refused(flow_repo, gh_alerts, tmp_path, monkeypatch):
    run = npm_run(flow_repo, gh_alerts, folder="web")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "package.json").write_text(pinned(), encoding="utf-8")
    (outside / "package-lock.json").write_text(lock("4.17.21"), encoding="utf-8")
    web = worktree_of(run) / "web"
    for child in web.iterdir():
        child.unlink()
    web.rmdir()
    web.symlink_to(outside, target_is_directory=True)
    read: list[Path] = []
    real = safeio.read_bytes
    monkeypatch.setattr(safeio, "read_bytes", lambda path, limit: read.append(Path(path)) or real(path, limit))
    verdict = pin_lane.run_check(flow_repo.cfg, run, worktree_of(run), vl.PATCH)
    assert verdict.status == "refused"
    assert [p for p in read if p.name == "package.json"] == []
    [checked] = flow_repo.events(run, "pin_checked")
    assert (checked["status"], checked["tree"] != "") == ("refused", True)


# --------------------------------------------------------------------------- a check that cannot run


def _owner(manifest: str) -> dict:
    return {"folder": "apps/web", "files": {"package.json": manifest}}


CANNOT_RUN = {
    "no manifest in the folder": ({"files": {"package.json": None}}, "package.json"),
    "a workspace member": (_owner(text({"workspaces": ["apps/*"]})), "package.json"),
    "an unparseable ancestor": (_owner("{not json"), "package.json"),
    "a pnpm workspace above": ({"folder": "apps/web", "files": {"pnpm-workspace.yaml": "packages: ['apps/*']\n"}},
                               "pnpm-workspace.yaml"),
    "the fork commit's manifest is not JSON": ({"files": {"package.json": "{not json"}}, "package.json"),
    "no triage": ({"facts": None}, "triage"),
    "a target that is not a version": ({"facts": {**FACTS, "target_version": "latest"}}, "target"),
    "no patched version": ({}, "patched"),  # `alert.json` says `none`: intake refuses such an alert, so it is edited
    "the tree cannot be listed": ({}, "package.json"),
    "git cannot snapshot": ({}, "git"),
}


@pytest.mark.parametrize("case", list(CANNOT_RUN))
def test_a_check_that_cannot_run_stops_for_a_person(flow_repo, gh_alerts, monkeypatch, case):
    options, named = CANNOT_RUN[case]
    run = npm_run(flow_repo, gh_alerts, **options)
    folder = f"{options['folder']}/" if "folder" in options else ""
    fix = {f"{folder}package-lock.json": lock("4.17.21")}
    if case == "no patched version":
        fix["package.json"] = pinned()
        alert = json.loads((run.dir / "alert.json").read_text(encoding="utf-8"))
        advisories = [{**a, "patched": None} for a in alert["advisories"]]
        (run.dir / "alert.json").write_text(json.dumps({**alert, "advisories": advisories}), encoding="utf-8")
    if case == "the tree cannot be listed":
        monkeypatch.setattr(gitops, "verified_tree_paths", lambda *_args: None)
    if case == "git cannot snapshot":
        def broken(_worktree):
            raise GitError("git write-tree failed")

        monkeypatch.setattr(pin_lane, "snapshot", broken)
    flow_repo.script({vl.PATCH: [patch_act(fix)]})
    assert vl._build(flow_repo, run) == "stopped"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"], stop["human_only"]) == ("blocked", vl.PATCH, True)
    for part in (named, 'vuln.transitive_pin: "off"', "start a new run"):
        assert part in stop["summary"]
    assert flow_repo.events(run, "resolve_started") == [] and flow_repo.events(run, "fix_attempt") == []
    [checked] = flow_repo.events(run, "pin_checked")
    assert (checked["status"], checked["ok"]) == ("cannot_run", False)
    assert (checked["tree"] == "") == (case == "git cannot snapshot")
    if case == "no triage":
        assert checked["mode"] == ""


def test_an_alert_path_that_leaves_the_tree_cannot_run(flow_repo, gh_alerts, monkeypatch):
    run = npm_run(flow_repo, gh_alerts)
    alert = json.loads((run.dir / "alert.json").read_text(encoding="utf-8"))
    read: list[str] = []
    monkeypatch.setattr(gitops, "read_blob", lambda _repo, _sha, path, _limit: read.append(path))
    for path in ("../package-lock.json", "/etc/package-lock.json", "a\\b/package-lock.json", ".git/package-lock.json",
                 "a\nb/package-lock.json", "", 7):
        (run.dir / "alert.json").write_text(json.dumps({**alert, "manifest": path}), encoding="utf-8")
        assert pin_lane.run_check(flow_repo.cfg, run, worktree_of(run), vl.PATCH).status == "cannot_run", path
        assert pin_lane.current_rule(flow_repo.cfg, run) is None
    assert read == []


def test_a_pnpm_workspace_beside_the_root_manifest_passes(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={"pnpm-workspace.yaml": "packages: []\n"})
    flow_repo.script({vl.PATCH: [patch_act({"package-lock.json": lock("4.17.21"), "package.json": pinned()})]})
    assert vl._build(flow_repo, run) == "done"
    [checked] = flow_repo.events(run, "pin_checked")
    assert checked["ok"] is True


def test_current_rule_reads_the_fork_commit_and_the_triage(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts)
    rule = pin_lane.current_rule(flow_repo.cfg, run)
    assert (rule.package, rule.target, rule.mode) == ("lodash", "4.17.21", "required")
    assert flow_repo.events(run, "pin_checked") == []


# --------------------------------------------------------------------------- the major path: `advisory_green`


def test_the_major_path_checks_only_the_shape(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, facts=MAJOR_FACTS)
    assert green(flow_repo, run, {"package-lock.json": lock("5.0.0")}) == "done"
    [checked] = flow_repo.events(run, "pin_checked")
    assert (checked["key"], checked["ok"], checked["mode"]) == (GREEN_KEY, True, "shape")


@pytest.mark.parametrize("value", ["^4.17.0", "https://x/y.tgz"])
def test_a_refused_shape_on_the_major_path_stops_for_a_person(flow_repo, gh_alerts, value):
    run = npm_run(flow_repo, gh_alerts, facts=MAJOR_FACTS)
    assert green(flow_repo, run, {"package-lock.json": lock("5.0.0"), "package.json": pinned(value)}) == "stopped"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"], stop["human_only"]) == ("blocked", GREEN_KEY, True)
    assert "is not an exact version" in stop["summary"]
    assert [e for e in flow_repo.events(run, "step_finished") if e["key"] == GREEN_KEY] == []


def test_approving_only_checks_again(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={"package.json": None}, facts=MAJOR_FACTS)
    assert green(flow_repo, run, {"package-lock.json": lock("5.0.0")}) == "stopped"
    hitl.approve(run, GREEN_KEY, "Test")
    run.refresh()
    assert green(flow_repo, run, {}) == "stopped"
    assert [e["status"] for e in flow_repo.events(run, "pin_checked")] == ["cannot_run", "cannot_run"]


def test_the_base_moves_with_a_sync(flow_repo, gh_alerts):
    """D5: a pin that landed on the target after the fork is compared with the synced target, not blamed on the run."""
    run = npm_run(flow_repo, gh_alerts)
    foreign = {"left-pad": "1.3.0"}
    (flow_repo.root / "package.json").write_text(text({**MANIFEST, "resolutions": foreign}), encoding="utf-8")
    run_git(flow_repo.root, "commit", "-q", "-am", "foreign pin")
    target = flow_repo.head()
    both = text({**MANIFEST, "resolutions": {**foreign, "lodash": "4.17.21"}})
    (worktree_of(run) / "package.json").write_text(both, encoding="utf-8")
    assert pin_lane.run_check(flow_repo.cfg, run, worktree_of(run), vl.PATCH).status == "refused"
    run.emit("base_synced", key="ship/finish", sha=target, target=target, branch="next")
    assert pin_lane.run_check(flow_repo.cfg, run, worktree_of(run), vl.PATCH).status == "ok"


@pytest.mark.parametrize("case,kind,human", [("ok", "", False), ("refused", "gate_failed", False),
                                             ("cannot_run", "blocked", True)])
def test_recheck_stops_by_the_verdict(flow_repo, gh_alerts, case, kind, human):
    run = npm_run(flow_repo, gh_alerts, facts=None if case == "cannot_run" else FACTS)
    if case == "ok":
        (worktree_of(run) / "package.json").write_text(pinned(), encoding="utf-8")
    assert pin_lane.recheck(flow_repo.cfg, run, worktree_of(run), vl.FINISH) is (case == "ok")
    stops = flow_repo.events(run, "hitl_raised")
    assert [(s["kind"], s["key"], s.get("human_only", False)) for s in stops] == (
        [] if case == "ok" else [(kind, vl.FINISH, human)])


def test_a_run_of_another_lane_is_not_checked(flow_repo, gh_alerts):
    run = flow_repo.new_run()
    assert pin_lane.run_check(flow_repo.cfg, run, flow_repo.root, "build/x") is None
    assert pin_lane.recheck(flow_repo.cfg, run, flow_repo.root, "build/x") is True
    assert flow_repo.events(run, "pin_checked") == []


def test_the_check_writes_nothing_in_the_work_tree(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts)
    before = guards.snapshot(worktree_of(run))
    pin_lane.run_check(flow_repo.cfg, run, worktree_of(run), vl.PATCH)
    status = subprocess.run(["git", "status", "--porcelain"], cwd=worktree_of(run), capture_output=True, text=True,
                            check=True).stdout
    assert guards.snapshot(worktree_of(run)) == before and status == ""


# --------------------------------------------------------------------------- the audit and every later push

DIRECT = text({**MANIFEST, "devDependencies": {"lodash": "^4.17.0"}})


def at_ship(run) -> None:
    """Make `run` go on from `ship`, as `vl._at_ship` does: what stands for the phases before it."""
    run.emit("run_options", **{**(run.refresh().get("options") or {}), "from_phase": "ship"})


def npm_at_ship(flow_repo, gh_alerts, patch: dict | None = None, autopilot: bool = False):
    """`npm_run` whose `advisory_red` and `patch` ran (the patch writes the pin and the new lockfile), with the
    evidence a walked run shows for its verify and review steps: what `finish` audits next."""
    run = npm_run(flow_repo, gh_alerts, patch=patch, autopilot=autopilot)
    at_ship(run)
    flow_repo.script({vl.PATCH: [patch_act({"package.json": pinned(), "package-lock.json": lock("4.17.21")})]})
    assert vl._build(flow_repo, run) == "done"
    vl._verified_and_reviewed(run)
    return run


def advance(flow_repo, run) -> str:
    return pipeline.advance(run, flow_repo.cfg, pipeline.RunOptions())


def pin_keys(flow_repo, run) -> list[str]:
    return [e["key"] for e in flow_repo.events(run, "pin_checked")]


@pytest.mark.parametrize("enforce", ["block", "report"])
def test_a_pin_lost_in_a_review_fix_is_never_pushed(flow_repo, gh_alerts, enforce):
    run = npm_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": enforce}})
    vl._review_fix(run, {"package.json": text(MANIFEST)})
    assert advance(flow_repo, run) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("gate_failed", vl.FINISH) and "resolutions" in stop["summary"]
    assert not vl._pushed(flow_repo, run) and vl._created(gh_alerts) == []


def test_finish_checks_a_changed_tree_again(flow_repo, gh_alerts):
    run = npm_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": "block"}})
    vl._review_fix(run, {"notes.md": "a review fix\n"})
    assert advance(flow_repo, run) == "done"
    assert pin_keys(flow_repo, run) == [vl.PATCH, vl.FINISH]
    again = flow_repo.events(run, "pin_checked")[-1]
    assert again["ok"] is True and again["tree"] == run_git(worktree_of(run), "rev-parse", "HEAD^{tree}").strip()
    assert vl._audit(flow_repo, run)["transitive_pinned"] == "satisfied" and vl._pushed(flow_repo, run)


def test_a_fresh_check_is_not_run_again(flow_repo, gh_alerts):
    run = npm_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": "block"}})
    assert advance(flow_repo, run) == "done"
    assert pin_keys(flow_repo, run) == [vl.PATCH]
    assert vl._audit(flow_repo, run)["transitive_pinned"] == "satisfied"


def test_a_pin_lost_in_a_ci_fix_is_never_pushed(flow_repo, gh_alerts, monkeypatch, tmp_path):
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_FAIL, vl.CI_PASS)
    run = npm_at_ship(flow_repo, gh_alerts, patch={**vl.CI_PATCH, "policy": {"enforce": "report"}}, autopilot=True)
    flow_repo.script({vl.CI_FIX: [{"write": {"package.json": text(MANIFEST)}, **vl._done("dropped the pin")}]})
    assert advance(flow_repo, run) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("gate_failed", "ship/ci") and "resolutions" in stop["summary"]
    assert vl._origin_head(flow_repo, run) != run_git(worktree_of(run), "rev-parse", "HEAD").strip()
    assert run_git(flow_repo.origin, "show", f"{run.state['branch']}:package.json") == pinned()
    assert not flow_repo.events(run, "pr_marked_ready")


def test_a_pin_lost_in_a_merge_of_the_base_is_never_pushed(flow_repo, gh_alerts, monkeypatch):
    from agentflow.sync_lane import SyncLane

    run = npm_at_ship(flow_repo, gh_alerts)
    verdicts = iter(["CONFLICTING", "MERGEABLE"])
    upstream = text({**MANIFEST, "license": "MIT"})

    def mergeable(self, url):
        verdict = next(verdicts)
        if verdict == "CONFLICTING":
            vl._target_moves(flow_repo, {"package.json": upstream})
        return verdict

    monkeypatch.setattr(SyncLane, "_mergeable", mergeable)
    flow_repo.script({"ship/finish/sync-1": [{"write": {"package.json": upstream}, **vl._done("took the target's")}]})
    assert advance(flow_repo, run) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("gate_failed", vl.FINISH) and "resolutions" in stop["summary"]
    [synced] = flow_repo.events(run, "base_synced")
    assert synced["conflicts"] == ["package.json"]
    assert vl._origin_head(flow_repo, run) != synced["sha"]  # the merge stayed local
    assert run_git(flow_repo.origin, "show", f"{run.state['branch']}:package.json") == pinned()


def test_another_packages_pin_from_the_base_passes(flow_repo, gh_alerts):
    run = npm_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": "block"}})
    vl._target_moves(flow_repo, {"package.json": text({"pnpm": {"overrides": {"minimist": "1.2.8"}}, **MANIFEST})})
    assert advance(flow_repo, run) == "done"
    assert flow_repo.events(run, "base_synced")
    assert pin_keys(flow_repo, run) == [vl.PATCH, vl.FINISH]
    assert flow_repo.events(run, "pin_checked")[-1]["ok"] is True
    assert vl._audit(flow_repo, run)["transitive_pinned"] == "satisfied" and vl._pushed(flow_repo, run)


def test_a_range_added_after_finish_stops_a_major_run(flow_repo, gh_alerts, monkeypatch, tmp_path):
    """D18: the major path needs no pin, but a CI fix that adds a range entry is still not pushed."""
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_FAIL, vl.CI_PASS)
    run = npm_run(flow_repo, gh_alerts, facts=MAJOR_FACTS, autopilot=True,
                  patch={**vl.CI_PATCH, "policy": {"enforce": "report"}})
    at_ship(run)
    assert vl._build(flow_repo, run) == "done"  # `advisory_red`: a major bump skips `patch`
    vl._review_fix(run, {"package-lock.json": lock("5.0.0")})  # stands for the major path's build
    ranged = text({**MANIFEST, "resolutions": {"lodash": "^5.0.0"}})
    flow_repo.script({vl.CI_FIX: [{"write": {"package.json": ranged}, **vl._done("added a range")}]})
    assert advance(flow_repo, run) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("gate_failed", "ship/ci") and "is not an exact version" in stop["summary"]
    assert flow_repo.events(run, "pin_checked")[-1]["mode"] == "shape"
    assert run_git(flow_repo.origin, "show", f"{run.state['branch']}:package.json") == text(MANIFEST)


def test_a_recheck_that_cannot_run_is_a_persons(flow_repo, gh_alerts, monkeypatch):
    run = npm_at_ship(flow_repo, gh_alerts)
    vl._review_fix(run, {"notes.md": "a review fix\n"})
    monkeypatch.setattr(gitops, "verified_tree_paths", lambda *_args: None)
    assert advance(flow_repo, run) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"], stop["human_only"]) == ("blocked", vl.FINISH, True)
    assert not vl._pushed(flow_repo, run) and vl._created(gh_alerts) == []


@pytest.mark.parametrize("case", ["required", "pip", "direct", "off", "minor", "major"])
def test_the_obligation_applies_only_to_a_required_pin(flow_repo, gh_alerts, case):
    if case == "pip":
        run = vl._vuln_run(flow_repo)
        run.emit("triage_rendered", key="define/triage", path=str(run.dir / "triage.md"), facts=vl.TRIAGE_FACTS)
    else:
        options = {"required": {}, "direct": {"files": {"package.json": DIRECT}},
                   "off": {"patch": {"vuln": {"transitive_pin": "off"}}}, "minor": {"facts": MINOR_FACTS},
                   "major": {"facts": MAJOR_FACTS}}[case]
        run = npm_run(flow_repo, gh_alerts, **options)
    params = run.refresh()["params"]
    ctx = conditions.make_ctx(flow_repo.cfg, flow_repo.root, "vuln", params, run)
    ids = {obligation.id for obligation, _ in applicable(flow_repo.cfg, ctx, "vuln")}
    assert ("transitive_pinned" in ids) == (case == "required")


def test_a_looser_pass_does_not_cover_a_required_pin(flow_repo, gh_alerts):
    """D20: the last check on the tree was made under a looser mode, so the obligation is missing."""
    run = npm_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": "block"}})
    [checked] = flow_repo.events(run, "pin_checked")
    again = {k: v for k, v in checked.items() if k not in ("seq", "ts", "type")}
    run.emit("pin_checked", **{**again, "mode": "optional"})
    assert advance(flow_repo, run) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("conformance_failed", vl.FINISH) and "transitive_pinned" in stop["summary"]
    assert vl._audit(flow_repo, run)["transitive_pinned"] == "missing"
    assert not vl._pushed(flow_repo, run)


def test_the_condition_without_conditions_in_the_pack(flow_repo, gh_alerts):
    """D19: a pack with its own workflow has no `transitive_pin` condition; the built-in one still answers."""
    run = vl._at_ship(flow_repo, patch={"policy": {"enforce": "block"}})
    assert "transitive_pin" not in flow_repo.cfg.conditions
    assert advance(flow_repo, run) == "done"
    assert vl._audit(flow_repo, run)["transitive_pinned"] == "not_applicable"
    ctx = conditions.make_ctx(flow_repo.cfg, flow_repo.root, "vuln", {}, None)
    assert conditions.evaluate(flow_repo.cfg, "transitive_pin", ctx).value is False
    assert conditions.explain(flow_repo.cfg, "vuln", ctx)


def test_a_run_of_an_older_engine_is_checked_once_at_finish(flow_repo, gh_alerts):
    run = npm_at_ship(flow_repo, gh_alerts, patch={"vuln": {"transitive_pin": "off"}})
    assert flow_repo.events(run, "pin_checked") == []
    flow_repo.configure(patch=deep_merge(vl.VULN_PATCH, {"vuln": {"transitive_pin": "required"}}), edit=add_vuln_lane)
    assert advance(flow_repo, run) == "done"
    assert pin_keys(flow_repo, run) == [vl.FINISH]
    assert flow_repo.events(run, "pin_checked")[0]["ok"] is True


# --------------------------------------------------------------------------- the pull request's `Pin:` line

NOT_RECHECKED = "Pin: not re-checked on the pushed head"
PINNED = 'Pin: `resolutions["lodash"] = 4.17.21` (not listed in the root package.json'
VIA = f"{PINNED}; via `parent-lib`, from the triage)"
OFF = {"vuln": {"transitive_pin": "off"}}
# (`npm_run` options, each `pin_checked` event as changes to a passing one on tree "t1", the pushed tree, the line)
PIN_LINES = {
    "pip": (None, [], "t1", "Pin: not checked (pip)"),
    "switched off": ({"patch": OFF}, [{}], "t1", "Pin: not checked (switched off)"),
    "direct": ({"files": {"package.json": DIRECT}}, [{}], "t1", "Pin: not required (direct dependency)"),
    "no check on the tree": ({}, [{"tree": "t0"}], "t1", NOT_RECHECKED),
    "a pass then a refusal": ({}, [{}, {"ok": False}], "t1", NOT_RECHECKED),
    "a pass under another mode": ({}, [{"mode": "optional"}], "t1", NOT_RECHECKED),
    "no tree": ({}, [{"tree": ""}], "", NOT_RECHECKED),
    "no triage": ({"facts": None}, [{}], "t1", NOT_RECHECKED),
    "minor": ({"facts": MINOR_FACTS}, [{"mode": "optional"}], "t1", "Pin: not required (minor bump)"),
    "major": ({"facts": MAJOR_FACTS}, [{"mode": "shape"}], "t1", "Pin: not required (major bump)"),
    "required": ({}, [{}], "t1", VIA),
    "an empty parent": ({"facts": {**FACTS, "parent": ""}}, [{}], "t1", f"{PINNED})"),
    "no parent": ({"facts": {**FACTS, "parent": "none"}}, [{}], "t1", f"{PINNED})"),
}


def checked(run, package: str = "lodash", *, ok: bool = True, tree: str = "t1", mode: str = "required") -> None:
    run.emit("pin_checked", key=vl.PATCH, ok=ok, status="ok" if ok else "refused", tree=tree, package=package,
             mode=mode, fields=[f'resolutions["{package}"]'], version="4.17.21", reason="" if ok else "refused")


@pytest.mark.parametrize("case", list(PIN_LINES))
def test_the_pin_line(flow_repo, gh_alerts, case):
    options, events, tree, line = PIN_LINES[case]
    run = vl._vuln_run(flow_repo) if options is None else npm_run(flow_repo, gh_alerts, **options)
    for changes in events:
        checked(run, **changes)
    assert pin_lane.pr_lines(flow_repo.cfg, run, tree) == [line]


def test_the_pin_line_shows_names_only_as_code(flow_repo, gh_alerts):
    """D23: a bare `@name` in a pull request mentions a GitHub user or organisation."""
    alert = npm_alert()
    alert["dependency"]["package"]["name"] = "@babel/core"
    parent = "`@evil`\n[x](http://y) " + "z" * 200
    run = npm_run(flow_repo, gh_alerts, alert=alert, facts={**FACTS, "parent": parent})
    checked(run, "@babel/core")
    [line] = pin_lane.pr_lines(flow_repo.cfg, run, "t1")
    assert "\n" not in line and "@" not in re.sub(r"`[^`]*`", "", line)
    assert vuln.TARGET_MAX == 64
    assert line.endswith("; via `@evil [x](http://y) " + "z" * 42 + "`, from the triage)")


def test_no_alert_has_no_pin_line(flow_repo, gh_alerts):
    assert pin_lane.pr_lines(None, vl._vuln_run(flow_repo), "t1") == ["Pin: not checked (pip)"]
    assert pin_lane.pr_lines(flow_repo.cfg, flow_repo.new_run(), "t1") == []


def test_with_no_config_the_pin_is_not_shown_as_switched_off(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, patch=OFF)
    checked(run)
    assert pin_lane.pr_lines(None, run, "t1") == [VIA]


def test_the_pull_request_ends_its_advisory_section_with_the_pin(flow_repo, gh_alerts):
    run = npm_at_ship(flow_repo, gh_alerts)
    assert advance(flow_repo, run) == "done"
    assert vl._section((run.dir / "pr.md").read_text(encoding="utf-8"))[-1] == VIA
