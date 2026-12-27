"""The pin lane's folder checks (`pin_folders`): `resolutions` stays in step with npm's `overrides` and with the
`overrides` of pnpm-workspace.yaml, for every folder that holds an npm target, direct dependencies and majors
included."""

from __future__ import annotations

import json

import pytest
import test_vuln_lane as vl
from conftest import deep_merge, run_git
from test_vuln_pin_lane import (
    DIRECT,
    MAJOR_FACTS,
    MANIFEST,
    OFF,
    VIA,
    advance,
    at_ship,
    lock,
    npm_at_ship,
    npm_run,
    patch_act,
    pin_keys,
    pinned,
    text,
    worktree_of,
)

from agentflow import pin_lane

WS = "pnpm-workspace.yaml"
BASE = {"lodash": "4.17.20", "semver": "6.3.1"}
FIXED = {"lodash": "4.17.21", "semver": "6.3.1"}
ALIAS = "overrides:\n  lodash: &v 4.17.21\n  semver: *v\n"
NOT_COPIED = "'semver' is missing from resolutions"
DIRECT_PIN = "Pin: not required (direct dependency)"


def workspace(overrides: dict) -> str:
    return "packages: []\noverrides:\n" + "".join(
        f"  {json.dumps(key)}: {json.dumps(value)}\n" for key, value in overrides.items())


def resolved(pins: dict, base: str = "", **fields) -> str:
    """A `package.json` with `resolutions` `pins`; `base` is another manifest's text to build on."""
    return text({**(json.loads(base) if base else MANIFEST), **fields, "resolutions": pins})


def check(flow_repo, run, files: dict[str, str | None] | None = None) -> dict:
    """Write `files` in the work tree (None removes one), run the check and return its `pin_checked` event."""
    for name, body in (files or {}).items():
        path = worktree_of(run) / name
        if body is None:
            path.unlink()
        else:
            path.write_text(body, encoding="utf-8")
    pin_lane.run_check(flow_repo.cfg, run, worktree_of(run), vl.PATCH)
    return flow_repo.events(run, "pin_checked")[-1]


def row(event: dict) -> dict:
    [found] = event["workspace"]
    return found


def commit_link(flow_repo, name: str, target: str) -> None:
    """Stage a symlink, which `npm_run`'s commit of the fork takes with it."""
    (flow_repo.root / name).symlink_to(target)
    run_git(flow_repo.root, "add", "--", name)


def test_a_missing_override_is_refused_by_name_then_fixed(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE)})
    flow_repo.script({vl.PATCH: [
        patch_act({"package-lock.json": lock("4.17.21"), "package.json": pinned(), WS: workspace(FIXED)}),
        patch_act({"package.json": resolved(FIXED)})]})
    assert vl._build(flow_repo, run) == "done"
    first, second = flow_repo.events(run, "pin_checked")
    assert (first["ok"], first["status"], row(first)["status"]) == (False, "refused", "refused")
    assert NOT_COPIED in first["reason"]
    assert first["fields"] == ['resolutions["lodash"]']  # the pin itself passed
    assert NOT_COPIED in vl._patch_calls(flow_repo)[1]["argv"][-1]
    assert (second["ok"], second["workspace"]) == (True, [{"folder": "", "status": "ok", "reason": "", "keys": 2}])


def test_a_partial_copy_on_the_base_is_refused(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE), "package.json": resolved({"lodash": "4.17.20"})})
    event = check(flow_repo, run, {"package.json": pinned(), WS: workspace(FIXED)})
    assert (event["ok"], event["status"]) == (False, "refused") and NOT_COPIED in event["reason"]


def test_an_override_added_and_copied_on_the_branch_is_refused(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE)})
    added = {**FIXED, "left-pad": "1.3.0"}
    event = check(flow_repo, run, {"package.json": resolved(added), WS: workspace(added)})
    assert (event["ok"], event["status"]) == (False, "refused") and "left-pad" in event["reason"]
    assert row(event)["status"] == "refused" and "'left-pad' was added" in row(event)["reason"]


def test_a_removed_workspace_file_is_refused(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE)})
    gone = check(flow_repo, run, {"package.json": pinned(), WS: None})
    assert (gone["ok"], row(gone)["status"]) == (False, "refused") and f"{WS} was removed" in row(gone)["reason"]
    emptied = check(flow_repo, run, {WS: "packages: []\n"})
    assert (emptied["ok"], row(emptied)["status"]) == (False, "refused")
    assert "overrides were removed" in row(emptied)["reason"]


def test_an_unreadable_file_changed_on_the_branch_is_refused(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE)})
    event = check(flow_repo, run, {"package.json": pinned(), WS: ALIAS})
    assert (event["ok"], row(event)["status"]) == (False, "refused")
    assert "holds a YAML anchor" in row(event)["reason"]


def test_an_unreadable_file_the_same_as_the_base_cannot_run(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: ALIAS})
    flow_repo.script({vl.PATCH: [patch_act({"package-lock.json": lock("4.17.21"), "package.json": pinned()})]})
    assert vl._build(flow_repo, run) == "stopped"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"], stop["human_only"]) == ("blocked", vl.PATCH, True)
    assert "cannot run" in stop["summary"] and pin_lane.WAYS_OUT in stop["summary"]
    [event] = flow_repo.events(run, "pin_checked")
    assert (event["ok"], event["status"], row(event)["status"]) == (False, "cannot_run", "cannot_run")


def test_a_repair_in_the_work_tree_does_not_clear_an_unreadable_base_file(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: ALIAS})
    event = check(flow_repo, run, {"package.json": resolved(FIXED), WS: workspace(FIXED)})
    assert (event["ok"], row(event)["status"]) == (False, "cannot_run")
    assert f"{WS} at the merge base" in row(event)["reason"]


def test_the_workspace_file_need_not_override_the_target(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace({"semver": "6.3.1"})})
    event = check(flow_repo, run, {"package-lock.json": lock("4.17.21"), "package.json": resolved(FIXED)})
    assert (event["ok"], row(event)["status"], row(event)["keys"]) == (True, "ok", 1)


def test_a_head_symlink_is_never_followed(flow_repo, gh_alerts, tmp_path):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE)})
    outside = tmp_path / "outside.yaml"
    outside.write_text(workspace(FIXED), encoding="utf-8")  # followed, it would pass
    (worktree_of(run) / WS).unlink()
    (worktree_of(run) / WS).symlink_to(outside)
    event = check(flow_repo, run, {"package.json": resolved(FIXED)})
    assert (event["ok"], row(event)["status"]) == (False, "refused") and "symlink" in row(event)["reason"]


@pytest.mark.parametrize("replaced", [False, True])
def test_a_base_symlink_is_never_followed(flow_repo, gh_alerts, replaced):
    commit_link(flow_repo, WS, "real.yaml")
    run = npm_run(flow_repo, gh_alerts, files={"real.yaml": workspace(FIXED)})
    if replaced:
        (worktree_of(run) / WS).unlink()
    event = check(flow_repo, run, {"package.json": resolved(FIXED), **({WS: workspace(FIXED)} if replaced else {})})
    assert (event["ok"], row(event)["status"]) == (False, "cannot_run")


def test_a_direct_dependency_gets_the_folder_checks_alone(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE), "package.json": DIRECT})
    short = check(flow_repo, run, {"package.json": resolved({"lodash": "4.17.21"}, DIRECT), WS: workspace(FIXED)})
    assert (short["ok"], short["mode"]) == (False, "") and NOT_COPIED in short["reason"]
    full = check(flow_repo, run, {"package.json": resolved(FIXED, DIRECT)})
    assert (full["ok"], full["mode"], row(full)["keys"]) == (True, "", 2)
    assert pin_lane.pr_lines(flow_repo.cfg, run, full["tree"]) == [
        DIRECT_PIN, f"Workspace pins: `resolutions` holds all 2 overrides of `{WS}`"]


def test_a_direct_dependency_in_a_workspace_member_is_not_stopped(flow_repo, gh_alerts):
    above = "packages: ['packages/*']\noverrides:\n  semver: 6.3.1\n"
    run = npm_run(flow_repo, gh_alerts, folder="packages/web",
                  files={WS: above, "packages/web/package.json": DIRECT})
    flow_repo.script({vl.PATCH: [patch_act({"packages/web/package-lock.json": lock("4.17.21")})]})
    assert vl._build(flow_repo, run) == "done"
    [event] = flow_repo.events(run, "pin_checked")
    assert (event["ok"], event["workspace"]) == (
        True, [{"folder": "packages/web", "status": "ok", "reason": "", "keys": 0}])
    assert flow_repo.events(run, "hitl_raised") == []


@pytest.mark.parametrize("odd", ["alias", "symlink"])
def test_a_pack_without_resolutions_needs_nothing(flow_repo, gh_alerts, odd):
    files = {"package.json": DIRECT, "real.yaml": workspace(BASE)}
    if odd == "symlink":
        commit_link(flow_repo, WS, "real.yaml")
    else:
        files[WS] = ALIAS
    run = npm_run(flow_repo, gh_alerts, files=files)
    event = check(flow_repo, run, {"package-lock.json": lock("4.17.21")})
    assert (event["ok"], event["workspace"]) == (True, [{"folder": "", "status": "ok", "reason": "", "keys": 0}])
    assert pin_lane.pr_lines(flow_repo.cfg, run, event["tree"]) == [DIRECT_PIN]


@pytest.mark.parametrize("value", ["npm:evil@1.0.0", "^4.17.21", "4.17.20", "git+https://example.com/x.git"])
@pytest.mark.parametrize("base", [None, {"semver": "6.3.1"}, {"lodash": "4.17.19", "semver": "6.3.1"}],
                         ids=["no file", "added", "changed"])
def test_with_no_resolutions_a_targets_new_override_needs_the_target_version(flow_repo, gh_alerts, base, value):
    run = npm_run(flow_repo, gh_alerts, files={"package.json": DIRECT, **({WS: workspace(base)} if base else {})})
    redirect = workspace({**(base or {}), "lodash": value})
    event = check(flow_repo, run, {"package-lock.json": lock("4.17.21"), WS: redirect})
    assert (event["ok"], row(event)["status"]) == (False, "refused")
    assert "not the target" in row(event)["reason"]


def test_with_no_resolutions_an_exact_or_unchanged_target_override_passes(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={"package.json": DIRECT, WS: workspace(BASE)})
    raised = check(flow_repo, run, {"package-lock.json": lock("4.17.21"), WS: workspace(FIXED)})
    assert (raised["ok"], row(raised)["status"]) == (True, "ok")
    commented = check(flow_repo, run, {WS: "# a note\n" + workspace(BASE)})
    assert (commented["ok"], row(commented)["status"]) == (True, "ok")


def test_a_major_leaves_other_overrides_to_the_reviewer(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE)}, facts=MAJOR_FACTS)
    moved = {"lodash": "5.0.0", "semver": "7.0.0"}
    copied = check(flow_repo, run, {"package.json": resolved(moved), WS: workspace(moved)})
    assert (copied["ok"], copied["mode"], row(copied)["keys"]) == (True, "shape", 2)
    missing = check(flow_repo, run, {"package.json": resolved({"lodash": "5.0.0"})})
    assert (missing["ok"], missing["status"]) == (False, "refused") and NOT_COPIED in missing["reason"]


def test_npm_versions_that_differ_are_refused(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={"package.json": DIRECT})  # no pin rule: only the folder check looks
    head = resolved({"lodash": "4.17.22"}, DIRECT, overrides={"lodash": "4.17.21"})
    event = check(flow_repo, run, {"package.json": head})
    assert (event["ok"], row(event)["status"]) == (False, "refused")
    assert "4.17.21" in row(event)["reason"] and "4.17.22" in row(event)["reason"]


def test_off_turns_it_all_off(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE)}, patch=OFF)
    (worktree_of(run) / "package.json").write_text(pinned(), encoding="utf-8")
    assert pin_lane.run_check(flow_repo.cfg, run, worktree_of(run), vl.PATCH) is None
    assert flow_repo.events(run, "pin_checked") == []


def test_a_ci_fix_that_drops_a_copied_entry_is_not_pushed(flow_repo, gh_alerts, monkeypatch, tmp_path):
    vl._ci_checks(monkeypatch, tmp_path, vl.CI_FAIL, vl.CI_PASS)
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace(BASE)}, autopilot=True,
                  patch=deep_merge(vl.CI_PATCH, {"policy": {"enforce": "report"}}))
    at_ship(run)
    flow_repo.script({vl.PATCH: [patch_act(
        {"package-lock.json": lock("4.17.21"), "package.json": resolved(FIXED), WS: workspace(FIXED)})]})
    assert vl._build(flow_repo, run) == "done"
    vl._verified_and_reviewed(run)
    flow_repo.script({vl.CI_FIX: [{"write": {"package.json": pinned()}, **vl._done("dropped a copy")}]})
    assert advance(flow_repo, run) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("gate_failed", "ship/ci") and NOT_COPIED in stop["summary"]
    assert vl._origin_head(flow_repo, run) != run_git(worktree_of(run), "rev-parse", "HEAD").strip()
    assert run_git(flow_repo.origin, "show", f"{run.state['branch']}:package.json") == resolved(FIXED)


def test_an_old_event_is_checked_again(flow_repo, gh_alerts):
    run = npm_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": "block"}})
    [first] = flow_repo.events(run, "pin_checked")
    assert pin_lane.unproven(run.events.read(), first["tree"]) is False
    old = {k: v for k, v in first.items() if k not in ("seq", "ts", "type", "workspace")}
    run.emit("pin_checked", **old)
    assert pin_lane.unproven(run.events.read(), first["tree"]) is True
    assert advance(flow_repo, run) == "done"
    assert pin_keys(flow_repo, run) == [vl.PATCH, vl.PATCH, vl.FINISH]
    assert "workspace" in flow_repo.events(run, "pin_checked")[-1]


def test_the_pr_line(flow_repo, gh_alerts):
    others = {f"pkg-{number}": "1.0.0" for number in range(11)}
    run = npm_run(flow_repo, gh_alerts, files={WS: workspace({"lodash": "4.17.20", **others})})
    full = {"lodash": "4.17.21", **others}
    event = check(flow_repo, run, {"package.json": resolved(full), WS: workspace(full)})
    line = f"Workspace pins: `resolutions` holds all 12 overrides of `{WS}`"
    assert pin_lane.pr_lines(flow_repo.cfg, run, event["tree"]) == [VIA, line]
    assert line not in pin_lane.pr_lines(flow_repo.cfg, run, "another tree")
    refused = check(flow_repo, run, {"package.json": pinned()})
    assert line not in pin_lane.pr_lines(flow_repo.cfg, run, refused["tree"])
