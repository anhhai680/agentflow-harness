"""What `init` proposes for a repository's folders: `inputs`, every CI test job and the frozen installs."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from agentflow import backlog_file, config_validate, detect, detect_folders, init
from agentflow.ci_tools import Stated
from agentflow.config import load_config
from conftest import run_git

ALL = ("pnpm", "npm", "yarn", "uv")
PNPM = "node-pnpm"  # a starter with an audit probe, so the pack gets the vuln lane
ROOT_PACKAGE = json.dumps({"name": "toy", "private": True})


def repo_of(tmp_path: Path, files: dict[str, str]) -> Path:
    """A git repository on `main` with one commit holding `files`."""
    repo = tmp_path / "toy"
    repo.mkdir()
    run_git(repo, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
        run_git(repo, "config", key, value)
    for name, text in {"README.md": "toy\n", **files}.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "c")
    return repo


def workflow(*steps: dict, jobs: dict | None = None) -> dict[str, str]:
    """A workflow file: one job `test` of `steps`, or the given `jobs`."""
    jobs = jobs or {"test": {"runs-on": "ubuntu-latest", "steps": list(steps)}}
    return {".github/workflows/ci.yml": yaml.safe_dump({"name": "CI", "on": "push", "jobs": jobs}, sort_keys=False)}


def web_step(run: str = "pnpm test", name: str = "Tests") -> dict:
    return {"name": name, "run": run, "working-directory": "web"}


def web_files(package: dict | None = None, lock: str = "pnpm-lock.yaml") -> dict[str, str]:
    return {"web/package.json": json.dumps(package or {}), f"web/{lock}": "lockfileVersion: '9.0'\n"}


def web_gate(found: detect.Detected) -> dict:
    return next(gate for gate in found.gates.values() if gate.get("cwd") == "web")


def pack_of(found: detect.Detected, *, base: dict | None = None, **options) -> dict:
    return init.pack_data(found, base=base or init.base_of(found.starter), **options)


def input_notes(found: detect.Detected) -> list[str]:
    return [note for note in found.notes if "`inputs`" in note]


# --- inputs ---------------------------------------------------------------------------------------------------------

def test_a_subfolder_with_its_own_lockfile_gets_inputs(tmp_path):
    found = detect.detect(repo_of(tmp_path, {**web_files(), **workflow(web_step())}))
    assert web_gate(found)["inputs"] == ["web/**"]
    assert input_notes(found) == []
    text = init.render_pack(found, base=init.base_of(found.starter))
    assert yaml.safe_load(text)["gates_confirmed"] is False
    comments = " ".join(line.lstrip("# ") for line in text.splitlines() if line.startswith("#"))
    assert "check each `inputs` before `gates_confirmed: true`" in comments


@pytest.mark.parametrize("above", [
    {"package.json": json.dumps({"workspaces": ["web"]})},
    {"pnpm-workspace.yaml": "packages:\n  - web\n"},
    {"pyproject.toml": "[tool.uv.workspace]\nmembers = ['web']\n"},
    {"go.work": "go 1.22\n\nuse ./web\n"},
], ids=["workspaces", "pnpm", "uv", "go"])
def test_a_workspace_member_only_gets_a_note(tmp_path, above):
    found = detect.detect(repo_of(tmp_path, {**above, **web_files(), **workflow(web_step())}))
    assert "inputs" not in web_gate(found)
    [note] = input_notes(found)
    assert next(iter(above)) in note


def test_a_subfolder_with_no_lockfile_only_gets_a_note(tmp_path):
    files = {"web/package.json": "{}", **workflow(web_step())}
    found = detect.detect(repo_of(tmp_path, files))
    assert "inputs" not in web_gate(found)
    assert len(input_notes(found)) == 1


def test_a_root_gate_gets_neither_inputs_nor_a_note(tmp_path):
    files = {"package.json": ROOT_PACKAGE, "pnpm-lock.yaml": "", **workflow({"name": "Tests", "run": "pnpm test"})}
    found = detect.detect(repo_of(tmp_path, files))
    assert all("inputs" not in gate for gate in found.gates.values())
    assert input_notes(found) == []


def test_a_folder_a_glob_could_read_another_way_gets_no_inputs():
    gates = {"tests": {"run": "pnpm test", "cwd": "apps/[id]"}}
    inputs, notes = detect_folders.own_inputs(gates, ["apps/[id]/pnpm-lock.yaml"], {}.get)
    assert inputs == {}
    assert len(notes) == 1


# --- every CI test job ----------------------------------------------------------------------------------------------

def _job(name: str, *runs: str) -> dict:
    return {"name": name, "runs-on": "ubuntu-latest", "steps": [{"name": run, "run": run} for run in runs]}


def test_every_ci_test_job_is_listed(tmp_path):
    jobs = {"style": _job("style", "flake8"), "unit": _job("unit", "pytest tests/unit", "pytest tests/more"),
            "e2e": _job("e2e", "pytest tests/e2e"), "bad": _job("bad # name", "pytest tests/bad")}
    found = detect.detect(repo_of(tmp_path, workflow(jobs=jobs)))
    assert found.ci_test_jobs == ("unit", "e2e", "bad # name")
    text = init.render_pack(found, base=init.base_of(found.starter))
    assert '#   ci_checks: ["unit", "e2e"]\n' in text
    assert init.CI_NAME_NOTE in init._checked(found)[3]


def test_at_most_ten_ci_test_jobs_are_listed():
    verify = [f"tests_{n}" for n in range(12)]
    gates = {name: {"run": "pytest"} for name in verify}
    jobs = {name: f"job {n}" for n, name in enumerate(verify)}
    assert detect_folders.ci_test_jobs(verify, gates, jobs) == tuple(f"job {n}" for n in range(10))


def test_a_fast_check_or_a_gate_with_no_job_names_no_ci_test_job():
    gates = {"lint": {"run": "ruff check ."}, "tests": {"run": "pytest"}, "other": {"run": "pytest other"}}
    jobs = {"lint": "Lint job", "tests": None, "other": "Other"}
    assert detect_folders.ci_test_jobs(["lint", "tests", "other"], gates, jobs) == ("Other",)


# --- the frozen installs --------------------------------------------------------------------------------------------

def test_the_frozen_install_is_proposed(tmp_path, monkeypatch):
    monkeypatch.setattr(detect_folders, "TESTED", ALL)
    files = {**web_files({"packageManager": "pnpm@10.4.1"}), **workflow(web_step())}
    pack = pack_of(detect.detect(repo_of(tmp_path, files), PNPM))
    assert pack["gates"]["web_lockfile"] == {
        "run": "npx --yes pnpm@10.4.1 install --frozen-lockfile --lockfile-only --ignore-scripts", "cwd": "web",
        "inputs": ["web/package.json", "web/pnpm-lock.yaml", "web/pnpm-workspace.yaml"]}
    assert pack["gate_sets"]["lockfiles"] == ["web_lockfile"]
    assert all("web_lockfile" not in pack["gate_sets"].get(name, []) for name in ("setup", "build", "verify"))


def test_the_version_ci_states_is_used(tmp_path):
    setup = {"uses": "pnpm/action-setup@v4", "with": {"version": 10}}
    pack = pack_of(detect.detect(repo_of(tmp_path, {**web_files(), **workflow(setup, web_step())}), PNPM))
    assert pack["gates"]["web_lockfile"]["run"].startswith("npx --yes pnpm@10 install ")


def test_each_manager_gets_its_command_and_inputs():
    files = {"package.json": json.dumps({"packageManager": "npm@11.2.0"}), "api/pyproject.toml": "[project]\n"}
    found = detect_folders.lockfiles(["package-lock.json", "api/uv.lock"])
    gates, notes = detect_folders.frozen_gates(found, [], set(), files.get)
    assert notes == []
    assert gates == {
        "api_lockfile": {"run": "uv lock --check", "cwd": "api", "inputs": ["api/pyproject.toml", "api/uv.lock"]},
        "root_lockfile": {"run": "npx --yes npm@11.2.0 ci --dry-run --ignore-scripts",
                          "inputs": ["package.json", "package-lock.json"]}}


@pytest.mark.parametrize("lock,manifest,members,extra", [
    ("package-lock.json", "package.json", {"package.json": json.dumps(
        {"packageManager": "npm@11.2.0", "workspaces": ["packages/*"]})}, "**/package.json"),
    ("pnpm-lock.yaml", "package.json", {"package.json": json.dumps({"packageManager": "pnpm@10.4.1"}),
                                        "pnpm-workspace.yaml": "packages: ['packages/*']\n"}, "**/package.json"),
    ("uv.lock", "pyproject.toml", {"pyproject.toml": "[tool.uv.workspace]\nmembers = ['packages/*']\n"},
     "**/pyproject.toml"),
])
def test_a_workspace_root_also_reads_its_members_manifests(lock, manifest, members, extra):
    gates, _ = detect_folders.frozen_gates(detect_folders.lockfiles([lock]), [], set(), members.get)
    inputs = gates["root_lockfile"]["inputs"]
    assert extra in inputs and manifest not in inputs and lock in inputs


def test_a_taken_gate_name_gets_a_number():
    found = detect_folders.lockfiles(["apps/web-ui/uv.lock"])
    gates, _ = detect_folders.frozen_gates(found, [], {"apps_web_ui_lockfile"}, {}.get)
    assert list(gates) == ["apps_web_ui_lockfile_2"]


@pytest.mark.parametrize("folder", ["@scope", "-x", "a b", "we;b", "w*", "{web}", "web/$HOME"])
def test_a_folder_read_in_another_way_gets_a_note_and_no_gate(folder):
    gates, notes = detect_folders.frozen_gates(detect_folders.lockfiles([f"{folder}/uv.lock"]), [], set(), {}.get)
    assert gates == {}
    assert len(notes) == 1


@pytest.mark.parametrize("version", ["10.4.1; rm -rf /", "10.x", "^10", "latest", "10.4.1\n", None])
@pytest.mark.parametrize("manager,lock", [("pnpm", "pnpm-lock.yaml"), ("npm", "package-lock.json")])
def test_a_version_that_is_not_plain_never_reaches_a_command(manager, lock, version):
    package = {} if version is None else {"packageManager": f"{manager}@{version}"}
    read = {"package.json": json.dumps(package)}.get
    stated = [] if version is None else [Stated("pnpm", version, "ci.yml")]
    gates, notes = detect_folders.frozen_gates(detect_folders.lockfiles([lock]), stated, set(), read)
    assert gates == {}
    assert len(notes) == 1


@pytest.mark.parametrize("package,proposed", [
    ({"packageManager": "yarn@4.1.0+sha224.abc"}, True), ({"packageManager": "yarn@1.22.0"}, False),
    ({"packageManager": "yarn@" + "9" * 5000}, True), ({"packageManager": "yarn@berry"}, False), ({}, False)])
def test_yarn_needs_a_stated_yarn_2(monkeypatch, package, proposed):
    monkeypatch.setattr(detect_folders, "TESTED", ALL)
    read = {"package.json": json.dumps(package)}.get
    gates, notes = detect_folders.frozen_gates(detect_folders.lockfiles(["yarn.lock"]), [], set(), read)
    if proposed:
        assert gates == {"root_lockfile": {"run": "yarn install --immutable --mode=skip-build",
                                           "inputs": ["package.json", "yarn.lock", ".yarnrc.yml"]}}
        assert notes == []
    else:
        assert gates == {}
        assert len(notes) == 1


def test_no_proposal(tmp_path):
    assert detect_folders.TESTED == ("pnpm", "npm", "uv")  # Yarn writes to the work tree: see the hand check
    files = {**web_files({"packageManager": "yarn@4.1.0"}, "yarn.lock"), **workflow(web_step("yarn test"))}
    found = detect.detect(repo_of(tmp_path, files))
    assert found.lockfile_gates == {}
    assert len([note for note in found.notes if "web/yarn.lock" in note]) == 1


def test_no_frozen_install_without_the_vuln_lane(tmp_path):
    files = {**web_files({"packageManager": "pnpm@10.4.1"}), **workflow(web_step())}
    found = detect.detect(repo_of(tmp_path, files), PNPM)
    base = init.base_of(found.starter)
    assert "web_lockfile" in pack_of(found)["gates"]
    packs = [pack_of(found, azure_repos=True),
             pack_of(found, base={**base, "lanes": ["feature", "bug"]}),
             pack_of(found, base={**base, "vuln": {**base["vuln"], "probe": ""}})]
    for pack in packs:
        assert "web_lockfile" not in pack.get("gates", {})
        assert "lockfiles" not in pack.get("gate_sets", {})


def test_the_written_pack_validates(tmp_path):
    files = {**web_files({"packageManager": "pnpm@10.4.1"}), **workflow(web_step()),
             "backlog.yml": backlog_file.render([])}  # as `init` writes beside the pack
    repo = repo_of(tmp_path, files)
    found = detect.detect(repo, PNPM)
    path = repo / ".agentflow" / "config.yaml"
    path.parent.mkdir()
    path.write_text(init.render_pack(found, base=init.base_of(found.starter)), encoding="utf-8")
    cfg = load_config(path)
    assert cfg.gate_sets["lockfiles"] == ["web_lockfile"]
    assert [i.message for i in config_validate.validate(cfg, repo) if i.level == "error"] == []
