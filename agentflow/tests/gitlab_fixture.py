"""The flow fixture of a GitLab run (issue-280), the counterpart of `azure_fixture.py`: `flow_repo` as a repository whose
forge is GitLab, served by `fake_gitlab`. The real `origin` stays the fixture's bare repository; only the URL the engine
reads for host detection is the GitLab one."""

from __future__ import annotations

import os
import shlex
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import deep_merge, run_git
from fake_gitlab import env as gitlab_env
from test_azure_repos_run import script, to_ship
from test_ci import go
from test_git_auth_gitlab import write_gitlab_user

from agentflow import (
    ci_conflict_lane,
    ci_gitlab_lane,
    ci_lane,
    forge_gitlab,
    gitlab_auth,
    integrations_run,
    token_store,
    tracker_gitlab,
)
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, start
from agentflow.state import Run

HOSTNAMES = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
TOKEN_ENV = "AGENTFLOW_GITLAB_TEST_PAT"
SENTINEL = "GL-SENTINEL-TOKEN-flow-5d1e"
_PACK = {
    "gate_sets": {"build": ["ok"], "verify": ["ok"], "setup": []},
    "ci": {"poll_s": 0, "appear_min": 0, "timeout_min": 0},
    "autonomy": {"residual_findings": "carry"},  # a run files no issue unless a test asks for it
    "backlog": {"claim_ref": "branch"},
}


def setup(
    flow,
    monkeypatch,
    fake,
    *,
    kind: str = "gitlab",
    token: str = "env",
    git_auth: str = "token",
    project: str = "fabrikam/platform/api",
    origin: str | None = None,
    patch: dict | None = None,
) -> None:
    """Make `flow` (a `FlowRepo`) the GitLab `project` of a `kind` host, served by `fake`: the user file (one connection
    for the project's top group), the token and the seam in the environment, `origin` (by default the project's HTTPS
    URL) as what host detection reads, a bare `origin` that takes push options and gives `fake` the head of each branch,
    the `feature` lane on autopilot, and a `gh` that records its call in `gh_log(flow)` and fails. `token="env"` gives
    the connection `token: env:<TOKEN_ENV>` and the sentinel in that variable; any other value is written as the
    connection's token source."""
    hostname = HOSTNAMES[kind]
    write_gitlab_user(kind, token=f"env:{TOKEN_ENV}" if token == "env" else token, git_auth=git_auth,
                      path=project.split("/")[0], hostname=hostname)
    if token == "env":
        monkeypatch.setenv(TOKEN_ENV, SENTINEL)
    for name, value in gitlab_env(fake).items():
        monkeypatch.setenv(name, value)
    fake.serve(project)
    fake.head_of = lambda branch: run_git(flow.origin, "rev-parse", f"refs/heads/{branch}").strip()
    url = origin or f"https://{hostname}/{project}.git"
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)
    run_git(flow.origin, "config", "receive.advertisePushOptions", "true")
    flow.configure(deep_merge(_PACK, patch or {}), autopilot=True)
    _refuse_gh(gh_log(flow), monkeypatch)


def clock(monkeypatch, fake) -> None:
    """The clock of `ci_lane`, `ci_conflict_lane`, `ci_gitlab_lane`, `forge_gitlab` and `tracker_gitlab`: `sleep(s)` moves
    both clocks on by `s` and takes `fake`'s pipelines to their next moment, and reading a clock moves nothing, so one
    poll sees one state. The global `time` module is untouched."""
    marks = {"monotonic": 0.0, "time": time.time()}

    def sleep(seconds: float) -> None:
        for name in marks:
            marks[name] += seconds
        fake.tick()

    stopped = SimpleNamespace(monotonic=lambda: marks["monotonic"], time=lambda: marks["time"], sleep=sleep)
    for module in (ci_lane, ci_conflict_lane, ci_gitlab_lane, forge_gitlab, tracker_gitlab):
        monkeypatch.setattr(module, "time", stopped)


def issue_to_ship(flow, number: str = "7", acts: dict | None = None, on_start=None) -> tuple[Run, str]:
    """`to_ship` for a run that starts from issue `number` of the served project."""
    script(flow, acts)
    run = start(flow.cfg, flow.root, "feature", {"module": "demo", "issue": number}, RunOptions())
    if on_start is not None:
        on_start(run)
    status = go(flow, run)
    while status == "awaiting_approval":
        approve(run, run.state["waiting"]["phase"], by="me")
        status = go(flow, run)
    return run, status


def file_token_run(flow, monkeypatch, fake, *, patch: dict | None = None) -> tuple[Run, str]:
    """A feature run whose connection says `token: file`, the sentinel in that owner-only file. Returns `(run, status)`
    as `to_ship` does."""
    setup(flow, monkeypatch, fake, token="file", patch=patch)
    conn = integrations_run.gitlab_connection_for(flow.root, flow.cfg)
    token_store.write_file(gitlab_auth.token_file(conn), SENTINEL, AssertionError)
    return to_ship(flow)


def gh_log(flow) -> Path:
    """Where the fixture's `gh` records its calls; it does not exist while none came."""
    return flow.root.parent / "no-gh" / "calls.log"


def _refuse_gh(log: Path, monkeypatch) -> None:
    """Put a `gh` that records its arguments in `log` and exits 1 first on `PATH`, for a child process, and fail the
    test when this process starts `gh` (which also covers Windows, where a script is not found as `gh`)."""
    log.parent.mkdir()
    script = log.parent / "gh"
    script.write_text(f"#!/bin/sh\necho \"gh $*\" >> {shlex.quote(log.as_posix())}\nexit 1\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{log.parent}{os.pathsep}{os.environ['PATH']}")

    class NoGh(subprocess.Popen):
        def __init__(self, args, *rest, **kwargs) -> None:
            program = args if isinstance(args, (str, bytes, os.PathLike)) else args[0]
            if Path(os.fsdecode(program)).stem == "gh":
                pytest.fail(f"a GitLab repository called gh: {args}")
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", NoGh)
