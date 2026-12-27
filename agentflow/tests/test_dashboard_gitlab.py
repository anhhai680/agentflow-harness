"""GitLab in `GET /api/user-config` and `/api/info` (issue-284, P3 and P4)."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import test_dashboard_setup
import yaml
from conftest import user_config_file
from test_integrations_run import configure

from agentflow import integrations_view, repo_context

ROOT = Path(__file__).resolve().parents[2]

add_repo = test_dashboard_setup.add_repo
serve = test_dashboard_setup.serve
gh_log = test_dashboard_setup.gh_log
integrations_of = test_dashboard_setup.integrations_of

OFF = {"enabled": False, "connections": []}
TEAM = {"path": "fabrikam/team", "token": "keychain"}
GROUP = {"path": "fabrikam", "token": "file"}
SELF_MANAGED = {"hostname": "gitlab.contoso.com", "path": "platform", "token": "env:GL_PAT"}
API_URL = "https://gitlab.com/fabrikam/team/api.git"
WEB_URL = "https://gitlab.com/fabrikam/web.git"
OPS_URL = "https://gitlab.contoso.com/platform/ops.git"


def write_user(**blocks: dict) -> None:
    user_config_file().write_text(yaml.safe_dump(blocks), encoding="utf-8")


def listed(found: dict, kind: str) -> list[tuple[str, list[str]]]:
    return [(conn["path"], conn["repos"]) for conn in found[kind]["connections"]]


def test_info_names_the_five_switches(add_repo, serve):
    dash = serve(add_repo("api", API_URL))
    write_user(gitlab={"enabled": True, "connections": [TEAM]}, azure_devops={"enabled": True})
    assert json.loads(dash.get("/api/info")[2])["integrations"] == {
        "github": True, "azure_devops": True, "github_enterprise": False, "gitlab": True, "gitlab_enterprise": False}


def test_the_gitlab_objects_are_always_there(add_repo, serve):
    found = integrations_of(serve(add_repo("api", API_URL)))
    assert found["gitlab"] == OFF and found["gitlab_enterprise"] == OFF


def test_connections_are_listed_with_the_switch_off(add_repo, serve):
    write_user(gitlab={"enabled": False, "connections": [GROUP, TEAM]},
               gitlab_enterprise={"enabled": False, "connections": [SELF_MANAGED]})
    found = integrations_of(serve(add_repo("api", API_URL), add_repo("web", WEB_URL), add_repo("ops", OPS_URL)))
    assert listed(found, "gitlab") == [("fabrikam", ["web"]), ("fabrikam/team", ["api"])]
    assert listed(found, "gitlab_enterprise") == [("platform", ["ops"])]
    (ops,) = found["gitlab_enterprise"]["connections"]
    assert (ops["kind"], ops["hostname"], ops["token"]) == ("gitlab_enterprise", "gitlab.contoso.com", "env:GL_PAT")


def test_the_log_is_read_for_a_listed_connection_with_every_switch_off(add_repo, serve):
    write_user(gitlab={"enabled": False, "connections": [TEAM]})
    integrations_view.append_log("gitlab_token_replaced", "fabrikam/team", host="gitlab.com", scopes=["api"])
    (conn,) = integrations_of(serve(add_repo("api", API_URL)))["gitlab"]["connections"]
    assert (conn["stored"], conn["scopes"]) == (True, ["api"]) and conn["checked_at"] is not None


def test_a_pinned_repository_is_served_by_no_gitlab_connection(add_repo, serve):
    write_user(gitlab={"enabled": True, "connections": [TEAM]})
    pinned = add_repo("pinned", API_URL)
    cfg, stamp = repo_context.load_stamped(configure(pinned.repo, forge={"host": "github"}))
    found = integrations_of(serve(replace(pinned, cfg=cfg, stamp=stamp), add_repo("api", API_URL)))
    assert listed(found, "gitlab") == [("fabrikam/team", ["api"])]


def test_a_user_file_that_cannot_be_read_gives_empty_lists(add_repo, serve):
    dash = serve(add_repo("api", API_URL))
    user_config_file().write_text("gitlab: [unclosed\n", encoding="utf-8")
    found = integrations_of(dash)
    assert found["gitlab"] == OFF and found["gitlab_enterprise"] == OFF


STATUS = """
import sys
sys.path.insert(0, sys.argv[1])
from agentflow import integrations, integrations_view
found = integrations_view.live_status(integrations.Switches(False, False), [])
loaded = [name for name in ("gitlab_auth", "gitlab_http") if "agentflow." + name in sys.modules]
print("RESULT", len(found["gitlab"]["connections"]), len(found["gitlab_enterprise"]["connections"]), loaded)
"""


def test_status_loads_no_gitlab_client():
    write_user(gitlab={"enabled": False, "connections": [TEAM]},
               gitlab_enterprise={"enabled": False, "connections": [SELF_MANAGED]})
    done = subprocess.run([sys.executable, "-c", STATUS, str(ROOT)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().splitlines()[-1] == "RESULT 1 1 []"
