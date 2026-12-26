"""`ci_tools`: the tool versions CI states, and `detect_folders`: the lockfiles and the kinds of a CI step."""

from __future__ import annotations

import pytest

from agentflow.ci_tools import Stated, differs, plain, stated
from agentflow.detect_folders import Lockfile, kinds, lockfiles

WF = ".github/workflows/ci.yml"


def _wf(uses: str, with_: str = "") -> dict[str, str]:
    block = f"        with:\n          {with_}\n" if with_ else ""
    return {WF: f"on: push\njobs:\n  t:\n    runs-on: x\n    steps:\n      - uses: {uses}\n{block}"}


def _stated(workflows: dict[str, str], files: dict[str, str] | None = None) -> list[tuple[str, str]]:
    return [(s.tool, s.version) for s in stated(workflows, (files or {}).get)]


@pytest.mark.parametrize("value, version", [
    ("22", "22"), (22, "22"), ("v20.11.1", "20.11.1"), ("3.12.x", "3.12"), ("22.x", "22"), (">=20", None),
    ("latest", None), ("lts/*", None), ("${{ matrix.node }}", None), ("1.2.3.4", None), ("20-beta", None),
    (None, None), ([22], None), (3.1, None), (True, None)])
def test_plain(value, version):
    assert plain(value) == version


def test_only_the_stated_parts_are_compared():
    assert differs("22.4.1", [Stated("node", "22", "ci.yml")]) is None
    assert differs("22.4.1", [Stated("node", "20", "a.yml"), Stated("node", "22.4", "b.yml")]) is None
    assert differs("20.11", [Stated("node", "22", "ci.yml")]) == Stated("node", "22", "ci.yml")
    assert differs("2.10.0", [Stated("uv", "2.1", "ci.yml")]) is not None


@pytest.mark.parametrize("uses, key, tool", [
    ("actions/setup-node@v4", "node-version", "node"), ("actions/setup-python@v5", "python-version", "python"),
    ("actions/setup-go@v5", "go-version", "go"), ("astral-sh/setup-uv@v3", "version", "uv"),
    ("pnpm/action-setup@v4", "version", "pnpm")])
def test_a_version_input(uses, key, tool):
    assert stated(_wf(uses, f"{key}: '9.1'"), {}.get) == [Stated(tool, "9.1", WF)]


@pytest.mark.parametrize("uses, key, name, text, tool, version", [
    ("actions/setup-node@v4", "node-version-file", ".nvmrc", "v20.11.1\n", "node", "20.11.1"),
    ("actions/setup-node@v4", "node-version-file", "package.json", '{"volta": {"node": "22.1.0"}}', "node", "22.1.0"),
    ("actions/setup-node@v4", "node-version-file", ".tool-versions", "python 3.9\nnodejs 18.2.0\n", "node", "18.2.0"),
    ("actions/setup-python@v5", "python-version-file", ".python-version", "# pin\n3.12\n", "python", "3.12"),
    ("actions/setup-go@v5", "go-version-file", "go.mod", "module x\n\ngo 1.22\n", "go", "1.22"),
    ("actions/setup-go@v5", "go-version-file", "go.mod", "go 1.22\ntoolchain go1.23.4\n", "go", "1.23.4"),
    ("astral-sh/setup-uv@v3", "version-file", "uv.toml", 'required-version = "0.5.1"\n', "uv", "0.5.1"),
    ("astral-sh/setup-uv@v3", "version-file", "pyproject.toml", '[tool.uv]\nrequired-version = "0.5"\n', "uv",
     "0.5")])
def test_a_version_file(uses, key, name, text, tool, version):
    assert stated(_wf(uses, f"{key}: {name}"), {name: text}.get) == [Stated(tool, version, WF)]


@pytest.mark.parametrize("uses, key", [("actions/setup-python@v5", "python-version-file"),
                                       ("actions/setup-node@v4", "node-version-file"),
                                       ("actions/setup-go@v5", "go-version-file")])
def test_a_toml_version_file_states_only_uvs_version(uses, key):
    files = {"pyproject.toml": '[project]\nrequires-python = ">=3.12"\n[tool.uv]\nrequired-version = "0.5.1"\n'}
    assert _stated(_wf(uses, f"{key}: pyproject.toml"), files) == []


def test_pnpm_without_a_version_reads_package_manager():
    files = {"package.json": '{"packageManager": "pnpm@9.15.0+sha512.abc"}'}
    assert _stated(_wf("pnpm/action-setup@v4"), files) == [("pnpm", "9.15.0")]
    assert _stated(_wf("pnpm/action-setup@v4", "version: 10"), files) == [("pnpm", "10")]
    assert _stated(_wf("pnpm/action-setup@v4", "version: latest"), files) == []


def test_several_lines_state_several_versions():
    workflows = _wf("actions/setup-python@v5", 'python-version: "3.11\\n3.12"')
    assert _stated(workflows) == [("python", "3.11"), ("python", "3.12")]


def test_an_unquoted_float_gives_no_row():
    assert _stated(_wf("actions/setup-python@v5", "python-version: 3.10")) == []
    assert _stated(_wf("actions/setup-python@v5", "python-version: '3.10'")) == [("python", "3.10")]


@pytest.mark.parametrize("path", ["../.nvmrc", "a/../../.nvmrc", "/etc/.nvmrc", "~/.nvmrc"])
def test_a_version_file_outside_the_repository_is_not_read(path):
    asked: list[str] = []

    def read(name: str) -> str:
        asked.append(name)
        return "20"

    assert stated(_wf("actions/setup-node@v4", f"node-version-file: '{path}'"), read) == []
    assert asked == []


@pytest.mark.parametrize("text", [
    "jobs: [unclosed", "- a list", "jobs: 3", "jobs:\n  t: 4", "jobs:\n  t:\n    steps: 4", "[" * 5000,
    "jobs:\n  t:\n    steps:\n      - uses: 7\n      - uses: actions/setup-node@v4\n        with: 3\n",
    # a tag's constructor raises something other than a YAML error
    "x: !!int ''", "x: !!float ''", "x: !!int '-'", "x: !!bool 'maybe'", "x: !!timestamp 'x'"])
def test_broken_workflows_give_nothing(text):
    assert stated({WF: text}, {}.get) == []


def test_too_many_steps_are_not_read():
    steps = "      - uses: actions/setup-node@v4\n        with: {node-version: 20}\n" * 501
    assert stated({WF: f"jobs:\n  t:\n    steps:\n{steps}"}, {}.get) == []


@pytest.mark.parametrize("name, text", [("package.json", "{broken"), ("package.json", "[1]"), ("uv.toml", "= broken"),
                                        (".nvmrc", "lts/*\n"), (".nvmrc", "")])
def test_a_version_file_with_no_plain_version_gives_nothing(name, text):
    uses, key = ("astral-sh/setup-uv@v3", "version-file") if name == "uv.toml" else (
        "actions/setup-node@v4", "node-version-file")
    assert stated(_wf(uses, f"{key}: {name}"), {name: text}.get) == []


def test_lockfiles():
    paths = ["web/pnpm-lock.yaml", "package-lock.json", "a/b/yarn.lock", "api/uv.lock", "x/npm-shrinkwrap.json",
             "web/package.json", "node_modules/y/yarn.lock"]
    assert lockfiles(paths) == [
        Lockfile("a/b/yarn.lock", "a/b", "yarn"), Lockfile("api/uv.lock", "api", "uv"),
        Lockfile("package-lock.json", "", "npm"), Lockfile("web/pnpm-lock.yaml", "web", "pnpm"),
        Lockfile("x/npm-shrinkwrap.json", "x", "npm")]


@pytest.mark.parametrize("name, run, found", [
    ("tests", "npm test", {"test"}), ("lint", "npm run lint", {"lint"}), ("ruff_2", "x", {"lint"}),
    ("types", "npx tsc --noEmit", {"types"}), ("type_check", "x", {"types"}), ("fmt", "x", {"format"}),
    ("style", "npx prettier --check .", {"format"}), ("style", "ruff format --check .", {"lint", "format"}),
    ("compile", "npm run build", {"build"}), ("both", "npm run lint && npm test", {"lint", "test"}),
    ("deploy", "bash -e -c 'export CI=true\nexport NODE_ENV=test\n./deploy.sh'", set()), ("check", "make check", set())])
def test_kinds(name, run, found):
    assert kinds(name, run) == found
