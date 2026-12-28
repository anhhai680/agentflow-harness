"""The pin check and the dependency review over several targets: every kept npm target needs its pin in its own
`package.json`, the pins of the others don't count as "another package", and the pushed head's review needs a change to
every kept package."""
from __future__ import annotations

import copy
import json

import pytest
import test_vuln_lane as vl
from agentflow import pin_lane, pipeline, vuln
from agentflow.config import ADVISORY_PRESENT
from agentflow.state import Run
from agentflow.transitive_pin import OK, REFUSED, REQUIRED, PinRule, check
from conftest import VULN_ALERT, add_vuln_lane, deep_merge, run_git
from test_vuln_batch_start import GHSA, GHSA_B, batch_run
from test_vuln_pin_lane import FACTS, MANIFEST, patch_act, text, worktree_of

MINIMIST = {**FACTS, "current_version": "1.2.5", "target_version": "1.2.8"}
PACKAGES = {"lodash": ("4.17.20", "4.17.21", GHSA, FACTS), "minimist": ("1.2.5", "1.2.8", GHSA_B, MINIMIST)}
AUDIT_NPM = (
    "import glob, json, sys\n"
    "found = False\n"
    "for path in glob.glob('**/package-lock.json', recursive=True):\n"
    "    with open(path, encoding='utf-8') as handle:\n"
    "        packages = json.load(handle)['packages']\n"
    f"    for name, floor, ghsa in (('lodash', (4, 17, 21), '{GHSA}'), ('minimist', (1, 2, 8), '{GHSA_B}')):\n"
    "        entry = packages.get('node_modules/' + name)\n"
    "        if entry and tuple(map(int, entry['version'].split('.'))) < floor:\n"
    "            print(name + ' ' + ghsa + ' bad')\n"
    "            found = True\n"
    "if found:\n"
    "    sys.exit(1)\n"
    "print('No known vulnerabilities found')\n"
)
BOTH = {"lodash": "4.17.21", "minimist": "1.2.8"}


def manifest(pins: dict | None = None, **fields) -> str:
    return text({**MANIFEST, **fields, **({"resolutions": pins} if pins else {})})


def lock(*names: str, fixed: bool = False) -> str:
    return text({"name": "app", "lockfileVersion": 3, "packages": {
        f"node_modules/{n}": {"version": PACKAGES[n][1 if fixed else 0]} for n in names}})


def alert(number: int, ecosystem: str, package: str, path: str, ghsa: str, patched: str) -> dict:
    data = copy.deepcopy(VULN_ALERT)
    data["number"] = number
    data["html_url"] = f"https://github.com/acme/app/security/dependabot/{number}"
    data["dependency"] = {"package": {"ecosystem": ecosystem, "name": package}, "manifest_path": path}
    data["security_advisory"].update(ghsa_id=ghsa, cve_id=None, identifiers=[])
    data["security_vulnerability"] = {"vulnerable_version_range": f"< {patched}",
                                      "first_patched_version": {"identifier": patched}}
    return data


def npm_batch(flow_repo, gh_alerts, folders: dict[str, str] | None = None, *, extra_alerts: list[dict] = (),
              extra_files: dict[str, str] | None = None, facts: dict[str, dict] | None = None,
              skip: tuple[str, ...] = (), fields: dict | None = None) -> Run:
    """A batch run over `lodash` and `minimist`, each in the folder `folders` names (both at the root by default), with
    the `triage_rendered` rows a walked run has by `build`; `skip` is approved by a person, and `fields` are added to
    each `package.json` of the fork commit."""
    folders = folders or {"lodash": "", "minimist": ""}
    files = {"audit.py": AUDIT_NPM, **(extra_files or {})}
    alerts = []
    for number, (package, folder) in zip((42, 50), folders.items()):
        prefix = f"{folder}/" if folder else ""
        files[f"{prefix}package.json"] = manifest(**(fields or {}))
        files[f"{prefix}package-lock.json"] = lock(*[p for p, f in folders.items() if f == folder])
        alerts.append(alert(number, "npm", package, f"{prefix}package-lock.json", PACKAGES[package][2],
                            PACKAGES[package][1]))
    for name, body in files.items():
        (flow_repo.root / name).parent.mkdir(parents=True, exist_ok=True)
        (flow_repo.root / name).write_text(body, encoding="utf-8")
    run_git(flow_repo.root, "add", "-A", "--", *files)
    run_git(flow_repo.root, "commit", "-q", "-m", "npm project")
    gh_alerts.write([*alerts, *extra_alerts])
    flow_repo.configure(patch=deep_merge(vl.VULN_PATCH, {}), edit=add_vuln_lane)
    run = pipeline.start(flow_repo.cfg, flow_repo.root, "vuln", {"all_alerts": True}, pipeline.RunOptions())
    targets = json.loads((run.dir / vuln.ALERT_JSON).read_text(encoding="utf-8"))["targets"]
    rows = [{"ecosystem": t["ecosystem"], "package": t["package"], "manifest": t["manifest"], "matched": True,
             "skip": "no safe path" if t["package"] in skip else "",
             "facts": {**PACKAGES[t["package"]][3], **(facts or {}).get(t["package"], {})}
             if t["package"] in PACKAGES else {}} for t in targets]
    run.emit("triage_rendered", key="define/triage", facts={}, targets=rows)
    if skip:
        run.emit("phase_approved", phase="define", by="me")
    return run


def write(run: Run, files: dict[str, str]) -> None:
    for name, body in files.items():
        (worktree_of(run) / name).write_text(body, encoding="utf-8")


def checked(flow_repo, run: Run) -> dict:
    """Run the check and return its `pin_checked` event."""
    pin_lane.run_check(flow_repo.cfg, run, worktree_of(run), vl.PATCH)
    return flow_repo.events(run, "pin_checked")[-1]


def rows(event: dict) -> list[tuple[str, str, bool]]:
    return sorted((t["package"], t["manifest"], t["ok"]) for t in event["targets"])


def test_two_pins_in_one_manifest(flow_repo, gh_alerts):
    run = npm_batch(flow_repo, gh_alerts)
    write(run, {"package.json": manifest(BOTH)})
    event = checked(flow_repo, run)
    assert (event["ok"], event["status"], event["mode"], event["package"], event["reason"]) == (
        True, "ok", "required", "", "")
    assert rows(event) == [("lodash", "package-lock.json", True), ("minimist", "package-lock.json", True)]
    [row] = [t for t in event["targets"] if t["package"] == "minimist"]
    assert (row["status"], row["mode"], row["fields"], row["version"], row["reason"]) == (
        "ok", "required", ['resolutions["minimist"]'], "1.2.8", "")
    assert pin_lane.current_rule(flow_repo.cfg, run).mode == REQUIRED


def test_one_required_target_makes_the_batch_required(flow_repo, gh_alerts):
    optional = {"bump": "minor", "current_version": "4.16.0"}
    run = npm_batch(flow_repo, gh_alerts, facts={"lodash": optional})
    write(run, {"package.json": manifest({"minimist": "1.2.8"})})
    assert pin_lane.current_rule(flow_repo.cfg, run).package == "minimist"
    event = checked(flow_repo, run)
    assert (event["ok"], event["mode"]) == (True, "required")
    assert sorted((t["package"], t["mode"]) for t in event["targets"]) == [("lodash", "optional"),
                                                                           ("minimist", "required")]


@pytest.mark.parametrize("locked", ["4.17.20, 5.0.0", "5.0.0, 4.17.20"])
def test_a_consolidation_in_a_batch_requires_its_pin(flow_repo, gh_alerts, locked):
    consolidated = {"bump": "major", "method": "override", "target_version": "5.0.1", "locked_versions": locked}
    run = npm_batch(flow_repo, gh_alerts, facts={"lodash": consolidated})
    write(run, {"package.json": manifest({"minimist": "1.2.8"})})
    refused = checked(flow_repo, run)
    assert (refused["status"], rows(refused)) == (
        "refused", [("lodash", "package-lock.json", False), ("minimist", "package-lock.json", True)])
    write(run, {"package.json": manifest({"lodash": "5.0.1", "minimist": "1.2.8"})})
    assert checked(flow_repo, run)["ok"] is True
    assert sorted((t["package"], t["mode"]) for t in flow_repo.events(run, "pin_checked")[-1]["targets"]) == [
        ("lodash", "required"), ("minimist", "required")]


def test_one_missing_pin_refuses_the_step(flow_repo, gh_alerts):
    run = npm_batch(flow_repo, gh_alerts)
    fixed = lock("lodash", "minimist", fixed=True)
    flow_repo.script({vl.PATCH: [patch_act({"package-lock.json": fixed, "package.json": manifest(
        {"lodash": "4.17.21"})}, "one pin"), patch_act({"package.json": manifest(BOTH)}, "both")]})
    assert vl._build(flow_repo, run) == "done"
    first, second = flow_repo.events(run, "pin_checked")
    assert (first["ok"], first["status"], second["ok"]) == (False, "refused", True)
    assert first["reason"].startswith("minimist") and "resolutions has no entry for 'minimist'" in first["reason"]
    assert rows(first) == [("lodash", "package-lock.json", True), ("minimist", "package-lock.json", False)]
    assert "resolutions has no entry for 'minimist'" in vl._patch_calls(flow_repo)[1]["argv"][-1]


def test_a_third_package_is_still_refused():
    rule = PinRule("lodash", "4.17.21", "4.17.21", REQUIRED)
    base = manifest()
    assert check(rule, manifest(BOTH), base).status == REFUSED
    assert check(rule, manifest(BOTH), base, also=("minimist",)).status == OK
    verdict = check(rule, manifest({**BOTH, "left-pad": "1.3.0"}), base, also=("minimist",))
    assert verdict.status == REFUSED and "left-pad" in verdict.reason


@pytest.mark.parametrize("key", ["**/minimist", "minimist@^1", "minimist@>=1 <2", "minimist@npm:1.2.8",
                                 "**/@scope/name@^1"])
def test_a_key_naming_one_other_target_is_allowed(key):
    rule = PinRule("lodash", "4.17.21", "4.17.21", REQUIRED)
    head = manifest({"lodash": "4.17.21", key: "1.2.8"})
    assert check(rule, head, manifest(), also=("minimist", "@scope/name")).status == OK


@pytest.mark.parametrize("fields", [
    {"resolutions": {"lodash": "4.17.21", "lodash/minimist": "1.2.8"}},
    {"resolutions": {"lodash": "4.17.21", "parent-lib>minimist": "1.2.8"}},
    {"resolutions": {"lodash": "4.17.21", "@scope/parent/minimist": "1.2.8"}},
    {"resolutions": {"lodash": "4.17.21", "minimist@file:../left-pad": "1.2.8"}},
    {"resolutions": {"lodash": "4.17.21"}, "overrides": {"parent-lib": {"minimist": "1.2.8"}}},
    {"resolutions": {"lodash": "4.17.21"}, "overrides": {"parent-lib": {"minimist": {".": "1.2.8"}}}},
])
def test_a_key_naming_two_packages_is_still_refused(fields):
    rule = PinRule("lodash", "4.17.21", "4.17.21", REQUIRED)
    assert check(rule, text({**MANIFEST, **fields}), manifest(), also=("minimist",)).status == REFUSED


def test_two_folders_are_checked_apart(flow_repo, gh_alerts):
    run = npm_batch(flow_repo, gh_alerts, {"lodash": "web", "minimist": "api"})
    write(run, {"web/package.json": manifest(BOTH)})  # minimist's pin is in the wrong folder
    event = checked(flow_repo, run)
    assert rows(event) == [("lodash", "web/package-lock.json", False), ("minimist", "api/package-lock.json", False)]
    by = {t["package"]: t["reason"] for t in event["targets"]}
    assert "another package" in by["lodash"]  # `also` does not reach into api/'s targets
    assert "no entry for 'minimist'" in by["minimist"]
    write(run, {"web/package.json": manifest({"lodash": "4.17.21"}),
                "api/package.json": manifest({"minimist": "1.2.8"})})
    assert checked(flow_repo, run)["ok"] is True


def workspace(**overrides: str) -> str:
    return "overrides:\n" + "".join(f"  {name}: {version}\n" for name, version in overrides.items())


def test_each_folder_has_its_own_workspace_row(flow_repo, gh_alerts):
    files = {"web/pnpm-workspace.yaml": workspace(lodash="4.17.20"),
             "api/pnpm-workspace.yaml": workspace(minimist="1.2.5")}
    run = npm_batch(flow_repo, gh_alerts, {"lodash": "web", "minimist": "api"}, extra_files=files)
    write(run, {"web/package.json": manifest({"lodash": "4.17.21"}),
                "web/pnpm-workspace.yaml": workspace(lodash="4.17.21"),
                "api/package.json": manifest({"minimist": "1.2.8"})})  # api's workspace file is not raised
    refused = checked(flow_repo, run)
    assert [(r["folder"], r["status"]) for r in refused["workspace"]] == [("web", "ok"), ("api", "refused")]
    assert (refused["ok"], refused["status"]) == (False, "refused") and refused["reason"].startswith("api: ")
    assert [t["ok"] for t in refused["targets"]] == [True, True]  # the pins themselves pass
    write(run, {"api/pnpm-workspace.yaml": workspace(minimist="1.2.8")})
    event = checked(flow_repo, run)
    assert event["ok"] is True
    assert pin_lane.pr_lines(flow_repo.cfg, run, event["tree"])[-1] == (
        "Workspace pins: `resolutions` holds all 1 override of `web/pnpm-workspace.yaml`; "
        "`resolutions` holds all 1 override of `api/pnpm-workspace.yaml`")


def test_a_direct_target_beside_a_pinned_one_can_raise_its_workspace_override(flow_repo, gh_alerts):
    """The folder check wants the direct target in both files, so the pin check must not call it another package's."""
    listed = {"devDependencies": {"minimist": "^1.2.0"}}
    run = npm_batch(flow_repo, gh_alerts, fields=listed,
                    extra_files={"pnpm-workspace.yaml": workspace(minimist="1.2.5")})
    write(run, {"package.json": manifest(BOTH, **listed), "pnpm-workspace.yaml": workspace(minimist="1.2.8")})
    event = checked(flow_repo, run)
    assert (event["ok"], rows(event)) == (True, [("lodash", "package-lock.json", True)])
    write(run, {"package.json": manifest({**BOTH, "minimist": "1.2.9"}, **listed),
                "pnpm-workspace.yaml": workspace(minimist="1.2.9")})  # not the target: still another package's
    assert checked(flow_repo, run)["targets"][0]["ok"] is False


@pytest.mark.parametrize("how", ["skipped", "dropped"])
def test_a_dropped_or_skipped_target_needs_no_pin(flow_repo, gh_alerts, how):
    run = npm_batch(flow_repo, gh_alerts, skip=("minimist",) if how == "skipped" else ())
    if how == "dropped":
        run.emit("expectation_checked", key="build/advisory_red", expect=ADVISORY_PRESENT, ok=True, matched=[GHSA])
    write(run, {"package.json": manifest({"lodash": "4.17.21"})})
    event = checked(flow_repo, run)
    assert event["ok"] is True and rows(event) == [("lodash", "package-lock.json", True)]
    write(run, {"package.json": manifest(BOTH)})  # it has no rule now, so its entry is another package's
    assert checked(flow_repo, run)["status"] == "refused"


def test_a_pip_target_beside_an_npm_one(flow_repo, gh_alerts):
    pip = alert(51, "pip", "requests", "requirements.txt", "GHSA-rrrr-2345-vwxj", "2.32.0")
    run = npm_batch(flow_repo, gh_alerts, {"lodash": ""}, extra_alerts=[pip],
                    extra_files={"requirements.txt": "requests==2.31.0\n"})
    write(run, {"package.json": manifest({"lodash": "4.17.21"})})
    event = checked(flow_repo, run)
    assert event["ok"] is True and rows(event) == [("lodash", "package-lock.json", True)]


def test_an_unreadable_alert_json_cannot_run(flow_repo, gh_alerts):
    run = npm_batch(flow_repo, gh_alerts)
    (run.dir / vuln.ALERT_JSON).write_text("{", encoding="utf-8")
    event = checked(flow_repo, run)
    assert (event["ok"], event["status"]) == (False, "cannot_run") and "alert.json" in event["reason"]
    assert pin_lane.current_rule(flow_repo.cfg, run) is None


def change(kind: str, name: str, version: str, *found: str) -> dict:
    return vl._change(kind, name, version, *[(g, "high") for g in found])


def test_review_needs_a_change_to_every_kept_package(flow_repo, gh_alerts, monkeypatch, tmp_path):
    run = batch_run(flow_repo, gh_alerts, {"vuln": {"dependency_review": True}})
    compare = tmp_path / "compare.json"
    monkeypatch.setenv("FAKE_GH_COMPARE", str(compare))

    def review(head: str, changes: list[dict]) -> tuple[str, str]:
        compare.write_text(json.dumps(changes), encoding="utf-8")
        return vuln.review_dependencies(flow_repo.cfg, run, worktree_of(run), "ship/ci", head * 40)

    requests = [change("added", "requests", "2.32.0")]
    verdict, summary = review("a", requests)
    assert verdict == "dependency_review_failed" and "no change to flask" in summary
    both = [*requests, change("added", "flask", "3.0.0")]
    assert review("b", both)[0] == "ok"
    assert len(vl._compare_calls(gh_alerts)) == 2  # one request a review, however many targets
    verdict, summary = review("c", [*both, change("added", "idna", "3.0", vl.IDNA_GHSA)])
    assert verdict == "new_advisory" and "adds 1 advisory" in summary
    [hit] = flow_repo.events(run, "dependency_reviewed")[-1]["advisories"]
    assert hit["package"] == "idna"
    run.emit("expectation_checked", key="build/advisory_red", expect=ADVISORY_PRESENT, ok=True, matched=[GHSA])
    assert review("d", requests)[0] == "ok"  # flask left the run
