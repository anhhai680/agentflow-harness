"""The workspace's knowledge graphs: which repositories are indexed and linked, the share gate, and the relink.

The workspace is `repo_set.from_user_config()`. A repository is **indexed** when its pack has `graph.enabled: true`,
or when the user's `workspace.graph` is on (it is in the workspace); it is **linked** when `workspace.graph` is on and
its `graph.share` is not `none`. A repository with no pack is built with the engine's settings (`settings_for`).

A sibling's pack and its published store are hostile input. The share gate reads one file of a sibling's tree, its
`.agentflow/config.yaml`, only when `os.lstat` shows a regular file, opened with no symlink followed and size-capped;
anything but exactly `none` or `interface` is `none`. The relink reads each linked repository's *published* store
read-only (`graph_store.open_read` with the sibling's checkout, so a store inside it is refused), checks every meta
value it keeps against a fixed shape, and catches every error of a read: a store that fails is skipped with a note,
and its pairs and rows are dropped. Notes are fixed sentences around a cleaned label, never text a store holds. The
links file is `graph_links.links_path()`, loaded, merged and saved under `graph_links.locked`. Nothing is ever
written in a checkout, and with `workspace.graph` off nothing is opened and nothing is written.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from agentflow import (graph_build, graph_git, graph_impact, graph_link, graph_links, graph_store, graph_topology, layers, pack,
                       repo_set)
from agentflow.config import GRAPH_SHARES, load_config
from agentflow.graph_http import CALL

SHARES = GRAPH_SHARES
DEFAULT_SHARE = "interface"
LABEL_MAX = 100  # a longer folder name is shown as the repository's id
# The id the links file admits (`graph_links.ID`; it drops any other): `pack.repo_id` when it is of that set, else
# `repo-<the 8 hex of its path hash>`, so a folder named `Mobile App` is still linked.
_ID, _COMMIT, _EPOCH = graph_links.ID, graph_links.COMMIT, graph_links.EPOCH
_HASH = re.compile(r"[0-9a-f]{8}")
_DIGEST = re.compile(r"[0-9a-f]{16,64}")
SETTINGS_MAX = 65_536  # the longest `meta.settings` value read (a build writes a few hundred bytes)
_READ_ERRORS = (sqlite3.Error, graph_store.Unusable, OSError, ValueError, TypeError, RecursionError, MemoryError)
_NO_USER_FILE = "the user config file cannot be read: no repository is linked"


@dataclass(frozen=True)
class Member:
    id: str  # the id in the links file (`member_id`)
    label: str  # the folder name, or the id when the name is not printable or longer than `LABEL_MAX`
    path: Path  # the main checkout
    has_pack: bool
    graph_enabled: bool  # the pack's own `graph.enabled`
    share: str  # `none` or `interface`
    indexed: bool
    linked: bool


@dataclass(frozen=True)
class RelinkResult:
    joined: int  # pairs joined again from the two stores
    unchanged: int  # pairs looked at whose two digests had not moved, kept as they were
    rows: int  # rows in the links file after the relink
    notes: tuple[str, ...] = ()
    skipped: int = 0  # linked repositories whose store was refused, missing or could not be read


def member_id(root: Path) -> str:
    """`pack.repo_id(root)` when the links file admits it, else `repo-<8 hex>` of the same path hash."""
    rid = pack.repo_id(root)
    if _ID.fullmatch(rid):
        return rid
    tail = rid.rpartition("-")[2]
    if not _HASH.fullmatch(tail):
        tail = hashlib.sha256(str(Path(root).resolve()).encode("utf-8", "replace")).hexdigest()[:8]
    return f"repo-{tail}"


def _label(path: Path, ident: str) -> str:
    """The folder name when it is printable (no control, format or bidi character) and short, else `ident`."""
    name = path.name
    return name if name and len(name) <= LABEL_MAX and name.isprintable() else ident


def enabled() -> bool:
    """The user file's `workspace.graph`; False on any error reading it."""
    try:
        return layers.load_user_settings().workspace.graph is True
    except Exception:
        return False


# --- the share gate: the one file of a sibling's tree that is read ---


def _read_text(path: Path) -> str | None:
    """The text of `path`, opened with no symlink followed and never blocking, at most `layers.MAX_CONFIG_BYTES`;
    None when it is longer or not a regular file. Raises `OSError` and `UnicodeDecodeError`."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks: list[bytes] = []
        size = 0
        while size <= layers.MAX_CONFIG_BYTES:
            chunk = os.read(fd, layers.MAX_CONFIG_BYTES + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    finally:
        os.close(fd)
    if size > layers.MAX_CONFIG_BYTES:
        return None
    return b"".join(chunks).decode("utf-8")


def _pack_data(checkout: Path) -> tuple[str, object]:
    """`("absent", None)` when the checkout has no pack config, `("refused", None)` when it cannot be read as one
    (a symlink, not a regular file, too long, not UTF-8, not YAML, refused by `layers.parse_config`), else
    `("read", <the parsed document>)`. Never raises."""
    folder = Path(checkout) / pack.PACK_DIR
    config = folder / "config.yaml"
    try:
        for path, regular in ((folder, stat.S_ISDIR), (config, stat.S_ISREG)):
            try:
                info = os.lstat(path)
            except FileNotFoundError:
                return "absent", None
            if not regular(info.st_mode):
                return "refused", None
        text = _read_text(config)
        if text is None:
            return "refused", None
        return "read", layers.parse_config(text)
    except Exception:
        return "refused", None


def _graph_block(data: object) -> dict | None:
    """The pack's `graph` mapping, `{}` when the pack has none, None when the pack or the block is not a mapping."""
    if not isinstance(data, dict):
        return None
    block = data.get("graph", {})
    return block if isinstance(block, dict) else None


def _share(state: str, data: object) -> str:
    if state == "absent":
        return DEFAULT_SHARE
    block = _graph_block(data) if state == "read" else None
    if block is None:
        return "none"
    value = block.get("share", DEFAULT_SHARE)
    return value if isinstance(value, str) and value in SHARES else "none"


def share_of(checkout: Path) -> str:
    """The checkout's `graph.share`: `interface` with no pack or no key, `none` when the pack cannot be read or the
    value is anything but exactly `none` or `interface` (the gate fails closed). Never raises."""
    return _share(*_pack_data(checkout))


def _graph_enabled(state: str, data: object) -> bool:
    block = _graph_block(data) if state == "read" else None
    return block is not None and block.get("enabled") is True


# --- the members ---


@dataclass(frozen=True)
class _Found:
    member: Member
    path: Path | None  # the store its pack names, as named (opened so, so a symlink at it is refused); None when
    # it cannot be resolved
    store: str | None  # the same, symlinks resolved (compared with the others)
    default: str  # the store at the default state dir, symlinks resolved
    pack_state: str = "absent"  # `_pack_data`'s verdict on its pack config: absent, refused or read


def _real(path: Path) -> str:
    return os.path.realpath(path)


def _stores(checkout: Path, state: str, data: object) -> tuple[Path | None, str]:
    """The store the pack's `paths.state_dir` names (read from the document the share gate parsed, so the sibling's
    config is read once) and the store at the default state dir, both with symlinks resolved. A pack that could
    not be read is taken to name the default (such a pack is never linked, its share being `none`)."""
    fallback = graph_store.path_for((pack.user_state_root() / pack.repo_id(checkout)).resolve())  # as pack.state_dir
    default = _real(fallback)
    paths = data.get("paths") if state == "read" and isinstance(data, dict) else None
    value = paths.get("state_dir") if isinstance(paths, dict) else None
    if not (isinstance(value, str) and value.strip()):
        return fallback, default
    try:
        return graph_store.path_for(pack.resolve_state_dir(value, checkout)), default
    except Exception:
        return None, default


def _members() -> tuple[bool, list[_Found], list[str], tuple[tuple[str, str], ...]]:
    """`workspace.graph`, the workspace's members deduplicated by id with their store paths, notes, and the
    `workspace.calls` lines as the user file gave them. Never raises."""
    try:
        found = repo_set.from_user_config()
    except repo_set.NoWorkspace:
        return False, [], [], ()
    except Exception:
        return False, [], [_NO_USER_FILE], ()
    key = found.settings.graph is True
    out: list[_Found] = []
    notes: list[str] = []
    seen: set[str] = set()
    linked = 0
    for ref in found.repos:
        ident = member_id(ref.path)
        label = _label(ref.path, ident)
        if ident in seen:
            notes.append(f"{label}: another repository of the workspace has the id {ident}: it is left out")
            continue
        seen.add(ident)
        state, data = _pack_data(ref.path)
        graph_on, share = _graph_enabled(state, data), _share(state, data)
        links = key and share != "none"
        if links and linked >= graph_links.MAX_REPOS:
            links = False
            notes.append(f"{label}: past the cap of {graph_links.MAX_REPOS} linked repositories: it is not linked")
        linked += links
        member = Member(ident, label, ref.path, ref.state == "live", graph_on, share, graph_on or key, links)
        try:
            path, default = _stores(ref.path, state, data)
            store = _real(path) if path is not None else None
        except Exception:
            path, store, default = None, None, ""
        out.append(_Found(member, path, store, default, state))
    return key, out, notes, found.settings.calls


def members() -> tuple[list[Member], list[str]]:
    """The workspace's members, deduplicated by id, and notes; no members when there is no workspace or the user file
    cannot be read. Never raises."""
    _, found, notes, _ = _members()
    return [entry.member for entry in found], notes


@dataclass(frozen=True)
class Placement:
    member: Member
    store: Path | None  # the store its build writes, as its pack names it (read from the share gate's document)
    note: str | None  # why it is not built, or None


def placements() -> tuple[list[Placement], list[str]]:
    """Each member with the store its build writes and, when it may not be built, the note saying why: its pack
    config is a symlink or cannot be read as one (`_pack_data`), or its store breaks `_refusal`'s placement rules (a
    store inside any member's checkout, or another member's own or default store). `graph build --all` builds
    nothing for a refused member. Never raises."""
    _, found, notes, _ = _members()
    out: list[Placement] = []
    for entry in found:
        if entry.pack_state == "refused":
            note: str | None = f"{entry.member.label}: its pack config cannot be read safely: it is not built"
        else:
            note = _refusal(entry.member, entry.store, entry.default, found, building=True)
        out.append(Placement(entry.member, entry.path, note))
    return out, notes


def refusal_at(member: Member, store: Path) -> str | None:
    """The note refusing a build of `member` into `store` (`graph build` in one member of the workspace), by
    `_refusal`'s rules against the other members; None when it may be built there. Never raises."""
    try:
        _, found, _, _ = _members()
        entry = next((e for e in found if e.member.id == member.id), None)
        real: str | None = _real(store)
    except Exception:
        found, entry, real = [], None, None
    return _refusal(member, real, entry.default if entry is not None else "", found, building=True)


def linked_ids() -> frozenset[str]:
    """The ids of the members linked now (`workspace.graph` on, a share that is not `none`, within the cap), read
    from the user file and each sibling's share gate only: no store is opened. Empty with the key off, and on any
    error. Never raises."""
    try:
        if not enabled():
            return frozenset()
        return frozenset(member.id for member in members()[0] if member.linked)
    except Exception:
        return frozenset()


def member_of(root: Path) -> Member:
    """This checkout as a `Member`: it has a pack, is indexed (the caller serves its own store), and is `linked` as
    `linked_ids` says; `graph_enabled` and `share` come from its own pack config. Never raises."""
    ident = member_id(root)
    state, data = _pack_data(root)
    return Member(ident, _label(Path(root), ident), Path(root), True, _graph_enabled(state, data), _share(state, data),
                  True, ident in linked_ids())


def open_linked(skip: str, deadline: float) -> list[tuple[Member, sqlite3.Connection | None]]:
    """Each linked member but `skip`, in member order, with its published store opened read-only by `_open` (the
    sibling's pack and store are hostile input, so every check of the relink runs), or None when `_refusals` names it,
    `_open` finds the store unusable, or the clock (`time.monotonic`) is past `deadline`: once it is, that member and
    every later one get None. Reads the user file and each sibling's pack once. The caller closes each connection.
    Never raises."""
    opened: list[tuple[Member, sqlite3.Connection | None]] = []
    try:
        key, found, _, _ = _members()
        if not key:
            return []
        refused = _refusals(found)
        late = False
        for entry in found:
            member = entry.member
            if not member.linked or member.id == skip:
                continue
            late = late or time.monotonic() > deadline
            store = None
            if not late and member.id not in refused:
                try:
                    store = _open(entry, [], deadline)
                except graph_build.BuildError:  # `_open` raises only this, when the deadline passed during its checks
                    late = True
            opened.append((member, store.conn if store is not None else None))
        return opened
    except Exception:
        for _, conn in opened:
            if conn is not None:
                conn.close()
        return []


# --- workspace.calls: which repository a line names ---

CALL_VERDICTS = ("linked", "no such repository", "two repositories have this name", "not linked")


@dataclass(frozen=True)
class CallLine:
    consumer: str  # a name of `layers.CALL_NAME`'s shape, as the user wrote it
    provider: str
    verdict: str  # one of `CALL_VERDICTS`


def _names(member: Member) -> frozenset[str]:
    """What a line may call `member`: its label, its folder name and the label `graph impact` prints for it."""
    shown = graph_impact.label(graph_links.RepoRow(member.id, member.label, "", "", ""))
    return frozenset({member.label, member.path.name, shown})


def call_pairs(found: Sequence[_Found], lines: Sequence[tuple[str, str]],
               ) -> tuple[frozenset[tuple[str, str]], list[CallLine], list[str]]:
    """Resolve each `(consumer, provider)` name pair against the members: the `(consumer id, provider id)` pairs of
    the lines whose two names each match exactly one member and both are linked, a verdict for every line, and a
    fixed note for each line that names no single repository (the names are `layers.CALL_NAME`'s, so nothing
    untrusted is echoed). A line that names the same member on both sides gives nothing. Never raises."""
    pairs: set[tuple[str, str]] = set()
    out: list[CallLine] = []
    notes: list[str] = []
    try:
        names = [(entry.member, _names(entry.member)) for entry in found]
    except Exception:
        names = []
    for consumer, provider in lines:
        sides = [[member for member, known in names if name in known] for name in (consumer, provider)]
        if any(not side for side in sides):
            verdict = "no such repository"
        elif any(len(side) > 1 for side in sides):
            verdict = "two repositories have this name"
        elif sides[0][0].id == sides[1][0].id:
            verdict = "no such repository"
        elif sides[0][0].linked and sides[1][0].linked:
            verdict = "linked"
            pairs.add((sides[0][0].id, sides[1][0].id))
        else:
            verdict = "not linked"
        out.append(CallLine(consumer, provider, verdict))
        if verdict in CALL_VERDICTS[1:3]:
            notes.append(f"workspace.calls: {consumer} -> {provider} names no single repository of the workspace")
    return frozenset(pairs), out, notes


def allowed_calls() -> frozenset[tuple[str, str]]:
    """The `(consumer id, provider id)` pairs the user's `workspace.calls` lines declare now (`call_pairs`): an `http`
    row is shown only for one of them wherever rows are read (`graph_links.http_gated`). Empty with no workspace, the
    graph off, no line, or on any error. Never raises."""
    try:
        _, found, _, calls = _members()
        return call_pairs(found, calls)[0]
    except Exception:
        return frozenset()


def call_lines() -> list[CallLine]:
    """Each `workspace.calls` line with its verdict; empty with no workspace, no line, or on any error. Never
    raises."""
    try:
        _, found, _, calls = _members()
        return call_pairs(found, calls)[1]
    except Exception:
        return []


def settings_for(member: Member) -> graph_build.Settings:
    """The build settings of `member`: its pack's, or the engine's when it has none; `BuildError` when its pack does
    not load."""
    try:
        if not member.has_pack:
            return graph_build.Settings.engine(member.path)
        return graph_build.Settings.of(load_config(pack.pack_config_path(member.path)))
    except Exception as exc:
        raise graph_build.BuildError(f"{member.label}: its pack does not load: {exc}") from exc


# --- the relink ---
#
# The invariant the links file keeps, for its readers: a pair is current exactly when its `provider_digest` and
# `consumer_digest` equal the `digest` of the provider's and the consumer's `repos` rows. A relink records a pair only
# with the digests its rows were joined at, and only when all of its rows are in the file; a pair whose digests differ
# from its repos rows was kept from an earlier relink and is joined again when one of its sides is relinked.


@dataclass
class _Store:
    member: Member
    conn: sqlite3.Connection
    repo: graph_links.RepoRow
    reads: dict[str, object] = field(default_factory=dict)


def _check(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() > deadline:
        raise graph_build.BuildError(graph_build.TIMED_OUT)


def _meta_value(conn: sqlite3.Connection, key: str) -> object:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else row[0]


def _refusal(member: Member, store: str | None, default: str, found: list[_Found], *,
             building: bool = False) -> str | None:
    """The note refusing `member`'s store `store` (symlinks resolved; None when it cannot be resolved), else None:
    a store that lies inside any member's checkout, or that is another member's store (its own or its default one) or
    is shared with one. A member keeps its own default store (`default`) when another one names it. A pack's
    `paths.state_dir` is the sibling's own text, so this is what stops one repository's pack presenting another's
    index as its own, or a build writing into another member's tree or over its store. `building` picks the
    notes' ending (`it is not built` instead of the relink's).

    Paths are compared with `graph_store.within` and `graph_store.same_path` (inode, then a casefolded NFC text), so
    a case or normalization variant on an insensitive filesystem is no way around it. By design this can only deny:
    a member that keeps its store at a custom state dir another pack also names is refused with it, and its links
    are dropped until the two paths differ; a member's own default store is never taken from it this way."""
    label = member.label
    if store is None:
        return f"{label}: its state dir cannot be found: " + ("it is not built" if building else "its links are dropped")
    tail = "it is not built" if building else "it is not read"
    if any(graph_store.within(store, _real(entry.member.path)) for entry in found):
        return f"{label}: its graph store lies inside a checkout of the workspace: {tail}"
    for other in found:
        if other.member.id == member.id or not any(
                theirs and graph_store.same_path(store, theirs) for theirs in (other.store, other.default)):
            continue
        if default and graph_store.same_path(store, default) and not (
                other.default and graph_store.same_path(store, other.default)):
            continue  # the other one names this member's own default store: that one is refused, not this
        return f"{label}: its graph store is another repository's, or shared with one: {tail}"
    return None


def _refusals(found: list[_Found]) -> dict[str, str]:
    """The linked members whose store may not be read, each with its note (`_refusal`)."""
    refused: dict[str, str] = {}
    for entry in found:
        if not entry.member.linked:
            continue
        note = _refusal(entry.member, entry.store, entry.default, found)
        if note is not None:
            refused[entry.member.id] = note
    return refused


def _open(entry: _Found, notes: list[str], deadline: float | None = None) -> _Store | None:
    """The member's published store opened read-only, with its commit, date and link digest checked; None, with a
    note, when it is missing, unusable, holds a value of the wrong shape, was built for another repository (its
    `meta.settings` names another `repo_id`), or indexes a commit its repository does not have. The caller has refused the stores `_refusals` names. Raises
    only `BuildError(TIMED_OUT)`, when `deadline` passed during the commit check (the store is closed first), and
    nothing else."""
    member = entry.member
    label = member.label
    if entry.path is None:
        notes.append(f"{label}: its state dir cannot be found: its links are dropped")
        return None
    path = entry.path
    try:
        os.lstat(path)
    except FileNotFoundError:
        notes.append(f"{label}: it has no graph store yet: build it")
        return None
    except (OSError, ValueError):
        notes.append(f"{label}: its graph store cannot be read: its links are dropped")
        return None
    conn: sqlite3.Connection | None = None
    try:
        conn = graph_store.open_read(path, checkout=member.path)
        commit, built_at, digest = (_meta_value(conn, key) for key in ("commit", "built_at", "link_digest"))
    except _READ_ERRORS:
        if conn is not None:
            conn.close()
        notes.append(f"{label}: its graph store cannot be read: its links are dropped")
        return None
    if digest is None:
        conn.close()
        notes.append(f"{label}: its graph store was built before cross-repository links: rebuild it")
        return None
    shaped = (isinstance(commit, str) and _COMMIT.fullmatch(commit) and isinstance(built_at, str)
              and _EPOCH.fullmatch(built_at) and isinstance(digest, str) and _DIGEST.fullmatch(digest))
    if not shaped:
        conn.close()
        notes.append(f"{label}: its graph store holds a value of the wrong shape: its links are dropped")
        return None
    if not _builds_of(conn, member.path):
        conn.close()
        notes.append(f"{label}: its graph store is not this repository's: it is not read")
        return None
    try:
        own = graph_git.is_commit(member.path, commit)  # type: ignore[arg-type]
    except Exception:
        own = False
    if deadline is not None and time.monotonic() > deadline:  # the commit check runs git, which can take a while
        conn.close()
        raise graph_build.BuildError(graph_build.TIMED_OUT)
    if not own:
        conn.close()
        notes.append(f"{label}: its graph store indexes a commit its repository does not have: it is not read")
        return None
    return _Store(member, conn, graph_links.RepoRow(member.id, label, commit, built_at, digest))  # type: ignore[arg-type]


def _builds_of(conn: sqlite3.Connection, checkout: Path) -> bool:
    """Whether the store's `meta.settings` (the JSON every build writes) names `pack.repo_id(checkout)` as its
    `repo_id`: a store another repository's build wrote is not this one's, whatever path a pack names it by. A
    value that is missing, longer than `SETTINGS_MAX`, not JSON or not an object is not. Never raises."""
    try:
        value = _meta_value(conn, "settings")
        if not isinstance(value, str) or len(value) > SETTINGS_MAX:
            return False
        data = json.loads(value)
        return isinstance(data, dict) and data.get("repo_id") == pack.repo_id(checkout)
    except Exception:
        return False


def _read(store: _Store, what: str, deadline: float | None) -> object:
    """The store's offer, ask or type names (`what` is `"offer"`, `"ask"` or `"types"`), read once, with the deadline
    checked before it and, for an offer or an ask, every `graph_store.CHECK_EVERY` rows of it; raises what the read
    raises (the caller drops the store)."""
    if what not in store.reads:
        _check(deadline)
        if what == "types":
            store.reads[what] = graph_store.type_names(store.conn)
        else:
            reader: Callable = graph_store.offer if what == "offer" else graph_store.ask
            store.reads[what] = reader(store.conn, store.member.id, check=functools.partial(_check, deadline))
    return store.reads[what]


def _reaches(rows: Sequence[graph_link.Row]) -> dict[str, set[str]]:
    """For each consumer, the providers it takes code from: a `module` row, or a `package` row of an ecosystem where
    the package is the module (`graph_link.FILE_ECOSYSTEMS`: npm, Go)."""
    reach: dict[str, set[str]] = {}
    for row in rows:
        if row.grain == "module" or (row.grain == "package" and any(
                row.key.startswith(f"pkg:{eco}/") for eco in graph_link.FILE_ECOSYSTEMS)):
            reach.setdefault(row.consumer, set()).add(row.provider)
    return reach


def _shared_types(ends: tuple[str, str], reach: dict[str, set[str]], stores: dict[str, _Store],
                  failed: set[str], deadline: float | None) -> frozenset[str]:
    """The type names of every third member both ends of the pair reach (`_reaches`), each read once a relink. A
    member whose read fails adds no names: the pair is still joined (and `BuildError(TIMED_OUT)` still propagates)."""
    provider, consumer = ends
    names: set[str] = set()
    for third in sorted((reach.get(provider, set()) & reach.get(consumer, set())) - set(ends) - failed):
        try:
            names |= _read(stores[third], "types", deadline)  # type: ignore[arg-type]
        except graph_build.BuildError:
            raise
        except _READ_ERRORS:
            stores[third].reads["types"] = frozenset()  # not read again this relink
    return frozenset(names)


PROPOSE_CALLS_MAX = 2000  # most `call:` wants one relink's proposals read: they are matched with every endpoint
PROPOSE_ENDPOINTS_MAX = 500  # most gateway endpoints one relink's proposals read


def _clusters(stores: Mapping[str, _Store], labels: Mapping[str, str]) -> dict[str, str]:
    """Every cluster name of the endpoints of the read `stores` (their offer or ask), each with the one repository id
    `graph_topology.resolve` says it names among `labels` (id to label), or `""` when it names none or several, or when
    the label it names is a label of more than one id (a label is a way back to an id only when it is unique)."""
    names: set[str] = set()
    for store in stores.values():
        for what in ("offer", "ask"):
            read = store.reads.get(what)
            if read is not None:
                names.update(endpoint.cluster for endpoint in read.endpoints)  # type: ignore[attr-defined]
    every = list(labels.values())
    count = Counter(every)
    by_label = {label: ident for ident, label in labels.items() if count[label] == 1}
    return {name: by_label.get(graph_topology.resolve(name, every).label, "") for name in sorted(names)}


def _merge_topology(old: graph_topology.Proposals, new: graph_topology.Proposals,
                    read: Collection[str]) -> graph_topology.Proposals:
    """`new` (computed from the stores read now, whose labels are `read`) together with what `old` holds that this
    relink did not read: a proposal whose consumer and provider are both not in `read`, and an unmatched name whose
    gateway is not. Sorted and cut as `graph_topology.propose` does."""
    proposals = [p for p in old.proposals if p.consumer not in read and p.provider not in read]
    lost = [u for u in old.unmatched if u.repo not in read]
    merged = sorted([*new.proposals, *proposals], key=lambda p: (p.consumer, p.provider))
    unmatched = sorted([*new.unmatched, *lost], key=lambda u: (u.repo, u.path, u.line, u.name))
    p_cut, u_cut = len(merged) - graph_topology.PROPOSALS_MAX, len(unmatched) - graph_topology.UNMATCHED_MAX
    return graph_topology.Proposals(
        tuple(merged[:graph_topology.PROPOSALS_MAX]), new.more + max(p_cut, 0) + (old.more if proposals else 0),
        tuple(unmatched[:graph_topology.UNMATCHED_MAX]), new.unmatched_more + max(u_cut, 0) + (old.unmatched_more if lost else 0))


def relink(focus: str | None = None, *, deadline: float | None = None) -> RelinkResult:
    """Join again the pairs of linked repositories with `focus` on one side (every pair when None) whose provider's
    or consumer's link digest moved or whose `workspace.calls` gate changed (`call_pairs`, whose notes it records),
    keep the rest, drop the repositories that are gone, not linked or unreadable, and save the links file when it
    changed, all under `graph_links.locked`. Nothing is opened with `workspace.graph` off. Raises
    `graph_links.LinksBusy` when the lock is held, `graph_store.Unusable` when the links directory cannot be used, and `graph_build.BuildError(TIMED_OUT)` past `deadline` (nothing is saved)."""
    if not enabled():  # before any sibling's pack is read
        return RelinkResult(0, 0, 0, ())
    key, found, notes, lines = _members()
    if not key:
        return RelinkResult(0, 0, 0, ())
    calls, _, call_notes = call_pairs(found, lines)
    notes.extend(call_notes)
    refused = _refusals(found)
    notes.extend(refused[entry.member.id] for entry in found if entry.member.id in refused)
    linked = [entry for entry in found if entry.member.linked and entry.member.id not in refused]
    path = graph_links.links_path()
    with graph_links.locked(path.parent):
        try:
            old = graph_links.load(path)
        except graph_store.Unusable:
            old = graph_links.EMPTY
            notes.append("the links file could not be read: it is written again")
        stores: dict[str, _Store] = {}
        skipped = set(refused)
        try:
            for entry in linked:
                _check(deadline)
                store = _open(entry, notes, deadline)
                if store is not None:
                    stores[entry.member.id] = store
                else:
                    skipped.add(entry.member.id)
            links, joined, unchanged, failed = _join(old, stores, focus, deadline, notes, calls)
        finally:
            for store in stores.values():
                store.conn.close()
        if links != old:
            graph_links.save(path, links)
    return RelinkResult(joined, unchanged, len(links.rows), tuple(notes), len(skipped | failed))


SIBLINGS_DEADLINE_S = 5.0  # the time one flow walk may spend opening sibling stores, from its first open


@contextmanager
def siblings(here: str) -> Iterator[Callable[[str], sqlite3.Connection | None]]:
    """The opener `graph_walk.flow(siblings=...)` takes (K9d), for the walk of the member `here`: `open_member(id)` gives
    that linked member's published store opened read-only by `_open` (its checked meta, `_builds_of` and commit check,
    unchanged), or None. Lazy: nothing is read until the first call, which also starts the `SIBLINGS_DEADLINE_S` clock.
    Gives None, and never raises, for a call inside a run (checked at every call: `graph_pin.ENV` or `AGENTFLOW_RUN` is
    set), for `here` itself, a member that is not linked now, one `_refusals` names, one `_open` gives None or times out
    for, one asked for once `graph_walk.SIBLINGS_MAX` stores are open, and any one asked for past the deadline. A member
    is opened at most once and a None is remembered. A sibling's pack is read only by `_members`' share gate. Every
    connection is closed on exit, also when the body raises."""
    from agentflow import graph_pin, graph_walk  # graph_pin imports this module

    opened: dict[str, sqlite3.Connection | None] = {}
    deadline: float | None = None
    read: tuple[dict[str, _Found], dict[str, str]] | None = None  # the members by id, and `_refusals`, read once

    def open_member(member: str) -> sqlite3.Connection | None:
        nonlocal deadline, read
        try:
            if graph_pin.ENV in os.environ or "AGENTFLOW_RUN" in os.environ:
                return None
            if member == here:
                return None
            if member in opened:
                return opened[member]
            if deadline is None:
                deadline = time.monotonic() + SIBLINGS_DEADLINE_S
            if time.monotonic() > deadline:
                return None
            if sum(conn is not None for conn in opened.values()) >= graph_walk.SIBLINGS_MAX:
                return None
            if read is None:
                key, found, _, _ = _members()
                read = ({e.member.id: e for e in found} if key else {}, _refusals(found) if key else {})
            entry = read[0].get(member)
            if entry is None or not entry.member.linked or member in read[1]:
                opened[member] = None
                return None
            store = _open(entry, [], deadline)
            opened[member] = None if store is None else store.conn
            return opened[member]
        except Exception:
            opened.setdefault(member, None)
            return None

    try:
        yield open_member
    finally:
        for conn in opened.values():
            if conn is not None:
                conn.close()


def _topology(old: graph_topology.Proposals, stores: Mapping[str, _Store], labels: Mapping[str, str],
              declared: Collection[tuple[str, str]], deadline: float | None, notes: list[str]) -> graph_topology.Proposals:
    """The proposals of the stores read now (`labels` holds their ids and labels; every one has its offer and its ask),
    kept with the old ones this relink did not read (`_merge_topology`). `declared` is the id pairs `workspace.calls`
    names. At most `PROPOSE_ENDPOINTS_MAX` endpoints and `PROPOSE_CALLS_MAX` calls are read, the first of each store in
    order, and a note says when more were left out."""
    endpoints: list[tuple[str, graph_link.GatewayEndpoint]] = []
    wants: list[tuple[str, graph_link.Want]] = []
    for ident in sorted(labels):
        endpoints.extend((labels[ident], e) for e in stores[ident].reads["offer"].endpoints)  # type: ignore[attr-defined]
        wants.extend((labels[ident], w) for w in stores[ident].reads["ask"].wants  # type: ignore[attr-defined]
                     if w.key.startswith(CALL))
    if len(endpoints) > PROPOSE_ENDPOINTS_MAX or len(wants) > PROPOSE_CALLS_MAX:
        notes.append(f"proposals read at most {PROPOSE_ENDPOINTS_MAX} gateway endpoints and {PROPOSE_CALLS_MAX} calls")
    _check(deadline)
    pairs = {(labels[consumer], labels[provider]) for consumer, provider in declared
             if consumer in labels and provider in labels}
    found = graph_topology.propose(endpoints[:PROPOSE_ENDPOINTS_MAX], wants[:PROPOSE_CALLS_MAX], list(labels.values()), pairs)
    _check(deadline)
    return _merge_topology(old, found, set(labels.values()))


def _join(old: graph_links.LinkSet, stores: dict[str, _Store], focus: str | None, deadline: float | None,
          notes: list[str], calls: frozenset[tuple[str, str]] = frozenset(),
          ) -> tuple[graph_links.LinkSet, int, int, set[str]]:
    """The new links from the open `stores`, the counts of pairs joined and kept, and the ids whose read failed.

    `calls` holds the `(consumer id, provider id)` pairs a `workspace.calls` line declares (`call_pairs`): only those
    are joined with HTTP, gRPC and message rows, and each is joined again at every relink, whatever its digests are and
    whether or not `focus` is on it (its message rows depend on the type names of third members). Two passes: every
    fresh pair is joined without the declared rows, then each declared one again with them and with the type names
    of the third members both its ends reach, its rows replacing the first pass's."""
    ids = sorted(stores)
    old_rows: dict[tuple[str, str], list[graph_link.Row]] = {}
    for row in old.rows:
        old_rows.setdefault((row.provider, row.consumer), []).append(row)
    fresh: list[tuple[str, str]] = []
    kept: list[tuple[str, str]] = []
    looked: set[tuple[str, str]] = set()  # the kept pairs this relink looked at (on `focus`'s side, or every one)
    for provider in ids:
        for consumer in ids:
            if provider == consumer:
                continue
            ends = (provider, consumer)
            before = old.pairs.get(ends)
            same = (before is not None and before.provider_digest == stores[provider].repo.digest
                    and before.consumer_digest == stores[consumer].repo.digest
                    and before.calls == ((consumer, provider) in calls))
            if (consumer, provider) in calls:
                fresh.append(ends)
            elif focus is not None and focus not in ends:
                if before is not None:
                    kept.append(ends)  # joined at another repository's relink: left as it was
            elif same:
                kept.append(ends)
                looked.add(ends)
            else:
                fresh.append(ends)
    failed: set[str] = set()

    def read(ident: str, what: str) -> None:
        if ident in failed:
            return
        try:
            _read(stores[ident], what, deadline)
        except graph_build.BuildError:
            raise
        except _READ_ERRORS:
            failed.add(ident)
            notes.append(f"{stores[ident].member.label}: its graph store cannot be read: its links are dropped")

    for provider, consumer in fresh:
        read(provider, "offer")
        read(consumer, "ask")
    if fresh:  # the proposals and the cluster names come from every member's endpoints and calls
        for ident in ids:
            read(ident, "offer")
            read(ident, "ask")
    labels = {ident: stores[ident].repo.label for ident in ids if ident not in failed}
    clusters = _clusters({ident: stores[ident] for ident in labels}, labels) if fresh else {}
    pairs: dict[tuple[str, str], graph_links.Pair] = {}
    rows_of: dict[tuple[str, str], tuple[graph_link.Row, ...]] = {}
    joined = unchanged = 0
    for ends in kept:
        if failed.isdisjoint(ends):  # a pair of a store that failed its read goes with the store
            pairs[ends] = old.pairs[ends]
            rows_of[ends] = tuple(old_rows.get(ends, ()))
            unchanged += ends in looked
    for ends in fresh:
        if not failed.isdisjoint(ends):
            continue
        provider, consumer = ends
        rows, note = graph_link.link(stores[provider].reads["offer"], stores[consumer].reads["ask"])  # type: ignore[arg-type]
        pairs[ends] = graph_links.Pair(provider, consumer, stores[provider].repo.digest,
                                       stores[consumer].repo.digest, note, False)
        rows_of[ends] = rows
        joined += 1
    reach = _reaches([row for ends in sorted(rows_of) for row in rows_of[ends]])
    for ends in fresh:
        provider, consumer = ends
        if (consumer, provider) not in calls or ends not in pairs:
            continue
        shared = _shared_types(ends, reach, stores, failed, deadline)
        rows, note = graph_link.link(stores[provider].reads["offer"], stores[consumer].reads["ask"],  # type: ignore[arg-type]
                                     declared=True, shared_types=shared, clusters=clusters)
        pairs[ends] = graph_links.Pair(provider, consumer, stores[provider].repo.digest,
                                       stores[consumer].repo.digest, note, True)
        rows_of[ends] = rows
    out: list[graph_link.Row] = []
    cut = 0
    for ends in sorted(pairs):
        if len(out) + len(rows_of[ends]) > graph_links.MAX_ROWS:
            del pairs[ends]  # not recorded, so the next relink joins it again
            cut += 1
            continue
        out.extend(rows_of[ends])
    if cut:
        notes.append(f"{cut} pairs past the links file's cap of {graph_links.MAX_ROWS} rows are left out: "
                     "they are joined again at the next relink")
    repos = {ident: stores[ident].repo for ident in ids if ident not in failed}
    topology = _topology(old.topology, stores, labels, calls, deadline, notes) if fresh else old.topology
    return graph_links.LinkSet(repos, dict(sorted(pairs.items())), tuple(out), topology), joined, unchanged, failed
