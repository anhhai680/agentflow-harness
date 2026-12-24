"""`integrations_run.py`: the user file's switches, `origin` resolution, the matching connection and the parked verdict."""

from __future__ import annotations

import dataclasses
import fcntl
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import test_claim_runs
import test_issue_status
import yaml
from conftest import run_git, user_config_file

from agentflow import claim_sync, claims, integrations, integrations_run, layers, run_control
from agentflow.config import load_config
from agentflow.integrations import (
    DEFAULT_SWITCHES,
    GITHUB_ONLY,
    NO_CONNECTION_LINE,
    PARKED_LINE,
    Hosts,
    Parked,
    Switches,
)
from agentflow.pipeline import RunOptions, start
from agentflow.state import runs_root

AZURE_URL = "https://dev.azure.com/contoso/Fabrikam/_git/r"


def write_user(text: str) -> Path:
    path = user_config_file()
    path.write_text(text, encoding="utf-8")
    return path


def git_repo(root: Path, origin: str | None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    run_git(root, "init", "-q", "-b", "main")
    if origin is not None:
        run_git(root, "remote", "add", "origin", origin)
    return root


def configure(repo: Path, **blocks: dict) -> Path:
    """The `python` fixture pack's config with `blocks` (top-level keys, replacing whole) written over it."""
    path = repo / ".agentflow" / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data.update(blocks)
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_switches_reads_the_file_each_call():
    write_user("github:\n  enabled: true\nazure_devops:\n  enabled: false\n")
    assert integrations_run.switches() == Switches(True, False)
    write_user("azure_devops:\n  enabled: true\n")
    assert integrations_run.switches() == Switches(True, True)


def test_switches_defaults_with_no_user_file():
    assert integrations_run.switches() == DEFAULT_SWITCHES


def test_the_gitlab_switches_come_from_the_user_file_only(pack_repo_python):
    path = configure(pack_repo_python, gitlab={"enabled": True})
    assert load_config(path).switches == DEFAULT_SWITCHES
    write_user("gitlab:\n  enabled: true\n")
    want = Switches(True, False, False, True, False)
    assert load_config(path).switches == want == integrations_run.switches()


def test_switches_raises_on_a_broken_file():
    write_user("github: [unclosed\n")
    with pytest.raises(layers.LayerError):
        integrations_run.switches()
    write_user("github:\n  enabled: maybe\n")
    with pytest.raises(layers.LayerError, match="github.enabled"):
        integrations_run.switches()


@pytest.mark.parametrize(
    "origin, want",
    [
        (AZURE_URL, "azure_repos"),
        ("https://github.com/acme/app.git", "github"),
        ("https://gitlab.example/x/y.git", "github"),  # an unrecognised host is GitHub, as before
        (None, "github"),
    ],
)
def test_resolve_from_origin(tmp_path, monkeypatch, origin, want):
    repo = git_repo(tmp_path / "r", origin)
    assert integrations_run.resolve(repo, "auto", "auto") == Hosts(want, "azure_boards" if want == "azure_repos" else "github")
    calls: list[list[str]] = []
    real = subprocess.run

    def counting(argv, *args, **kwargs):
        calls.append(list(argv))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(integrations_run.subprocess, "run", counting)
    again = integrations_run.resolve(repo, "auto", "auto")
    assert again.forge == want
    assert calls == []  # the second resolve of the same path ran no git


def test_resolve_honours_explicit_keys(tmp_path):
    repo = git_repo(tmp_path / "r", "https://github.com/acme/app.git")
    assert integrations_run.resolve(repo, "github", "azure_boards") == Hosts("github", "azure_boards")
    with pytest.raises(ValueError):
        integrations_run.resolve(repo, "bitbucket", "auto")


def test_resolve_survives_a_missing_git(tmp_path, monkeypatch):
    def broken(argv, *args, **kwargs):
        raise OSError("no git")

    monkeypatch.setattr(integrations_run.subprocess, "run", broken)
    assert integrations_run.resolve(tmp_path / "x", "auto", "auto") == GITHUB_ONLY


def test_resolve_survives_a_git_timeout(tmp_path, monkeypatch):
    def slow(argv, *args, **kwargs):
        raise subprocess.TimeoutExpired(argv, 10)

    monkeypatch.setattr(integrations_run.subprocess, "run", slow)
    assert integrations_run.resolve(tmp_path / "y", "auto", "auto") == GITHUB_ONLY


def test_resolve_runs_git_without_prompts_or_system_config(tmp_path, monkeypatch):
    seen: dict = {}
    real = subprocess.run

    def spy(argv, *args, **kwargs):
        seen.update(kwargs, argv=list(argv))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(integrations_run.subprocess, "run", spy)
    integrations_run.resolve(git_repo(tmp_path / "r", None), "auto", "auto")
    assert seen["argv"] == ["git", "remote", "get-url", "origin"]
    assert seen["env"]["GIT_TERMINAL_PROMPT"] == "0" and seen["env"]["GIT_CONFIG_NOSYSTEM"] == "1"
    assert seen["timeout"] == 10 and seen["capture_output"] is True


def test_load_config_fills_hosts_and_switches(pack_repo_python):
    path = pack_repo_python / ".agentflow" / "config.yaml"
    cfg = load_config(path)
    assert cfg.hosts == GITHUB_ONLY and cfg.switches == DEFAULT_SWITCHES
    configure(pack_repo_python, github={"enabled": False})  # D4: a pack cannot turn a host off
    assert load_config(path).switches == DEFAULT_SWITCHES
    write_user("azure_devops:\n  enabled: true\n")
    assert load_config(path).switches == Switches(True, True)
    write_user("github:\n  enabled: false\n")
    assert load_config(path).switches == Switches(False, False)


def test_load_config_resolves_the_pair_from_the_pack_and_origin(pack_repo_python):
    run_git(pack_repo_python, "remote", "add", "origin", AZURE_URL)
    path = pack_repo_python / ".agentflow" / "config.yaml"
    assert load_config(path).hosts == Hosts("azure_repos", "azure_boards")


def test_load_config_keeps_github_only_for_a_refused_pair(pack_repo_python):
    path = configure(pack_repo_python, forge={"host": "bitbucket"})
    assert load_config(path).hosts == GITHUB_ONLY  # validate reports the value; the load does not fail


def conn_cfg(repo: Path, *, forge: str = "auto", tracker: str = "auto", project: str = ""):
    path = configure(repo, forge={"host": forge}, tracker={"kind": tracker}, azure_boards={"project": project})
    return load_config(path)


def test_connection_for_azure_repos(pack_repo_python):
    run_git(pack_repo_python, "remote", "add", "origin", AZURE_URL)
    write_user("azure_devops:\n  enabled: true\n  connections:\n"
               "    - url: https://dev.azure.com/contoso\n    - url: https://dev.azure.com/contoso/Fabrikam\n")
    conn = integrations_run.connection_for(pack_repo_python, conn_cfg(pack_repo_python))
    assert conn is not None and conn.index == 1 and conn.project == "Fabrikam"


def test_connection_for_a_tie_is_none(pack_repo_python):
    # the same project name in two organizations: `match_project` raises `Tie`, `connection_for` answers None
    write_user("azure_devops:\n  enabled: true\n  connections:\n"
               "    - url: https://dev.azure.com/contoso/shared\n    - url: https://dev.azure.com/fabrikam/shared\n")
    cfg = conn_cfg(pack_repo_python, tracker="azure_boards", project="shared")
    assert integrations_run.connection_for(pack_repo_python, cfg) is None


def test_connection_for_a_github_repository_is_none(pack_repo_python):
    write_user("azure_devops:\n  enabled: true\n  connections:\n    - url: https://dev.azure.com/contoso\n")
    assert integrations_run.connection_for(pack_repo_python, conn_cfg(pack_repo_python)) is None


def test_connection_for_matches_case_and_percent_spelling(pack_repo_python):
    run_git(pack_repo_python, "remote", "add", "origin", "https://dev.azure.com/Contoso/My%20Project/_git/r")
    write_user("azure_devops:\n  enabled: true\n  connections:\n"
               "    - url: https://dev.azure.com/contoso/my%20project\n")
    conn = integrations_run.connection_for(pack_repo_python, conn_cfg(pack_repo_python))
    assert conn is not None and conn.index == 0 and conn.org == "contoso"


def test_connection_for_boards_on_github(pack_repo_python):
    write_user("azure_devops:\n  enabled: true\n  connections:\n"
               "    - url: https://dev.azure.com/contoso\n    - url: https://dev.azure.com/contoso/shared\n")
    conn = integrations_run.connection_for(
        pack_repo_python, conn_cfg(pack_repo_python, tracker="azure_boards", project="Shared"))
    assert conn is not None and conn.index == 1 and conn.project == "shared"
    assert integrations_run.connection_for(
        pack_repo_python, conn_cfg(pack_repo_python, tracker="azure_boards", project="")) is None


def test_connection_for_ignores_a_pack_that_names_connections(pack_repo_python):
    configure(pack_repo_python, azure_devops={"enabled": True, "connections": [{"url": "https://dev.azure.com/contoso"}]})
    run_git(pack_repo_python, "remote", "add", "origin", AZURE_URL)
    assert integrations_run.connection_for(pack_repo_python, conn_cfg(pack_repo_python)) is None


def test_parked(pack_repo_python):
    run_git(pack_repo_python, "remote", "add", "origin", AZURE_URL)
    cfg = conn_cfg(pack_repo_python)
    assert integrations_run.parked(cfg, pack_repo_python) == Parked("azure_devops", PARKED_LINE["azure_devops"])
    write_user("azure_devops:\n  enabled: true\n")
    assert integrations_run.parked(cfg, pack_repo_python) == Parked("azure_devops", NO_CONNECTION_LINE)
    write_user("azure_devops:\n  enabled: true\n  connections:\n    - url: https://dev.azure.com/contoso\n")
    assert integrations_run.parked(cfg, pack_repo_python) is None


def test_parked_reads_the_live_switches_not_the_loaded_ones(tmp_path, pack_repo_python):
    cfg = load_config(pack_repo_python / ".agentflow" / "config.yaml")
    assert integrations_run.parked(cfg, pack_repo_python) is None  # GitHub, on by default
    write_user("github:\n  enabled: false\nazure_devops:\n  enabled: true\n")
    assert integrations_run.parked(cfg, pack_repo_python) == Parked("github", PARKED_LINE["github"])


def test_parked_fails_closed_on_a_broken_user_file(pack_repo_python):
    cfg = load_config(pack_repo_python / ".agentflow" / "config.yaml")
    write_user("github:\n  enabled: maybe\n")
    with pytest.raises(layers.LayerError):
        integrations_run.parked(cfg, pack_repo_python)


# --------------------------------------------------------------------------- owed writes and the sweep (issue 156)

# Fixtures and helpers of the two files that already run whole runs against a bare `origin` and the fake `gh`.
cflow = test_claim_runs.cflow
gh = test_issue_status.gh
calls = test_issue_status.calls
removes = test_issue_status.removes
LABEL = test_issue_status.LABEL


def github(on: bool) -> None:
    """The user file's switches now: GitHub `on` (Azure DevOps takes the other value, since one must stay on)."""
    write_user(f"github:\n  enabled: {str(on).lower()}\nazure_devops:\n  enabled: {str(not on).lower()}\n")


def github_off(cfg):
    return dataclasses.replace(cfg, switches=Switches(github=False, azure_devops=True))


def owing(cflow):
    """A backlog run on a claimed item with a marked issue, cancelled while GitHub is off: `(cfg, root, run)`."""
    cfg, root = cflow.cfg, cflow.repo.root
    run = start(cfg, root, "feature", {"module": "b"}, RunOptions())
    run.emit("issue_marked", issue="7", label=LABEL, commented=False)
    run_control.cancel(run, "me", cfg=github_off(cfg), grace_s=0)
    return cfg, root, run


def kinds(run, *types: str) -> list[tuple]:
    return [(e["type"], e["what"], e["target"]) for e in run.events.read() if e["type"] in types]


def test_cancel_with_github_off_owes_the_claim_release(cflow, gh):
    cfg, root, run = owing(cflow)
    pending = [e for e in run.events.read() if e["type"] == "host_write_pending" and e["what"] == "claim_release"]
    assert [(e["host"], e["target"]) for e in pending] == [("github", "b")]
    assert claims.read(cfg, root, "b") is not None  # the ref is still on `origin`
    assert run.refresh()["claim"]["released"] is False
    assert calls(gh) == []
    # a second end-of-run pass owes nothing new, and release_merged pushes nothing while GitHub is off
    assert claim_sync.release_merged(github_off(cfg), root) == []
    claim_sync.release_run(github_off(cfg), run, "cancelled")
    assert len(kinds(run, "host_write_pending")) == 2  # the claim and the label, once each
    assert claims.read(cfg, root, "b") is not None


def test_sweep_settles_after_switch_on(cflow, gh):
    cfg, root, run = owing(cflow)
    github(False)
    integrations_run.settle_pending(cfg, root)  # GitHub is still off: nothing is done
    assert not kinds(run, "host_write_done") and claims.read(cfg, root, "b") is not None
    github(True)
    integrations_run.settle_pending(cfg, root)
    assert claims.read(cfg, root, "b") is None
    assert removes(gh) == [["issue", "edit", "7", "--remove-label", LABEL]]
    assert kinds(run, "host_write_done") == [
        ("host_write_done", "claim_release", "b"),
        ("host_write_done", "issue_label_remove", "7"),
    ]
    assert run.refresh()["claim"]["released"] is True
    assert [e["reason"] for e in run.events.read() if e["type"] == "claim_released"] == ["cancelled"]
    assert len([e for e in run.events.read() if e["type"] == "issue_released"]) == 1
    assert integrations.pending(run.events.read()) == []
    before = len(calls(gh))
    integrations_run.settle_pending(cfg, root)  # a second sweep does nothing
    assert len(calls(gh)) == before and len(kinds(run, "host_write_done")) == 2


@pytest.mark.parametrize("kind, want", [
    ("network", integrations_run.REASON_UNREACHABLE),
    ("server", integrations_run.REASON_UNREACHABLE),
    ("throttled", integrations_run.REASON_UNREACHABLE),
    ("auth", integrations_run.REASON_REFUSED),
])
def test_reason_for_ado_errors(kind, want):
    from agentflow.ado_http import AdoError

    assert integrations_run.reason_for(AdoError(kind)) == want


def test_sweep_failure_is_recorded_hourly(cflow, gh, monkeypatch):
    cfg, root, run = owing(cflow)
    github(True)
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "issue edit")
    integrations_run.settle_pending(cfg, root)
    failed = [e for e in run.events.read() if e["type"] == "host_write_failed"]
    assert [(e["host"], e["what"], e["target"]) for e in failed] == [("github", "issue_label_remove", "7")]
    assert failed[0]["reason"] and "issue edit" not in failed[0]["reason"]  # a fixed text, never the host's reply
    assert len(kinds(run, "host_write_done")) == 1  # the claim release went through
    assert integrations.pending(run.events.read())[0]["what"] == "issue_label_remove"  # still owed
    integrations_run.settle_pending(cfg, root)  # within the hour: tried, but not recorded again
    assert len([e for e in run.events.read() if e["type"] == "host_write_failed"]) == 1
    assert len(removes(gh)) == 2
    later = datetime.now(UTC) + timedelta(hours=2)
    monkeypatch.setattr(integrations_run, "_now", lambda: later)
    integrations_run.settle_pending(cfg, root)
    assert len([e for e in run.events.read() if e["type"] == "host_write_failed"]) == 2
    monkeypatch.delenv("FAKE_GH_FAIL_ON")
    integrations_run.settle_pending(cfg, root)  # GitHub answers again: the label comes off
    assert integrations.pending(run.events.read()) == []


def test_sweep_reads_no_log_when_nothing_is_owed(cflow, gh, monkeypatch):
    from agentflow import state

    cfg, root = cflow.cfg, cflow.repo.root
    start(cfg, root, "feature", {"module": "b"}, RunOptions())
    github(True)

    def scanned(*args, **kwargs):
        raise AssertionError("the sweep scanned the runs")

    monkeypatch.setattr(state, "list_runs", scanned)
    assert integrations_run.settle_pending(cfg, root) == 0


def test_owed_mark_follows_the_owed_writes(cflow, gh, monkeypatch):
    cfg, root, run = owing(cflow)
    mark = runs_root(root) / integrations_run.OWED_MARK
    assert mark.exists()
    github(False)
    assert integrations_run.settle_pending(cfg, root) == 0
    assert mark.exists()  # the host is off: still owed
    github(True)
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "issue edit")
    assert integrations_run.settle_pending(cfg, root) == 1  # the claim; the label write fails
    assert mark.exists()
    monkeypatch.delenv("FAKE_GH_FAIL_ON")
    assert integrations_run.settle_pending(cfg, root) == 1
    assert not mark.exists()
    run.emit("host_write_pending", host="github", what="issue_label_remove", target="8", label=LABEL)
    integrations_run.owe(run, "github", "issue_label_remove", "9", label=LABEL)  # a new owe makes the mark again
    assert mark.exists()


def test_sweep_lock_is_non_blocking(cflow, gh):
    cfg, root, run = owing(cflow)
    github(True)
    path = runs_root(root) / "host_writes.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as other:
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)  # another holder is sweeping
        integrations_run.settle_pending(cfg, root)  # returns at once
    assert not kinds(run, "host_write_done", "host_write_failed")
    assert claims.read(cfg, root, "b") is not None and calls(gh) == []


def test_pending_writes_lists_archived_runs(cflow, gh):
    cfg, root, run = owing(cflow)
    run_control.archive(run, "me", cfg=github_off(cfg))
    assert run.refresh()["archived"]
    found = integrations_run.pending_writes(root)
    assert [(run_id, e["what"], e["target"]) for run_id, e in found] == [
        (run.id, "claim_release", "b"),
        (run.id, "issue_label_remove", "7"),
    ]


def test_a_queue_tick_settles_the_owed_writes_and_says_so(cflow, gh):
    from agentflow import module_queue

    cfg, root, run = owing(cflow)
    github(True)
    said: list[str] = []
    module_queue._settle_owed(cfg, root, said.append)
    assert said == ["host writes: 2 owed writes done now that the host is on"]
    assert claims.read(cfg, root, "b") is None
    module_queue._settle_owed(cfg, root, said.append)  # nothing owed: nothing said
    assert len(said) == 1


def test_sweep_asks_the_seam_for_a_lock_that_does_not_wait_and_releases_it(cflow, gh, monkeypatch):
    from agentflow import platform_compat

    cfg, root, run = owing(cflow)
    github(True)
    seen: list[str] = []
    real_lock, real_unlock = platform_compat.lock, platform_compat.unlock

    def lock(target, *, blocking=True):
        real_lock(target, blocking=blocking)
        if str(getattr(target, "name", "")).endswith(integrations_run.LOCK_NAME):  # the run's own locks are not the sweep's
            seen.append(f"lock {blocking}")

    def unlock(target):
        real_unlock(target)
        if str(getattr(target, "name", "")).endswith(integrations_run.LOCK_NAME):
            seen.append("unlock")

    monkeypatch.setattr(platform_compat, "lock", lock)
    monkeypatch.setattr(platform_compat, "unlock", unlock)
    integrations_run.settle_pending(cfg, root)
    assert seen == ["lock False", "unlock"]


def test_a_busy_seam_lock_ends_the_sweep_quietly(cflow, gh, monkeypatch):
    from agentflow import platform_compat

    cfg, root, run = owing(cflow)
    github(True)

    real_lock = platform_compat.lock

    def busy(target, *, blocking=True):
        if not str(getattr(target, "name", "")).endswith(integrations_run.LOCK_NAME):  # the run's own locks stay real
            return real_lock(target, blocking=blocking)
        raise BlockingIOError

    monkeypatch.setattr(platform_compat, "lock", busy)
    assert integrations_run.settle_pending(cfg, root) == 0
    assert not kinds(run, "host_write_done", "host_write_failed") and calls(gh) == []


def test_the_pending_mark_is_made_through_the_seams_open(cflow, monkeypatch):
    import os

    from agentflow import platform_compat

    cfg, root, run = owing(cflow)
    opened: list[tuple] = []
    real = platform_compat.open_nofollow

    def spy(path, flags, mode=0o600, *, nonblock):
        opened.append((flags & (os.O_WRONLY | os.O_CREAT), mode, nonblock))
        return real(path, flags, mode, nonblock=nonblock)

    monkeypatch.setattr(platform_compat, "open_nofollow", spy)
    integrations_run._touch_mark(root)
    assert opened == [(os.O_WRONLY | os.O_CREAT, 0o600, False)]
    assert integrations_run._mark_path(root).exists()
