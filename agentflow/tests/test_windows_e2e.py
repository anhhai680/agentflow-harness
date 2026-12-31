"""Native Windows, end to end (issue #237): the `windows` CI job's own tests. Every test here runs only on Windows.

`init` on a pack-less toy repository, `validate`, `explain` and a dry run on the fixture pack, one full run of the
fake agent that finishes, one on a GitLab repository with a token file, the `sh` that gates run under, and an agent
that `PATH` holds only as a `.cmd`. Every test works in a folder named `Đồ án` (issue 341). The rest of the suite runs
on POSIX only."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import gitlab_fixture
import pytest

from agentflow import doctor, gates, lanes, platform_compat, platform_report, platform_run
from agentflow.config import load_config
from agentflow.flow import main
from agentflow.run_cli import _preflight
from agentflow.hitl import approve
from conftest import PYTHON_CONFIG, run_git
from fake_gitlab import FakeGitLab
from test_pipeline import PIPE, PLAN, PLAN_PATH, begin, go
from test_plug_and_play import toy

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the native Windows end-to-end run")

DONE = {"status": "done", "summary": "did it"}


@pytest.fixture
def tmp_path(tmp_path):
    """Every repository here is under a folder git prints in UTF-8 and a Windows code page can't decode."""
    folder = tmp_path / "Đồ án"
    folder.mkdir()
    return folder


@pytest.fixture
def pipe(flow_repo):
    flow_repo.configure(PIPE)
    return flow_repo


def _tail(path: Path, chars: int = 2000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-chars:]
    except OSError as error:
        return f"<unreadable: {error}>"


def held_report(run) -> str:
    """Why an agent call was held: the events that say it, and the stderr and stream of each of its calls."""
    kinds = {"agent_started", "agent_exited", "run_held", "step_stopped", "platform_degraded"}
    lines = [f"{e['type']}: { {k: v for k, v in e.items() if k not in ('type', 'ts')} }"
             for e in run.events.read() if e["type"] in kinds]
    for path in sorted((run.dir / "transcripts").glob("*")):
        lines.append(f"--- {path.name} (tail)\n{_tail(path)}")
    return "the fake agent's call was held instead of finishing:\n" + "\n".join(lines)


@pytest.fixture(autouse=True)
def fail_on_hold(monkeypatch):
    """A held call backs off for minutes with no cap, so a call that dies here would hang the job until its timeout
    with nothing in the log. Fail at once, with the reason."""
    def fail(self, until):
        raise AssertionError(held_report(self.run))

    monkeypatch.setattr(lanes.Executor, "_wait_until", fail)


def test_init_writes_a_pack_on_a_packless_repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    repo = toy("docs", tmp_path)
    assert not (repo / ".agentflow").exists()
    assert main(["-C", str(repo), "init"]) == 0
    assert (repo / ".agentflow" / "config.yaml").is_file()
    assert main(["-C", str(repo), "validate"]) == 0


def test_an_agent_installed_only_as_a_cmd_is_refused(tmp_path, monkeypatch):
    npm = tmp_path / "npm"
    npm.mkdir()
    (npm / "agentflow-npm-only.cmd").write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setenv("PATH", f"{npm}{os.pathsep}{os.environ['PATH']}")
    with pytest.raises(FileNotFoundError):  # why it is refused: the bare name doesn't start a `.cmd`
        subprocess.run(["agentflow-npm-only"], check=False)
    cfg = load_config(PYTHON_CONFIG)
    for name, spec in cfg.agents.items():
        spec.enabled = name == "claude"
    cfg.agents["claude"].command = ["agentflow-npm-only"]

    assert "can't start" in (_preflight(cfg) or "")
    assert doctor.agent_check(cfg, tmp_path, "claude").status == "fail"


def test_validate_explain_and_dry_run_on_the_python_pack(pack_repo_python, monkeypatch, capsys):
    monkeypatch.chdir(pack_repo_python)
    assert main(["validate"]) == 0
    assert "0 warnings" in capsys.readouterr().out
    assert main(["explain", "feature", "--module", "demo"]) == 0
    assert main(["run", "feature", "--module", "demo", "--dry-run"]) == 0
    assert "verify" in capsys.readouterr().out


def test_a_full_fake_agent_run_finishes(pipe):
    pipe.script({"plan/plan": [{"write": {PLAN_PATH: PLAN}, "result": DONE}]})
    run = begin(pipe, from_phase="plan", to_phase="verify")
    for phase in ("plan", "build", "verify"):
        assert go(pipe, run) == "awaiting_approval" and run.state["waiting"]["phase"] == phase
        approve(run, phase, by="me")
    assert go(pipe, run) == "done"
    state = run.refresh()
    assert state["status"] == "done" and len(pipe.events(run, "run_finished")) == 1

    worktree = Path(state["worktree"])
    assert int(run_git(worktree, "rev-list", "--count", f"{state['base_sha']}..HEAD").strip()) >= 1
    assert PLAN_PATH in run_git(worktree, "ls-tree", "-r", "--name-only", "HEAD").split()  # the runner committed it
    ran = [g for results in state["gates"].values() for g in results]
    assert ran and all(g["passed"] for g in ran if not g["skipped"])
    (degraded,) = pipe.events(run, "platform_degraded")
    assert degraded["guarantees"]


def test_a_gitlab_run_with_a_file_token_finishes(flow_repo, monkeypatch):
    with FakeGitLab() as served:
        run, status = gitlab_fixture.file_token_run(flow_repo, monkeypatch, served)
        assert status == "done", run.state["waiting"]
        [mr] = served.mrs
        assert mr["draft"] is False and mr["state"] == "opened"
        assert len([e for e in run.events.read() if e["type"] == "ci_watching"]) == 1
        assert any(r["path"].endswith("/jobs") for r in served.requests)  # its passing pipeline was read


def test_shell_command_uses_git_for_windows_sh(tmp_path):
    argv, shell = platform_compat.shell_command("test -f x")
    assert argv[0].lower().endswith("sh.exe") and not shell
    assert gates._shell("test -f x", tmp_path, 30)[0] == 1
    (tmp_path / "x").write_text("", encoding="utf-8")
    assert gates._shell("test -f x", tmp_path, 30)[0] == 0


def test_doctor_reports_the_real_windows_guarantees():
    got = platform_report.rows()
    assert platform_run.ON_WINDOWS and len(got) == 10
    assert got[0][:3] == ("platform", "warn", "Windows support: experimental")
    name, status, detail, _ = got[-1]
    assert (name, status) == ("gate shell", "ok")
    assert Path(detail.removeprefix("full: ").removesuffix(" runs gate and condition commands")).is_file()
    payload = set(platform_run.guarantees())
    for g, row in zip(platform_report.ROWS[:-1], got[1:-1], strict=True):
        assert row[2].startswith("degraded: " if payload & set(g.c1) else "full: ")
