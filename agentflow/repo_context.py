"""One repository as the dashboard serves it, and the pure rescan that turns a workspace into a map of them.

A `RepoContext` holds a repository's checkout, its loaded pack and its state together, so a request uses one
repository's `repo`, `cfg` and `config` and never a mix. A scanned repository's files are untrusted input: loading
its pack, counting its runs and looking for a live runner catch every `Exception` and turn it into an `error`
context, zero counts or a kept `missing` context, so one broken repository never costs the others their place.
A context keeps a stamp (digests of its pack file and the user file) of the config it loaded, so `reload_changed`
can load an edited file again without a restart.

Nothing here starts a server or a thread; the dashboard calls `reconcile` and swaps in what it returns, and
`agentflow dashboard` calls `plan_start` to decide what it serves."""

from __future__ import annotations

import copy
import hashlib
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import Literal, NamedTuple

from . import hitl, integrations, integrations_run, layers, pack, repo_set, state
from .config import Config, ConfigError, load_config
from .events import lock_state
from .repo_set import RepoRef, RepoSet, Skipped

State = Literal["live", "not_set_up", "missing", "error"]
Stamp = tuple[str, str]  # the digests of a pack's config file and of the user config file; "" for one that can't be read

ERROR_MAX = 300  # an error text is cut to one line of at most this many characters
ACTIVE = ("running", "refining", "held")  # the `display_status` values of a run that is working
COUNTS_TTL_S = 5.0  # how long `CountCache` reuses a repository's counts


@dataclass
class RepoContext:
    id: str  # `pack.repo_id` of the main checkout
    name: str
    repo: Path
    cfg: Config | None = None
    config: Path | None = None  # the `--config` file a single-repository dashboard was started with
    state: State = "live"
    error: str | None = None
    # the runs directory resolved when a workspace context was built; None for a single-repository context, which
    # follows its pack's `paths.state_dir` as it changes
    runs: Path | None = None
    # `config_stamp` of the files `cfg` was loaded from (None until a load records one), and the stamp of the last
    # load that failed, so a broken edit is reported once and a fixed one is tried again
    stamp: Stamp | None = None
    failed_stamp: Stamp | None = None


def _one_line(text: object) -> str:
    return " ".join(str(text).split())[:ERROR_MAX]


def _failed(ctx: RepoContext, text: object) -> RepoContext:
    return replace(ctx, cfg=None, state="error", error=_one_line(text))


def runs_dir(ctx: RepoContext) -> Path | None:
    """The runs directory `ctx.repo`'s pack names now, resolved; None when it can't be resolved."""
    try:
        return state.runs_root(ctx.repo).resolve()
    except Exception:  # a hostile `paths.state_dir`: `~nosuchuser`, a NUL byte, an unreadable folder
        return None


def load_context(ref: RepoRef) -> RepoContext:
    """`ref` as a context: its pack loaded when it has one, else `not_set_up`; any failure is an `error` context
    with the reason on one line. A `.agentflow` that is a symlink is an error, and the pack it leads to is not read.
    Never raises."""
    ctx = RepoContext(ref.id, ref.name, ref.path)
    if ref.state != "live":
        return replace(ctx, state="not_set_up")
    try:
        why = _symlink_reason(ref.path)
        if why:
            return _failed(ctx, why)
        cfg, stamp = load_stamped(pack.pack_config(ref.path))
        runs = runs_dir(ctx)
        if runs is None:
            return _failed(ctx, "its state directory (paths.state_dir) cannot be resolved")
        return replace(ctx, cfg=cfg, runs=runs, stamp=stamp)
    except Exception as exc:  # whatever the pack's files make `load_config` or a path raise
        return _failed(ctx, exc)


def _symlink_reason(repo: Path) -> str | None:
    """Why `repo`'s `.agentflow` may not be read (it is a symlink, so it could lead to another repository's pack),
    or None."""
    folder = repo / pack.PACK_DIR
    if folder.is_symlink():
        return f"{folder} is a symlink; a workspace repository's pack must be its own"
    return None


def _digest(path: Path) -> str:
    """The sha256 of the first `MAX_CONFIG_BYTES + 1` bytes of `path` (what `layers.read_config_text` reads), or ""
    when it cannot be opened or read."""
    try:
        with path.open("rb") as handle:
            return hashlib.sha256(handle.read(layers.MAX_CONFIG_BYTES + 1)).hexdigest()
    except (OSError, ValueError):
        return ""


def config_stamp(config: Path) -> Stamp:
    """What a load of `config` would read: the digests of the pack file and the user file. A file that is missing or
    unreadable is "". Never raises."""
    try:
        user = layers.user_config_path()
    except Exception:  # a hostile home directory
        return (_digest(config), "")
    return (_digest(config), _digest(user))


def load_stamped(config: Path) -> tuple[Config, Stamp]:
    """`load_config(config)` and the stamp taken just before it, so a file that changes during the load is seen as
    changed on the next check. Raises what `load_config` raises."""
    stamp = config_stamp(config)
    return load_config(config), stamp


def reload_changed(ctx: RepoContext, lock: threading.Lock, current: Callable[[], RepoContext | None]) -> str | None:
    """Load `ctx`'s config again when its pack or the user file changed since `ctx.stamp`.

    A live context whose files hash as they did (or as the last failed load did) costs two reads and nothing else.
    A changed stamp is loaded under `lock`, once, and the new `cfg` and `stamp` are set on `ctx` and on `current()`,
    the snapshot's own context for `ctx.id` now. A load that fails keeps the old `cfg`, records `failed_stamp` and
    returns the failure on one line, once per stamp. Never raises and never changes `state`, `error` or `runs`."""
    try:
        if ctx.state != "live" or ctx.cfg is None:
            return None
        path = Path(ctx.cfg.path)
        seen = config_stamp(path)
        if seen in (ctx.stamp, ctx.failed_stamp):
            return None
        with lock:
            if seen in (ctx.stamp, ctx.failed_stamp):  # another thread got here first
                return None
            try:
                if ctx.runs is not None:
                    why = _symlink_reason(ctx.repo)
                    if why:
                        raise ConfigError("", why)
                cfg, stamp = load_stamped(path)
            except Exception as exc:
                ctx.failed_stamp = seen
                return _one_line(exc)
            for target in {id(c): c for c in (ctx, current()) if c is not None and c.state == "live"}.values():
                target.cfg, target.stamp, target.failed_stamp = cfg, stamp, None
        return None
    except Exception:  # nothing a repository's files make this do may reach a request or the background thread
        return None


def single_context(repo: Path, cfg: Config, config: Path | None = None) -> RepoContext:
    """The one live context of a single-repository dashboard (`make_server`, `--config`): `repo` as given, and no
    frozen runs directory, so it follows its pack as today."""
    root = pack.checkout_root(repo)
    return RepoContext(pack.repo_id(root), root.name, Path(repo), cfg=cfg, config=config)


def usable(ctx: RepoContext) -> bool:
    """Whether a request or a background pass may use `ctx`: it is live, and a workspace context's pack still names
    the runs directory it was built with."""
    return ctx.state == "live" and (ctx.runs is None or runs_dir(ctx) == ctx.runs)


def _runs(ctx: RepoContext) -> list[state.Run]:
    """Every run of `ctx.repo` that loads, oldest first; one that can't be loaded is skipped. An unreadable runs
    root raises."""
    root = state.runs_root(ctx.repo)
    if not root.is_dir():
        return []
    runs = []
    for path in sorted(root.iterdir()):
        try:
            if (path / "events.jsonl").is_file():
                runs.append(state.Run.load(ctx.repo, path.name))
        except Exception:
            continue
    return runs


def counts(ctx: RepoContext) -> dict[str, int]:
    """What `ctx`'s runs need: `waiting` (every inbox item, parked stops included), `active` (a runner is working)
    and `failed` (failed, or stalled with no runner). Zeros when the context is not `usable` (a pack that now names
    another runs directory would count another repository's runs) or its runs can't be read; a run that fails on
    its own costs only its own share."""
    out = {"waiting": 0, "active": 0, "failed": 0}
    if not usable(ctx):
        return out
    try:
        runs = _runs(ctx)
    except Exception:
        return out
    for run in runs:
        try:
            out["waiting"] += len(hitl.inbox_items(ctx.repo, [run]))
        except Exception:
            pass
        try:
            shown = state.display_status(run)
            if shown in ACTIVE:
                out["active"] += 1
            elif run.state["status"] == "failed" or shown == "stalled":
                out["failed"] += 1
        except Exception:
            continue
    return out


class CountCache:
    """`counts` per context, reused for `ttl` seconds. It remembers the context object it counted, so a rescan that
    replaces a context (same id, new object) is counted afresh; a lock keeps its table whole across request threads."""

    def __init__(self, ttl: float = COUNTS_TTL_S, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl = ttl
        self.clock = clock
        self._lock = threading.Lock()
        self._held: dict[str, tuple[RepoContext, float, dict[str, int]]] = {}

    def get(self, ctx: RepoContext) -> dict[str, int]:
        """`counts(ctx)`, as counted at most `ttl` seconds ago for this very object. A caller's copy, never the table's."""
        now = self.clock()
        with self._lock:
            held = self._held.get(ctx.id)
            if held is not None and held[0] is ctx and now - held[1] < self.ttl:
                return dict(held[2])
        fresh = counts(ctx)  # outside the lock: reading runs is slow, and another repository's request must not wait
        with self._lock:
            self._held[ctx.id] = (ctx, now, fresh)
        return dict(fresh)


def in_flight(ctx: RepoContext) -> bool:
    """Whether a runner holds a live lock on any run of `ctx`: in the runs directory it was built with (`ctx.runs`),
    never the one its pack names now, and in `state.runs_root` only for a context with none. True when the runs
    can't be read at all, so a repository is never dropped on a transient error. The lock is checked without
    loading the run, so a run whose log is corrupt still counts when its runner is alive."""
    try:
        root = ctx.runs if ctx.runs is not None else state.runs_root(ctx.repo)
        paths = sorted(root.iterdir()) if root.is_dir() else []
    except Exception:
        return True
    for path in paths:
        try:
            if (path / "events.jsonl").is_file() and lock_state(path) == "live":
                return True
        except Exception:
            continue
    return False


def _resolved(path: Path) -> Path | None:
    try:
        return path.resolve()
    except Exception:
        return None


def _own_default(ctx: RepoContext) -> Path | None:
    """The runs directory `ctx` has when its pack sets no `paths.state_dir`."""
    try:
        return _resolved(pack.user_state_root() / ctx.id / "runs")
    except Exception:
        return None


def _inside(path: Path, folder: Path | None) -> bool:
    return folder is not None and path.is_relative_to(folder)


def _refusal(ctx: RepoContext, holders: dict[Path, list[RepoContext]], state_root: Path | None,
             checkouts: list[tuple[RepoContext, Path | None]], roots: tuple[Path, ...]) -> str | None:
    """Why the live workspace context `ctx` may not use its runs directory, or None when it may."""
    if ctx.runs is None:
        return "its state directory (paths.state_dir) cannot be resolved"
    sharing = holders.get(ctx.runs, [])
    if len(sharing) > 1:
        owner = next((c for c in sharing if _own_default(c) == ctx.runs), None)
        if owner is None:
            others = sorted(c.name for c in sharing if c is not ctx)
            return f"its state directory is shared with {', '.join(others)}"
        if owner is not ctx:
            return f"its state directory belongs to {owner.name}"
    own = _resolved(ctx.repo)
    if _inside(ctx.runs, own):
        return "its state directory is inside the repository"
    for other, checkout in checkouts:
        if other is not ctx and checkout != own and _inside(ctx.runs, checkout):
            return f"its state directory is inside {other.name}'s checkout"
    if state_root is None:
        return "the agentflow state folder cannot be resolved"
    if _inside(ctx.runs, state_root):
        if ctx.runs != _own_default(ctx):
            return "its state directory is in the agentflow state folder but is not this repository's own"
        return None  # its own default, which the user's state folder holds even when a root holds that folder
    root = next((r for r in roots if _inside(ctx.runs, r)), None)
    if root is not None:
        return f"its state directory is inside the workspace root {root}"
    return None


def settle_dirs(contexts: list[RepoContext], roots: Iterable[Path] = ()) -> list[RepoContext]:
    """`contexts` in the same order, each live one that may not use its runs directory replaced by an `error` copy
    (a context is never changed in place). A directory several contexts hold stays with the one whose default it
    is, and with none when it is nobody's default; `missing` contexts hold theirs but are never refused here. A
    live context's directory may not lie inside its own checkout, inside the checkout of any other context given
    (in any state), inside one of the resolved workspace `roots`, nor in the agentflow state folder unless it is
    its own default there (which a root may hold). A clone can ship a state directory; every folder a workspace
    reads repositories from is one. Order-independent."""
    holders: dict[Path, list[RepoContext]] = {}
    for ctx in contexts:
        if ctx.state in ("live", "missing") and ctx.runs is not None:
            holders.setdefault(ctx.runs, []).append(ctx)
    try:
        state_root = _resolved(pack.user_state_root())
    except Exception:
        state_root = None
    checkouts = [(ctx, _resolved(ctx.repo)) for ctx in contexts]
    roots = tuple(roots)
    out = []
    for ctx in contexts:
        reason = _refusal(ctx, holders, state_root, checkouts, roots) if ctx.state == "live" else None
        out.append(ctx if reason is None else _failed(ctx, reason))
    return out


def reconcile(current: dict[str, RepoContext], found: RepoSet,
              busy: Callable[[RepoContext], bool] = in_flight) -> dict[str, RepoContext]:
    """The next map, in `found`'s order: a live repository whose live context is still usable keeps that object;
    every other found repository is loaded again. A live or missing context of `current` that `found` no longer
    holds follows as a `missing` copy while `busy` says a runner is in it, and is dropped otherwise (an `error` or
    `not_set_up` one is dropped without asking); nothing else is read for it. The
    runs-directory rule (`settle_dirs`) is applied over the found and the missing contexts together, with the
    roots `found` was resolved from."""
    built: list[RepoContext] = []
    for ref in found.repos:
        old = current.get(ref.id)
        if ref.state == "live" and old is not None and old.state == "live" and usable(old):
            built.append(old if old.name == ref.name else replace(old, name=ref.name))
        else:
            built.append(load_context(ref))
    ids = {ref.id for ref in found.repos}
    # only a context that was served (live, or already missing) can be kept: a refused or unset-up one never had a
    # runs directory of its own, so a lock found there (a clone can ship one) keeps nothing
    missing = [replace(ctx, state="missing") for key, ctx in current.items()
               if key not in ids and ctx.state in ("live", "missing") and busy(ctx)]
    return {ctx.id: ctx for ctx in settle_dirs(built + missing, repo_set.root_folders(found.settings))}


def saved_default(contexts: Iterable[RepoContext], entry: str | None) -> str | None:
    """The id of the context whose main checkout the user's `workspace.default` entry names, whatever its state;
    None with no entry, or one that names no context (a path outside the workspace, a linked worktree, one that
    can't be resolved). Only `~` is expanded and the path resolved: nothing is opened and nothing is run."""
    if not entry:
        return None
    try:
        wanted = pack.repo_id(Path(entry).expanduser())
    except (OSError, RuntimeError, ValueError):
        return None
    return next((ctx.id for ctx in contexts if ctx.id == wanted), None)


def parked_line(cfg: Config | None, repo: Path) -> str | None:
    """Why `repo` is parked (its host is off, or Azure DevOps has no connection for it), as the one fixed line of
    `integrations.PARKED_LINE`/`NO_CONNECTION_LINE`; None when it is usable, `cfg` is None, or the answer cannot be
    had (an unreadable user file is reported by `user_config_error`, never as a parked repository). Reads the user
    file's switches now."""
    if cfg is None:
        return None
    try:
        found = integrations_run.parked(cfg, repo)
    except Exception:  # a listing must never fail for this
        return None
    return found.line if found is not None else None


HOST_LABELS: Mapping[str, str] = MappingProxyType(
    {"github": "GitHub", "github_enterprise": "GitHub Enterprise", "azure_repos": "Azure Repos",
     "azure_boards": "Azure Boards", "gitlab": "GitLab", "gitlab_enterprise": "GitLab Enterprise"})


def host_line(hosts: integrations.Hosts, parked: str | None) -> str:
    """The one line `--all` prints under a repository's header: its forge, then its tracker when that differs, then
    why it is parked. A host with no label prints its raw value."""
    forge = HOST_LABELS.get(hosts.forge, hosts.forge)
    tracker = HOST_LABELS.get(hosts.tracker, hosts.tracker)
    line = f"host: {forge}" + (f" · {tracker}" if tracker != forge else "")
    return line + (f" (parked: {parked})" if parked else "")


def repos_view(contexts: Iterable[RepoContext], skipped: Iterable[Skipped], default: str | None,
               user_error: str | None, count: Callable[[RepoContext], dict] | None = None,
               preferred: str | None = None) -> dict:
    """The `/api/repos` body. No context's checkout path is a field of it; a `skipped` entry is the setting as
    written, and a skipped reason (a root child's main checkout outside that root) or an `error` text may name a
    path, both for the token holder. `count` gives each context's counts (`counts` by default, read when called).
    `default` is the server's default (what the legacy routes serve) and `preferred` the user's saved default
    (`saved_default` of `workspace.default`), which the page opens on."""
    count = count or counts
    rows = []
    for ctx in contexts:
        live = ctx.state == "live" and ctx.cfg is not None
        rows.append({
            "id": ctx.id, "name": ctx.name, "state": ctx.state,
            "pack_version": ctx.cfg.version if live else None,
            **count(ctx),
            "error": ctx.error if ctx.state == "error" else None,
            "parked": parked_line(ctx.cfg, ctx.repo) if live else None,
            "hosts": {"forge": ctx.cfg.hosts.forge, "tracker": ctx.cfg.hosts.tracker} if live else None,
        })
    return {
        "repos": rows,
        "skipped": [{"entry": s.entry, "reason": s.reason} for s in skipped],
        "default": default,
        "preferred": preferred,
        "user_config_error": user_error,
    }


def engine_user_settings() -> layers.UserSettings:
    """The user settings of the engine defaults alone, for when the user file can't be read: no workspace, the
    defaults' `dashboard` block, and no file."""
    merged, _ = layers.merge(layers.base_layers(None))
    dashboard = merged.get("dashboard")
    return layers.UserSettings(layers.WorkspaceSettings((), (), ()),
                               copy.deepcopy(dashboard) if isinstance(dashboard, dict) else {}, None)


class StartPlan(NamedTuple):
    """What `agentflow dashboard` serves, decided before it binds. `workspace` False is the single-repository
    dashboard of before (`contexts` holds its one context); True serves `contexts` (perhaps none) as a workspace.
    `prefer` is the user's saved default when it is usable, else the start repository's id when it is served;
    `left_out` is its name when a workspace is served
    without it; `skipped` is the workspace's skipped entries; `user_error` is why the user file could not be used."""

    contexts: list[RepoContext]
    prefer: str | None
    workspace: bool
    user: layers.UserSettings
    user_error: str | None
    skipped: tuple[Skipped, ...] = ()
    left_out: str | None = None


def _single(start: Path, user: layers.UserSettings, user_error: str | None) -> StartPlan:
    """The one repository `start` with its own pack, loaded as the CLI loads it (`PackError`, `ConfigError`)."""
    ctx = single_context(start, load_config(pack.pack_config(start)))
    return StartPlan([ctx], ctx.id, False, user, user_error)


def plan_start(start: Path | None, config: Path | None) -> StartPlan:
    """What a dashboard started in the main checkout `start` (None outside any) serves.

    With `config`, the one repository `start` with that pack, and the user's workspace is not read. Else the user
    file decides: with no workspace in it, `start` alone as today (and nothing when there is no `start`); with one,
    every repository it resolves to, through `settle_dirs`, preferring the user's `workspace.default` when it names
    a usable one of them, else `start` only when it is one of them. A user
    file that can't be used is `user_error`: with `start`, its pack is loaded as today (and raises as `load_config`
    does); without, nothing is served. Raises `ConfigError` and `PackError` as the CLI does."""
    if config is not None:
        cfg = load_config(config)
        if start is None:
            raise ConfigError("", "not inside a git checkout")
        ctx = single_context(start, cfg, config)
        return StartPlan([ctx], ctx.id, False, engine_user_settings(), None)
    try:
        user = layers.load_user_settings()
    except layers.LayerError as exc:
        error = _one_line(exc)
        if start is None:
            return StartPlan([], None, True, engine_user_settings(), error)
        return _single(start, engine_user_settings(), error)
    if not user.workspace.roots and not user.workspace.repos:
        if start is None:
            return StartPlan([], None, True, user, None)
        return _single(start, user, None)
    found = repo_set.resolve(user.workspace)
    contexts = settle_dirs([load_context(ref) for ref in found.repos], repo_set.root_folders(user.workspace))
    prefer = left_out = None
    if start is not None:
        root = pack.checkout_root(start)
        if pack.repo_id(root) in {ctx.id for ctx in contexts}:
            prefer = pack.repo_id(root)
        else:
            left_out = root.name
    saved = saved_default(contexts, user.workspace.default)
    if saved is not None and any(ctx.id == saved and usable(ctx) for ctx in contexts):
        prefer = saved
    return StartPlan(contexts, prefer, True, user, None, found.skipped, left_out)
