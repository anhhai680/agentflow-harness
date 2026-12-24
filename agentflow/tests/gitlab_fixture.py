"""The flow fixture of a GitLab run (issue-280), the counterpart of `azure_fixture.py`: `flow_repo` as a repository whose
forge is GitLab, served by `fake_gitlab`. The real `origin` stays the fixture's bare repository; only the URL the engine
reads for host detection is the GitLab one."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from conftest import deep_merge, run_git
from fake_gitlab import env as gitlab_env
from test_git_auth_gitlab import write_gitlab_user

from agentflow import integrations_run

HOSTNAMES = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
TOKEN_ENV = "AGENTFLOW_GITLAB_TEST_PAT"
SENTINEL = "GL-SENTINEL-TOKEN-flow-5d1e"
_PACK = {
    "gate_sets": {"build": ["ok"], "verify": ["ok"], "setup": []},
    "ci": {"poll_s": 0, "appear_min": 0, "timeout_min": 0},
    "autonomy": {"residual_findings": "carry"},  # no issue can be filed on GitLab until L5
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
    patch: dict | None = None,
) -> None:
    """Make `flow` (a `FlowRepo`) the GitLab `project` of a `kind` host, served by `fake`: the user file (one connection
    for the project's top group), the token and the seam in the environment, the project's URL as `origin` for host
    detection, a bare `origin` that takes push options, the `feature` lane on autopilot, and a `gh` that fails the test.
    `token="env"` gives the connection `token: env:<TOKEN_ENV>` and the sentinel in that variable; any other value is
    written as the connection's token source."""
    hostname = HOSTNAMES[kind]
    write_gitlab_user(kind, token=f"env:{TOKEN_ENV}" if token == "env" else token, git_auth=git_auth,
                      path=project.split("/")[0], hostname=hostname)
    if token == "env":
        monkeypatch.setenv(TOKEN_ENV, SENTINEL)
    for name, value in gitlab_env(fake).items():
        monkeypatch.setenv(name, value)
    fake.serve(project)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: f"https://{hostname}/{project}.git")
    run_git(flow.origin, "config", "receive.advertisePushOptions", "true")
    flow.configure(deep_merge(_PACK, patch or {}), autopilot=True)
    _refuse_gh(flow.root.parent / "no-gh", monkeypatch)


def _refuse_gh(folder: Path, monkeypatch) -> None:
    """Put a `gh` that only exits 1 first on `PATH`, for a child process, and fail the test when this process starts
    `gh` (which also covers Windows, where a script is not found as `gh`)."""
    folder.mkdir()
    script = folder / "gh"
    script.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")

    class NoGh(subprocess.Popen):
        def __init__(self, args, *rest, **kwargs) -> None:
            program = args if isinstance(args, (str, bytes, os.PathLike)) else args[0]
            if Path(os.fsdecode(program)).stem == "gh":
                pytest.fail(f"a GitLab repository called gh: {args}")
            super().__init__(args, *rest, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", NoGh)
