"""GitHub Enterprise remotes and the `github_enterprise` branch of `forge.for_repo` and `tracker.for_repo` (E1, C2)."""

from __future__ import annotations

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


def _run(code: str) -> subprocess.CompletedProcess:
    prelude = (
        f"import sys; sys.path.insert(0, {str(ENGINE_PARENT)!r})\n"
        "import tempfile\n"
        "from pathlib import Path\n"
        "from types import SimpleNamespace\n"
        "from agentflow import forge, tracker, integrations\n"
        "GHE = integrations.Hosts('github_enterprise', 'github_enterprise')\n"
        "def cfg(on):\n"
        "    return SimpleNamespace(switches=integrations.Switches(not on, False, on), hosts=GHE)\n"
        "repo = Path(tempfile.gettempdir())\n"
    )
    return subprocess.run([sys.executable, "-I", "-c", prelude + code], capture_output=True, text=True, timeout=60)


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


def test_ghe_on_is_not_shipped():
    code = (
        "for mod in (forge, tracker):\n"
        "    try:\n"
        "        mod.for_repo(repo, cfg(True))\n"
        "    except integrations.HostOff:\n"
        "        raise SystemExit('HostOff')\n"
        "    except forge.HostError as exc:\n"
        "        assert str(exc) == forge.GHE_NOT_SHIPPED_LINE, str(exc)\n"
        "    else:\n"
        "        raise SystemExit('no HostError')\n" + _LOADED
    )
    done = _run(code)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"


def test_not_shipped_line_is_the_spec_text():
    assert forge.GHE_NOT_SHIPPED_LINE == (
        "GitHub Enterprise runs are not available in this version yet; "
        "turn GitHub Enterprise off or wait for the forge slice."
    )
    assert forge.GITHUB_ENTERPRISE == "github_enterprise"
