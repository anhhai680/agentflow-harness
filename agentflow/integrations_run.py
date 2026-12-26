"""The actor beside `integrations.py` (issue-156, slice A2): it reads the user file's switches, the repository's
`origin` and the user's connections, and hands them to the pure rules. It imports no host module.

`switches()` reads the user file on every call, so a switch the dashboard flips takes effect in a running process
without a restart. `resolve` runs one `git remote get-url origin` per repository path per process. Nothing here
reads a token.
"""

from __future__ import annotations

import copy
import os
import subprocess
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from agentflow import forge, host_setup, integrations, integrations_gitlab, layers, platform_compat
from agentflow.events import parse_iso
from agentflow.integrations import Connection, GheConnection, Hosts, Parked, Switches
from agentflow.integrations_gitlab import GitLabConnection

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.state import Run
    from agentflow.tracker import Tracker

_ORIGINS: dict[Path, str | None] = {}  # the `origin` URL of each repository path asked about, None for no origin
_GIT_TIMEOUT_S = 10


def switches() -> Switches:
    """The host switches in the user file now. Raises the `layers.LayerError` of a user file that cannot be read or
    holds a value `layers.switch_values` refuses; there is no cache."""
    settings = layers.load_user_settings()
    return Switches(*layers.switch_values({host: getattr(settings, host) for host in integrations.HOSTS}))


def _origin_url(repo: Path) -> str | None:
    """`origin`'s URL for `repo`, asked once per process per resolved path; None when there is none or git fails."""
    try:
        key = Path(repo).resolve()
    except (OSError, RuntimeError):
        key = Path(repo)
    if key in _ORIGINS:
        return _ORIGINS[key]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
    url: str | None
    try:
        done = subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo, env=env, timeout=_GIT_TIMEOUT_S,
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        url = done.stdout.strip() if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        url = None
    _ORIGINS[key] = url or None
    return _ORIGINS[key]


def enterprise_hosts() -> frozenset[str]:
    """The hostnames of the user file's valid `github_enterprise.connections`, whatever the switch says (a switch that is
    off still names a GitHub Enterprise repository, so it is parked and not taken for github.com). It reads no token.
    Raises the `layers.LayerError` of a user file that cannot be read."""
    conns, _ = integrations.parse_ghe_connections(layers.load_user_settings().github_enterprise.get("connections"))
    return frozenset(conn.hostname for conn in conns)


def gitlab_hosts() -> frozenset[str]:
    """The hostnames of the user file's valid `gitlab_enterprise.connections`, whatever the switch says, as
    `enterprise_hosts`. `gitlab.com` is built in and never among them. It reads no token. Raises the `layers.LayerError`
    of a user file that cannot be read."""
    raw = layers.load_user_settings().gitlab_enterprise.get("connections")
    return frozenset(conn.hostname for conn in integrations_gitlab.parse_connections("gitlab_enterprise", raw)[0])


def resolve(repo: Path, forge_key: str, tracker_key: str) -> Hosts:
    """The forge and tracker `repo` uses, from its `origin`, the hostnames of the user's GitHub Enterprise and GitLab
    Enterprise connections and the two config keys. The user file is read only when it is needed to tell the host: a
    `gitlab.com` origin, or a GitLab `forge.host`, stays on GitLab beside a file that cannot be read. Raises
    `integrations.resolve_hosts`' `ValueError` and `enterprise_hosts`' `LayerError`."""
    url = _origin_url(repo)
    origin_host = forge.host_of(url)
    if origin_host != forge.GITLAB and forge_key not in integrations.GITLAB_KINDS:
        origin_host = forge.host_of(url, enterprise_hosts(), gitlab_hosts())
    return integrations.resolve_hosts(forge_key, tracker_key, origin_host)


def connection_for(repo: Path, cfg: Config) -> Connection | None:
    """The user's connection that serves `repo`'s pair, or None: nothing matches, two match equally (`validate`
    reports the tie), or the pair needs no Azure DevOps. An `azure_repos` forge is matched by `origin`'s
    organization and project; a GitHub forge with an `azure_boards` tracker, by `azure_boards.project` (an unset
    project matches nothing). Only the user file's connections count. It reads no token."""
    hosts = cfg.hosts
    if "azure_devops" not in integrations.needs(hosts):
        return None
    conns, _ = integrations.parse_connections(layers.load_user_settings().azure_devops.get("connections"))
    try:
        if hosts.forge == "azure_repos":
            remote = forge.Remote.parse(_origin_url(repo))
            if remote is None or remote.host != forge.AZURE_REPOS:
                return None
            return integrations.match(conns, remote.org, remote.project or None)
        block = cfg.merged.get("azure_boards")
        project = block.get("project") if isinstance(block, dict) else None
        if not isinstance(project, str) or not project:
            return None
        return integrations.match_project(conns, project)
    except integrations.Tie:
        return None


def ghe_connection_for(repo: Path, cfg: Config) -> GheConnection | None:
    """The user's GitHub Enterprise connection that serves `repo`, or None: the pair does not use GitHub Enterprise as
    its forge, `origin` is not on a connection's host, or no connection has `origin`'s organization. Only the user
    file's connections count. It reads no token and runs no `gh`."""
    hosts = cfg.hosts
    if integrations.GHE not in integrations.needs(hosts) or hosts.forge != integrations.GHE:
        return None
    known = enterprise_hosts()
    remote = forge.Remote.parse(_origin_url(repo), known)
    if remote is None or remote.host != forge.GITHUB_ENTERPRISE:
        return None
    conns, _ = integrations.parse_ghe_connections(layers.load_user_settings().github_enterprise.get("connections"))
    return integrations.match_ghe(conns, remote.hostname, remote.owner)


def gitlab_connection_for(repo: Path, cfg: Config) -> GitLabConnection | None:
    """The user's GitLab connection that serves `repo`, or None: the pair is not GitLab, `origin` is not on the pair's
    own kind of host, or no connection's path holds `origin`'s project. Only the user file's connections count. It
    reads no token."""
    kind = cfg.hosts.forge
    if kind not in integrations.GITLAB_KINDS:
        return None
    remote = forge.Remote.parse(_origin_url(repo), enterprise_hosts(), gitlab_hosts())
    if remote is None or remote.host != kind:
        return None
    raw = getattr(layers.load_user_settings(), kind).get("connections")
    conns = integrations_gitlab.parse_connections(kind, raw)[0]
    return integrations_gitlab.match_path(conns, remote.hostname, f"{remote.owner}/{remote.name}")


def boards_project(repo: Path, cfg: Config) -> str:
    """The Azure DevOps project a run's work items live in: `origin`'s project on an `azure_repos` forge, else
    `azure_boards.project` for an `azure_boards` tracker, else `""` (also when the value is not a non-empty string).
    It reads no token."""
    hosts = cfg.hosts
    if hosts.forge == "azure_repos":
        remote = forge.Remote.parse(_origin_url(repo))
        return remote.project if remote is not None and remote.host == forge.AZURE_REPOS else ""
    if hosts.tracker == "azure_boards":
        block = cfg.merged.get("azure_boards")
        project = block.get("project") if isinstance(block, dict) else None
        return project if isinstance(project, str) else ""
    return ""


def parked(cfg: Config, repo: Path) -> Parked | None:
    """Why `repo` is parked (`integrations.verdict` of its pair, the user file's switches now and its connection), or
    None when it is usable. It fails closed: a `LayerError` from `switches()` propagates."""
    found = integrations.verdict(cfg.hosts, switches(), connection_for(repo, cfg), ghe_connection_for(repo, cfg),
                                 gitlab_connection_for(repo, cfg))
    return found if isinstance(found, Parked) else None


def forge_set(cfg: Config) -> bool:
    """The merged config's `forge.host` is not `auto`: the pack says which host the repository is on."""
    block = cfg.merged.get("forge")
    return isinstance(block, dict) and block.get("host", "auto") != "auto"


def _hosts_now(cfg: Config, repo: Path) -> Hosts:
    """`cfg.hosts` resolved again, as a config load resolves it: the user's connections may have changed since `cfg`
    was loaded."""
    def key(block: str, name: str) -> str:
        found = cfg.merged.get(block)
        value = found.get(name, "auto") if isinstance(found, dict) else "auto"
        return value if isinstance(value, str) else ""

    try:
        return resolve(repo, key("forge", "host"), key("tracker", "kind"))
    except ValueError as exc:
        return getattr(exc, "hosts", integrations.GITHUB_ONLY)


def setup_repo(name: str, repo: Path, cfg: Config) -> host_setup.SetupRepo:
    """What `host_setup.setup_rows` needs to know of `repo`. It reads no token; a `LayerError` propagates."""
    known, self_managed = enterprise_hosts(), gitlab_hosts()
    cfg = replace(cfg, hosts=_hosts_now(cfg, repo))
    url = _origin_url(repo)
    return host_setup.SetupRepo(name, forge.Remote.parse(url, known, self_managed),
                                host_setup.unknown_host(url, known, self_managed), forge_set(cfg), parked(cfg, repo))


def start_line(cfg: Config, repo: Path, params: Mapping[str, object] | None = None) -> str | None:
    """The line that refuses a start for `repo`, or None: `parked`'s line, whatever its host, else `GITLAB_NO_ISSUES`
    for a GitLab pair whose `params` name an `issue`, which it cannot read yet. It raises what `parked` raises."""
    found = parked(cfg, repo)
    if found is not None:
        return found.line
    if cfg.hosts.forge in integrations.GITLAB_KINDS and (params or {}).get("issue") not in (None, ""):
        return integrations.GITLAB_NO_ISSUES
    return None


# --------------------------------------------------------------------------- owed writes (a host that is off)

LOCK_NAME = "host_writes.lock"  # under the runs root: held by a sweep pass
OWED_MARK = "host_writes.owed"  # under the runs root: a write may be owed; a hint, the run logs are the truth
FAILED_EVERY_S = 3600  # a still-owed write that keeps failing is recorded once an hour at most

# What `host_write_failed` says, one fixed text per kind of failure: never the host's reply.
REASON_UNREACHABLE = "the host could not be reached"
REASON_REFUSED = "the host refused the write"
REASON_MOVED = "the claim moved again, so it was not deleted"
REASON_OTHER = "the write failed"


def _now() -> datetime:
    return datetime.now(UTC)


def github_off(cfg: Config, run: Run | None = None) -> bool:
    """A GitHub forge's writes are owed: the forge is GitHub (the `run`'s recorded pair, else `cfg`'s) and `cfg`'s
    switch for GitHub is off. It reads the loaded switches, as `forge.for_repo` and `tracker.for_repo` do."""
    if run is not None:
        from agentflow import config_trust  # here: it imports config, which imports this module

        hosts = config_trust.run_hosts(run)
    else:
        hosts = getattr(cfg, "hosts", integrations.GITHUB_ONLY)
    return hosts.forge == "github" and not getattr(cfg, "switches", integrations.DEFAULT_SWITCHES).github


def azure_off(cfg: Config, run: Run | None = None) -> bool:
    """An Azure Boards tracker's writes are owed: the tracker is `azure_boards` (the `run`'s recorded pair, else `cfg`'s)
    and `cfg`'s switch for Azure DevOps is off. As `github_off`, it reads the loaded switches."""
    if run is not None:
        from agentflow import config_trust  # here: it imports config, which imports this module

        hosts = config_trust.run_hosts(run)
    else:
        hosts = getattr(cfg, "hosts", integrations.GITHUB_ONLY)
    return hosts.tracker == "azure_boards" and not getattr(cfg, "switches", integrations.DEFAULT_SWITCHES).azure_devops


def ghe_off(cfg: Config, repo: Path, run: Run | None = None) -> bool:
    """A GitHub Enterprise forge's writes are owed: the forge is GitHub Enterprise (the `run`'s recorded pair, else
    `cfg`'s) and either `cfg`'s switch for it is off or no connection of the user file serves `repo`'s `origin`
    (`ghe_connection_for`, read live, on that pair). A user file that cannot be read counts as off. It reads no token
    and runs no `gh`."""
    if run is not None:
        from agentflow import config_trust  # here: it imports config, which imports this module

        hosts = config_trust.run_hosts(run)
    else:
        hosts = getattr(cfg, "hosts", integrations.GITHUB_ONLY)
    if hosts.forge != integrations.GHE:
        return False
    if not getattr(cfg, "switches", integrations.DEFAULT_SWITCHES).github_enterprise:
        return True
    pinned = copy.copy(cfg)
    pinned.hosts = hosts
    try:
        return ghe_connection_for(Path(repo), pinned) is None
    except layers.LayerError:
        return True


def gitlab_off(cfg: Config, repo: Path, run: Run | None = None) -> bool:
    """`ghe_off` for a GitLab forge (the `run`'s recorded pair, else `cfg`'s): its writes are owed when `cfg`'s switch
    for the pair's kind is off, or when no connection of the user file serves `repo`'s `origin`
    (`gitlab_connection_for`, read live). A user file that cannot be read counts as off. It reads no token."""
    if run is not None:
        from agentflow import config_trust  # here: it imports config, which imports this module

        hosts = config_trust.run_hosts(run)
    else:
        hosts = getattr(cfg, "hosts", integrations.GITHUB_ONLY)
    if hosts.forge not in integrations.GITLAB_KINDS:
        return False
    if not getattr(getattr(cfg, "switches", integrations.DEFAULT_SWITCHES), hosts.forge):
        return True
    pinned = copy.copy(cfg)
    pinned.hosts = hosts
    try:
        return gitlab_connection_for(Path(repo), pinned) is None
    except layers.LayerError:
        return True


def owe(run: Run, host: str, what: str, target: str, **extra: str) -> None:
    """Record `host_write_pending` for a write to `host` that is off, once: a write already owed (no later
    `host_write_done`) is not recorded again. Raises nothing the event log does not."""
    if any((e.get("host"), e.get("what"), e.get("target")) == (host, what, target)
           for e in integrations.pending(run.events.read())):
        return
    run.emit("host_write_pending", host=host, what=what, target=target, **extra)
    _touch_mark(Path(run.repo))


def tracker_unbuilt(run: Run, host: Tracker, what: str) -> bool:
    """True when `host` writes nothing yet (its class sets `unbuilt`), so the caller skips the write named `what`. The
    first skip of a run is recorded as `tracker_unsupported`; later ones are not."""
    if not getattr(host, "unbuilt", False):
        return False
    if not any(e.get("type") == "tracker_unsupported" for e in run.events.read()):
        run.emit("tracker_unsupported", tracker=host.name, what=what)
    return True


def _mark_path(repo: Path) -> Path:
    from agentflow.state import runs_root  # here: state imports config, which imports this module

    return runs_root(Path(repo)) / OWED_MARK


def _touch_mark(repo: Path) -> None:
    """Note that a write may be owed, so the sweep looks at the run logs. A hint only: never raises."""
    try:
        path = _mark_path(repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        os.close(platform_compat.open_nofollow(path, os.O_WRONLY | os.O_CREAT, 0o600, nonblock=False))
    except OSError:
        pass


def pending_writes(repo: Path) -> list[tuple[str, dict]]:
    """Every owed write of the repository's runs, archived ones included, as `(run id, its host_write_pending
    event)`, oldest run first. A run whose log cannot be read is left out."""
    from agentflow.state import list_runs  # here: state imports config, which imports this module

    found: list[tuple[str, dict]] = []
    for run in list_runs(Path(repo)):
        try:
            found.extend((run.id, event) for event in integrations.pending(run.events.read()))
        except Exception:  # one unreadable log is not a reason to list no other
            continue
    return found


def reason_for(exc: BaseException) -> str:
    """The fixed text for a failed owed write, by the kind of exception; never the exception's own text."""
    from agentflow import claims

    if isinstance(exc, claims.Unreachable | OSError | subprocess.SubprocessError):
        return REASON_UNREACHABLE
    if isinstance(exc, claims.Lost):
        return REASON_MOVED
    if isinstance(exc, forge.HostError) and getattr(exc, "kind", None) in ("network", "server", "throttled"):
        return REASON_UNREACHABLE  # an Azure call that may work later (`ado_http.AdoError.kind`)
    if isinstance(exc, claims.ClaimError | forge.HostError):
        return REASON_REFUSED
    return REASON_OTHER


def _failure_due(events: list[dict], key: tuple, now: datetime) -> bool:
    """No `host_write_failed` of `key` was recorded within the last `FAILED_EVERY_S`."""
    for event in reversed(events):
        if event.get("type") == "host_write_failed" and (event.get("host"), event.get("what"),
                                                         event.get("target")) == key:
            at = parse_iso(event.get("ts"))
            return at is None or (now - at).total_seconds() >= FAILED_EVERY_S
    return True


def _do(cfg: Config, run: Run, event: dict) -> None:
    """Make one owed write. Raises what the write raises."""
    what, target = event.get("what"), str(event.get("target"))
    if what in ("claim_release", "boards_claim_release"):
        from agentflow import claim_sync

        claim_sync.release_owed(cfg, run, str(event.get("reason") or "released"))
    elif what == "issue_label_remove":
        from agentflow import tracker

        label = str(event.get("label") or cfg.issues.in_progress_label)
        from agentflow import config_trust  # here: it imports config, which imports this module

        owed_to = copy.copy(cfg)
        # the write is the host it was owed to whatever the pack names now: GitHub Enterprise and GitLab on the run's
        # own pair
        own_pair = event.get("host") in (integrations.GHE, *integrations.GITLAB_KINDS)
        owed_to.hosts = config_trust.run_hosts(run) if own_pair else integrations.GITHUB_ONLY
        tracker.for_repo(run.repo, owed_to).remove_label(run.repo, target, label)
        if not any(e.get("type") == "issue_released" for e in run.events.read()):
            run.emit("issue_released", issue=target, label=label)
    else:
        raise ValueError(what)  # a write a later slice owes: this engine cannot make it


def _settle(cfg: Config, repo: Path, on: Switches) -> tuple[int, bool]:
    """One pass: `(writes done, a write is still owed)`."""
    from agentflow.state import list_runs

    live = copy.copy(cfg)
    live.switches = on
    done = 0
    owed = False
    for run in list_runs(repo):
        for event in integrations.pending(run.events.read()):
            host = event.get("host")
            if (host not in integrations.HOSTS or not getattr(on, str(host))
                    or (host == integrations.GHE and ghe_off(live, run.repo, run))  # no connection: no attempt
                    or (host in integrations.GITLAB_KINDS and gitlab_off(live, run.repo, run))):
                owed = True
                continue
            key = (host, event.get("what"), event.get("target"))
            try:
                _do(live, run, event)
            except Exception as exc:  # the write stays owed; the next pass tries it again
                owed = True
                if _failure_due(run.events.read(), key, _now()):
                    run.emit("host_write_failed", host=host, what=key[1], target=key[2], reason=reason_for(exc))
                continue
            run.emit("host_write_done", host=host, what=key[1], target=key[2])
            done += 1
    return done, owed


def settle_pending(cfg: Config, repo: Path) -> int:
    """Do every owed write whose host is on now (the user file's switches, read live) and record `host_write_done`;
    one that fails stays owed, with a `host_write_failed` event at most once an hour per write. Returns the number
    done. With no `OWED_MARK` (nothing was ever owed since the last clean pass) no run log is read. One pass at a
    time per repository (`runs/host_writes.lock`; another pass holding it ends this one at once). Never raises."""
    try:
        on = switches()
        if not any(getattr(on, host) for host in integrations.HOSTS):
            return 0
        mark = _mark_path(Path(repo))
        if not mark.exists():
            return 0
        path = mark.parent / LOCK_NAME
        with open(path, "a", encoding="utf-8") as handle:
            try:
                platform_compat.lock(handle, blocking=False)
            except OSError:
                return 0
            try:
                mark.unlink(missing_ok=True)  # before the scan: an owe() that races it makes the mark again
                done, owed = _settle(cfg, Path(repo), on)
                if owed:
                    _touch_mark(Path(repo))
                return done
            finally:
                platform_compat.unlock(handle)
    except Exception:  # a sweep that cannot run is tried again by the next one
        return 0
