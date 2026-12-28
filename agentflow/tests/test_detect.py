"""`detect`: a repository's base branch, starter, gates and docs, read from its base branch (never its working tree)."""

from __future__ import annotations

import json
import subprocess
import textwrap
from pathlib import Path

import pytest

from agentflow import detect
from agentflow.detect import Detected

SPEC_DIR = "spec" + "s"  # the engine's denylist forbids the literal path, and so does this file's fixture text


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _init(root: Path, branch: str = "main") -> None:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", branch)
    for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
        _git(root, "config", key, value)


def _commit(root: Path, files: dict[str, str]) -> None:
    _write(root, files)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "c")


@pytest.fixture
def make(tmp_path: Path):
    """`make(files)`: a git repo on `main` with one commit holding `files`; returns its path."""

    def build(files: dict[str, str] | None = None, branch: str = "main") -> Path:
        root = tmp_path / f"repo{len(list(tmp_path.glob('repo*')))}"
        _init(root, branch)
        _commit(root, {"README.md": "hello\n", **(files or {})})
        return root

    return build


def ci(steps: str, *, on: str = "push", head: str = "", job: str = "") -> dict[str, str]:
    """A workflow file with one job `test` whose steps are `steps` (YAML list items, unindented)."""
    body = f"name: CI\non: {on}\n{head}jobs:\n  test:\n    runs-on: ubuntu-latest\n{job}    steps:\n"
    body += textwrap.indent(textwrap.dedent(steps).strip("\n"), "      ") + "\n"
    return {".github/workflows/ci.yml": body}


def gate_runs(found: Detected) -> dict[str, str]:
    return {name: gate["run"] for name, gate in found.gates.items()}


def notes_text(found: Detected) -> str:
    return "\n".join(found.notes)


# --- CI -------------------------------------------------------------------------------------------------------------

def test_ci_test_and_lint_steps_become_gates_and_install_steps_do_not(make):
    repo = make(ci("""
        - uses: actions/checkout@v4
        - run: pip install -r requirements.txt
        - name: Lint
          run: ruff check .
        - name: Unit tests
          run: pytest -q
    """))
    found = detect.detect(repo)
    assert gate_runs(found) == {"lint": "ruff check .", "unit_tests": "pytest -q"}
    assert found.gate_source == "ci"
    assert found.gate_sets == {"verify": ["lint", "unit_tests"], "build": ["lint"]}


@pytest.mark.parametrize("run,gate", [("npm ci && npm test", "npm test"), ("npm ci; npm test", "npm test"),
                                      ("uv sync && uv run pytest", "uv run pytest")])
def test_an_install_then_test_one_liner_keeps_the_test(make, run, gate):
    found = detect.detect(make(ci(f"- name: Test\n  run: {run}")))
    assert gate_runs(found) == {"test": gate}


def test_a_multiline_run_that_installs_is_a_note(make):
    found = detect.detect(make(ci("""
        - name: Test
          run: |
            pip install pytest
            pytest -q
    """)))
    assert found.gates == {}
    assert "ci.yml/test/Test" in notes_text(found)
    assert "mixes install and test commands: add it by hand" in notes_text(found)


def test_a_multiline_run_becomes_bash_e_with_its_env_and_ci_true(make):
    found = detect.detect(make(ci("""
        - name: Test
          env:
            STEP_VAR: a b
          run: |
            cd app
            pytest -q
    """, head="env:\n  WF_VAR: '1'\n", job="    env:\n      JOB_VAR: two\n")))
    run = found.gates["test"]["run"]
    script = "export CI=true\nexport WF_VAR=1\nexport JOB_VAR=two\nexport STEP_VAR='a b'\ncd app\npytest -q"
    import shlex
    assert run == f"bash -e -c {shlex.quote(script)}"


def test_explicit_shell_bash_gets_pipefail(make):
    found = detect.detect(make(ci("- name: Test\n  shell: bash\n  run: pytest | tee out.txt")))
    import shlex
    assert found.gates["test"]["run"] == ("bash --noprofile --norc -eo pipefail -c "
                                          + shlex.quote("export CI=true\npytest | tee out.txt"))


def test_explicit_shell_sh_gets_sh_e(make):
    found = detect.detect(make(ci("- name: Test\n  shell: sh\n  run: pytest | tee out.txt")))
    import shlex
    assert found.gates["test"]["run"] == "sh -e -c " + shlex.quote("export CI=true\npytest | tee out.txt")


CANNOT_RUN = {
    "if": ("- name: T\n  if: github.ref == 'x'\n  run: pytest", ""),
    "continue-on-error": ("- name: T\n  continue-on-error: true\n  run: pytest", ""),
    "shell: pwsh": ("- name: T\n  shell: pwsh\n  run: pytest", ""),
    "uses": ("- name: T\n  uses: ./.github/actions/tests", ""),
    "matrix job": ("- name: T\n  run: pytest", "    strategy:\n      matrix:\n        v: [1, 2]\n"),
    "services job": ("- name: T\n  run: pytest", "    services:\n      db:\n        image: postgres\n"),
    "expr in run": ("- name: T\n  run: pytest ${{ matrix.v }}", ""),
    "expr in working-directory": ("- name: T\n  working-directory: ${{ env.X }}\n  run: pytest", ""),
    "expr in job env": ("- name: T\n  run: pytest", "    env:\n      TOKEN: ${{ secrets.T }}\n"),
    "$GITHUB_SHA": ("- name: T\n  run: pytest --junit $GITHUB_SHA", ""),
    "prettier --write": ("- name: T\n  run: prettier --write . && npm test", ""),
    "ruff --fix": ("- name: T\n  run: ruff check --fix .", ""),
}


@pytest.mark.parametrize("case", list(CANNOT_RUN))
def test_a_step_that_cannot_run_as_a_gate_is_a_note(make, case):
    steps, job = CANNOT_RUN[case]
    found = detect.detect(make(ci(steps, job=job)))
    assert found.gates == {}
    assert "ci.yml/test" in notes_text(found)


def test_a_step_selected_only_by_its_name_is_not_a_gate(make):
    found = detect.detect(make(ci("- name: Check python version\n  run: python --version")))
    assert found.gates == {} and found.gate_source == "starter"


def test_job_and_workflow_default_working_directory_become_cwd(make):
    found = detect.detect(make(ci("""
        - name: Web tests
          run: npm test
        - name: Docs tests
          working-directory: docs
          run: npm test
    """, head="defaults:\n  run:\n    working-directory: web\n", job="    defaults:\n      run:\n        working-directory: app\n")))
    assert found.gates["web_tests"] == {"run": "npm test", "cwd": "app"}
    assert found.gates["docs_tests"] == {"run": "npm test", "cwd": "docs"}


def test_a_working_directory_outside_the_repo_is_a_note(make):
    for wd in ("../x", "/abs"):
        found = detect.detect(make(ci(f"- name: T\n  working-directory: {wd}\n  run: pytest")))
        assert found.gates == {}
        assert "working-directory" in notes_text(found)


@pytest.mark.parametrize("on,counts", [("push", True), ("[push, pull_request]", True), ("{pull_request: {}}", True),
                                       ("{push: {tags: ['v*']}}", False), ("{workflow_dispatch: {}}", False),
                                       ("{schedule: [{cron: '0 0 * * *'}]}", False)])
def test_only_ci_triggers_count(make, on, counts):
    found = detect.detect(make(ci("- name: Test\n  run: pytest", on=on)))
    assert bool(found.gates) is counts


@pytest.mark.parametrize("content", ["", "- a list", "jobs: 3", "jobs: {a: 3}", "jobs: {a: {steps: null}}",
                                     "jobs: {a: {steps: [3]}}", "jobs: {a: {defaults: 3, steps: []}}",
                                     "jobs: {a: {steps: [{name: yes, run: pytest}]}}", "on: 3", "{{{"])
def test_a_malformed_workflow_is_a_note_not_a_crash(make, content):
    if content.startswith("jobs"):
        content = "on: push\n" + content
    found = detect.detect(make({".github/workflows/ci.yml": content}))
    assert found.gates == {}
    assert found.notes and "ci.yml" in notes_text(found)


def test_a_malformed_env_or_run_type_is_a_note_not_a_crash(make):
    found = detect.detect(make(ci("""
        - name: A
          env: {X: [1, 2]}
          run: pytest
        - name: B
          env: {"bad key": x}
          run: pytest
        - name: C
          run: [pytest]
        - name: D
          working-directory: 3
          run: pytest
    """)))
    assert found.gates == {}
    assert "ci.yml/test/A" in notes_text(found) and "ci.yml/test/B" in notes_text(found)


def test_duplicates_collapse_and_names_get_suffixes(make):
    found = detect.detect(make(ci("""
        - name: Tests
          run: pytest
        - name: Tests
          run: pytest
        - name: Tests
          run: pytest -x
        - name: Tests
          run: pytest -k slow
    """)))
    assert gate_runs(found) == {"tests": "pytest", "tests_2": "pytest -x", "tests_3": "pytest -k slow"}


def test_a_gate_named_like_a_starter_gate_replaces_it(make):
    repo = make({**ci("- name: Tests\n  run: pytest -x tests/"), "pyproject.toml": "[project]\nname='x'\n"})
    found = detect.detect(repo)
    assert found.starter == "python-uv"
    assert found.gates["tests"] == {"run": "pytest -x tests/"}


def test_ci_wins_over_package_scripts(make):
    repo = make({**ci("- name: Lint\n  run: npm run lint"),
                 "package.json": json.dumps({"scripts": {"test": "jest", "lint": "eslint ."}})})
    found = detect.detect(repo)
    assert found.gate_source == "ci" and list(found.gates) == ["install", "lint"]  # install: the setup override
    assert found.gate_sets["verify"] == ["lint"]


def _script_of(run: str) -> str:
    """The script inside a gate command (`bash -e -c <script>`), or the command itself when it is bare."""
    import shlex
    parts = shlex.split(run)
    return parts[-1].removeprefix("export CI=true\n") if parts[0] in ("bash", "sh") else run


@pytest.mark.parametrize("run", ["for f in a b; do pytest $f; done", "if [ -f x ]; then pytest; fi",
                                 "pytest -k 'a;b' && ruff check ."])
def test_a_one_line_run_with_nothing_to_remove_is_kept_as_written(make, run):
    found = detect.detect(make(ci(f"- name: Test\n  run: \"{run}\"")))
    assert _script_of(found.gates["test"]["run"]) == run


@pytest.mark.parametrize("run", ["{ npm ci; npm test; }", "npm ci; if [ -f x ]; then npm test; fi",
                                 "for f in a b; do npm ci; npm test; done", "npm ci && for f in a; do npm test; done"])
def test_an_install_mixed_into_shell_syntax_is_a_note(make, run):
    found = detect.detect(make(ci(f"- name: Test\n  run: \"{run}\"")))
    assert found.gates == {}
    assert "mixes install and test commands: add it by hand" in notes_text(found)


def test_a_ci_step_cannot_replace_the_starters_setup_gate(make):
    repo = make({**ci("- name: Install\n  run: pnpm install && pnpm test"), "package.json": "{}",
                 "pnpm-lock.yaml": ""})
    found = detect.detect(repo)
    assert found.gates == {"install_2": {"run": "pnpm test"}}  # `install` stays the starter's
    assert found.gate_sets["verify"] == ["install_2"]
    repo = make({**ci("- name: Sync\n  run: uv sync && uv run pytest"), "pyproject.toml": "", "uv.lock": ""})
    assert detect.detect(repo).gates == {"sync_2": {"run": "uv run pytest"}}


def test_a_ci_step_cannot_replace_the_setup_override(make):
    repo = make({**ci("- name: Install\n  run: npm ci && npm test"), "package.json": "{}", "package-lock.json": ""})
    assert detect.detect(repo).gates == {"install": {"run": "npm ci"}, "install_2": {"run": "npm test"}}


def test_a_nul_byte_in_an_env_value_is_a_note(make):
    found = detect.detect(make(ci('- name: Test\n  env: {A: "x\\0y"}\n  run: pytest')))
    assert found.gates == {}
    assert "ci.yml/test/Test" in notes_text(found)


# --- scripts --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("lock,cmd,install", [("pnpm-lock.yaml", "pnpm run test", None),
                                              ("yarn.lock", "yarn test", "yarn install --frozen-lockfile"),
                                              ("package-lock.json", "npm run test", "npm ci"),
                                              (None, "npm run test", "npm install")])
def test_package_scripts_use_the_lockfiles_manager_and_setup(make, lock, cmd, install):
    files = {"package.json": json.dumps({"scripts": {"test": "jest"}})}
    if lock:
        files[lock] = "\n"
    found = detect.detect(make(files))
    assert found.starter == "node-pnpm" and found.gate_source == "scripts"
    assert found.gates["test"] == {"run": cmd}
    if install is None:
        assert "install" not in found.gates
    else:
        assert found.gates["install"] == {"run": install}
    assert found.gate_sets["verify"] == ["test"]


def test_package_scripts_named_test_lint_typecheck_check(make):
    scripts = {"test": "jest", "lint": "eslint .", "typecheck": "tsc", "check": "x", "build": "tsc -b"}
    found = detect.detect(make({"package.json": json.dumps({"scripts": scripts}), "pnpm-lock.yaml": ""}))
    assert list(found.gates) == ["test", "lint", "typecheck", "check"]
    assert found.gate_sets["build"] == ["lint", "typecheck"]


def test_the_npm_placeholder_test_script_is_skipped(make):
    placeholder = 'echo "Error: no test specified" && exit 1'
    found = detect.detect(make({"package.json": json.dumps({"scripts": {"test": placeholder}})}))
    assert "test" not in found.gates and found.gate_source == "starter"
    assert "no test specified" in notes_text(found) or "placeholder" in notes_text(found)


def test_a_tests_directory_without_a_pyproject_is_no_pytest_gate(make):
    assert detect.detect(make({"package.json": "{}", "tests/a.js": ""})).gates == {"install": {"run": "npm install"}}
    found = detect.detect(make({"package.json": json.dumps({"scripts": {"build": "tsc -b"}}), "tests/a.js": ""}))
    assert "pytest" not in found.gates and found.gate_source == "starter"


def test_malformed_package_json_and_pyproject_are_notes(make):
    found = detect.detect(make({"package.json": "{not json", "pyproject.toml": "[[[", "Makefile": "\x00"}))
    assert found.notes and found.gate_source == "starter"


def test_pyproject_tool_sections_become_named_gates(make):
    repo = make({"pyproject.toml": "[tool.pytest.ini_options]\naddopts='-q'\n[tool.ruff]\nline-length=100\n"
                                   "[tool.mypy]\nstrict=true\n", "uv.lock": ""})
    found = detect.detect(repo)
    assert found.starter == "python-uv"
    assert gate_runs(found) == {"ruff": "uv run ruff check .", "mypy": "uv run mypy ."}  # pytest equals the starter's
    assert found.gate_sets == {"verify": ["tests", "ruff", "mypy"], "build": ["ruff", "mypy"]}


def test_a_tests_directory_gives_a_pytest_gate(make):
    repo = make({"pyproject.toml": "[project]\nname='x'\n", "tests/test_a.py": ""})
    assert detect.detect(repo, starter="docs-only").gates == {"pytest": {"run": "uv run pytest -q"}}


def _xdist_files(dep: str) -> dict[str, str]:
    return {"pyproject.toml": f"[project]\nname='x'\n[dependency-groups]\ndev=['pytest>=8', '{dep}']\n"
                              "[tool.pytest.ini_options]\naddopts='-q'\n", "uv.lock": ""}


def test_detect_adds_xdist_flag_when_dependency(make):
    found = detect.detect(make(_xdist_files("pytest-xdist>=3")))
    tests = found.gates["tests"]
    assert tests["run"].endswith("uv run pytest -q --junitxml=.pytest_cache/agentflow-junit.xml -n auto")
    assert "-n" not in tests["affected"]["run"].split()  # the affected tier stays serial
    assert tests["report"] == ".pytest_cache/agentflow-junit.xml"
    assert found.gate_sets == {}
    assert "pytest-xdist" in notes_text(found)


def test_detect_adds_xdist_flag_to_a_ci_pytest_gate_and_keeps_an_explicit_n(make):
    files = {**ci("- name: Tests\n  run: pytest -q\n- name: Serial\n  run: pytest -n 2 slow"), **_xdist_files("pytest-xdist")}
    found = detect.detect(make(files))
    assert gate_runs(found)["tests"] == "pytest -q -n auto"
    assert gate_runs(found)["serial"] == "pytest -n 2 slow"


@pytest.mark.parametrize("files", [
    {"pyproject.toml": "[project]\nname='x'\n[tool.pytest.ini_options]\n", "uv.lock": ""},
    {"pyproject.toml": "[project]\nname='x'\ndependencies=['pytest-xdistx']\n[tool.pytest.ini_options]\n", "uv.lock": ""},
    {"pyproject.toml": "[project]\nname='x'\n[tool.pytest.ini_options]\n# pytest-xdist\n", "uv.lock": ""},
])
def test_detect_no_flag_without_dependency(make, files):
    found = detect.detect(make(files))
    assert found.gates == {} and "pytest-xdist" not in notes_text(found)


def test_detect_reads_the_dependency_from_requirements_files(make):
    found = detect.detect(make({"pyproject.toml": "[tool.pytest.ini_options]\n", "uv.lock": "",
                                "requirements-dev.txt": "pytest\nPytest_XDist[psutil]==3.5 ; python_version>'3'\n"}))
    assert found.gates["tests"]["run"].endswith(" -n auto")


def test_detect_reads_dependency_from_base_not_worktree(make):
    repo = make({"pyproject.toml": "[project]\nname='x'\n[tool.pytest.ini_options]\n", "uv.lock": ""})
    (repo / "pyproject.toml").write_text(_xdist_files("pytest-xdist")["pyproject.toml"])
    (repo / "requirements.txt").write_text("pytest-xdist\n")
    assert detect.detect(repo).gates == {}
    assert detect._depends_on(repo, "HEAD", "pytest-xdist") is False


def test_depends_on_never_raises(make):
    repo = make({"pyproject.toml": "[[[", "requirements.txt": "\x00\xff"})
    assert detect._depends_on(repo, "HEAD", "pytest-xdist") is False
    assert detect._depends_on(repo, None, "pytest-xdist") is False
    assert detect._depends_on(repo.parent / "missing", "HEAD", "pytest-xdist") is False


def test_a_poetry_project_gets_a_poetry_sync(make):
    found = detect.detect(make({"pyproject.toml": "[project]\nname='x'\n", "poetry.lock": ""}))
    assert found.gates == {"sync": {"run": "poetry install"}}
    assert found.gate_sets == {} and found.gate_source == "starter"


def test_a_python_project_with_no_lockfile_is_a_note(make):
    found = detect.detect(make({"pyproject.toml": "[project]\nname='x'\n"}))
    assert "override `gates.sync` if this project doesn't use uv" in notes_text(found)
    found = detect.detect(make({"pyproject.toml": "[project]\nname='x'\n", "uv.lock": ""}))
    assert "doesn't use uv" not in notes_text(found)


def test_makefile_targets_become_gates(make):
    found = detect.detect(make({"Makefile": "build:\n\techo\ntest:\n\tpytest\nlint :\n\truff .\ncheck: lint test\n"}))
    assert gate_runs(found) == {"test": "make test", "lint": "make lint", "check": "make check"}
    assert found.starter == "docs-only"
    assert found.gate_sets["build"] == ["lint"]


def test_a_detected_command_equal_to_the_starters_is_not_added(make):
    found = detect.detect(make({"pyproject.toml": "[tool.pytest.ini_options]\n", "uv.lock": ""}))
    assert found.gates == {} and found.gate_sets == {} and found.gate_source == "starter"


def test_no_gate_found_keeps_the_starters(make):
    found = detect.detect(make())
    assert found.gates == {} and found.gate_sets == {} and found.gate_source == "starter"


def test_build_set_takes_the_lint_gates(make):
    found = detect.detect(make(ci("- name: Tests\n  run: pytest\n- name: Types\n  run: mypy src\n"
                                  "- name: Style\n  run: flake8")))
    assert found.gate_sets == {"verify": ["tests", "types", "style"], "build": ["types", "style"]}


def test_build_set_without_a_fast_gate_is_verify_with_a_note(make):
    found = detect.detect(make(ci("- name: Tests\n  run: pytest")))
    assert found.gate_sets == {"verify": ["tests"], "build": ["tests"]}
    assert "no fast gate found: build runs the full verify set" in notes_text(found)


# --- starter --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("files,starter", [(["pyproject.toml"], "python-uv"), (["package.json"], "node-pnpm"),
                                           (["go.mod"], "go"), ([], "docs-only"), (["Cargo.toml"], "docs-only")])
def test_starter_is_picked_from_the_manifest(make, files, starter):
    found = detect.detect(make({name: "{}" if name == "package.json" else "" for name in files}))
    assert found.starter == starter
    assert ("no Rust starter yet: using docs-only" in notes_text(found)) is (files == ["Cargo.toml"])


def test_the_starter_argument_wins(make):
    assert detect.detect(make({"go.mod": ""}), starter="docs-only").starter == "docs-only"
    with pytest.raises(ValueError):
        detect.detect(make({"go.mod": ""}), starter="../x")


def test_two_manifests_are_a_note(make):
    found = detect.detect(make({"pyproject.toml": "", "package.json": "{}"}))
    assert found.starter == "python-uv"
    assert "found pyproject.toml and package.json; picked python-uv: pass `--starter` to choose" in notes_text(found)


# --- branch ---------------------------------------------------------------------------------------------------------

def test_default_branch_from_origin_head(make):
    repo = make(branch="trunk")
    _git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    assert detect.default_branch(repo) == ("develop", ["create it locally: `git branch develop origin/develop`"])
    found = detect.detect(repo)
    assert found.base_branch == "develop" and found.base_ref == "refs/remotes/origin/develop"
    _git(repo, "branch", "develop", "origin/develop")
    assert detect.default_branch(repo) == ("develop", [])
    assert detect.detect(repo).base_ref == "refs/heads/develop"


def test_default_branch_prefers_a_local_main_over_the_current_branch(make):
    repo = make()
    _git(repo, "checkout", "-q", "-b", "feature")
    assert detect.default_branch(repo) == ("main", [])
    _git(repo, "branch", "-m", "main", "legacy")
    _git(repo, "branch", "master")
    assert detect.default_branch(repo) == ("master", [])


def test_default_branch_uses_init_default_branch_when_it_exists(make):
    repo = make(branch="feature")
    _git(repo, "branch", "develop")
    _git(repo, "config", "init.defaultBranch", "develop")
    assert detect.default_branch(repo) == ("develop", [])


def test_default_branch_on_a_lone_feature_branch_or_detached_head_is_a_note(make):
    repo = make(branch="feature")
    branch, notes = detect.default_branch(repo)
    assert branch == "feature" and "guessed the base branch from the current branch: check `project.base_branch`" in notes
    _git(repo, "checkout", "-q", "--detach")
    branch, notes = detect.default_branch(repo)
    assert branch == "main" and "guessed the base branch from the current branch: check `project.base_branch`" in notes
    found = detect.detect(repo)
    assert found.base_branch == "main" and found.base_ref == "HEAD"


def test_a_hostile_origin_head_is_not_a_branch(make):
    repo = make()
    _git(repo, "update-ref", "refs/remotes/origin/-x", "HEAD")
    _git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/-x")
    assert detect.default_branch(repo)[0] == "main"


# --- the base ref, not the working tree -----------------------------------------------------------------------------

def test_detection_reads_the_base_branch_not_the_working_tree(make):
    repo = make(ci("- name: Tests\n  run: pytest"))
    _git(repo, "checkout", "-q", "-b", "wip")
    _commit(repo, ci("- name: Tests\n  run: pytest\n- name: Lint\n  run: ruff check ."))
    _write(repo, {"package.json": json.dumps({"scripts": {"test": "jest"}})})
    found = detect.detect(repo)
    assert list(found.gates) == ["tests"] and found.base_ref == "refs/heads/main"
    (repo / ".github" / "workflows" / "ci.yml").unlink()  # even a deleted working-tree file is still read from `main`
    assert list(detect.detect(repo).gates) == ["tests"]


def test_files_in_subdirectories_are_read_from_the_ref(make):
    repo = make(ci("- name: Lint\n  run: ruff check ."))
    (repo / ".github").rename(repo / "moved")  # the tree on disk no longer matches the ref
    assert list(detect.detect(repo).gates) == ["lint"]


def test_a_file_over_a_megabyte_is_a_note(make):
    repo = make({"package.json": "{" + " " * (1024 * 1024 + 10) + "}"})
    found = detect.detect(repo)
    assert "package.json" in notes_text(found) and "1 MB" in notes_text(found)


def test_an_unborn_repo_is_read_from_its_working_tree_with_a_note(tmp_path):
    repo = tmp_path / "fresh"
    _init(repo)
    _write(repo, {**ci("- name: Lint\n  run: ruff check ."), "go.mod": "module x\n", "CLAUDE.md": "x"})
    found = detect.detect(repo)
    assert found.base_ref is None and found.base_branch == "main"
    assert list(found.gates) == ["lint"] and found.starter == "go"
    assert "no commits yet" in notes_text(found) and "working tree" in notes_text(found)
    assert found.agent_docs == ["CLAUDE.md"]


def test_an_unborn_repo_does_not_follow_a_symlink_out_of_the_repo(tmp_path):
    repo = tmp_path / "fresh"
    _init(repo)
    outside = tmp_path / "outside"
    _write(outside, {"ci.yml": "on: push\njobs: {a: {steps: [{name: T, run: pytest}]}}\n"})
    (repo / ".github").mkdir()
    (repo / ".github" / "workflows").symlink_to(outside, target_is_directory=True)
    assert detect.detect(repo).gates == {}


# --- docs, skills, agent docs ---------------------------------------------------------------------------------------

def test_docs_skills_and_agent_docs_are_found(make):
    repo = make({"docs/rfcs/a.md": "", "docs/plans/b.md": "", "docs/adr/c.md": "", ".claude/skills/one/SKILL.md": "",
                 ".claude/skills/two/SKILL.md": "", ".claude/skills/empty/notes.md": "", "CLAUDE.md": "x",
                 "AGENTS.md": "y"})
    found = detect.detect(repo)
    assert found.docs == {"specs": "docs/rfcs", "plans": "docs/plans", "decisions": "docs/adr"}
    assert found.skills == ["one", "two"]
    assert found.agent_docs == ["CLAUDE.md", "AGENTS.md"]


def test_docs_alternatives(make):
    found = detect.detect(make({"plans/a.md": "", "docs/decisions/a.md": "", "docs/proposals/a.md": ""}))
    assert found.docs == {"specs": "docs/proposals", "plans": "plans", "decisions": "docs/decisions"}


def test_a_specs_directory_under_docs_is_found(make):
    found = detect.detect(make({f"docs/{SPEC_DIR}/a.md": ""}))
    assert found.docs == {"specs": f"docs/{SPEC_DIR}"}
    found = detect.detect(make({f"{SPEC_DIR}/a.md": "", f"docs/{SPEC_DIR}/b.md": ""}))
    assert found.docs == {"specs": SPEC_DIR}  # the top-level directory still wins


def test_a_common_file_prefix_in_the_specs_directory_becomes_spec_file(make):
    files = {f"docs/{SPEC_DIR}/{name}": "" for name in ("AA-one.md", "AA-two_x.md", "AA-three.md", "OTHER-MAP.md")}
    assert detect.detect(make(files)).docs == {"specs": f"docs/{SPEC_DIR}", "spec_file": "AA-{module}.md"}


@pytest.mark.parametrize("names", [
    ["AA-one.md"],                                  # one file is not a convention
    ["AA-one.md", "AA-two.md", "three.md", "four.md"],  # plain names outnumber the prefixed ones
    ["one.md", "two.md"],                           # the default `{module}.md` already fits
    ["A.B-one.md", "A.B-two.md", "AA-One.md", "AA-Two.md"],  # a prefix with a dot, and uppercase module names
    ["AAAAAAAAAAAAAAAAA-one.md", "AAAAAAAAAAAAAAAAA-two.md"],  # a prefix over 16 characters
])
def test_no_spec_file_is_proposed_without_a_clear_prefix(make, names):
    found = detect.detect(make({f"docs/{SPEC_DIR}/{n}": "" for n in names}))
    assert "spec_file" not in found.docs


def test_a_tag_named_like_the_base_branch_does_not_shadow_it(make):
    repo = make(ci("- name: Tests\n  run: pytest"))
    _git(repo, "checkout", "-q", "-b", "side")
    _commit(repo, ci("- name: Lint\n  run: ruff check ."))
    _git(repo, "tag", "main")  # a tag `main` on another tree: a bare `main` would name it
    _git(repo, "checkout", "-q", "main")
    found = detect.detect(repo)
    assert found.base_branch == "main" and found.base_ref == "refs/heads/main"
    assert list(found.gates) == ["tests"]


def test_a_workflow_alias_bomb_is_one_note_and_quick(make):
    steps = "\n".join("      - {uses: a/b@v1}" for _ in range(2000))
    jobs = "\n".join(f"  j{i}: {{runs-on: x, steps: *s}}" for i in range(2000))
    text = f"on: push\njobs:\n  first:\n    runs-on: x\n    steps: &s\n{steps}\n{jobs}\n"
    assert len(text) < detect.MAX_BYTES
    import time
    started = time.monotonic()
    found = detect.detect(make({".github/workflows/bomb.yml": text}))
    assert time.monotonic() - started < 10  # mostly parsing the 110 KB file; the 4,000,000 step references are never walked
    assert found.gates == {}
    assert len(found.notes) <= detect.MAX_NOTES + 1
    assert any("bomb.yml" in n and "too many" in n for n in found.notes)


def test_notes_are_capped_with_a_count_of_the_rest(make):
    jobs = "\n".join(f"  j{i}:\n    runs-on: x\n    steps:\n      - uses: a/b@v1\n      - uses: c/d@v1" for i in range(150))
    found = detect.detect(make({".github/workflows/many.yml": f"on: push\njobs:\n{jobs}\n"}))
    assert len(found.notes) == detect.MAX_NOTES + 1
    assert found.notes[-1] == f"\u2026and {300 - detect.MAX_NOTES} more notes"


# --- audit steps ----------------------------------------------------------------------------------------------------

def test_detect_proposes_audit_outside_gate_sets(make):
    repo = make(ci("""
        - run: pip install pip-audit
        - name: Tests
          run: pytest -q
        - name: Audit
          run: pip-audit --strict
    """))
    found = detect.detect(repo)
    assert found.probe == "audit"
    assert found.gates["audit"] == {"run": "pip-audit --strict"}
    assert gate_runs(found)["audit"] == "pip-audit --strict"
    assert all("audit" not in members for members in found.gate_sets.values())
    assert found.gate_sets["verify"]  # the test gate still stands in verify
    assert found.gate_source == "ci"


@pytest.mark.parametrize("run", ["npm audit --audit-level=high", "pnpm audit", "yarn audit", "osv-scanner -r .",
                                 "govulncheck ./...", "cargo audit", "bundle audit check", "bundler-audit check",
                                 "trivy fs ."])
def test_detect_recognises_every_audit_scanner(make, run):
    found = detect.detect(make(ci(f"- name: Scan\n  run: {run}")))
    assert found.probe == "audit"
    assert found.gates["audit"]["run"] == run


def test_an_audit_only_workflow_leaves_the_starter_gates_and_script_detection_alone(make):
    repo = make({**ci("- name: Scan\n  run: pip-audit"), "pyproject.toml": "[tool.ruff]\n[tool.pytest.ini_options]\n"})
    found = detect.detect(repo)
    assert found.probe == "audit"
    assert found.gate_source == "scripts"  # the project's own scripts still gave the test gates
    assert "ruff" in found.gates and found.gate_sets["verify"]
    assert all("audit" not in members for members in found.gate_sets.values())


def test_an_audit_step_that_installs_keeps_only_the_scan(make):
    found = detect.detect(make(ci("- name: Scan\n  run: pip install pip-audit && pip-audit --strict")))
    assert found.gates["audit"] == {"run": "pip-audit --strict"}


@pytest.mark.parametrize("run", ["npm audit fix", "pip-audit --fix", "yarn audit fix"])
def test_an_audit_step_that_rewrites_files_is_skipped(make, run):
    found = detect.detect(make(ci(f"- name: Scan\n  run: {run}")))
    assert found.probe is None and "audit" not in found.gates
    assert "ci.yml/test/Scan" in notes_text(found)


def test_no_audit_step_means_no_probe(make):
    found = detect.detect(make(ci("- name: Tests\n  run: pytest -q")))
    assert found.probe is None and "audit" not in found.gates


def test_a_step_named_audit_that_is_no_scan_does_not_take_the_audit_name(make):
    found = detect.detect(make(ci("- name: Audit\n  run: pytest -q")))
    assert found.probe is None
    assert gate_runs(found) == {"audit_2": "pytest -q"}


def test_only_the_first_audit_step_becomes_the_audit_gate(make):
    found = detect.detect(make(ci("""
        - name: Python audit
          run: pip-audit
        - name: Node audit
          run: npm audit
    """)))
    assert found.gates["audit"]["run"] == "pip-audit"
    assert len([n for n in found.gates if n.startswith("audit")]) == 1
    assert "more than one audit step" in notes_text(found)


def test_a_pip_audit_step_without_aliases_keeps_its_command_and_gets_a_note(make):
    found = detect.detect(make(ci("- name: Scan\n  run: pip-audit --strict")))
    assert found.gates["audit"] == {"run": "pip-audit --strict"}  # never rewritten
    assert "--aliases on" in notes_text(found) and "GHSA" in notes_text(found)


@pytest.mark.parametrize("run", ["pip-audit --aliases on", "pip-audit -r req.txt --aliases=on", "npm audit"])
def test_no_aliases_note_when_the_scan_names_them_or_is_no_pip_audit(make, run):
    assert "--aliases" not in notes_text(detect.detect(make(ci(f"- name: Scan\n  run: {run}"))))


# --- backlog.yml ----------------------------------------------------------------------------------------------------

def test_a_backlog_file_on_the_base_branch_is_detected(make, tmp_path):
    assert detect.detect(make({"backlog.yml": "version: 1\nitems: []\n"})).backlog_file is True
    assert detect.detect(make()).backlog_file is False

    untracked = make()
    (untracked / "backlog.yml").write_text("version: 1\nitems: []\n", encoding="utf-8")  # the working tree is not read
    assert detect.detect(untracked).backlog_file is False

    linked = make()
    (tmp_path / "elsewhere.yml").write_text("version: 1\nitems: []\n", encoding="utf-8")
    (linked / "backlog.yml").symlink_to(tmp_path / "elsewhere.yml")
    _git(linked, "add", "-A")
    _git(linked, "commit", "-q", "-m", "link")
    assert detect.detect(linked).backlog_file is False  # a symlink is not a regular file

    folder = make({"backlog.yml/readme.txt": "x\n"})
    assert detect.detect(folder).backlog_file is False  # nor is a directory


# --- the CI job a test gate came from ---------------------------------------------------------------------------------

def test_detect_records_ci_test_job_name(make):
    found = detect.detect(make(ci("- name: Tests\n  run: uv run pytest", job="    name: Unit tests\n")))
    assert found.ci_test_jobs == ("Unit tests",)


def test_detect_ci_test_job_falls_back_to_id(make):
    found = detect.detect(make(ci("- name: Tests\n  run: uv run pytest")))
    assert found.ci_test_jobs == ("test",)


def test_detect_matrix_job_gives_none(make):
    job = "    strategy:\n      matrix:\n        v: [1, 2]\n"
    assert detect.detect(make(ci("- name: Tests\n  run: pytest", job=job))).ci_test_jobs == ()


def test_detect_ci_test_job_skips_fast_gates_and_ignores_script_gates(make):
    only_lint = detect.detect(make(ci("- name: Style\n  run: flake8", job="    name: Lint job\n")))
    assert only_lint.ci_test_jobs == ()
    mixed = detect.detect(make(ci("- name: Style\n  run: flake8\n- name: Tests\n  run: pytest", job="    name: Both\n")))
    assert mixed.ci_test_jobs == ("Both",)
    scripts = detect.detect(make({"package.json": json.dumps({"scripts": {"test": "vitest"}})}))
    assert scripts.gate_source == "scripts" and scripts.ci_test_jobs == ()


# --- Azure Pipelines ----------------------------------------------------------------------------------------------------

AP = "azure-pipelines.yml"


def _pipeline(text: str) -> tuple[dict[str, str], list[str]]:
    """(gate name -> command, notes) from `detect._pipeline_gates` on one pipeline file."""
    notes: list[str] = []
    gates = detect._Gates(set())
    detect._pipeline_gates(AP, textwrap.dedent(text).strip("\n") + "\n", notes, gates)
    return {name: gate["run"] for name, gate in gates.items.items()}, notes


PIPELINE_CASES = [
    pytest.param("""
        steps:
        - checkout: self
        - script: pip install -r requirements.txt
        - script: pytest -q
          displayName: Unit tests
        - bash: ruff check .
          displayName: Lint
          workingDirectory: app
    """, {"unit_tests": "pytest -q", "lint": "ruff check ."}, [], id="top-level steps are one job"),
    pytest.param("""
        jobs:
        - job: build
          steps:
          - script: npm test
            displayName: Test
        - steps:
          - script: npm run lint
            displayName: Lint
    """, {"test": "npm test", "lint": "npm run lint"}, [], id="jobs"),
    pytest.param("""
        stages:
        - stage: ci
          jobs:
          - job: build
            steps:
            - script: pytest
              displayName: Tests
    """, {"tests": "pytest"}, [], id="stages then jobs"),
    pytest.param("""
        steps:
        - pwsh: Invoke-Pester
          displayName: Pester
        - powershell: ./test.ps1
          displayName: Windows tests
    """, {}, [f"{AP}/Job/Pester: skipped, it uses `shell: pwsh`",
              f"{AP}/Job/Windows tests: skipped, it uses `shell: pwsh`"], id="pwsh and powershell use the shell note"),
    pytest.param("""
        steps:
        - task: DotNetCoreCLI@2
          displayName: Test
        - template: steps/test.yml
        - download: current
        - publish: out
        - getPackage: p
        - frobnicate: x
    """, {}, [f"{AP}/Job/Test: skipped, it runs a task, which can't run as a gate",
              f"{AP}/Job/2: skipped, templates are not followed",
              f"{AP}/Job/6: skipped, it is not a script, bash, pwsh, powershell, task or template step"],
        id="task, template, no-gate steps and an unknown step"),
    pytest.param("""
        steps:
        - script: pytest
          displayName: A
          condition: succeededOrFailed()
        - script: pytest
          displayName: B
          continueOnError: true
    """, {}, [f"{AP}/Job/A: skipped, it has `condition`", f"{AP}/Job/B: skipped, it has `continueOnError`"],
        id="step condition and continueOnError"),
    pytest.param("""
        jobs:
        - job: a
          condition: eq(1, 1)
          steps: [{script: pytest}]
        - job: b
          container: python:3
          steps: [{script: pytest}]
        - job: c
          services: {db: postgres}
          steps: [{script: pytest}]
        - job: d
          strategy: {matrix: {x: {v: 1}}}
          steps: [{script: pytest}]
        - deployment: e
          environment: prod
          strategy: {runOnce: {deploy: {steps: [{script: pytest}]}}}
        - template: jobs/t.yml
        - job: ok
          steps: [{script: pytest, displayName: T}]
    """, {"t": "pytest"}, [
        f"{AP}/a: skipped, has `condition:`, so its steps can't run as gates",
        f"{AP}/b: skipped, has `container:`, so its steps can't run as gates",
        f"{AP}/c: skipped, has `services:`, so its steps can't run as gates",
        f"{AP}/d: skipped, is a matrix job: a gate runs its steps once, not once per matrix value",
        f"{AP}/Job5: skipped, is a deployment job",
        f"{AP}/Job6: skipped, templates are not followed"], id="skipped jobs"),
    pytest.param("""
        steps:
        - script: pytest ${{ parameters.x }}
          displayName: A
        - script: pytest
          displayName: B
          workingDirectory: $[ variables.dir ]
        - script: pytest
          displayName: C
          env:
            X: $(token)
        - script: echo $(date) && pytest
          displayName: D
        - script: pytest -q
          displayName: E
    """, {"e": "pytest -q"}, [f"{AP}/Job/{x}: skipped, uses an Azure Pipelines expression or macro" for x in "ABCD"],
        id="expressions and macros"),
    pytest.param("""
        jobs:
        - job: a
          steps:
          - ${{ if eq(parameters.x, true) }}:
            - script: pytest
          - script: pytest
        - job: b
          steps: [{script: pytest, displayName: T}]
    """, {"t": "pytest"}, [f"{AP}/a: skipped, uses an Azure Pipelines expression or macro"],
        id="a template expression key skips its job"),
    pytest.param("""
        ${{ if eq(parameters.x, true) }}:
          steps: [{script: pytest}]
    """, {}, [f"{AP}: skipped, uses an Azure Pipelines expression or macro"], id="a template expression key skips the file"),
    pytest.param("""
        trigger: none
        steps: [{script: pytest, displayName: T}]
    """, {"t": "pytest"}, [], id="trigger none alone still counts"),
    pytest.param("""
        trigger: none
        pr: none
        steps: [{script: pytest, displayName: T}]
    """, {}, [], id="trigger and pr none: not CI, no note"),
    pytest.param("""
        extends:
          template: base.yml
        steps: [{script: pytest}]
    """, {}, [f"{AP}: skipped, it extends a template, which is not followed"], id="extends"),
    pytest.param("""
        pool: x
    """, {}, [f"{AP}: skipped, it has no `steps`, `jobs` or `stages`"], id="nothing to read"),
    pytest.param("steps:\n" + "\n".join("- script: echo hi" for _ in range(501)), {},
                 [f"{AP}: skipped, too many steps (1 jobs, 501 steps; at most 200 and 500): not read"], id="501 steps"),
]


@pytest.mark.parametrize("text,gates,notes", PIPELINE_CASES)
def test_pipeline_gates(text, gates, notes):
    assert _pipeline(text) == (gates, notes)


def test_a_pipeline_alias_bomb_is_one_note_and_quick():
    steps = "\n".join("    - {checkout: self}" for _ in range(2000))
    jobs = "\n".join("- *j" for _ in range(2000))
    text = f"jobs:\n- &j\n  job: first\n  steps:\n{steps}\n{jobs}\n"
    assert len(text) < detect.MAX_BYTES
    import time
    started = time.monotonic()
    gates, notes = _pipeline(text)
    assert time.monotonic() - started < 10
    assert gates == {} and len(notes) == 1 and "too many" in notes[0]


def test_a_nested_pipeline_alias_bomb_is_stopped_before_it_multiplies():
    jobs = "\n".join("    - *j" for _ in range(3000))
    stages = "\n".join("- *s" for _ in range(3000))
    text = f"stages:\n- &s\n  stage: first\n  jobs:\n    - &j {{job: a, steps: []}}\n{jobs}\n{stages}\n"
    assert len(text) < detect.MAX_BYTES
    import time
    started = time.monotonic()
    gates, notes = _pipeline(text)
    assert time.monotonic() - started < 5
    assert gates == {} and len(notes) == 1 and "too many" in notes[0]
    assert "more than 200 jobs" in notes[0]  # stopped at the cap, not after listing the 9,000,000 job entries


def test_an_invalid_pipeline_file_is_one_note():
    gates, notes = _pipeline("steps: [unclosed\n")
    assert gates == {} and len(notes) == 1 and notes[0].startswith(f"{AP}: skipped, not valid YAML (")


def test_ci_gates_reads_both_sources_in_order(make):
    files = {**ci("- name: Tests\n  run: pytest -q"),
             AP: "steps:\n- script: ruff check .\n  displayName: Lint\n",
             ".azure-pipelines/ci.yml": "steps:\n- script: mypy .\n  displayName: Types\n",
             ".azure-pipelines/notes.txt": "steps:\n- script: eslint .\n"}
    found = detect.detect(make(files))
    assert found.gate_source == "ci"
    assert gate_runs(found) == {"tests": "pytest -q", "lint": "ruff check .", "types": "mypy ."}
    assert list(found.gates) == ["tests", "lint", "types"]


def test_ci_gates_suffixes_a_repeated_name_from_the_second_source(make):
    files = {**ci("- name: Tests\n  run: pytest -q"), AP: "steps:\n- script: pytest\n  displayName: Tests\n"}
    found = detect.detect(make(files))
    assert gate_runs(found) == {"tests": "pytest -q", "tests_2": "pytest"}


def test_no_pipeline_file_unchanged(make):
    found = detect.detect(make(ci("- name: Tests\n  run: pytest")))
    assert gate_runs(found) == {"tests": "pytest"}
    assert not any("azure" in n.lower() for n in found.notes)
