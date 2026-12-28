"""`doctor_ci`: this machine and the pack compared with CI. The tools are fake shell scripts on PATH."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentflow import detect, doctor, doctor_ci
from agentflow.gate_config import Gate

WF = ".github/workflows/ci.yml"


def _script(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def bins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The only folder on PATH besides git's and the system's, so no real node or pnpm is found first."""
    folder = tmp_path / "bins"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    _script(folder / "node", "echo v20.11.0\n")
    return folder


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "--allow-empty", "-m", "x"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return repo


def _cfg(gates: dict[str, Gate] | None = None, sets: dict[str, list[str]] | None = None, lanes: tuple[str, ...] = (),
         forge: str = "github"):
    gates = gates or {}
    return SimpleNamespace(gates=gates, gate_sets=sets if sets is not None else {"verify": list(gates)},
                           lanes=list(lanes), vuln=SimpleNamespace(probe=None), hosts=SimpleNamespace(forge=forge))


def _gate(run: str, cwd: str | None = None, inputs: tuple[str, ...] = ()) -> Gate:
    return Gate(name="g", run=run, cwd=cwd, inputs=list(inputs))


def _workflow(steps: str) -> str:
    return f"on: push\njobs:\n  t:\n    runs-on: x\n    steps:\n{steps}"


def _setup(uses: str, with_: str) -> str:
    return _workflow(f"      - uses: {uses}\n        with: {{{with_}}}\n")


NODE_22 = _setup("actions/setup-node@v4", "node-version: 22")


def _versions(cfg, repo: Path) -> list:
    return [c for c in doctor_ci.checks(cfg, repo) if c.name.startswith("version:")]


def test_a_version_that_differs_warns(tmp_path, bins):
    rows = _versions(_cfg({"test": _gate("npm test")}), _repo(tmp_path, {WF: NODE_22}))
    assert [(r.name, r.status, r.detail) for r in rows] == [
        ("version:node", "warn", f"node 20.11.0 here, CI uses 22 ({WF})")]


def test_a_matching_version_and_an_unused_tool_give_no_row(tmp_path, bins):
    repo = _repo(tmp_path, {WF: _setup("actions/setup-node@v4", "node-version: 20")})
    assert _versions(_cfg({"test": _gate("npm test")}), repo) == []
    other = _repo(tmp_path / "b", {WF: NODE_22}) if (tmp_path / "b").mkdir() is None else None
    assert _versions(_cfg({"test": _gate("make test")}), other) == []
    assert _versions(_cfg({"test": _gate("npm test")}, sets={"verify": []}), other) == []


def test_a_gate_written_as_a_shell_script_counts_its_tools(tmp_path, bins):
    cfg = _cfg({"test": _gate("bash -e -c 'export CI=true\nnpm test'")})
    assert [r.name for r in _versions(cfg, _repo(tmp_path, {WF: NODE_22}))] == ["version:node"]


@pytest.mark.parametrize("run, package", [
    ("pnpm test", '{"packageManager": "pnpm@10.1.0"}'), ("npx pnpm@10 test", "{}")])
def test_a_pinned_manager_is_not_compared(tmp_path, bins, run, package):
    _script(bins / "pnpm", "echo 8.0.0\n")
    repo = _repo(tmp_path, {WF: _setup("pnpm/action-setup@v4", "version: 9"), "package.json": package})
    assert _versions(_cfg({"test": _gate(run)}), repo) == []


def test_an_unpinned_manager_is_compared(tmp_path, bins):
    _script(bins / "pnpm", "echo 8.0.0\n")
    repo = _repo(tmp_path, {WF: _setup("pnpm/action-setup@v4", "version: 9"), "web/package.json": "{}"})
    assert [r.detail for r in _versions(_cfg({"test": _gate("pnpm test", "web")}), repo)] == [
        f"pnpm 8.0.0 here, CI uses 9 ({WF})"]


@pytest.mark.parametrize("cwd", ["/web", "//web", "/"])
def test_an_absolute_gate_folder_gives_no_manager_row(tmp_path, bins, cwd):
    _script(bins / "pnpm", "echo 8.0.0\n")
    repo = _repo(tmp_path, {WF: _setup("pnpm/action-setup@v4", "version: 9")})
    assert _versions(_cfg({"test": _gate("pnpm test", cwd)}), repo) == []


@pytest.mark.parametrize("bad", ["x: !!int ''\n", "x: !!float ''\n", "x: !!int '-'\n", "x: !!bool 'maybe'\n",
                                 "x: !!timestamp 'x'\n"])
def test_a_file_that_cannot_be_parsed_keeps_the_other_rows(tmp_path, bins, bad):
    workflow = NODE_22 + _run_step("lint", "npm run lint")
    repo = _repo(tmp_path, {".github/workflows/bad.yml": bad, "azure-pipelines.yml": bad, WF: workflow})
    rows = doctor_ci.checks(_cfg({"test": _gate("npm test")}), repo)
    assert [r.name for r in rows] == ["version:node", "ci checks"]


@pytest.mark.parametrize("uses, with_, run, tool, output", [
    ("actions/setup-python@v5", "python-version: '3.12'", "python3 -m pytest", "python3", "Python 3.11.2"),
    ("actions/setup-go@v5", "go-version: '1.22'", "go test ./...", "go", "go version go1.21.0 darwin/arm64"),
    ("astral-sh/setup-uv@v3", "version: '0.5.1'", "uvx ruff check .", "uv", "uv 0.4.0 (abc 2024-01-01)")])
def test_the_other_tools(tmp_path, bins, uses, with_, run, tool, output):
    wanted = "version" if tool == "go" else "--version"
    _script(bins / tool, f'[ "$1" = {wanted} ] || exit 2\necho "{output}"\n')
    repo = _repo(tmp_path, {WF: _setup(uses, with_)})
    assert len(_versions(_cfg({"test": _gate(run)}), repo)) == 1


def test_the_tool_never_comes_from_the_repository(tmp_path, bins, monkeypatch):
    ran = tmp_path / "ran"
    repo = _repo(tmp_path, {WF: NODE_22})
    _script(repo / "tools" / "node", f"touch {ran}\necho v1.0.0\n")
    monkeypatch.setenv("PATH", f"{repo / 'tools'}{os.pathsep}{os.environ['PATH']}")
    assert _versions(_cfg({"test": _gate("npm test")}), repo) == []
    assert not ran.exists()


def test_a_link_into_the_repository_is_not_run(tmp_path, bins):
    ran = tmp_path / "ran"
    repo = _repo(tmp_path, {WF: NODE_22})
    target = _script(repo / "tools" / "node", f"touch {ran}\necho v1.0.0\n")
    (bins / "node").unlink()
    (bins / "node").symlink_to(target)
    assert _versions(_cfg({"test": _gate("npm test")}), repo) == []
    assert not ran.exists()


def test_the_tool_runs_in_an_empty_temporary_folder(tmp_path, bins):
    seen = tmp_path / "seen"
    _script(bins / "node", f'pwd -P > {seen}\nls -A >> {seen}\necho v20.0.0\n')
    repo = _repo(tmp_path, {WF: NODE_22})
    assert len(_versions(_cfg({"test": _gate("npm test")}), repo)) == 1
    lines = seen.read_text().splitlines()
    assert len(lines) == 1 and not Path(lines[0]).exists() and Path(lines[0]) != repo.resolve()


@pytest.mark.parametrize("body", ["echo v20.0.0\nexit 1\n", "echo hello there\n", "exec sleep 20\n"])
def test_a_tool_with_no_usable_version_gives_no_row(tmp_path, bins, monkeypatch, body):
    monkeypatch.setattr(doctor, "TIMEOUT_S", 1)
    _script(bins / "node", body)
    assert _versions(_cfg({"test": _gate("npm test")}), _repo(tmp_path, {WF: NODE_22})) == []


def _ci(cfg, repo: Path) -> list:
    return [c for c in doctor_ci.checks(cfg, repo) if c.name == "ci checks"]


def _run_step(name: str, run: str, folder: str = "") -> str:
    where = f"        working-directory: {folder}\n" if folder else ""
    return f"      - name: {name}\n        run: {run}\n{where}"


def test_ci_steps_with_no_gate_make_one_row(tmp_path):
    steps = (_run_step("lint", "npm run lint", "web") + _run_step("types", "npx tsc", "api")
             + _run_step("test", "npm test", "web") + _run_step("deploy", "./deploy.sh"))
    repo = _repo(tmp_path, {WF: _workflow(steps)})
    cfg = _cfg({"test": _gate("npm test", "web"), "lint": _gate("npm run lint", "api")})
    rows = _ci(cfg, repo)
    assert [(r.status, r.detail) for r in rows] == [
        ("warn", "CI runs these with no gate here: lint (web), types (api)")]


def test_format_and_build_steps_are_read_too(tmp_path):
    steps = _run_step("style", "npx prettier --check .") + _run_step("compile", "npm run build")
    repo = _repo(tmp_path, {WF: _workflow(steps)})
    assert _ci(_cfg(), repo)[0].detail == "CI runs these with no gate here: style, compile"
    covered = _cfg({"fmt": _gate("npx prettier --check ."), "build": _gate("npm run build")})
    assert _ci(covered, repo) == []


def test_a_step_of_two_kinds_needs_both(tmp_path):
    repo = _repo(tmp_path, {WF: _workflow(_run_step("style", "ruff format --check ."))})
    assert len(_ci(_cfg({"ruff": _gate("ruff check .")}), repo)) == 1
    assert _ci(_cfg({"ruff": _gate("ruff format --check .")}), repo) == []


def test_more_than_ten_steps_are_counted(tmp_path):
    steps = "".join(_run_step(f"test {n}", f"npm run test{n}") for n in range(12))
    detail = _ci(_cfg(), _repo(tmp_path, {WF: _workflow(steps)}))[0].detail
    assert detail.endswith("test_8, test_9 and 2 more") and "test_10" not in detail


def test_unnamed_steps_are_shown_by_their_command(tmp_path):
    steps = "".join(f"      - run: {run}\n" for run in ("npm run lint", "npm run build"))
    repo = _repo(tmp_path, {WF: _workflow(steps)})
    assert _ci(_cfg(), repo)[0].detail == "CI runs these with no gate here: `npm run lint`, `npm run build`"
    assert _ci(_cfg({"lint": _gate("npm run lint")}), repo)[0].detail == "CI runs these with no gate here: `npm run build`"


def test_steps_that_share_a_name_are_told_apart_and_counted(tmp_path):
    steps = "".join(_run_step("check", f"npm run test{n}:test", "web") for n in range(12))
    detail = _ci(_cfg(), _repo(tmp_path, {WF: _workflow(steps)}))[0].detail
    assert detail.startswith("CI runs these with no gate here: `npm run test0:test` (web), `npm run test1:test` (web), ")
    assert detail.endswith(" and 2 more")


def test_a_step_repeated_with_another_env_is_one_step(tmp_path):
    steps = "".join(f"      - run: npm test\n        env: {{MODE: {mode}}}\n" for mode in ("a", "b"))
    assert _ci(_cfg(), _repo(tmp_path, {WF: _workflow(steps)}))[0].detail == (
        "CI runs these with no gate here: `npm test`")


def test_an_unnamed_steps_command_is_shown_short_and_safe(tmp_path):
    steps = ('      - run: "npm test \\e[31m"\n        env: {TOKEN: hidden}\n'
             "      - run: |\n          npm run lint\n          echo " + "x" * 300 + "\n")
    detail = _ci(_cfg(), _repo(tmp_path, {WF: _workflow(steps)}))[0].detail
    assert "`npm test ?[31m`, `npm run lint echo xxx" in detail and detail.endswith("x...`")
    assert "hidden" not in detail and len(detail) < 160


def test_an_option_of_an_unnamed_step_names_no_kind(tmp_path):
    repo = _repo(tmp_path, {WF: _workflow("      - run: ruff --output-format=github check .\n")})
    assert _ci(_cfg({"ruff": _gate("ruff check .")}), repo) == []


def test_ci_steps_names_every_step_and_its_folder(tmp_path):
    steps = (_run_step("Build it", "npm run build", "web") + _run_step("test", "npm test")
             + "      - run: npm ci && npm run lint\n        env: {MODE: a}\n")
    found, source = detect.ci_steps(_repo(tmp_path, {WF: _workflow(steps)}))
    assert found == [("build_it", "npm run build", "web"), ("test", "npm test", ""), ("", "npm run lint", "")]
    assert source.read(WF) is not None


GL = {".gitlab-ci.yml": "web:\n  script: [npm run lint, npm test]\n"}


@pytest.mark.parametrize("forge", ["gitlab", "gitlab_enterprise"])
def test_a_gitlab_command_with_no_gate_warns(tmp_path, forge):
    repo = _repo(tmp_path, GL)
    assert [(r.status, r.detail) for r in _ci(_cfg(forge=forge), repo)] == [
        ("warn", "CI runs these with no gate here: `npm run lint`, `npm test`")]
    assert _ci(_cfg({"l": _gate("npm run lint"), "t": _gate("npm test")}, forge=forge), repo) == []


@pytest.mark.parametrize("forge", ["github", "github_enterprise", "azure_repos"])
def test_another_forge_does_not_read_the_gitlab_file(tmp_path, forge):
    assert _ci(_cfg(forge=forge), _repo(tmp_path, GL)) == []


def _locks(cfg, repo: Path) -> list:
    return [c for c in doctor_ci.checks(cfg, repo) if c.name.startswith("lockfile:")]


def test_a_lockfile_with_no_frozen_install_warns(tmp_path):
    repo = _repo(tmp_path, {"web/pnpm-lock.yaml": "x", "api/uv.lock": "x"})
    cfg = _cfg({"web_lockfile": _gate("pnpm i", "web", ("web/package.json", "web/pnpm-lock.yaml"))},
               sets={"lockfiles": ["web_lockfile"]}, lanes=("feature", "vuln"))
    assert [(c.name, c.status) for c in _locks(cfg, repo)] == [("lockfile:api/uv.lock", "warn")]
    cfg.lanes = ["feature"]
    assert _locks(cfg, repo) == []


def test_at_most_ten_lockfile_rows(tmp_path):
    repo = _repo(tmp_path, {f"p{n:02}/uv.lock": "x" for n in range(12)})
    assert len(_locks(_cfg(lanes=("vuln",)), repo)) == 10


def test_no_row_is_ever_a_failure(tmp_path, bins):
    repo = _repo(tmp_path, {WF: _workflow("      - uses: actions/setup-node@v4\n        with: {node-version: 22}\n"
                                          + _run_step("lint", "npm run lint")), "uv.lock": "x"})
    rows = doctor_ci.checks(_cfg({"test": _gate("npm test")}, lanes=("vuln",)), repo)
    assert [r.name for r in rows] == ["version:node", "ci checks", "lockfile:uv.lock"]
    assert {r.status for r in rows} == {"warn"}


def test_an_unreadable_repository_gives_nothing(tmp_path, bins):
    cfg = _cfg({"test": _gate("npm test")}, lanes=("vuln",))
    assert doctor_ci.checks(cfg, tmp_path / "absent") == []
    broken = tmp_path / "broken"
    (broken / ".git").mkdir(parents=True)
    assert doctor_ci.checks(cfg, broken) == []
