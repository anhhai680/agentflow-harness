"""The four rows of the host switch table, mid-run, and the secret sentinel (issue-156, slice A2: the spec's success
criteria 1 to 5). Each test starts from the user file's switches, as a person sets them in Your settings."""

from __future__ import annotations

import dataclasses
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import test_claim_runs
import test_dashboard
import test_integrations_run
import test_issue_status
import yaml
from conftest import ROOT, run_git, user_config_file
from fake_ado import SENTINEL, FakeAdo, leaks
from fake_ado import env as ado_env

from agentflow import config_edit, doctor, flow, integrations_run, layers, module_queue, run_cap
from agentflow.config import load_config
from agentflow.config_validate import validate
from agentflow.governor_lane import GovernorLane
from agentflow.hitl import approve
from agentflow.host_lane import HostLane
from agentflow.integrations import (
    BOTH_OFF,
    GITHUB_ONLY,
    PARKED_LINE,
    Hosts,
    Switches,
)
from agentflow.pipeline import RunOptions, advance, start, start_refusal
from agentflow.state import runs_root

# Fixtures the tests of other files define, under their own names.
cflow = test_claim_runs.cflow
dash = test_dashboard.dash
bdash = test_dashboard.bdash
idash = test_dashboard.idash
issue_gh = test_issue_status.gh

ORG = "https://dev.azure.com/contoso"
PROJECT = ORG + "/Fabrikam"
AZURE_ORIGIN = PROJECT + "/_git/r"
TOKEN_VAR = "AF_SWITCH_PAT"
URL = "https://github.com/acme/repo/pull/42"
PASS = {"checks": [{"name": "backend", "state": "SUCCESS", "bucket": "pass",
                    "link": "https://github.com/acme/repo/actions/runs/1/job/2"}]}
PIPE = {"gate_sets": {"build": ["ok"], "verify": ["ok"], "setup": []},
        "ci": {"poll_s": 0, "appear_min": 0, "timeout_min": 0}}
SPEC, PLAN = "docs/specs/SPEC-demo.md", "docs/plans/2026-10-29-demo.md"
LANE_ACTS = {
    "define/draft": [{"write": {SPEC: "# Spec: `demo`\n\n**Status: approved** 2026-10-01\n\n## Open Questions\n\n"
                                      "None for this module.\n"},
                      "result": {"status": "done", "summary": "drafted"}}],
    "plan/plan": [{"write": {PLAN: "# Plan: demo\n\n### Task 1: One\n\n**Depends on:** none\n\n- [ ] **Step 1: Do it**\n"},
                   "result": {"status": "done", "summary": "planned"}}],
}
ADO_MODULES = ("agentflow.ado_http", "agentflow.ado_auth")
GITHUB_MODULES = ("agentflow.forge_github", "agentflow.tracker_github")


# --------------------------------------------------------------------------- helpers


def user(github: bool = True, azure: bool = False, connection: bool = False, git_auth: str = "credential_manager") -> None:
    """The user file's switches (and, with `connection`, one Azure DevOps connection whose token is in `$TOKEN_VAR`)."""
    text = f"github:\n  enabled: {str(github).lower()}\nazure_devops:\n  enabled: {str(azure).lower()}\n"
    if connection:
        text += f"  connections:\n    - url: {PROJECT}\n      token: env:{TOKEN_VAR}\n      git_auth: {git_auth}\n"
    user_config_file().write_text(text, encoding="utf-8")


def azure_origin(flow_repo, monkeypatch, patch: dict | None = None):
    """`flow_repo` as an Azure Repos repository: an Azure `origin` and `forge.host: azure_repos` (the fixture's pack
    sits outside the repository, so `load_config` does not read its `origin`). Returns the loaded config."""
    monkeypatch.setattr(integrations_run, "_ORIGINS", {})  # the origin is read once per path per process
    run_git(flow_repo.root, "remote", "set-url", "origin", AZURE_ORIGIN)
    return flow_repo.configure({"forge": {"host": "azure_repos"}, **(patch or {})})


def scripted_ado(fake: FakeAdo) -> None:
    """Answer every call doctor and the panel make for `PROJECT`'s repository `r`."""
    fake.reply("GET", "/contoso/_apis/connectionData", 200, {"authenticatedUser": {}})
    fake.reply("GET", "/contoso/Fabrikam/_apis/git/repositories/r", 200, {"name": "r"})
    fake.reply("GET", "/contoso/Fabrikam/_apis/git/repositories", 200, {"value": []})
    fake.reply("GET", "/contoso/Fabrikam/_apis/build/builds", 200, {"value": []})
    fake.reply("POST", "/contoso/Fabrikam/_apis/wit/wiql", 200, {"workItems": []})
    fake.reply("GET", "/contoso/Fabrikam/_apis/wit/workitemtypes", 200, {"value": [{"name": "User Story"}]})  # `ado boards`


def seam(fake: FakeAdo, monkeypatch) -> None:
    for name, value in ado_env(fake).items():
        monkeypatch.setenv(name, value)


def lane(flow_repo, patch: dict | None = None):
    """The `feature` lane as shipped (autopilot), a passing CI and a script that drafts the spec and the plan."""
    flow_repo.configure({**PIPE, **(patch or {})}, autopilot=True)
    flow_repo.script(LANE_ACTS)
    return flow_repo.cfg


@pytest.fixture
def fake_checks(gh, tmp_path, monkeypatch) -> Path:
    """The fake `gh` (its argv log is the returned path) that reports passing checks."""
    checks = tmp_path / "checks.json"
    checks.write_text(json.dumps([PASS]), encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    monkeypatch.setenv("FAKE_GH_URL", URL)
    return gh


def finish_lane(run, cfg) -> tuple[str, list[str]]:
    """Advance `run` to its end, approving define and plan as a person would: `(status, phases asked)`."""
    asked: list[str] = []
    status = advance(run, cfg, RunOptions())
    while status == "awaiting_approval":
        asked.append(run.state["waiting"]["phase"])
        approve(run, asked[-1], by="me")
        status = advance(run, cfg, RunOptions())
    return status, asked


def gh_calls(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def written_text(folder: Path) -> str:
    """Every file under `folder`, read as text, joined: what a secret scan looks at."""
    parts: list[str] = []
    for path in sorted(folder.rglob("*")):
        if path.is_file() and not path.is_symlink():
            parts.append(path.read_bytes().decode("utf-8", "replace"))
    return "\n".join(parts)


PROCESS = """
import json, sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from agentflow import keepawake
keepawake.inhibitor_argv = lambda pid, platform=None: None
from agentflow.config import load_config
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, advance, start
cfg, repo = load_config(Path(sys.argv[2])), Path(sys.argv[3])
run = start(cfg, repo, "feature", {"module": "demo"}, RunOptions())
asked, status = [], advance(run, cfg, RunOptions())
while status == "awaiting_approval":
    asked.append(run.state["waiting"]["phase"])
    approve(run, asked[-1], by="me")
    status = advance(run, cfg, RunOptions())
print(json.dumps({"status": status, "asked": asked,
                  "loaded": sorted(m for m in sys.modules if m in ("agentflow.ado_http", "agentflow.ado_auth"))}))
"""

PROBE = """
import contextlib, faulthandler, io, json, sys, threading
faulthandler.dump_traceback_later(100, exit=True)
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from agentflow import dashboard, doctor, flow, keepawake, module_queue
keepawake.inhibitor_argv = lambda pid, platform=None: None
from agentflow.config import load_config
from agentflow.config_validate import validate
root, cfg_path, bare = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
cfg = load_config(cfg_path)
out = {"validate": [[i.level, i.message] for i in validate(cfg, root) if i.level == "error"]}
real = doctor.run_bounded
def serve(argv, cwd, env=None):
    if argv[-3:] == ["ls-remote", "origin", "HEAD"]:
        argv = [*argv[:-2], bare, argv[-1]]
    return real(argv, cwd, env)
doctor.run_bounded = serve
out["doctor"] = [[c.name, c.status, c.detail] for c in doctor.run_checks(cfg, root)]
with contextlib.redirect_stdout(io.StringIO()):
    out["status_rc"] = flow.main(["status", "--config", str(cfg_path)])
said, started = [], []
out["queue_rc"] = module_queue.run_queue(cfg, root, 5, lambda m: started.append(m) or "r", once=True, log=said.append)
out["queue"], out["started"] = said, started
server = dashboard.make_server(root, cfg, "127.0.0.1", 0, "k" * 40)
dashboard.refresh_once(server)
threading.Thread(target=server.serve_forever, daemon=True).start()
server.close()
err = io.StringIO()
with contextlib.redirect_stderr(err):
    out["start_rc"] = flow.main(["run", "feature", "--module", "x", "--dry-run", "--config", str(cfg_path)])
out["start_err"] = err.getvalue()
out["loaded"] = sorted(m for m in sys.modules if m in ("agentflow.forge_github", "agentflow.tracker_github"))
print(json.dumps(out))
"""


def subprocess_json(code: str, *args: object, cwd: Path) -> dict:
    done = subprocess.run([sys.executable, "-I", "-c", code, str(ROOT), *map(str, args)], cwd=cwd, capture_output=True,
                          text=True, timeout=150, env=dict(os.environ))
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


# --------------------------------------------------------------------------- GitHub on, Azure off (the default)


def test_github_on_azure_off_full_lane(flow_repo, fake_checks, monkeypatch):
    """A GitHub repository runs the whole `feature` lane, and the Azure modules are never imported."""
    with FakeAdo() as azure:
        seam(azure, monkeypatch)
        cfg = lane(flow_repo)
        found = subprocess_json(PROCESS, cfg.path, flow_repo.root, cwd=flow_repo.root)
        assert azure.requests == []
    assert found == {"status": "done", "asked": ["define", "plan"], "loaded": []}
    assert any(call[:2] == ["pr", "create"] for call in gh_calls(fake_checks))
    assert any(call[:2] == ["pr", "ready"] for call in gh_calls(fake_checks))


def test_github_on_azure_off_parks_azure_repos(idash, monkeypatch, capsys):
    """An Azure Repos repository with Azure DevOps off is parked everywhere, with the one parked line."""
    line = PARKED_LINE["azure_devops"]
    test_dashboard.azure_repos(idash, monkeypatch)  # an Azure origin and the pair; Azure DevOps stays off
    cfg = idash.flow.configure({"issues": {"sync_label": "agentflow"}, "forge": {"host": "azure_repos"}})  # the CLI reads it
    idash.server.cfg = cfg
    root = idash.flow.root
    assert [i.message for i in validate(cfg, root) if i.level == "error"] == [line]
    rows = doctor.run_checks(cfg, root)
    assert (rows[0].name, rows[0].status, rows[0].detail) == ("integrations", "fail", line)  # the first row, failing
    assert not [c for c in rows if c.name == "gh" or c.name.startswith("ado ")]
    assert flow.main(["run", "feature", "--module", "x", "--config", str(cfg.path)]) == 2
    assert line in capsys.readouterr().err
    said: list[str] = []
    started: list[str] = []
    assert module_queue.run_queue(cfg, root, 5, lambda m: started.append(m) or "r", once=True, log=said.append) == 0
    assert said.count(line) == 1 and started == []
    code, _, body = idash.post("/api/backlog/start", {"item": "issue:12"})
    assert code == 409 and test_dashboard.payload(body) == {"error": line}
    test_dashboard.settle(idash)
    assert idash.fake.calls == []  # no agent call, no run


# --------------------------------------------------------------------------- GitHub off, Azure on


def test_github_off_azure_on(flow_repo, gh, tmp_path, monkeypatch):
    """A GitHub repository is parked; an Azure Repos one is usable. Nothing in a
    process that never has GitHub on loads or calls it."""
    monkeypatch.setenv(TOKEN_VAR, SENTINEL)
    user(github=False, azure=True, connection=True)
    bare = tmp_path / "served.git"
    run_git(tmp_path, "init", "-q", "--bare", str(bare))  # what `git ls-remote origin` reads instead of Azure
    # a GitHub repository (the fixture's own `origin`): parked, with the GitHub line
    github_cfg = flow_repo.configure()
    assert [i.message for i in validate(github_cfg, flow_repo.root) if i.level == "error"] == [PARKED_LINE["github"]]
    assert integrations_run.parked(github_cfg, flow_repo.root).line == PARKED_LINE["github"]
    # an Azure Repos repository against the fake server
    with FakeAdo() as azure:
        scripted_ado(azure)
        seam(azure, monkeypatch)
        cfg = azure_origin(flow_repo, monkeypatch)
        # the dashboard's refresh runs `git pull|fetch origin` against the fake Azure URL: refuse it at once
        # instead of waiting on a real network that may drop packets (the fake server on 127.0.0.1 stays direct)
        for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, "http://127.0.0.1:9")
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
        found = subprocess_json(PROBE, flow_repo.root, cfg.path, bare, cwd=flow_repo.root)
        assert azure.requests  # doctor reached the fake server, with a token
        assert all(request["auth"] for request in azure.requests)
    assert found["validate"] == [], found["validate"]
    rows = {name: (status, detail) for name, status, detail in found["doctor"]}
    assert rows["integrations"][0] == "ok", rows["integrations"]
    assert [status for name, status, _ in found["doctor"] if name.startswith("ado ")] == ["ok"] * 8  # incl. `ado boards`
    assert rows["ado boards"][0] == "ok", rows["ado boards"]
    assert "gh" not in rows
    assert found["status_rc"] == 0
    assert found["queue_rc"] == 0 and not any("not supported yet" in line for line in found["queue"])
    assert found["start_rc"] == 0 and "not supported yet" not in found["start_err"]  # Azure Repos runs are accepted
    assert found["loaded"] == []  # neither GitHub module was imported by any of it
    assert gh_calls(gh) == []  # and no `gh` ran


# --------------------------------------------------------------------------- both on


def boards_patch() -> dict:
    return {"forge": {"host": "github"}, "tracker": {"kind": "azure_boards"}, "azure_boards": {"project": "Fabrikam"},
            "autonomy": {"residual_findings": "carry"}}


def boards_lane(flow_repo, patch: dict | None = None):
    """A GitHub repository with an Azure Boards tracker, both switches on, and a run that carries issue 7: it begins
    as the GitHub-tracker run `--issue 7` makes (the fake `gh` serves the issue), and goes on under the Boards
    config, as a run does when the pack's tracker changed. Returns `(run, boards config)`."""
    user(github=True, azure=True, connection=True)
    cfg = lane(flow_repo, {**boards_patch(), **(patch or {})})
    assert cfg.hosts == Hosts("github", "azure_boards") and cfg.switches == Switches(True, True)
    run = start(dataclasses.replace(cfg, hosts=GITHUB_ONLY), flow_repo.root, "feature", {"module": "demo", "issue": "7"},
                RunOptions())
    return run, cfg


def test_both_on_boards_tracker(flow_repo, issue_gh, monkeypatch):
    monkeypatch.setenv(TOKEN_VAR, SENTINEL)
    monkeypatch.setenv("FAKE_GH_URL", URL)
    with FakeAdo() as azure:
        scripted_ado(azure)
        seam(azure, monkeypatch)
        run, cfg = boards_lane(flow_repo)
        log = Path(os.environ["FAKE_GH_LOG"])
        checks = log.parent / "checks.json"
        checks.write_text(json.dumps([PASS]), encoding="utf-8")
        monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
        assert integrations_run.parked(cfg, flow_repo.root) is None  # the connection matches `azure_boards.project`
        assert start_refusal(cfg, flow_repo.root, {"module": "other", "issue": "7"}) is None  # an `--issue` is a work item
        before = len(gh_calls(log))
        assert finish_lane(run, cfg) == ("done", ["define", "plan"])
        assert not flow_repo.events(run, "tracker_unsupported")  # Boards writes are built (issue-160)
        assert run.state["params"]["issue"] == "7"
        body = (run.dir / "pr.md").read_text(encoding="utf-8")
        assert "Closes" not in body and "Refs" not in body
        after = gh_calls(log)[before:]
        assert any(call[:2] == ["pr", "create"] for call in after)
        assert not [call for call in after if "--remove-label" in call or call[:2] == ["issue", "comment"]]
        # the fake server has no work item 7, so the Boards writes are recorded failures, and the run went on to `done`
        assert {e["action"] for e in flow_repo.events(run, "issue_status_failed")} <= {"mark", "move", "link", "release"}
        assert any("/_apis/wit/" in request["path"] for request in azure.requests)  # the Boards calls reached it
        assert all(request["auth"] for request in azure.requests)
    assert flow_repo.cfg.autonomy["residual_findings"] == "carry"


# --------------------------------------------------------------------------- both off


def test_both_off_refused(flow_repo):
    user(github=False, azure=False)
    errors = [i for i in validate(load_config(flow_repo.configure().path), flow_repo.root) if i.level == "error"]
    assert BOTH_OFF in [i.message for i in errors]
    assert integrations_run.switches() == Switches(False, False)  # the file is read as written
    user(github=False, azure=True)
    path = user_config_file()
    before = path.read_text(encoding="utf-8")
    _, sha, _ = config_edit.read_user(path)
    with pytest.raises(config_edit.Refused) as refused:
        config_edit.propose_user(sha, [{"key": ["azure_devops", "enabled"], "value": False}], (), path)
    assert str(refused.value) == BOTH_OFF
    assert path.read_text(encoding="utf-8") == before  # nothing was written
    assert yaml.safe_load(before) == {"github": {"enabled": False}, "azure_devops": {"enabled": True}}


# --------------------------------------------------------------------------- mid-run


def test_mid_run_hold_and_resume(flow_repo, fake_checks, quick, monkeypatch):
    """GitHub goes off before the build phase's first step: the run holds, takes no run-cap slot, and carries on by
    itself once GitHub is on again."""
    cfg = lane(flow_repo)
    run = start(cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    flips: list[str] = []
    real_hold = HostLane.hold_for_hosts

    def hold(self, phase):
        if phase == "build" and not flips:
            flips.append("off")
            user(github=False, azure=True)  # a person turns GitHub off in Your settings
        return real_hold(self, phase)

    real_sleep = GovernorLane._governor_sleep

    def sleep(self):
        if flips == ["off"]:
            flips.append("on")
            user(github=True, azure=False)  # ... and back on while the run waits
        return real_sleep(self)

    entered: list[tuple[int, int]] = []
    real_working = run_cap.working

    def working(*args, **kwargs):
        log = [e["type"] for e in run.events.read()]
        entered.append((log.count("run_held"), log.count("run_hold_ended")))
        return real_working(*args, **kwargs)

    monkeypatch.setattr(HostLane, "hold_for_hosts", hold)
    monkeypatch.setattr(GovernorLane, "_governor_sleep", sleep)
    monkeypatch.setattr(run_cap, "working", working)
    assert finish_lane(run, cfg) == ("done", ["define", "plan"])
    assert flips == ["off", "on"]
    (held,) = flow_repo.events(run, "run_held")
    assert (held["key"], held["reason"], held["host"]) == ("build/host", "host_disabled", "github")
    assert [e["key"] for e in flow_repo.events(run, "run_hold_ended")] == ["build/host"]
    assert entered and (1, 0) not in entered  # no session or gate asked for a slot while the run was held
    assert (1, 1) in entered  # the build went on afterwards
    assert run.state["hold"] is None


def test_cancel_while_off_then_sweep(cflow, issue_gh):
    """A cancel while GitHub is off owes the claim release; the next sweep with GitHub on does it."""
    from agentflow import claims, integrations, run_control

    cfg, root = cflow.cfg, cflow.repo.root
    run = start(cfg, root, "feature", {"module": "b"}, RunOptions())
    user(github=False, azure=True)
    off = load_config(cfg.path)  # the config of a process started while GitHub is off
    assert off.switches == Switches(False, True)
    run.emit("issue_marked", issue="7", label=test_issue_status.LABEL, commented=False)
    run_control.cancel(run, "me", cfg=off, grace_s=0)
    pending = [e for e in run.events.read() if e["type"] == "host_write_pending" and e["what"] == "claim_release"]
    assert [(e["host"], e["target"]) for e in pending] == [("github", "b")]
    assert claims.read(cfg, root, "b") is not None  # still on `origin`
    user(github=True, azure=False)
    integrations_run.settle_pending(cfg, root)
    done = [(e["host"], e["what"], e["target"]) for e in run.events.read() if e["type"] == "host_write_done"]
    assert ("github", "claim_release", "b") in done
    assert claims.read(cfg, root, "b") is None
    assert [e for e in integrations.pending(run.events.read()) if e["what"] == "claim_release"] == []
    assert test_integrations_run.kinds(run, "host_write_done")[0][1] == "claim_release"


def test_cancel_and_archive_without_cfg_owe_the_label(cflow, issue_gh):
    """`cancel` and `archive` with no config (the dashboard's Cancel, `agentflow cancel`) take the run's own config:
    with GitHub off in the user file the label removal is owed and `gh` is not called."""
    from agentflow import run_control

    cfg, root = cflow.cfg, cflow.repo.root
    log = Path(os.environ["FAKE_GH_LOG"])
    run = start(cfg, root, "feature", {"module": "b"}, RunOptions())
    run.emit("issue_marked", issue="7", label=test_issue_status.LABEL, commented=False)
    user(github=False, azure=True)
    before = len(gh_calls(log))
    run_control.cancel(run, "me", grace_s=0)
    owed = [e for e in run.events.read() if e["type"] == "host_write_pending" and e["what"] == "issue_label_remove"]
    assert [e["target"] for e in owed] == ["7"]
    run_control.archive(run, "me")
    assert not [c for c in gh_calls(log)[before:] if "--remove-label" in c or c[:2] == ["issue", "comment"]]
    assert len([e for e in run.events.read() if e["type"] == "host_write_pending"
                and e["what"] == "issue_label_remove"]) == 1


# --------------------------------------------------------------------------- the sentinel


def test_sentinel_never_leaks(flow_repo, issue_gh, tmp_path, monkeypatch):
    """A run and a doctor with a connection whose token is the sentinel: no file of the run, the state dir or the panel's
    log, no recorded argv, and no environment of an agent or a gate holds the token or its base64."""
    monkeypatch.setenv(TOKEN_VAR, SENTINEL)
    monkeypatch.setenv("AZURE_DEVOPS_EXT_PAT", SENTINEL)
    monkeypatch.setenv("SYSTEM_ACCESSTOKEN", SENTINEL)
    monkeypatch.setenv("AGENTFLOW_ADO_X", SENTINEL)
    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", f"{TOKEN_VAR},AZURE_DEVOPS_EXT_PAT,SYSTEM_ACCESSTOKEN")
    monkeypatch.setenv("FAKE_GH_URL", URL)
    dump = tmp_path / "gate-env.jsonl"
    code = f"import json, os; open({str(dump)!r}, 'a').write(json.dumps(dict(os.environ)) + chr(10))"
    gate = f"{shlex.quote(sys.executable)} -c {shlex.quote(code)}"
    run, cfg = boards_lane(flow_repo, {"gates": {"ok": {"run": gate}}})
    log = Path(os.environ["FAKE_GH_LOG"])
    checks = tmp_path / "checks.json"
    checks.write_text(json.dumps([PASS]), encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    with FakeAdo() as azure:
        scripted_ado(azure)
        seam(azure, monkeypatch)
        assert finish_lane(run, cfg)[0] == "done"
        rows = doctor.run_checks(cfg, flow_repo.root)  # reaches the fake with the token
        from agentflow import integrations_view

        status, answer = integrations_view.azure_test({"url": PROJECT})  # the panel's test of the stored token
        assert status == 200 and answer["ok"] is True, answer
        assert azure.requests and all(request["auth"] for request in azure.requests)
        assert not leaks([request["path"] + request["query"] + request["body"] for request in azure.requests])
    assert [c.status for c in rows if c.name.startswith("ado ")] and "fail" not in [
        c.status for c in rows if c.name.startswith("ado ")]
    # the gate ran, and what it saw holds no token variable
    seen = [json.loads(line) for line in dump.read_text(encoding="utf-8").splitlines()]
    assert seen and all("PATH" in env for env in seen)
    for name in (TOKEN_VAR, "AZURE_DEVOPS_EXT_PAT", "SYSTEM_ACCESSTOKEN", "AGENTFLOW_ADO_X"):
        assert all(name not in env for env in seen), name
    assert not leaks(seen)
    # the agents' environments, as the fake agent recorded them
    calls = flow_repo.calls()
    assert calls
    for call in calls:
        assert not {TOKEN_VAR, "AZURE_DEVOPS_EXT_PAT", "SYSTEM_ACCESSTOKEN", "AGENTFLOW_ADO_X"} & set(call["env"])
    assert not leaks(calls)
    # every argv a fake recorded, the rows doctor printed, the run dir and the state dir (with `integrations.log`)
    assert not leaks(gh_calls(log))
    assert not leaks([(c.name, c.status, c.detail, c.fix) for c in rows], doctor.render(rows))
    assert not leaks(written_text(run.dir), written_text(runs_root(flow_repo.root).parent))
    assert not leaks(written_text(user_config_file().parent))  # the user file names `env:NAME`, never the value
    assert (layers.user_config_path()).read_text(encoding="utf-8").count(TOKEN_VAR) == 1
