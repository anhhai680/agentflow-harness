"""Which config a run may continue with when the command line names none.

A config decides which shell commands the runner runs (gates, `test_command` checks), so a config path
taken from a run's own record is loaded only when one of these holds; otherwise the run is refused with
a message that says how to go on (`--config <path>`):

1. it is the repository's pack (`<main checkout>/.agentflow/config.yaml`, the `default` below), or
2. it is the config the run was started with (the run's first `run_options` event, written by `start`),
   and the file's SHA-256 still equals the hash recorded then.

The run's later `run_options` events cannot point it at another file: a different path there is refused.
An explicit `--config` on the invocation always wins (the human named it), and is not checked here.

A run on the repository's pack takes `gates` and `gate_sets` from the pack as committed at the last `main` commit
it took in (`taken_sha`), so its gate commands match its work tree (`pin_gates`). That copy is read through git,
never from a work tree. Every other setting is the main checkout's.
"""

from __future__ import annotations

import copy
import hashlib
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

from agentflow import forge, pack, slots
from agentflow.config import FLOOR_IDS, Config, ConfigError, Step, layer_files, load_config, parse_evidence
from agentflow.gitops import merge_base, merge_in_progress, read_blob, verified_tree_paths
from agentflow.integrations import FORGES, GITHUB_ONLY, GITLAB_HOST_MOVED, GITLAB_KINDS, TRACKERS, Hosts
from agentflow.layers import MAX_CONFIG_BYTES, LayerError
from agentflow.state import Run

__all__ = ["GHE_HOST_MOVED", "ConfigUntrusted", "changed_layers", "config_sha256", "ghe_host_moved", "gitlab_host_moved",
           "layers_sha256", "pin_and_fit", "pin_gates", "pin_hosts", "run_config_path", "run_hosts", "start_options",
           "take_gates", "taken_sha", "trusted_config_path"]

PACK_FILE = f"{pack.PACK_DIR}/config.yaml"

GHE_HOST_MOVED = ("{run} started on GitHub Enterprise host {host}, and origin is not on that host now; a run never "
                  "changes host. Put origin back, or cancel the run and start a new one.")


class ConfigUntrusted(ConfigError):
    """The config recorded for a run is not one the runner may load without an explicit `--config`."""


def config_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def layers_sha256(paths: list[Path]) -> str:
    """One SHA-256 over each file's path and bytes, in order: it changes when a layer file's content, its place in
    the stack or the set of files changes. Bytes only: a broken file still has a digest."""
    digest = hashlib.sha256()
    for path in paths:
        path = Path(path)
        digest.update(str(path).encode("utf-8", "surrogateescape") + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def start_options(path: Path, layer_paths: list[Path] | None = None) -> dict[str, Any]:
    """What `start` records in `run_options` about its config: the absolute path and the content hash, and with
    `layer_paths` (`config.layer_files`) the digest of all the layers and each file's own digest, so a resume can
    name the layer files that changed since."""
    path = Path(path).resolve()
    options: dict[str, Any] = {"config": str(path), "config_sha256": config_sha256(path)}
    if layer_paths is not None:
        options["layers_sha256"] = layers_sha256(layer_paths)
        options["layer_digests"] = {str(p): config_sha256(p) for p in layer_paths}
    return options


def changed_layers(run: Run, cfg: Config) -> list[Path]:
    """The layer files of `cfg` that differ from the ones `run` started with: changed, new or gone. Empty when
    nothing changed, when the run was started before the digests were recorded, or when `cfg` is not the config the
    run started with (a `--config` the human named). It never decides what is trusted: see `trusted_config_path`."""
    first = next((e for e in run.events.read() if e["type"] == "run_options"), None)
    recorded = (first or {}).get("layer_digests")
    if not isinstance(recorded, dict) or not recorded:
        return []
    if str((first or {}).get("config") or "") != str(Path(cfg.path).resolve()):
        return []
    try:
        now = {str(p): config_sha256(p) for p in layer_files(cfg)}
    except OSError:
        return []  # a layer that cannot be read now is a load error the run reports itself
    names = [name for name in recorded if recorded.get(name) != now.get(name)]
    names += [name for name in now if name not in recorded]
    return [Path(name) for name in names]


def trusted_config_path(run: Run, explicit: str | Path | None, default: Path) -> Path:
    """The config `run` continues with: `explicit`, else the recorded one if trusted (see the module
    docstring), else `default` (the repository's pack) when nothing is recorded. Raises `ConfigUntrusted`."""
    if explicit:
        return Path(explicit)
    default = Path(default).resolve()
    first = next((e for e in run.events.read() if e["type"] == "run_options"), None)
    started = str((first or {}).get("config") or "")
    latest = str((run.state.get("options") or {}).get("config") or "")
    if latest and latest != started:
        raise ConfigUntrusted(latest, f"{run.id} records a config it was not started with ({started or 'none'}); "
                              f"refusing to load it. Pass `--config <path>` to choose one.")
    if not started:
        return default
    path = Path(started).resolve()
    if path == default:
        return path
    recorded = str(first.get("config_sha256") or "") if first else ""
    try:
        current = config_sha256(path)
    except OSError as exc:
        raise ConfigUntrusted(started, f"{run.id} was started with {started}, which cannot be read ({exc}). "
                              "Pass `--config <path>` to choose one. "
                              f"Pass --config {pack.PACK_DIR}/config.yaml to use the repository's pack.") from exc
    if not recorded or current != recorded:
        raise ConfigUntrusted(started, f"{started} changed since {run.id} started (its SHA-256 is not the one "
                              f"recorded then); refusing to load it. Pass `--config {started}` to use it as it is now.")
    return path


def run_hosts(run: Run) -> Hosts:
    """The forge and tracker `run` began with (its `run_started` event, as `state.py` reduced it): a run never
    changes host when its pack does. A log with neither field (a run from before slice A2), or one naming a
    host this engine does not know, is `GITHUB_ONLY`."""
    forge, tracker = run.state.get("forge"), run.state.get("tracker")
    if forge in FORGES and tracker in TRACKERS:
        return Hosts(forge, tracker)
    return GITHUB_ONLY


def ghe_host_moved(run: Run) -> str | None:
    """`GHE_HOST_MOVED` for `run` when it began on a GitHub Enterprise host (`ghe_host` in its `run_started`) and
    `origin` is not on that host now, else None (also for a run with no such host). It fails closed: a user file that
    cannot be read gives that error's text. It reads no token and runs no `gh`."""
    host = run.state.get("ghe_host")
    if not isinstance(host, str) or not host:
        return None
    from agentflow import integrations_run  # here: `config` imports it, and a run on github.com never loads it

    try:
        remote = forge.Remote.parse(integrations_run._origin_url(run.repo), integrations_run.enterprise_hosts())
    except LayerError as exc:
        return str(exc)
    if remote is not None and remote.host == forge.GITHUB_ENTERPRISE and remote.hostname == host:
        return None
    return GHE_HOST_MOVED.format(run=run.id, host=host)


def gitlab_host_moved(run: Run) -> str | None:
    """`ghe_host_moved` for a GitLab run (`gitlab_host` in its `run_started`): `GITLAB_HOST_MOVED` when `origin` is
    not on that host now. The recorded host counts as a GitLab host here, so a removed connection is not a moved
    `origin` (the run is held for it instead). Another project on the same host is not one either."""
    host = run.state.get("gitlab_host")
    if not isinstance(host, str) or not host:
        return None
    from agentflow import integrations_run  # here: `config` imports it, and a run on github.com never loads it

    try:
        remote = forge.Remote.parse(integrations_run._origin_url(run.repo),
                                    gitlab_hosts=integrations_run.gitlab_hosts() | {host})
    except LayerError as exc:
        return str(exc)
    if remote is not None and remote.host in GITLAB_KINDS and remote.hostname == host:
        return None
    return GITLAB_HOST_MOVED.format(run=run.id, host=host)


def pin_hosts(run: Run, cfg: Config) -> Config:
    """`cfg` with `hosts` set to the pair `run` recorded, for every config a run loads after it began (resume, the
    live loop's reload, the control actions). A copy: `cfg` itself is not changed. `ConfigUntrusted` when the run
    began on a GitHub Enterprise or GitLab host that `origin` has left (`ghe_host_moved`, `gitlab_host_moved`): a run
    never changes host."""
    moved = ghe_host_moved(run) or gitlab_host_moved(run)
    if moved is not None:
        raise ConfigUntrusted("", moved)
    pinned = copy.copy(cfg)
    pinned.hosts = run_hosts(run)
    return pinned


def taken_sha(run: Run, fork_from: str) -> str:
    """The last `main` commit `run` took in, from the runner's own events: the commit of a merge still in progress in
    its work tree, else the target of its last finished merge (the runner's, or a person's that was accepted), else its
    fork commit. "" for a run that records none.

    A merge's target counts only when it is on `origin/<fork_from>`: the sync picks a half-done merge up from
    `MERGE_HEAD`, which a session can write, and its commit must not choose what the runner runs."""

    def on_target(sha: str) -> bool:
        return merge_base(Path(run.repo), sha, f"refs/remotes/origin/{fork_from}") == sha

    taken, merging = "", ""
    for event in run.events.read():
        if event["type"] == "sync_started":
            merging = str(event.get("target_sha") or "")
        elif event["type"] in ("base_synced", "auto_merge_synced", "commits_accepted") and event.get("target"):
            target, merging = str(event["target"]), ""
            taken = target if on_target(target) else taken
    worktree = str(run.state.get("worktree") or "")
    if merging and worktree and Path(worktree).is_dir() and merge_in_progress(Path(worktree)) and on_target(merging):
        return merging
    return taken or str(run.state.get("base_sha") or "")


def _committed_pack(run: Run, cfg: Config, sha: str) -> Config | None:
    """The pack as committed at `sha`, loaded as `cfg.path` is; None when that commit holds no pack. `ConfigError`
    when it holds one that cannot be read or loaded: the main checkout's file never stands in for it."""
    where = f"{PACK_FILE} at {sha[:12]}, the last commit {run.id} took in"
    data = read_blob(Path(run.repo), sha, PACK_FILE, MAX_CONFIG_BYTES)
    if data is None:
        paths = verified_tree_paths(Path(run.repo), sha)
        if paths is not None and PACK_FILE not in paths:
            return None
        raise ConfigError("", f"cannot read {where}")
    try:
        return load_config(cfg.path, user=False, data=data)
    except ConfigError as exc:
        raise ConfigError(exc.path, f"{exc.message} (loading {where})") from exc


def pin_gates(run: Run, cfg: Config) -> Config:
    """`cfg` with `gates` and `gate_sets` of the pack committed at `taken_sha`, as a copy. `cfg` itself when they are
    the same, when it is not the repository's pack (a `--config` run), or when that commit holds no pack."""
    try:
        if Path(cfg.path).resolve() != Path(pack.pack_config(run.repo)).resolve():
            return cfg
    except (pack.PackError, subprocess.CalledProcessError, OSError):
        return cfg
    sha = taken_sha(run, cfg.project.fork_from)
    found = _committed_pack(run, cfg, sha) if sha else None
    if found is None or (found.gates, found.gate_sets) == (cfg.gates, cfg.gate_sets):
        return cfg
    pinned = copy.copy(cfg)
    pinned.gates, pinned.gate_sets = found.gates, found.gate_sets
    return pinned


SESSIONS = ("review", "fix", "sync")  # a step's own sessions, each a `Step` with its own gates


def _named(gates: str | list[str] | None) -> list[str]:
    return [gates] if isinstance(gates, str) else list(gates or [])


def _by_place(steps: list[Step], at: tuple[str, ...]):
    """Each step under `steps`, nested ones and sessions too, with its path of ids."""
    for step in steps:
        here = (*at, step.id)
        yield here, step
        yield from _by_place(step.steps, here)
        for slot in SESSIONS:
            session = getattr(step, slot)
            if session is not None:
                yield (*here, slot), session


def _fit_steps(steps: list[Step], at: tuple[str, ...], old: dict[tuple[str, ...], list[Step]], known: set[str],
               changed: list[str]) -> list[Step]:
    """`steps` (the caller's own copy) with each gate name outside `known` replaced by what the same step names in the
    old pack (`old`, by place), or dropped. A listed step that the old pack lacks and that is left with no gate is left
    out; a session is never left without its gates (`ConfigError`)."""

    def fit(step: Step, here: tuple[str, ...], listed: bool) -> bool:
        step.steps = _fit_steps(step.steps, here, old, known, changed)
        for slot in SESSIONS:
            session = getattr(step, slot)
            if session is not None:
                fit(session, (*here, slot), False)
        names = _named(step.gates)
        if all(name in known for name in names):
            return True
        same = old.get(here, [])
        before = next((s for s in same if s.lanes == step.lanes), same[0] if same else None)
        gates = before.gates if before is not None else None
        if gates is None:
            gates = [name for name in names if name in known] or None
        where = "/".join(here)
        if gates is None and not listed:
            raise ConfigError("", f"step {where}: the run's commit has none of the gates {names}")
        step.gates = copy.copy(gates)
        if gates is None and before is None:
            changed.append(f"step {where} is left out")
            return False
        changed.append(f"step {where}: gates {names} -> {_named(gates)}")
        return True

    return [step for step in steps if fit(step, (*at, step.id), True)]


def _fit(pinned: Config, found: Config) -> tuple[Config, list[str]]:
    """`pinned` with every reference to a gate or gate set that `found` (the run's commit) lacks replaced or left out,
    and one line for each. Every other setting, fences, approvals and phases included, stays as `pinned` has it."""
    known = {*found.gates, *found.gate_sets}
    changed: list[str] = []
    fitted = copy.copy(pinned)
    fitted.phases, fitted.policy, fitted.guardrails, fitted.raw = copy.deepcopy(
        (pinned.phases, pinned.policy, pinned.guardrails, pinned.raw))
    for name, phase in fitted.phases.items():
        before = found.phases.get(name)
        old: dict[tuple[str, ...], list[Step]] = {}
        for here, step in _by_place(before.steps if before else [], (name,)):
            old.setdefault(here, []).append(step)
        phase.steps = _fit_steps(phase.steps, (name,), old, known, changed)

    raw_obligations = (fitted.raw.get("policy") or {}).get("obligations") or {}
    for key, obligation in list(fitted.policy.obligations.items()):
        if key in FLOOR_IDS:
            continue
        lost = [e for e in obligation.require if e.kind == "gates" and e.arg not in found.gate_sets]
        if not lost:
            continue
        require = tuple(e for e in obligation.require if e not in lost)
        entry = raw_obligations.get(key)
        if require:
            fitted.policy.obligations[key] = replace(obligation, require=require)
            if isinstance(entry, dict):
                entry["require"] = [text for text in entry["require"] if parse_evidence(text) not in lost]
        else:
            del fitted.policy.obligations[key]
            raw_obligations.pop(key, None)
        changed.append(f"obligation {key}: left out {[f'gates:{e.arg}' for e in lost]}")

    guard = fitted.guardrails
    lifted = [name for name in guard.constraint_gates if name in found.gates]
    if lifted != guard.constraint_gates:
        changed.append(f"constraint_override: gates {guard.constraint_gates} -> {lifted}")
        guard.constraint_gates = lifted
        block = fitted.raw["guardrails"]
        if lifted:
            block["constraint_override"]["gates"] = list(lifted)
        else:  # the trailer stays in `reject_trailers`, so it stays refused
            guard.constraint_trailer = ""
            del block["constraint_override"]
    return fitted, changed


def pin_and_fit(run: Run, cfg: Config) -> Config:
    """`pin_gates` for a config the run cannot do without (a resume, a merge). Where `cfg` names a gate that the
    committed gates don't have, only that reference is taken from the pack committed there or left out (`_fit`), and
    the run records `config_reload_skipped`. `ConfigError` when the result still does not validate."""
    pinned = pin_gates(run, cfg)
    if pinned is cfg:
        return cfg
    from agentflow.config_validate import validate  # inline: config_validate -> retro -> pipeline -> this module

    def errors(of: Config) -> list[str]:
        return [f"{i.path}: {i.message}" for i in validate(of, run.repo) if i.level == "error"]

    known = errors(cfg)
    new = [line for line in errors(pinned) if line not in known]
    if not new:
        return pinned
    sha = taken_sha(run, cfg.project.fork_from)
    fitted, changed = _fit(pinned, _committed_pack(run, cfg, sha))
    left = [line for line in errors(fitted) if line not in known]
    if left:
        raise ConfigError("", f"{run.id} cannot use {cfg.path} with the gates of {sha[:12]}, the last commit it took "
                          f"in: {'; '.join(left)[:2000]}. Fix that file, or pass `--config <path>`.")
    run.emit("config_reload_skipped", sha256=layers_sha256(layer_files(cfg)), reason="; ".join(new)[:2000],
             commit=sha, changed="; ".join(changed)[:2000])
    return fitted


def take_gates(run: Run, cfg: Config) -> None:
    """Move a live `cfg` to the gates of the commit just merged in. It is changed in place, so the loop, the executor
    and the resolver, which all hold it, see the same gates."""
    pinned = pin_and_fit(run, cfg)
    if pinned is not cfg:
        vars(cfg).update(vars(slots.render(pinned, slots.slot_of(run))))


def run_config_path(run: Run, explicit: str | Path | None = None) -> Path:
    """`trusted_config_path` with the repository's pack as the default. A repository without a pack still
    continues a run on the trusted config it records; `PackError` only when the pack is the one it would load."""
    if explicit:
        return Path(explicit)
    default = pack.pack_config_path(run.repo)
    path = trusted_config_path(run, None, default)
    if path == default.resolve():
        return pack.pack_config(run.repo)  # `PackError` when the repository has no pack
    return path
