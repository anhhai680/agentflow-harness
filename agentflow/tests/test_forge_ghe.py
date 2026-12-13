"""GitHub Enterprise remotes and the `github_enterprise` branch of `forge.for_repo` and `tracker.for_repo` (E1, C2)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from agentflow import forge
from agentflow.forge import Remote, host_of

ENGINE_PARENT = Path(forge.__file__).resolve().parents[1]
E = frozenset({"github.contoso.com"})
GHE_REMOTE = Remote(host="github_enterprise", owner="fabrikam", name="app", hostname="github.contoso.com")


@pytest.mark.parametrize(
    "url",
    [
        "https://github.contoso.com/fabrikam/app.git",
        "https://GitHub.Contoso.com/fabrikam/app",
        "ssh://git@github.contoso.com:2222/fabrikam/app",
        "git@github.contoso.com:fabrikam/app.git",
    ],
)
def test_ghe_forms(url):
    assert Remote.parse(url, E) == GHE_REMOTE


@pytest.mark.parametrize(
    "url",
    [
        "https://github.contoso.com.evil.test/f/a",
        "https://evil.test/github.contoso.com/f/a",
        "https://github.contoso.com:443/f/a",
        "https://github.contoso.com/f/a/b",
        "https://github.contoso.com/f%2fa/b",
        "https://github.contoso.com/../a",
        "ssh://root@github.contoso.com/f/a",
        "git@github.contoso.com:f/a?x",
        "https://github.contoso.com/f/a\n",
    ],
)
def test_ghe_hostile_forms_are_none(url):
    assert Remote.parse(url, E) is None


def test_no_enterprise_hosts_is_today():
    assert Remote.parse("https://github.contoso.com/f/a") is None
    assert host_of("https://github.contoso.com/f/a") is None
    assert Remote.parse("git@github.contoso.com:f/a.git") is None


@pytest.mark.parametrize(
    ("url", "host"),
    [("https://github.com/o/r", "github"), ("https://dev.azure.com/org/proj/_git/repo", "azure_repos")],
)
def test_builtin_host_is_never_ghe(url, host):
    remote = Remote.parse(url, frozenset({"github.com", "dev.azure.com"}))
    assert remote is not None
    assert remote.host == host
    assert remote.hostname == ""


def test_host_of_enterprise():
    assert host_of("https://github.contoso.com/fabrikam/app", E) == "github_enterprise"
    assert host_of("https://github.com/o/r", E) == "github"


def _run(code: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    prelude = (
        f"import sys; sys.path.insert(0, {str(ENGINE_PARENT)!r})\n"
        "import os, tempfile\n"
        "from pathlib import Path\n"
        "from types import SimpleNamespace\n"
        "from agentflow import forge, tracker, integrations\n"
        "GHE = integrations.Hosts('github_enterprise', 'github_enterprise')\n"
        "def cfg(on, hosts=GHE):\n"
        "    return SimpleNamespace(switches=integrations.Switches(not on, False, on), hosts=hosts)\n"
        "repo = Path(os.environ.get('GHE_REPO_DIR') or tempfile.gettempdir())\n"
    )
    full = {**os.environ, **(env or {})}
    return subprocess.run(
        [sys.executable, "-I", "-c", prelude + code], capture_output=True, text=True, timeout=60, env=full
    )


def _ghe_env(tmp_path: Path, origin: str, user_yaml: str) -> dict[str, str]:
    """A git repository with `origin` and a user file under a temp XDG_CONFIG_HOME, as the child interpreter's env."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", origin], check=True)
    config_home = tmp_path / "xdg"
    (config_home / "agentflow").mkdir(parents=True)
    (config_home / "agentflow" / "config.yaml").write_text(user_yaml, encoding="utf-8")
    return {"GHE_REPO_DIR": str(repo), "XDG_CONFIG_HOME": str(config_home)}


ONE_CONNECTION = (
    "github_enterprise:\n  enabled: true\n  connections:\n"
    "    - {hostname: github.contoso.com, organization: fabrikam, token: keychain}\n"
)
GHE_ORIGIN = "https://github.contoso.com/fabrikam/app.git"

_LOADED = (
    "print(sorted(m for m in ('agentflow.forge_github', 'agentflow.tracker_github', 'agentflow.ghe_auth') "
    "if m in sys.modules))\n"
)


def test_ghe_off_raises_host_off_and_imports_nothing():
    code = (
        "for mod in (forge, tracker):\n"
        "    try:\n"
        "        mod.for_repo(repo, SimpleNamespace(switches=integrations.Switches(True, False, False), hosts=GHE))\n"
        "    except integrations.HostOff as exc:\n"
        "        assert exc.host == 'github_enterprise', exc.host\n"
        "    else:\n"
        "        raise SystemExit('no HostOff')\n" + _LOADED
    )
    done = _run(code)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


def test_ghe_on_returns_the_enterprise_forge_and_tracker(tmp_path):
    code = (
        "assert forge.for_repo(repo, cfg(True)).name == 'github_enterprise'\n"
        "assert tracker.for_repo(repo, cfg(True)).name == 'github_enterprise'\n" + _LOADED
    )
    done = _run(code, _ghe_env(tmp_path, GHE_ORIGIN, ONE_CONNECTION))
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "['agentflow.forge_github', 'agentflow.tracker_github']"


def test_ghe_on_with_no_matching_connection_raises_the_line(tmp_path):
    code = (
        "for mod in (forge, tracker):\n"
        "    try:\n"
        "        mod.for_repo(repo, cfg(True))\n"
        "    except integrations.HostOff:\n"
        "        raise SystemExit('HostOff')\n"
        "    except forge.HostError as exc:\n"
        "        assert str(exc) == integrations.NO_GHE_CONNECTION_LINE, str(exc)\n"
        "    else:\n"
        "        raise SystemExit('no HostError')\n"
    )
    env = _ghe_env(tmp_path, "https://github.contoso.com/other/app.git", ONE_CONNECTION)
    done = _run(code, env)
    assert done.returncode == 0, done.stderr


def test_ghe_on_with_an_unreadable_user_file_raises_host_error(tmp_path):
    code = (
        "from agentflow import layers\n"
        "for mod in (forge, tracker):\n"
        "    try:\n"
        "        mod.for_repo(repo, cfg(True))\n"
        "    except layers.LayerError:\n"
        "        raise SystemExit('LayerError escaped')\n"
        "    except forge.HostError:\n"
        "        pass\n"
        "    else:\n"
        "        raise SystemExit('no HostError')\n"
    )
    env = _ghe_env(tmp_path, GHE_ORIGIN, "github_enterprise: [x\n")
    done = _run(code, env)
    assert done.returncode == 0, done.stderr


def test_not_shipped_line_is_gone():
    assert not hasattr(forge, "GHE_NOT_SHIPPED_LINE")
    assert forge.GITHUB_ENTERPRISE == "github_enterprise"


def test_github_off_and_ghe_on_still_gives_the_ghe_forge(tmp_path):
    code = (
        "switches = integrations.Switches(False, False, True)\n"
        "ghe = SimpleNamespace(switches=switches, hosts=GHE)\n"
        "assert forge.for_repo(repo, ghe).name == 'github_enterprise'\n"
        "assert tracker.for_repo(repo, ghe).name == 'github_enterprise'\n"
    )
    done = _run(code, _ghe_env(tmp_path, GHE_ORIGIN, ONE_CONNECTION))
    assert done.returncode == 0, done.stderr


def test_default_switches_on_github_load_no_ghe_auth(tmp_path):
    code = (
        "from agentflow import git_auth\n"
        "plain = SimpleNamespace(switches=integrations.DEFAULT_SWITCHES, hosts=integrations.GITHUB_ONLY)\n"
        "assert forge.for_repo(repo, plain).name == 'github'\n"
        "git_auth.env_for(repo)\n"
        "assert 'agentflow.ghe_auth' not in sys.modules\n"
    )
    done = _run(code, _ghe_env(tmp_path, "https://github.com/o/r.git", ""))
    assert done.returncode == 0, done.stderr
