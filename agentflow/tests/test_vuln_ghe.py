"""The vuln lane on GitHub Enterprise (issue #276): its `gh` calls go to the connection's host with its token. `gh` is
the fake first on PATH, which logs each call's `GH_HOST` and the names of the token variables it was given."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from conftest import GLOBAL_ADVISORY, VULN_ALERT, add_vuln_lane, run_git, user_config_file

from agentflow import backlog, dashboard, forge, ghe_auth, intake, integrations, integrations_run, vuln

HOSTNAME = "github.contoso.com"
ORIGIN = f"https://{HOSTNAME}/fabrikam/app.git"
CONNECTION = {"hostname": HOSTNAME, "organization": "fabrikam", "token": "env:GHE_PAT"}
ENTERPRISE = (HOSTNAME, ["GH_ENTERPRISE_TOKEN"])
VULN_ALERT_IDS = [GLOBAL_ADVISORY["ghsa_id"]]


@pytest.fixture
def ghe(flow_repo, gh_alerts, tmp_path: Path, monkeypatch):
    """`flow_repo` as a GitHub Enterprise repository with the vuln lane and `vuln.sync`. `setup()` writes the user file
    and rebuilds the config; `calls()` is each `gh` call as `(argv[0], GH_HOST, token variable names)`."""
    env_log = tmp_path / "gh-env.log"
    advisories = tmp_path / "advisories.json"
    advisories.write_text(json.dumps([GLOBAL_ADVISORY]), encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_ADVISORIES", str(advisories))
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: ORIGIN)
    monkeypatch.setattr(ghe_auth, "_CACHE", {})
    monkeypatch.setenv("GHE_PAT", "ghe_sentinel_0123456789")
    monkeypatch.setenv("GH_TOKEN", "ambient_github_com_token")
    monkeypatch.delenv("GH_HOST", raising=False)
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(env_log))

    def setup(*, connections=(CONNECTION,), enabled=True, github=True, patch=None):
        user = {"github": {"enabled": github},
                "github_enterprise": {"enabled": enabled, "connections": list(connections)}}
        user_config_file().write_text(yaml.safe_dump(user), encoding="utf-8")
        vuln_patch = {"probe": "ok", "sync": True, "batch": False, **(patch or {})}
        flow_repo.configure(patch={"vuln": vuln_patch}, edit=add_vuln_lane)
        return flow_repo.cfg

    def calls():
        if not env_log.exists():
            return []
        rows = [json.loads(line) for line in env_log.read_text(encoding="utf-8").splitlines()]
        return [(row["argv"][0], row["GH_HOST"], row["tokens"]) for row in rows]

    return SimpleNamespace(setup=setup, calls=calls, root=flow_repo.root, fork=flow_repo.cfg.project.fork_from)


def test_alert_sync_on_ghe_uses_the_connections_host_and_token(ghe):
    cfg = ghe.setup()

    assert backlog.sync_alerts(cfg, ghe.root) == ""

    assert ghe.calls() == [
        ("api", *ENTERPRISE),  # the open alerts
        ("pr", *ENTERPRISE),  # the open Dependabot pull requests
    ]


def test_alert_intake_on_ghe_uses_the_connections_host_and_token(ghe):
    cfg = ghe.setup()

    params, _, _ = intake.gather({"alert": str(VULN_ALERT["number"])}, ghe.root, vuln_policy=cfg.vuln,
                                 fork_from=ghe.fork, cfg=cfg)

    assert params["alert"] == str(VULN_ALERT["number"])
    assert ghe.calls() == [("api", *ENTERPRISE), ("api", *ENTERPRISE), ("pr", *ENTERPRISE)]


@pytest.mark.parametrize("ref", [GLOBAL_ADVISORY["ghsa_id"], GLOBAL_ADVISORY["cve_id"]])
def test_advisory_intake_on_ghe_uses_the_connections_host_and_token(ghe, ref):
    cfg = ghe.setup()
    package = GLOBAL_ADVISORY["vulnerabilities"][0]["package"]["name"]

    params, _, _ = intake.gather({"advisory": ref, "package": package, "manifest": "requirements.txt"}, ghe.root,
                                 vuln_policy=cfg.vuln, fork_from=ghe.fork, cfg=cfg)

    assert params["advisory"] == ref
    assert ghe.calls() == [("api", *ENTERPRISE), ("pr", *ENTERPRISE)]


def test_dependency_review_on_ghe_uses_the_connections_host_and_token(ghe, tmp_path: Path):
    cfg = ghe.setup(patch={"dependency_review": True})
    head = run_git(ghe.root, "rev-parse", "HEAD").strip()
    run_git(ghe.root, "update-ref", f"refs/remotes/origin/{ghe.fork}", head)
    (tmp_path / "alert.json").write_text(json.dumps({"package": "requests", "ecosystem": "pip", "ids": VULN_ALERT_IDS}),
                                         encoding="utf-8")
    run = SimpleNamespace(state={"pipeline": "vuln"}, dir=tmp_path, id="r1", events=SimpleNamespace(read=list),
                          emit=lambda *args, **kwargs: None)

    vuln.review_dependencies(cfg, run, ghe.root, "ci", head)

    assert ghe.calls() == [("api", *ENTERPRISE)]


@pytest.mark.parametrize(("setup", "says"), [
    ({"connections": ({**CONNECTION, "organization": "other"},)}, integrations.NO_GHE_CONNECTION_LINE),
    ({"enabled": False}, integrations.PARKED_LINE[integrations.GHE]),
])
def test_an_unusable_ghe_connection_makes_no_gh_call_and_says_why(ghe, setup, says):
    cfg = ghe.setup(**setup)

    note = backlog.sync_alerts(cfg, ghe.root)

    assert says in note and ghe.calls() == []
    with pytest.raises(forge.HostError, match=re.escape(says)):
        intake.gather({"alert": "1"}, ghe.root, vuln_policy=cfg.vuln, fork_from=ghe.fork, cfg=cfg)
    assert ghe.calls() == []


def test_a_ghe_connection_with_no_token_makes_no_gh_call_and_names_the_variable(ghe, monkeypatch):
    cfg = ghe.setup()
    monkeypatch.delenv("GHE_PAT")

    note = backlog.sync_alerts(cfg, ghe.root)

    assert "GHE_PAT" in note and ghe.calls() == []


def test_the_dashboard_syncs_and_shows_ghe_alerts_with_github_off(ghe, monkeypatch):
    cfg = ghe.setup(github=False)
    ctx = SimpleNamespace(cfg=cfg, repo=ghe.root)
    monkeypatch.setattr(dashboard.repo_context, "parked_line", lambda cfg, repo: None)
    monkeypatch.setattr(dashboard.worktree_cleanup_run, "sweep", lambda cfg, repo: None)
    monkeypatch.setattr(dashboard.integrations_run, "settle_pending", lambda cfg, repo: None)

    dashboard._refresh(None, ctx)

    assert ("api", *ENTERPRISE) in ghe.calls()
    card = {"kind": "alert"}
    assert dashboard._board_hosts({"backlog": [card], "alerts_note": "n"}, ctx)["backlog"] == [card]


def test_github_off_keeps_a_github_com_repository_quiet_with_ghe_on(flow_repo, gh_alerts, monkeypatch):
    user = {"github": {"enabled": False}, "github_enterprise": {"enabled": True, "connections": [CONNECTION]}}
    user_config_file().write_text(yaml.safe_dump(user), encoding="utf-8")
    flow_repo.configure(patch={"vuln": {"probe": "ok", "sync": True, "batch": False}}, edit=add_vuln_lane)
    ctx = SimpleNamespace(cfg=flow_repo.cfg, repo=flow_repo.root)
    monkeypatch.setattr(dashboard.repo_context, "parked_line", lambda cfg, repo: None)
    monkeypatch.setattr(dashboard.worktree_cleanup_run, "sweep", lambda cfg, repo: None)
    monkeypatch.setattr(dashboard.integrations_run, "settle_pending", lambda cfg, repo: None)

    dashboard._refresh(None, ctx)

    assert not gh_alerts.log.exists()
    data = dashboard._board_hosts({"backlog": [{"kind": "alert"}], "alerts_note": "n"}, ctx)
    assert data["backlog"] == [] and data["alerts_note"] == ""
