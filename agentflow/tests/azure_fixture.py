"""The flow fixture of an Azure Repos run (issue-157, slice A3): `flow_repo` as a repository whose forge is Azure
Repos, served by `fake_ado`. The real `origin` stays the fixture's bare repository (or a `serve_git` URL); only the
URL the engine reads for host detection is the Azure one."""

from __future__ import annotations

import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from conftest import user_config_file
from fake_ado import AZ_SENTINEL, SENTINEL
from fake_ado import env as ado_env

from agentflow import integrations_run

AZURE_ORIGIN = "https://dev.azure.com/contoso/Fabrikam/_git/repo"
TOKEN_ENV = "AGENTFLOW_ADO_TEST_PAT"  # run_env.TOKEN_PREFIX keeps a variable of this name from agents and gates
CONNECTION_URL = "https://dev.azure.com/contoso/Fabrikam"
_CACHES = ("_REPO_IDS", "_USER_IDS", "_PROJECT_IDS")
_BOARDS_CACHES = ("_STATES", "_NAMES")  # tracker_azure's per-process caches


def setup(
    flow,
    monkeypatch,
    fake,
    *,
    github: bool = True,
    git_auth: str = "credential_manager",
    patch: dict | None = None,
    token: str = "env",
    edit: Callable[[dict], None] | None = None,
):
    """Make `flow` (a `FlowRepo`) an Azure Repos repository served by `fake`: the user file (both switches, one
    connection), the token and the seam in the environment, an Azure `origin` URL for host detection, empty
    `forge_azure` caches, and the `feature` lane as shipped (autopilot) with `forge.host: azure_repos`. `edit` changes
    the config last, as in `FlowRepo.configure`.

    `token="env"` (the default) gives the connection `token: env:<TOKEN_ENV>` and the PAT sentinel in that variable.
    `token="az_cli"` writes `token: az_cli`, sets no token variable, puts the fake `az` (scripted to hand out
    `AZ_SENTINEL`) first on `PATH` with a fresh config folder, makes `fake` accept only `Bearer AZ_SENTINEL`, and returns
    the `FakeAz`."""
    source = "az_cli" if token == "az_cli" else f"env:{TOKEN_ENV}"
    user_config_file().write_text(
        f"github:\n  enabled: {str(github).lower()}\n"
        "azure_devops:\n  enabled: true\n"
        f"  connections:\n    - url: {CONNECTION_URL}\n      token: {source}\n      git_auth: {git_auth}\n",
        encoding="utf-8",
    )
    fake_az = None
    if token == "az_cli":
        import fake_az as fake_az_module  # imported here: it pulls in `ado_auth`, which a test of the Azure-off path must not load early

        monkeypatch.delenv(TOKEN_ENV, raising=False)
        fake_az = fake_az_module.install(monkeypatch, Path(tempfile.mkdtemp()) / "az")
        fake.require_auth(f"Bearer {AZ_SENTINEL}")
    else:
        monkeypatch.setenv(TOKEN_ENV, SENTINEL)
    for name, value in ado_env(fake).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: AZURE_ORIGIN)
    for module_name, names in (("agentflow.forge_azure", _CACHES), ("agentflow.tracker_azure", _BOARDS_CACHES)):
        module = sys.modules.get(module_name)
        if module is not None:
            for name in names:
                if hasattr(module, name):
                    monkeypatch.setattr(module, name, {})
    flow.configure({"forge": {"host": "azure_repos"}, **(patch or {})}, autopilot=True, edit=edit)
    return fake_az
