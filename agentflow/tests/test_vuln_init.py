"""What `agentflow init` writes for the vuln lane (issue #276): the alert source beside an audit gate, `vuln.sync` on
GitHub Enterprise when the alerts are readable there, and why it is off otherwise."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from conftest import run_git, user_config_file
from test_init import fakebin, run_init, set_ci, toy_repo, written

from agentflow import config_validate, ghe_auth, integrations_run
from agentflow.config import load_config

__all__ = ["fakebin", "toy_repo"]  # fixtures

HOSTNAME = "github.contoso.com"
ORIGIN = f"https://{HOSTNAME}/fabrikam/app.git"
CONNECTION = {"hostname": HOSTNAME, "organization": "fabrikam", "token": "env:GHE_PAT"}
TOKEN = "ghe_sentinel_0123456789"
TRIVY = [{"name": "Audit", "run": "trivy fs ."}]


@pytest.fixture
def docs_only(toy_repo: Path) -> Path:
    """A project `detect` knows no starter for: the `docs-only` one."""
    run_git(toy_repo, "rm", "-q", "pyproject.toml", ".github/workflows/ci.yml")
    (toy_repo / "app.csproj").write_text("<Project/>\n", encoding="utf-8")
    run_git(toy_repo, "add", "app.csproj")
    run_git(toy_repo, "commit", "-q", "-m", "csproj")
    run_git(toy_repo, "push", "-q", "origin", "main")
    return toy_repo


@pytest.fixture
def on_ghe(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """`origin` reads as a GitHub Enterprise URL, with a connection for it; the returned file logs each `gh` call."""
    user = {"github_enterprise": {"enabled": True, "connections": [CONNECTION]}}
    user_config_file().write_text(yaml.safe_dump(user), encoding="utf-8")
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: ORIGIN)
    monkeypatch.setattr(ghe_auth, "_CACHE", {})
    monkeypatch.setenv("GHE_PAT", TOKEN)
    log = tmp_path / "gh-env.log"
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(log))
    return log


def vuln_errors(repo: Path) -> list[tuple[str, str]]:
    cfg = load_config(repo / ".agentflow" / "config.yaml")
    return [(i.path, i.message) for i in config_validate.validate(cfg, repo)
            if i.level == "error" and (i.path.startswith("vuln") or "vuln" in i.message)]


def alert_calls(log: Path) -> list[dict]:
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if any("dependabot/alerts" in arg for arg in row["argv"])]


def test_an_audit_gate_on_docs_only_gets_the_alert_source(docs_only):
    set_ci(docs_only, TRIVY)

    code, out = run_init(docs_only)

    assert code == 0, out
    assert written(docs_only)["vuln"] == {"probe": "audit", "source": "dependabot"}
    assert vuln_errors(docs_only) == []


def test_without_an_audit_gate_init_prints_the_settings_to_add(docs_only):
    code, out = run_init(docs_only)

    assert code == 0, out
    assert "vuln" not in written(docs_only)
    assert "vuln.sync is off" in out and "no audit gate" in out
    for setting in ("source: dependabot", "probe: audit", "sync: true"):
        assert setting in out
    assert vuln_errors(docs_only) == []


def test_ghe_with_an_audit_gate_and_readable_alerts_turns_sync_on(docs_only, on_ghe):
    set_ci(docs_only, TRIVY)

    code, out = run_init(docs_only)

    assert code == 0, out
    assert written(docs_only)["vuln"] == {"probe": "audit", "source": "dependabot", "sync": True}
    assert "forge github_enterprise" in out and "Dependabot alerts readable" in out
    calls = alert_calls(on_ghe)
    assert [(c["GH_HOST"], c["tokens"]) for c in calls] == [(HOSTNAME, ["GH_ENTERPRISE_TOKEN"])]
    assert TOKEN not in out and TOKEN not in (docs_only / ".agentflow" / "config.yaml").read_text(encoding="utf-8")
    assert vuln_errors(docs_only) == []


def test_ghe_with_unreadable_alerts_leaves_sync_off_and_says_why(docs_only, on_ghe, monkeypatch):
    set_ci(docs_only, TRIVY)
    monkeypatch.setenv("FAKE_GH_ALERTS_STATUS", "403")

    code, out = run_init(docs_only)

    assert code == 0, out
    assert written(docs_only)["vuln"] == {"probe": "audit", "source": "dependabot"}
    assert "vuln.sync is off: Dependabot alerts could not be read" in out and "HTTP 403" in out
    assert vuln_errors(docs_only) == []


def test_ghe_without_a_token_leaves_sync_off_and_names_the_variable(docs_only, on_ghe, monkeypatch):
    set_ci(docs_only, TRIVY)
    monkeypatch.delenv("GHE_PAT")

    code, out = run_init(docs_only)

    assert code == 0, out
    assert "sync" not in written(docs_only)["vuln"]
    line = next(line for line in out.splitlines() if "vuln.sync is off" in line)
    assert "GHE_PAT" in line


def test_the_doctor_inside_init_reports_azure_repos(toy_repo, monkeypatch):
    connection = {"url": "https://dev.azure.com/org", "token": "env:ADO_PAT"}
    user = {"azure_devops": {"enabled": True, "connections": [connection]}}
    user_config_file().write_text(yaml.safe_dump(user), encoding="utf-8")
    monkeypatch.delenv("ADO_PAT", raising=False)  # with no token the Azure rows stop before any request
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: "https://dev.azure.com/org/proj/_git/app")

    code, out = run_init(toy_repo)

    report = out.partition("\ndoctor:\n")[2]
    assert "forge azure_repos, tracker azure_boards" in report, (code, report[:600])


def test_validate_names_the_settings_a_sync_is_missing(docs_only):
    run_init(docs_only)
    path = docs_only / ".agentflow" / "config.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "\nvuln:\n  sync: true\n", encoding="utf-8")

    found = dict(vuln_errors(docs_only))

    assert "add `vuln.source: dependabot`" in found["vuln.sync"] and "`vuln.probe: <gate>`" in found["vuln.sync"]
