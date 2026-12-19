"""`agentflow init`: detect, write a sparse pack once, and run the gates on the base branch only when asked."""

from __future__ import annotations

import dataclasses
import io
import os
import shlex
import shutil
import signal
import stat
import time
from pathlib import Path

import pytest
import yaml

from agentflow import backlog_file, detect, doctor, flow, init, layers, pack, user_seed
from agentflow.config import Gate, load_config
from conftest import PYTHON_CONFIG, run_git

ENGINE_BIN = Path(__file__).resolve().parent / "bin"
SYSTEM_PATH = os.environ.get("PATH", "")
PERMISSION_COMMENT = ("runs are headless: this lets the agent use its tools; deny rules, hooks and agentflow's guards "
                      "still bind. Without it, each gate and the bug lane's test command need a Bash allow rule in "
                      ".claude/settings.json (validate lists them).")


def _script(path: Path, body: str) -> None:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def fakebin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Fakes first on PATH: a logged-in `claude`, the tests' `gh`, and a `uv` that logs its calls to `<tmp>/uv-calls`.
    `FAKE_UV=fail` fails `uv sync`; `FAKE_UV=hooks` makes it change `.git/config` and plant a hook;
    `FAKE_PYTEST_EXIT` is the exit code of `uv run pytest`."""
    bins = tmp_path / "fakebin"
    bins.mkdir()
    _script(bins / "claude", 'if [ "$1 $2" = "auth status" ]; then exit 0; fi\nexit 1\n')
    (bins / "gh").symlink_to(ENGINE_BIN / "gh")
    calls = shlex.quote(str(tmp_path / "uv-calls"))
    _script(bins / "uv", f"""echo "$*" >> {calls}
if [ "$1" = sync ]; then
  case "$FAKE_UV" in
    fail) echo "uv: cannot sync" >&2; exit 1 ;;
    hooks) git config core.hooksPath x && touch "$(git rev-parse --git-common-dir)/hooks/planted" ;;
  esac
  exit 0
fi
if [ "$1 $2" = "run pytest" ]; then exit "${{FAKE_PYTEST_EXIT:-0}}"; fi
exit 0
""")
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{SYSTEM_PATH}")
    for name in ("FAKE_UV", "FAKE_PYTEST_EXIT", "FAKE_GH_FAIL"):
        monkeypatch.delenv(name, raising=False)
    return bins


def _workflow(steps: list[dict]) -> str:
    return yaml.safe_dump({"name": "CI", "on": "push",
                           "jobs": {"test": {"runs-on": "ubuntu-latest", "steps": steps}}}, sort_keys=False)


def set_ci(repo: Path, steps: list[dict], files: dict[str, str] | None = None) -> None:
    """Commit a CI workflow with one job of `steps` (and `files`) on the current branch."""
    for name, text in {".github/workflows/ci.yml": _workflow(steps), **(files or {})}.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "ci")


@pytest.fixture
def toy_repo(tmp_path: Path, fakebin: Path) -> Path:
    """A git repo on `main` with one commit pushed to a bare `origin` (no `remote set-head`), holding a
    pyproject.toml and a CI workflow whose one gate is `pytest -q`."""
    origin = tmp_path / "origin.git"
    run_git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "toy"
    repo.mkdir()
    run_git(repo, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
        run_git(repo, "config", key, value)
    (repo / "pyproject.toml").write_text("[project]\nname = 'toy'\n", encoding="utf-8")
    set_ci(repo, [{"name": "Tests", "run": "pytest -q"}])
    run_git(repo, "remote", "add", "origin", str(origin))
    run_git(repo, "push", "-q", "origin", "main")
    return repo.resolve()


def git_status(repo: Path) -> str:
    return run_git(repo, "status", "--porcelain", "--untracked-files=all")


def run_init(repo: Path, *, starter: str | None = None, baseline: bool = False) -> tuple[int, str]:
    out = io.StringIO()
    code = init.init(repo, starter=starter, run_baseline=baseline, out=out)
    return code, out.getvalue()


def pack_file(repo: Path) -> Path:
    return repo / ".agentflow" / "config.yaml"


def written(repo: Path) -> dict:
    return yaml.safe_load(pack_file(repo).read_text(encoding="utf-8"))


def worktrees(repo: Path) -> list[Path]:
    out = run_git(repo, "worktree", "list", "--porcelain")
    return [Path(line.removeprefix("worktree ")) for line in out.splitlines() if line.startswith("worktree ")]


def leftovers(repo: Path) -> list[Path]:
    return [p for p in pack.state_dir(repo).glob("baseline-*") if p.name != "baseline-logs"]


def capture_rows(monkeypatch: pytest.MonkeyPatch) -> list:
    seen: list = []
    real = init.baseline

    def wrapped(*args, **kwargs):
        rows = real(*args, **kwargs)
        seen.extend(rows)
        return rows

    monkeypatch.setattr(init, "baseline", wrapped)
    return seen


def statuses(rows: list) -> dict[str, str]:
    return {row.gate: row.status for row in rows}


def tiny_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """The provisional pack's gates time out after the shortest time `gates` allows (one second)."""
    real = doctor.load_config

    def load(*args, **kwargs):
        cfg = real(*args, **kwargs)
        return dataclasses.replace(cfg, defaults=dataclasses.replace(cfg.defaults, gate_timeout_min=0.001))

    monkeypatch.setattr(doctor, "load_config", load)


def no_red(repo: Path) -> bool:
    return all("baseline" not in gate for gate in (written(repo).get("gates") or {}).values())


# --- the pack ---------------------------------------------------------------------------------------------------------

def test_init_writes_nothing_else(toy_repo):
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert git_status(toy_repo) == "?? .agentflow/config.yaml\n?? backlog.yml\n"
    shutil.rmtree(toy_repo / ".agentflow")
    (toy_repo / "backlog.yml").unlink()
    assert git_status(toy_repo) == ""


def test_init_runs_no_gate_without_the_baseline_flag(toy_repo, tmp_path):
    marker = tmp_path / "ran"
    set_ci(toy_repo, [{"name": "Tests", "run": f"touch {marker} # test"}])
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert not marker.exists() and not (tmp_path / "uv-calls").exists()
    assert "baseline not run: pass --baseline to run the detected gates once on `main`" in out
    assert "touch" in written(toy_repo)["gates"]["tests"]["run"]


def test_the_written_pack_loads_back_to_the_rendered_data(toy_repo):
    set_ci(toy_repo, [{"name": "Lint", "run": "ruff check ."}, {"name": "Tests", "run": "cd app\npytest -q\n"}],
           files={"docs/plans/a.md": "", "docs/adr/b.md": ""})
    code, out = run_init(toy_repo)
    assert code == 0, out
    text = pack_file(toy_repo).read_text(encoding="utf-8")
    found = detect.detect(toy_repo)
    base = layers.merge(layers.base_layers(found.starter))[0]
    assert text == init.render_pack(found, base=base)
    multi = "bash -e -c " + shlex.quote("export CI=true\ncd app\npytest -q")
    assert yaml.safe_load(text) == init.pack_data(found, base=base) == {
        "version": 2, "engine": ">=3,<4", "starter": "python-uv", "gates_confirmed": False,
        "agents": {"claude": {"permission_mode": "bypassPermissions"}},
        "project": {"docs": {"decisions": "docs/adr"}},  # docs/plans is the engine default: not written
        "work_source": {"kind": "backlog", "path": "backlog.yml"}, "dashboard": BACKLOG_DASHBOARD,
        "gates": {"lint": {"run": "ruff check ."}, "tests": {"run": multi}},
        "gate_sets": {"verify": ["lint", "tests"], "build": ["lint"]},
    }
    assert "run: |" in text  # a multi-line command is a literal block
    cfg = load_config(pack_file(toy_repo), user=False)
    assert cfg.gates["tests"].run == multi and cfg.gate_sets["setup"] == ["sync"]


def test_init_writes_vuln_probe_when_detected(toy_repo):
    set_ci(toy_repo, [{"name": "Tests", "run": "pytest -q"}, {"name": "Audit", "run": "pip-audit --strict"}])
    code, out = run_init(toy_repo)
    assert code == 0, out
    data = written(toy_repo)
    assert data["vuln"] == {"probe": "audit"}
    assert data["gates"]["audit"] == {"run": "pip-audit --strict"}
    assert "audit" not in data["gate_sets"]["verify"] and "audit" not in data["gate_sets"].get("build", [])
    text = pack_file(toy_repo).read_text(encoding="utf-8")
    assert "# the audit probe" in text
    cfg = load_config(pack_file(toy_repo), user=False)
    assert cfg.vuln.probe == "audit" and cfg.gates["audit"].run == "pip-audit --strict"


def test_init_writes_no_vuln_block_without_an_audit_step(toy_repo):
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert "vuln" not in written(toy_repo)


def test_a_dropped_audit_gate_leaves_no_probe():
    found = detect.Detected(base_branch="main", base_ref=None, starter="python-uv",
                            gates={"audit": {"run": "@x pip-audit"}}, probe="audit")
    assert "vuln" not in init.pack_data(found, base=init.base_of(found.starter))


SPECS_COMMENT = ("# the Backlog: one module per spec file in project.docs.specs; a new feature card writes a new "
                 "spec\n")


def _detected(**docs: str) -> detect.Detected:
    return detect.Detected(base_branch="main", base_ref=None, starter="python-uv", docs=dict(docs))


def test_a_found_specs_directory_adds_a_specs_work_source_and_a_feature_backlog():
    found = _detected(specs="docs/proposals")
    base = init.base_of(found.starter)
    data = init.pack_data(found, base=base)
    assert data["work_source"] == {"kind": "specs"}
    assert data["dashboard"] == {"backlog": {"module_lane": "feature",
                                             "new_task": {"feature": ["new_module", "issue", "after"],
                                                          "bug": ["issue", "task", "after"]}}}
    text = init.render_pack(found, base=base)
    assert SPECS_COMMENT + "work_source:\n  kind: specs\ndashboard:\n  backlog:\n    module_lane: feature\n" in text
    assert yaml.safe_load(text) == data


def test_a_detected_spec_file_pattern_is_written_beside_the_specs_directory():
    found = _detected(specs="docs/proposals", spec_file="AA-{module}.md")
    base = init.base_of(found.starter)
    data = init.pack_data(found, base=base)
    assert data["project"]["docs"] == {"specs": "docs/proposals", "spec_file": "AA-{module}.md"}
    assert data["work_source"] == {"kind": "specs"}
    assert yaml.safe_load(init.render_pack(found, base=base)) == data


BACKLOG_DASHBOARD = {"backlog": {"module_lane": "feature",
                                 "new_task": {"feature": ["new_module", "issue", "after"],
                                              "bug": ["issue", "task", "after"]}}}


def test_no_specs_directory_writes_a_backlog_work_source():
    found = _detected(plans="docs/plans")
    base = init.base_of(found.starter)
    data = init.pack_data(found, base=base)
    assert data["work_source"] == {"kind": "backlog", "path": "backlog.yml"}
    assert data["dashboard"] == BACKLOG_DASHBOARD
    text = init.render_pack(found, base=base)
    assert yaml.safe_load(text) == data
    assert "backlog.yml lists every item" in text
    assert init.empty_backlog(found) is True


def test_a_specs_directory_keeps_the_specs_kind():
    found = _detected(specs="docs/proposals")
    base = init.base_of(found.starter)
    data = init.pack_data(found, base=base)
    assert data["work_source"] == {"kind": "specs"}
    assert "backlog.yml lists every item" not in init.render_pack(found, base=base)
    assert init.empty_backlog(found) is False


def test_a_backlog_file_on_the_base_branch_wins_over_a_specs_directory():
    found = dataclasses.replace(_detected(specs="docs/proposals"), backlog_file=True)
    base = init.base_of(found.starter)
    data = init.pack_data(found, base=base)
    assert data["work_source"] == {"kind": "backlog", "path": "backlog.yml"}
    assert data["dashboard"] == BACKLOG_DASHBOARD
    assert yaml.safe_load(init.render_pack(found, base=base)) == data
    assert init.empty_backlog(found) is False


def test_init_creates_an_empty_backlog_file(toy_repo):
    code, out = run_init(toy_repo)
    assert code == 0, out
    path = toy_repo / "backlog.yml"
    assert path.read_text(encoding="utf-8") == backlog_file.render([])
    assert backlog_file.read(path) == ([], [])
    assert f"wrote {path}" in out
    assert written(toy_repo)["work_source"] == {"kind": "backlog", "path": "backlog.yml"}
    assert out.index("agentflow backlog add <id> --title") < out.index("agentflow explain feature")  # an item first


def test_init_leaves_a_backlog_file_that_is_there(toy_repo):
    (toy_repo / "backlog.yml").write_bytes(b"mine: true\n")
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert (toy_repo / "backlog.yml").read_bytes() == b"mine: true\n"
    assert pack_file(toy_repo).exists()
    assert "backlog.yml was left as it is" in out


@pytest.mark.parametrize("kind", ["link-out", "dangling", "folder"])
def test_init_does_not_follow_a_symlinked_backlog_file(toy_repo, tmp_path, kind):
    path = toy_repo / "backlog.yml"
    outside = tmp_path / "outside.txt"
    if kind == "link-out":
        outside.write_bytes(b"keep me\n")
        path.symlink_to(outside)
    elif kind == "dangling":
        path.symlink_to(tmp_path / "nowhere.txt")
    else:
        path.mkdir()
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert pack_file(toy_repo).exists()
    if kind == "link-out":
        assert outside.read_bytes() == b"keep me\n"
    elif kind == "dangling":
        assert not (tmp_path / "nowhere.txt").exists()
    else:
        assert path.is_dir() and not list(path.iterdir())
    assert "backlog.yml was left as it is" in out


def test_init_reports_a_backlog_file_it_could_not_write(toy_repo, monkeypatch):
    real = init.safeio.write_new

    def refuse(path, text, *args, **kwargs):
        if Path(path).name == "backlog.yml":
            raise PermissionError(13, "no way\x1b[31m")
        return real(path, text, *args, **kwargs)

    monkeypatch.setattr(init.safeio, "write_new", refuse)
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert pack_file(toy_repo).exists() and not (toy_repo / "backlog.yml").exists()
    assert "backlog.yml was not written" in out and "\x1b" not in out


def test_init_offers_import_when_it_finds_specs(toy_repo):
    set_ci(toy_repo, [{"name": "Tests", "run": "pytest -q"}], files={"docs/proposals/a.md": "# A\n"})
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert not (toy_repo / "backlog.yml").exists()
    assert "agentflow backlog import --dry-run" in out
    assert written(toy_repo)["work_source"] == {"kind": "specs"}


def test_a_specs_directory_that_looks_like_a_reference_does_not_make_the_specs_kind():
    found = _detected(specs="@specs")  # dropped by `_checked`, so the work source would read the wrong folder
    data = init.pack_data(found, base=init.base_of(found.starter))
    assert data["work_source"] == {"kind": "backlog", "path": "backlog.yml"}


def test_a_base_branch_other_than_main_is_written(toy_repo):
    run_git(toy_repo, "branch", "-m", "main", "trunk")
    run_git(toy_repo, "config", "init.defaultBranch", "trunk")
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert written(toy_repo)["project"] == {"base_branch": "trunk", "fork_from": "trunk"}


def test_the_pack_has_the_permission_line_with_its_comment(toy_repo):
    code, out = run_init(toy_repo)
    assert code == 0, out
    text = pack_file(toy_repo).read_text(encoding="utf-8")
    assert f"# {PERMISSION_COMMENT}\nagents:\n  claude:\n    permission_mode: bypassPermissions\n" in text
    assert text.startswith("#")
    assert "gates_confirmed: false" in text


def test_a_value_that_looks_like_a_reference_is_dropped(toy_repo):
    set_ci(toy_repo, [{"name": "Ref", "run": "@x pytest"},
                      {"name": "Web tests", "working-directory": "@scope/web", "run": "npm test"},
                      {"name": "Tests", "run": "pytest -q"}])
    code, out = run_init(toy_repo)
    assert code == 0, out
    data = written(toy_repo)
    assert data["gates"] == {"tests": {"run": "pytest -q"}}
    assert data["gate_sets"] == {"verify": ["tests"], "build": ["tests"]}
    assert "`ref`" in out and "`web_tests`" in out and "@" in out
    load_config(pack_file(toy_repo), user=False)


def test_init_refuses_an_existing_pack_a_broken_symlink_and_a_symlinked_dir(toy_repo, tmp_path):
    message = "this repository already has a pack: edit it, or remove .agentflow to start over"
    folder = toy_repo / ".agentflow"
    folder.mkdir()
    (folder / "config.yaml").write_text("mine\n", encoding="utf-8")
    code, out = run_init(toy_repo)
    assert code == 1 and message in out and "init" in out
    assert (folder / "config.yaml").read_text(encoding="utf-8") == "mine\n"

    (folder / "config.yaml").unlink()
    (folder / "config.yaml").symlink_to(tmp_path / "nowhere.yaml")
    code, out = run_init(toy_repo, baseline=True)
    assert code == 1 and message in out
    assert not (tmp_path / "nowhere.yaml").exists() and not (tmp_path / "uv-calls").exists()

    (folder / "config.yaml").unlink()
    folder.rmdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    folder.symlink_to(elsewhere, target_is_directory=True)
    code, out = run_init(toy_repo)
    assert code == 1 and "symlink" in out and "init" in out
    assert list(elsewhere.iterdir()) == []


def test_the_starter_flag_overrides_detection(toy_repo):
    code, out = run_init(toy_repo, starter="docs-only")
    assert code == 0, out
    assert written(toy_repo)["starter"] == "docs-only"


def test_an_unknown_starter_flag_is_refused(toy_repo, monkeypatch, capsys):
    code, out = run_init(toy_repo, starter="../defaults")
    assert code == 1 and "init" in out and "unknown starter" in out
    assert not (toy_repo / ".agentflow").exists()
    monkeypatch.chdir(toy_repo)
    assert flow.main(["init", "--starter", "nope"]) == 1
    printed = capsys.readouterr().out
    assert "init" in printed and "unknown starter" in printed and "runner stopped" not in printed


def test_cli_init_in_a_linked_worktree_writes_into_the_main_checkout(toy_repo, tmp_path, monkeypatch, capsys):
    linked = tmp_path / "linked"
    run_git(toy_repo, "worktree", "add", "-q", "-b", "side", str(linked))
    monkeypatch.chdir(linked)
    assert flow.main(["init"]) == 0
    out = capsys.readouterr().out
    assert str(toy_repo) in out
    assert pack_file(toy_repo).is_file() and not (linked / ".agentflow").exists()
    assert flow.main(["init"]) == 1
    out = capsys.readouterr().out
    assert "init" in out and "already has a pack" in out and "runner stopped" not in out


# --- the baseline -----------------------------------------------------------------------------------------------------

def test_baseline_marks_a_failing_gate_red_and_drops_it_from_every_set(toy_repo, monkeypatch):
    rows = capture_rows(monkeypatch)
    set_ci(toy_repo, [{"name": "Style", "run": "test -f nope.cfg # lint"}, {"name": "Tests", "run": "test -f pyproject.toml"}])
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert statuses(rows) == {"sync": "pass", "style": "fail", "tests": "pass"}
    data = written(toy_repo)
    assert data["gates"] == {"style": {"run": "test -f nope.cfg # lint", "baseline": "red"},
                             "tests": {"run": "test -f pyproject.toml"}}
    assert data["gate_sets"] == {"setup": ["sync"], "build": [], "verify": ["tests"]}
    assert load_config(pack_file(toy_repo), user=False).gates["style"].baseline == "red"
    assert "style" in out and "fail" in out


def test_baseline_marks_a_failing_starter_gate_red_with_its_run(toy_repo, monkeypatch):
    rows = capture_rows(monkeypatch)
    set_ci(toy_repo, [{"name": "Hello", "run": "echo hi"}], files={
        "pyproject.toml": "[project]\nname = 'toy'\n[tool.pytest.ini_options]\naddopts = '-q'\n[tool.ruff]\nline-length = 100\n"})
    monkeypatch.setenv("FAKE_PYTEST_EXIT", "1")
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert statuses(rows) == {"sync": "pass", "ruff": "pass", "tests": "fail"}
    data = written(toy_repo)
    junit = "--junitxml=.pytest_cache/agentflow-junit.xml"
    assert data["gates"] == {"ruff": {"run": "uv run ruff check ."},
                             "tests": {"run": f"uv run pytest -q {junit}",  # the starter's gate, written whole, plus the mark
                                       "affected": {"run": f"uv run pytest -q {junit} {{paths}}",
                                                    "paths": ["**/test_*.py", "**/*_test.py"]},
                                       "report": ".pytest_cache/agentflow-junit.xml", "baseline": "red"}}
    assert data["gate_sets"] == {"setup": ["sync"], "build": ["ruff"], "verify": ["ruff"]}


def test_baseline_keeps_red_gates_in_verify_when_nothing_else_is_left(toy_repo):
    set_ci(toy_repo, [{"name": "Tests", "run": "test -f nope.txt"}])
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    data = written(toy_repo)
    assert data["gates"]["tests"] == {"run": "test -f nope.txt", "baseline": "red"}
    assert data["gate_sets"] == {"setup": ["sync"], "build": [], "verify": ["tests"]}
    assert "every verify gate fails on `main`: runs cannot pass verify until you fix them" in out


def test_a_failing_setup_is_an_error_and_reddens_nothing(toy_repo, monkeypatch):
    rows = capture_rows(monkeypatch)
    monkeypatch.setenv("FAKE_UV", "fail")
    set_ci(toy_repo, [{"name": "Tests", "run": "test -f nope.txt"}])
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert statuses(rows) == {"sync": "error", "tests": "not run"}
    assert "setup failed" in rows[0].note
    assert no_red(toy_repo)


@pytest.mark.parametrize("run", ["exit 127", "sleep 5"])
def test_an_environment_failure_is_an_error_not_red(toy_repo, monkeypatch, run):
    rows = capture_rows(monkeypatch)
    tiny_timeout(monkeypatch)
    set_ci(toy_repo, [{"name": "Tests", "run": f"{run} # test"}])
    started = time.monotonic()
    code, out = run_init(toy_repo, starter="docs-only", baseline=True)  # no setup gate to share the tiny timeout
    assert code == 0, out
    assert statuses(rows) == {"tests": "error"}, out
    assert no_red(toy_repo)
    assert time.monotonic() - started < 5 + 20  # the sleep was cut short by the timeout


def test_a_gate_with_a_missing_program_is_not_run(toy_repo, monkeypatch):
    rows = capture_rows(monkeypatch)
    set_ci(toy_repo, [{"name": "Tests", "run": "nosuchtool-xyz --test"}])
    code, out = run_init(toy_repo, starter="docs-only", baseline=True)
    assert code == 0, out
    assert statuses(rows) == {"tests": "not run"}
    assert "nosuchtool-xyz" in rows[0].note
    assert no_red(toy_repo)


def test_a_skipped_gate_is_not_red(toy_repo):
    cfg = load_config(PYTHON_CONFIG, user=False)
    cfg = dataclasses.replace(cfg, gates={"opt": Gate("opt", "false", when_exists="nope"), "ok": Gate("ok", "true")},
                              gate_sets={"setup": [], "build": ["opt"], "verify": ["opt", "ok"]})
    rows = init.baseline(cfg, toy_repo, "main", set(), io.StringIO())
    assert statuses(rows) == {"opt": "skipped", "ok": "pass"}
    assert worktrees(toy_repo) == [toy_repo]


def test_baseline_runs_on_the_base_branch_not_the_working_tree(toy_repo, monkeypatch):
    rows = capture_rows(monkeypatch)
    set_ci(toy_repo, [{"name": "Tests", "run": "test -f on_main.txt"}], files={"on_main.txt": "x\n"})
    run_git(toy_repo, "checkout", "-q", "-b", "wip")
    run_git(toy_repo, "rm", "-q", "on_main.txt")
    run_git(toy_repo, "commit", "-q", "-m", "drop it")
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert statuses(rows)["tests"] == "pass"
    assert not (toy_repo / "on_main.txt").exists()


def test_baseline_runs_without_the_callers_virtualenv(toy_repo, monkeypatch, tmp_path):
    rows = capture_rows(monkeypatch)
    for name in ("VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONPATH"):
        monkeypatch.setenv(name, str(tmp_path / "venv"))
    set_ci(toy_repo, [{"name": "Tests", "run": 'test -z "$VIRTUAL_ENV$CONDA_PREFIX$PYTHONPATH"'}])
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert statuses(rows)["tests"] == "pass"


def test_baseline_leaves_no_worktree_even_when_a_gate_times_out(toy_repo, monkeypatch):
    rows = capture_rows(monkeypatch)
    tiny_timeout(monkeypatch)
    set_ci(toy_repo, [{"name": "Tests", "run": "sleep 5 # test"}])
    code, out = run_init(toy_repo, starter="docs-only", baseline=True)
    assert code == 0, out
    assert statuses(rows) == {"tests": "error"} and "timed out" in rows[-1].note, out
    assert worktrees(toy_repo) == [toy_repo] and leftovers(toy_repo) == []
    assert git_status(toy_repo) == "?? .agentflow/config.yaml\n?? backlog.yml\n"


def test_baseline_cleans_up_its_own_leftover_and_keeps_other_worktrees(toy_repo, tmp_path):
    state = pack.state_dir(toy_repo)
    state.mkdir(parents=True, exist_ok=True)
    leftover = state / "baseline-old"
    other = tmp_path / "other-worktree"
    gone = tmp_path / "gone-worktree"  # someone else's worktree whose directory is gone: never pruned by init
    for path in (leftover, other, gone):
        run_git(toy_repo, "worktree", "add", "-q", "--detach", str(path), "main")
    shutil.rmtree(gone)
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert sorted(worktrees(toy_repo)) == sorted([toy_repo, other.resolve(), gone.resolve()])
    assert not leftover.exists() and leftovers(toy_repo) == []
    assert "prune" not in out


def test_a_leftover_git_will_not_remove_because_it_is_gone_is_pruned_and_said(toy_repo, monkeypatch):
    state = pack.state_dir(toy_repo)
    state.mkdir(parents=True, exist_ok=True)
    leftover = state / "baseline-old"
    run_git(toy_repo, "worktree", "add", "-q", "--detach", str(leftover), "main")
    shutil.rmtree(leftover)
    real = init._git

    def refusing(repo, *args, **kwargs):
        if args[:2] == ("worktree", "remove") and Path(args[-1]) == leftover:
            return 128, f"fatal: '{leftover}' is not a working tree"
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(init, "_git", refusing)
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert "git worktree prune" in out
    assert worktrees(toy_repo) == [toy_repo]


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_an_interrupted_baseline_writes_no_pack(toy_repo, monkeypatch, sig):
    set_ci(toy_repo, [{"name": "Tests", "run": "test -f pyproject.toml"}])
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    real = init.run_gates

    def interrupting(cfg, names, *args, **kwargs):
        if names == ["sync"]:
            return real(cfg, names, *args, **kwargs)
        handler = signal.getsignal(sig)
        assert callable(handler) and handler not in before.values(), "no handler: the signal would end the test"
        os.kill(os.getpid(), sig)
        time.sleep(5)  # the handler raises KeyboardInterrupt here
        pytest.fail("the signal did not interrupt the baseline")

    monkeypatch.setattr(init, "run_gates", interrupting)
    code, out = run_init(toy_repo, baseline=True)
    assert code != 0 and "interrupted" in out
    assert not (toy_repo / ".agentflow").exists()
    assert worktrees(toy_repo) == [toy_repo] and leftovers(toy_repo) == []
    assert {s: signal.getsignal(s) for s in before} == before


def test_a_pack_created_during_the_baseline_is_not_overwritten(toy_repo, monkeypatch):
    real = init.baseline

    def racing(*args, **kwargs):
        (toy_repo / ".agentflow").mkdir()
        pack_file(toy_repo).write_text("theirs\n", encoding="utf-8")
        return real(*args, **kwargs)

    monkeypatch.setattr(init, "baseline", racing)
    code, out = run_init(toy_repo, baseline=True)
    assert code == 1 and "already has a pack" in out
    assert pack_file(toy_repo).read_text(encoding="utf-8") == "theirs\n"


def test_init_reports_changed_git_config_and_hooks(toy_repo, monkeypatch):
    monkeypatch.setenv("FAKE_UV", "hooks")
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert "core.hookspath=x" in out
    assert "planted" in out


@pytest.mark.usefixtures("fakebin")
def test_init_on_an_unborn_repo_writes_a_pack_and_skips_the_baseline(tmp_path):
    repo = tmp_path / "fresh"
    repo.mkdir()
    run_git(repo, "init", "-q", "-b", "main")
    (repo / "pyproject.toml").write_text("[project]\nname = 'fresh'\n", encoding="utf-8")
    code, out = run_init(repo, baseline=True)
    assert code == 0, out
    assert "baseline not run" in out and "no commits" in out
    assert not (tmp_path / "uv-calls").exists()
    assert written(repo)["starter"] == "python-uv"


def test_init_prints_a_bash_allow_rule_for_the_bug_lane(toy_repo):
    set_ci(toy_repo, [{"name": "Tests", "run": "pytest -q tests"}])
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert "Bash(pytest -q *)" in out
    shutil.rmtree(toy_repo / ".agentflow")
    set_ci(toy_repo, [{"name": "Hello", "run": "echo hi"}], files={
        "pyproject.toml": "[project]\nname = 'toy'\n[tool.pytest.ini_options]\naddopts = '-q'\n"})
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert "Bash(uv run pytest *)" in out


def test_the_baseline_checkout_runs_no_hook(toy_repo, tmp_path):
    marker = tmp_path / "hook-ran"
    _script(toy_repo / ".git" / "hooks" / "post-checkout", f"touch {shlex.quote(str(marker))}\n")
    set_ci(toy_repo, [{"name": "Tests", "run": "test -f pyproject.toml"}])
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert not marker.exists()


# --- fix round 1 ------------------------------------------------------------------------------------------------------

def _cfg_with(gates: dict[str, str]):
    cfg = load_config(PYTHON_CONFIG, user=False)
    return dataclasses.replace(cfg, gates={n: Gate(n, run) for n, run in gates.items()},
                               gate_sets={"setup": [], "build": [], "verify": list(gates)})


def test_a_runner_that_could_not_start_its_tool_or_a_signal_death_is_an_error_not_red(toy_repo):
    cfg = _cfg_with({"spawn": "echo 'error: Failed to spawn: `nosuchtool`' >&2; exit 2",
                     "shell_said": "echo 'sh: 1: nosuchtool: not found'; exit 1",
                     "bash_said": "echo 'bash: nosuchtool: command not found'; exit 1",
                     "killed": "exit 137", "plain": "exit 1"})
    rows = init.baseline(cfg, toy_repo, "main", set(), io.StringIO())
    assert statuses(rows) == {"spawn": "error", "shell_said": "error", "bash_said": "error", "killed": "error",
                              "plain": "fail"}


@pytest.mark.parametrize("run,rule", [
    ("python -m pytest -q", "Bash(python -m pytest *)"),
    ("python3 -m pytest", "Bash(python3 -m pytest *)"),
    ("node --test", "Bash(node --test *)"),
    ("uv --frozen run pytest", "Bash(uv --frozen run pytest *)"),
    ('git -c core.whitespace=-blank-at-eol diff --check "$(git hash-object -t tree /dev/null)"',
     "Bash(git -c core.whitespace=-blank-at-eol diff *)"),
    ("uv run pytest -q", "Bash(uv run pytest *)"),
    ("npm run test", "Bash(npm run test *)"),
    ("pytest -q tests", "Bash(pytest -q *)"),
    ("ruff check .", "Bash(ruff check *)"),
    ("cd app && pytest -q", "Bash(pytest -q *)"),
    ("python script.py", None), ("python -X dev -m pytest", None), ("node test.js", None), ("node", None),
    ("git", None), ("git --no-pager", None), ("uv --frozen", None), ("bash -e -c 'pytest'", None),
    ("sh run-tests.sh", None), ("test -f x", None)])
def test_the_bash_allow_rule_is_never_a_bare_interpreter_or_dispatcher(run, rule):
    assert init._allow_rule(run) == rule


def test_the_docs_only_starter_gets_a_narrow_git_rule(toy_repo):
    set_ci(toy_repo, [{"name": "Hello", "run": "echo hi"}])
    code, out = run_init(toy_repo, starter="docs-only")
    assert code == 0, out
    assert "Bash(git -c core.whitespace=-blank-at-eol diff *)" in out and "Bash(git *)" not in out


def test_a_second_baseline_while_one_runs_refuses_and_leaves_the_others_worktree(toy_repo):
    import fcntl

    state = pack.state_dir(toy_repo)
    state.mkdir(parents=True, exist_ok=True)
    live = state / "baseline-live"  # the other init's worktree, in use
    run_git(toy_repo, "worktree", "add", "-q", "--detach", str(live), "main")
    with open(state / "init.lock", "a+") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        code, out = run_init(toy_repo, baseline=True)
    assert code == 1 and "init" in out and "another" in out
    assert live.is_dir() and live.resolve() in worktrees(toy_repo)
    assert not (toy_repo / ".agentflow").exists()
    code, out = run_init(toy_repo, baseline=True)  # the lock is free again
    assert code == 0, out


# --- final review fixes -----------------------------------------------------------------------------------------------

def test_baseline_runs_the_branch_not_a_tag_of_the_same_name(toy_repo, monkeypatch):
    rows = capture_rows(monkeypatch)
    set_ci(toy_repo, [{"name": "Tests", "run": "test -f on_main.txt"}], files={"on_main.txt": "x\n"})
    run_git(toy_repo, "checkout", "-q", "-b", "side")
    run_git(toy_repo, "rm", "-q", "on_main.txt")
    run_git(toy_repo, "commit", "-q", "-m", "not on main")
    run_git(toy_repo, "tag", "main")
    run_git(toy_repo, "checkout", "-q", "main")
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert statuses(rows)["tests"] == "pass"
    assert "a worktree of `main`" in out and "read from `main`" in out and "refs/heads" not in out


def test_a_docker_daemon_that_is_down_means_docker_gates_are_not_run(toy_repo, fakebin, monkeypatch):
    rows = capture_rows(monkeypatch)
    _script(fakebin / "docker", "exit 1\n")
    set_ci(toy_repo, [{"name": "Tests", "run": "docker compose run tests"}])
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert statuses(rows)["tests"] == "not run" and "docker" in rows[-1].note
    assert no_red(toy_repo)


def test_baseline_drops_the_callers_venv_from_path_and_git_variables(toy_repo, tmp_path, monkeypatch):
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    monkeypatch.setenv("VIRTUAL_ENV", str(venv_bin.parent))
    monkeypatch.setenv("PATH", f"{venv_bin}{os.pathsep}{os.environ['PATH']}")
    for name, value in (("GIT_DIR", toy_repo / ".git"), ("GIT_WORK_TREE", toy_repo),
                        ("GIT_INDEX_FILE", toy_repo / ".git" / "index")):
        monkeypatch.setenv(name, str(value))
    cfg = _cfg_with({"path": f'case ":$PATH:" in *":{venv_bin}:"*) exit 1 ;; esac',
                     "git_vars": 'test -z "$GIT_DIR$GIT_WORK_TREE$GIT_INDEX_FILE"'})
    rows = init.baseline(cfg, toy_repo, "refs/heads/main", set(), io.StringIO())
    assert statuses(rows) == {"path": "pass", "git_vars": "pass"}
    assert git_status(toy_repo) == ""


def test_terminal_escapes_from_the_repository_are_not_printed(toy_repo, monkeypatch, capsys):
    set_ci(toy_repo, [{"name": "Tests", "run": "\x1b[1Atool --test"}])
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert "\x1b" not in out and "\\x1b[1Atool" in out
    text = doctor.render([doctor.Check("gate:x\x1b[2J", "fail", "`\x1b[1A` is not on PATH", "install `\x1b[1A`")])
    assert "\x1b" not in text


def test_the_baseline_names_its_log_folder_when_a_gate_fails_or_errs(toy_repo):
    set_ci(toy_repo, [{"name": "Tests", "run": "test -f pyproject.toml"}])
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert "baseline-logs" not in out.split("baseline:\n")[-1]
    shutil.rmtree(toy_repo / ".agentflow")
    set_ci(toy_repo, [{"name": "Tests", "run": "test -f nope.txt"}])
    code, out = run_init(toy_repo, baseline=True)
    assert code == 0, out
    assert f"logs: {pack.state_dir(toy_repo) / 'baseline-logs'}" in out


def _workspace_file(workspace: dict) -> Path:
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"workspace": workspace}), encoding="utf-8")
    return path


def test_init_notes_a_repository_outside_the_workspace(toy_repo, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "other").mkdir(parents=True)
    run_git(elsewhere / "other", "init", "-q", "-b", "main")
    path = _workspace_file({"roots": [str(elsewhere)]})
    code, output = run_init(toy_repo)
    assert code == 0
    notes = [line for line in output.splitlines() if line.startswith("note:")]
    assert len(notes) == 1
    assert "workspace.roots" in notes[0] and str(path) in notes[0]
    assert output.rstrip("\n").endswith(notes[0])


def test_init_has_no_workspace_note_inside_the_workspace_or_without_one(toy_repo, tmp_path):
    _, plain = run_init(toy_repo)
    assert "workspace" not in plain.split("next steps:")[1] and plain.count(f"\nwrote {user_seed._shown(layers.user_config_path())}: workspace.roots is ") == 1
    (toy_repo / ".agentflow" / "config.yaml").unlink()
    _workspace_file({"roots": [str(toy_repo.parent)]})
    _, inside = run_init(toy_repo)
    assert "note: this repository is not in your workspace" not in inside


def test_init_has_no_workspace_note_when_the_user_file_does_not_load(toy_repo):
    _workspace_file({"roots": "not a list"})
    code, output = run_init(toy_repo)
    assert code == 0
    assert "not in your workspace" not in output


# --- the commented CI-evidence block ----------------------------------------------------------------------------------

NOTE = "CI job name not safe to propose as a check: skipped the verify block"


def _named_ci(job_name: str | None, run: str = "uv run pytest") -> dict[str, str]:
    job: dict = {"runs-on": "ubuntu-latest", "steps": [{"name": "Tests", "run": run}]}
    if job_name is not None:
        job = {"name": job_name, **job}
    text = yaml.safe_dump({"name": "CI", "on": "push", "jobs": {"test": job}}, sort_keys=False)
    return {".github/workflows/ci.yml": text}


def _found(job: str | None) -> detect.Detected:
    return detect.Detected(base_branch="main", base_ref=None, starter="python-uv", ci_test_job=job)


def test_init_writes_commented_verify_block(toy_repo):
    set_ci(toy_repo, [{"name": "Tests", "run": "uv run pytest"}], _named_ci("Unit tests"))
    code, out = run_init(toy_repo)
    assert code == 0, out
    text = pack_file(toy_repo).read_text(encoding="utf-8")
    assert "# verify:\n#   evidence: ci\n" in text
    assert '#   ci_checks: ["Unit tests"]\n' in text
    assert "verify" not in written(toy_repo)
    assert NOTE not in out


def test_init_no_block_without_job(toy_repo):
    set_ci(toy_repo, [{"name": "Style", "run": "ruff check ."}], _named_ci("Lint", "ruff check ."))
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert "# verify:" not in pack_file(toy_repo).read_text(encoding="utf-8")
    assert NOTE not in out
    assert "# verify:" not in init.render_pack(_found(None), base=init.base_of("python-uv"))


def test_init_block_follows_the_vuln_block():
    text = init.render_pack(_found("Unit tests"), base=init.base_of("python-uv"))
    assert text.rstrip().endswith('#   ci_checks: ["Unit tests"]')
    assert "# CI evidence: take CI's full suite as the verify evidence instead of running it here.\n" in text
    assert "# Confirm the check's name on a real PR before you turn it on.\n" in text


BAD_NAMES = ["a\nverify:\n  evidence: ci", "x # y", "${{ matrix.os }}", "", "a" * 101, "a\rb", "a\x07b", "a\x7fb"]


@pytest.mark.parametrize("bad", BAD_NAMES)
def test_init_skips_unsafe_ci_job_name(bad):
    found = _found(bad)
    text = init.render_pack(found, base=init.base_of(found.starter))
    assert "# verify:" not in text and "ci_checks" not in text
    assert "verify" not in yaml.safe_load(text)
    assert NOTE in init._checked(found)[3]


@pytest.mark.parametrize("bad", BAD_NAMES)
def test_init_never_writes_active_verify(toy_repo, bad):
    set_ci(toy_repo, [{"name": "Tests", "run": "uv run pytest"}], _named_ci(bad))
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert NOTE in out
    text = pack_file(toy_repo).read_text(encoding="utf-8")
    assert "# verify:" not in text
    assert "verify" not in written(toy_repo)
    assert load_config(pack_file(toy_repo), user=False).verify.evidence == "local"


def test_init_quotes_a_safe_name_with_a_colon_or_quote():
    text = init.render_pack(_found('Tests: "py" 3.12'), base=init.base_of("python-uv"))
    line = next(row for row in text.splitlines() if row.startswith("#   ci_checks:"))
    assert yaml.safe_load(line.removeprefix("#   ")) == {"ci_checks": ['Tests: "py" 3.12']}


def test_init_stops_when_the_host_is_off(toy_repo):
    from agentflow import integrations_run
    from agentflow.integrations import PARKED_LINE

    integrations_run._ORIGINS.clear()  # the repository's origin is read once per process
    run_git(toy_repo, "remote", "set-url", "origin", "https://dev.azure.com/contoso/Fabrikam/_git/toy")
    code, out = run_init(toy_repo)  # Azure DevOps is off by default
    assert code == 1
    assert PARKED_LINE["azure_devops"] in out
    assert not (toy_repo / ".agentflow").exists()
    assert not list(pack.state_dir(toy_repo).glob("init"))  # not even the provisional pack


def test_init_parks_a_ghe_origin_while_off(toy_repo):
    from agentflow import integrations_run
    from agentflow.integrations import PARKED_LINE

    integrations_run._ORIGINS.clear()
    run_git(toy_repo, "remote", "set-url", "origin", "https://github.contoso.com/fabrikam/toy.git")
    user = layers.user_config_path()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text("github_enterprise:\n  enabled: false\n  connections:\n"
                    "    - {hostname: github.contoso.com, organization: fabrikam, token: keychain}\n", encoding="utf-8")
    code, out = run_init(toy_repo)
    assert code == 1
    assert PARKED_LINE["github_enterprise"] in out
    assert not (toy_repo / ".agentflow").exists()


def test_init_writes_the_pack_when_the_host_is_on(toy_repo):
    from agentflow import integrations_run

    integrations_run._ORIGINS.clear()
    run_git(toy_repo, "remote", "set-url", "origin", "https://dev.azure.com/contoso/Fabrikam/_git/toy")
    user = layers.user_config_path()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text("azure_devops:\n  enabled: true\n", encoding="utf-8")
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert pack_file(toy_repo).is_file()


GITHUB_PACK = (
    "# agentflow pack, written by `agentflow init`. A setting not written here comes from the engine defaults or the\n"
    "# starter: `agentflow config show --effective` lists every value and the layer it comes from.\n"
    "# The gates are a proposal read from the repository: check `gates` and `gate_sets`, then set `gates_confirmed: true`.\n"
    "version: 2\nengine: '>=3,<4'\nstarter: python-uv\ngates_confirmed: false\n\n"
    "# runs are headless: this lets the agent use its tools; deny rules, hooks and agentflow's guards still bind. "
    "Without it, each gate and the bug lane's test command need a Bash allow rule in .claude/settings.json "
    "(validate lists them).\n"
    "agents:\n  claude:\n    permission_mode: bypassPermissions\n\n"
    "# the Backlog: backlog.yml lists every item; `agentflow backlog add` appends one, and `agentflow backlog import` "
    "builds it from spec files\n"
    "work_source:\n  kind: backlog\n  path: backlog.yml\n"
    "dashboard:\n  backlog:\n    module_lane: feature\n    new_task:\n      feature:\n      - new_module\n"
    "      - issue\n      - after\n      bug:\n      - issue\n      - task\n      - after\n"
)
AZURE_BLOCK = ("# Azure Repos is not known to keep refs/agentflow/claims over git, so a hand-written item's claim is a "
               "branch\nbacklog:\n  claim_ref: branch\n")


def test_render_pack_github_unchanged():
    d = detect.Detected(base_branch="main", base_ref=None, starter="python-uv", ci_test_job=None)
    base = init.base_of("python-uv")
    assert init.render_pack(d, base=base) == GITHUB_PACK
    assert init.render_pack(d, base=base, azure_repos=False) == GITHUB_PACK


def test_render_pack_azure_repos_claim_ref():
    d = detect.Detected(base_branch="main", base_ref=None, starter="python-uv", ci_test_job=None)
    text = init.render_pack(d, base=init.base_of("python-uv"), azure_repos=True)
    assert text == GITHUB_PACK + "\n" + AZURE_BLOCK
    assert init.pack_data(d, base=init.base_of("python-uv"), azure_repos=True)["backlog"] == {"claim_ref": "branch"}
    assert "backlog" not in init.pack_data(d, base=init.base_of("python-uv"))


def test_the_baseline_signals_come_from_the_seam(monkeypatch):
    from agentflow import platform_compat

    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGUSR1)}
    monkeypatch.setattr(platform_compat, "hangup_signals", lambda: (signal.SIGUSR1,))
    with init._Interrupts():
        assert callable(signal.getsignal(signal.SIGTERM)) and signal.getsignal(signal.SIGTERM) != before[signal.SIGTERM]
        assert callable(signal.getsignal(signal.SIGUSR1)) and signal.getsignal(signal.SIGUSR1) != before[signal.SIGUSR1]
        assert signal.getsignal(signal.SIGHUP) == before[signal.SIGHUP]  # not on the seam's list here
    assert {s: signal.getsignal(s) for s in before} == before


def test_the_baseline_lock_does_not_wait_and_refuses_a_symlink(tmp_path):
    first = init._lock(tmp_path)
    try:
        with pytest.raises(init.BaselineBusy):
            init._lock(tmp_path)
    finally:
        os.close(first)
    (tmp_path / "other").write_text("", encoding="utf-8")
    link = tmp_path / "elsewhere"
    link.mkdir()
    (link / "init.lock").symlink_to(tmp_path / "other")
    with pytest.raises(OSError):
        init._lock(link)
