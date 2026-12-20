"""The `agentflow graph` commands: build, status, query, show, why, diagram, impact, links, flow and mcp.

Moved out of `flow.py` unchanged. `flow.py` imports the four names its parser needs; `graph_mcp.py` reaches the
rest through this module. Nothing here imports `flow`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

from agentflow.cli_context import _find_repo, _human_errors, _load_cfg, _workspace_or_error


def _graph_path(text: str) -> str:
    """A repository-relative path for `graph impact --path`: no empty, absolute or `..` part and no control character.
    It is only compared with stored paths, never opened."""
    import posixpath

    from agentflow import winpaths

    windows = winpaths.is_windows()
    text = winpaths.forward_slashes(text, windows=windows)  # on Windows `agentflow\graph_cli.py` is a path too
    if windows and len(text) > 1 and text[1] == ":":  # a drive: absolute
        raise argparse.ArgumentTypeError(f"not a path inside the repository: {text!r}")
    if not text or text.startswith("/") or "\\" in text or any(ord(ch) < 32 or ord(ch) == 127 for ch in text) \
            or ".." in text.split("/"):
        raise argparse.ArgumentTypeError(f"not a path inside the repository: {text!r}")
    clean = posixpath.normpath(text)
    if clean in (".", ""):
        raise argparse.ArgumentTypeError(f"not a path inside the repository: {text!r}")
    return clean


def _graph_number(low: int, high: int):
    """An argparse `type=` for a whole number from `low` to `high`."""

    def parse(text: str) -> int:
        try:
            number = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"{number} is not from {low} to {high}")
        return number

    return parse


def _graph_json(data: dict) -> str:
    """One JSON line; `allow_nan=False` makes a stray `nan` an error (`ValueError`) instead of invalid JSON."""
    return json.dumps(data, allow_nan=False)


@dataclass(frozen=True)
class GraphAt:
    """What a graph read uses instead of `_find_repo()` and the pack: built only by `graph_mcp`, for the workspace member
    its `repo` argument names. No pack of that repository is ever loaded."""

    repo: Path  # the member's main checkout
    store: Path  # its store as `graph_workspace.placements()` names it, opened read-only as named
    member: str  # its `graph_workspace.member_id`: flow's `here` and impact's provider id
    label: str  # `graph_impact.label` of the member: the card's "repo"
    base_branch: str  # "" for every sibling: `status` prints no `behind`


def _card_label(repo: Path, snapshot: Path | None) -> str:
    """The card's `repo`: the served repository's label as `graph_impact.label` prints it. "" inside a run (its
    `snapshot` is pinned, and no member is looked up), with the user's `workspace.graph` off, or when the repository is
    no member of the workspace."""
    from agentflow import graph_impact, graph_links, graph_workspace

    if snapshot is not None or "AGENTFLOW_RUN" in os.environ or not graph_workspace.enabled():
        return ""
    member = _graph_member(repo)
    if member is None:
        return ""
    return graph_impact.label(graph_links.RepoRow(member.id, member.label, "", "", ""))


def _graph_base_branch(repo: Path) -> str | None:
    """The repository's base branch: its pack's `project.base_branch`, else the engine's pick for a repository with no
    pack (as `graph build --all` does); None when neither can be read, which only means "no behind count"."""
    from agentflow import graph_build, pack
    from agentflow.config import load_config

    try:
        config = pack.pack_config_path(repo)
        if not config.is_file():  # no pack: the engine's pick, as `graph build` makes for such a member
            return graph_build.Settings.engine(repo).base_branch
        return load_config(config).project.base_branch
    except Exception:  # a pack that does not load: no behind count
        return None


def _graph_behind(repo: Path, base: str, commit: str) -> int | None:
    """How many commits `base` has that the indexed `commit` has not, or None when there is no such branch."""
    from agentflow import graph_git

    tip = graph_git.base_commit(repo, base)
    return graph_git.behind(repo, commit, tip) if tip is not None else None


def _target_error_lines(found) -> list[str]:
    """The `error:` lines for a `Missing` or `Ambiguous` target (`graph diagram` and `graph flow` print the same ones),
    or [] for a `Target`."""
    from agentflow import graph_walk
    from agentflow.doctor import printable

    if isinstance(found, graph_walk.Missing):
        return [f"error: {printable(found.message)}"]
    if isinstance(found, graph_walk.Ambiguous):
        return ["error: more than one node matches; name one of:", *(printable(c) for c in found.candidates)]
    return []


def _graph_read(repo: Path, args: argparse.Namespace, snapshot: Path | None = None,
                at: GraphAt | None = None) -> tuple[list[str], int] | None:
    """What `graph status`, `query`, `show`, `why`, `impact`, `flow` or `card` print and exit with, read from the
    repository's index in one pass (from the run's `snapshot` when there is one, never the live store then); None when
    there is no index to read. With `at`, its store and checkout replace the repository's own and no pack is read. The
    store is untrusted: a file that opens but fails at a query (a damaged middle page, a table with other columns)
    raises `sqlite3.Error`, which also means "no index"."""
    import sqlite3
    import time

    from agentflow import graph_report as report
    from agentflow import graph_store, pack

    try:
        if at is not None:
            live, checkout = at.store, at.repo
        else:
            live = snapshot if snapshot is not None else graph_store.path_for(pack.state_dir(repo))
            checkout = pack.checkout_root(repo)
        conn = graph_store.open_read(live, checkout=checkout)
        try:
            meta = graph_store.meta(conn)
            if not meta.get("commit"):
                return None
            commit, now = meta["commit"], time.time()
            if args.graph_command == "flow":
                return _graph_flow(conn, repo, args, commit, snapshot, at)
            if args.graph_command == "card":
                from agentflow import graph_card

                shown = graph_card.card(conn, at.label if at else _card_label(repo, snapshot))
                if args.json:
                    return [_graph_json(report.card_json(shown))], 0
                return report.card_lines(shown), 0
            if args.graph_command == "status":
                counts = graph_store.counts(conn)
                langs = report.language_states(graph_store.files(conn).values(), report.offered(meta))
                if at is not None:  # a sibling's pack is never loaded: no base branch, no behind count
                    base = at.base_branch or None
                else:
                    base = _graph_base_branch(repo) if snapshot is None else None  # a run's snapshot is read as it was pinned
                behind = _graph_behind(at.repo if at else repo, base, commit) if base else None
                lost = graph_store.dropped(conn)
                envoy = graph_store.envoy_dropped(conn)
                if args.json:
                    return [_graph_json(report.status_json(meta, counts, now, langs, behind=behind, dropped=lost, envoy_dropped=envoy))], 0
                return report.status_lines(meta, counts, now, langs, behind=behind, dropped=lost, base=base or "", envoy_dropped=envoy), 0
            if args.graph_command == "impact":
                return _graph_impact(conn, repo, args, commit, snapshot, at)
            if args.graph_command == "query":
                hits = graph_store.search(conn, args.text, args.kind, args.limit)
                if args.json:
                    return [_graph_json(report.query_json(hits, commit))], 0
                return report.query_lines(hits, commit), 0
            target = graph_store.node(conn, args.target) if ":" in args.target else None  # an id: `<repo>:<kind>:<path>#<name>`
            if target is None:
                here = graph_store.nodes_at(conn, args.target)
                target = next((n for n in here if n.kind in ("file", "doc")), here[0] if here else None)
            if target is None:
                row = graph_store.files(conn).get(args.target)
                return [report.no_node_line(args.target, row.state if row else None)], 1
            if args.graph_command == "why":
                groups = graph_store.why(conn, _why_nodes(conn, target))
                if args.json:
                    return [_graph_json(report.why_json(args.target, groups, commit))], 0
                return report.why_lines(args.target, groups, commit), 0
            around = graph_store.neighbours(conn, target.id, args.depth)
            if args.json:
                return [_graph_json(report.show_json(target, around, commit))], 0
            calls = graph_store.calls_of(conn, target.path, graph_store.CALLS_MAX) if target.kind == "file" else ()
            return report.show_lines(target, around, commit, calls), 0
        finally:
            conn.close()
    except (graph_store.Unusable, sqlite3.Error, TypeError, ValueError, OverflowError):
        return None  # a store that opens but holds a value of another type is no index either; never a traceback


def _impact_links(repo: Path, snapshot: Path | None, at: GraphAt | None = None):
    """`(the links, the provider's id, why there are none)` for `graph impact`: inside a run, only the run's pinned
    `links.sqlite` beside the snapshot, and no links at all when the run has none (the live file is never read);
    outside a run, the live links file, and only with the user's `workspace.graph` on. Either way an HTTP row shows only
    for a pair a `workspace.calls` line declares now. With `at`, the provider is `at.member`."""
    import sqlite3

    from agentflow import graph_links, graph_store, graph_workspace, pack

    in_run = snapshot is not None or "AGENTFLOW_RUN" in os.environ
    if not in_run and not graph_workspace.enabled():
        return None, "", "cross-repository links are off (workspace.graph)"
    if in_run:
        none = "no links are pinned for this run"
        if snapshot is None:  # a run with no pinned index has no pinned links either
            return None, "", none
        path = snapshot.parent / graph_links.RUN_FILE
    else:
        none, path = "no links yet: run `agentflow graph build --all`", graph_links.links_path()
    try:
        links = graph_links.load(path)
    except (graph_store.Unusable, sqlite3.Error, OSError, ValueError):
        return None, "", none
    links = graph_links.http_gated(links, graph_workspace.allowed_calls())  # a `workspace.calls` line removed since
    ident = at.member if at is not None else graph_workspace.member_id(pack.checkout_root(repo))
    if not links.repos:  # no file at all reads as no links
        return None, ident, none
    if ident not in links.repos:
        return None, ident, "this repository is not in the workspace's links"
    return links, ident, ""


def _diagram_links(repo: Path):
    """`(the gated links, why there are none)` for the repos and flow views: the live links file, only with the user's
    `workspace.graph` on, only the members that are linked now (`restricted`), and an HTTP row only for a pair a
    `workspace.calls` line declares now (`http_gated`). The file is untrusted: unreadable reads as no links."""
    import sqlite3

    from agentflow import graph_links, graph_store, graph_workspace

    if not graph_workspace.enabled():
        return None, "cross-repository links are off (workspace.graph)"
    none = "no links yet: run `agentflow graph build --all`"
    try:
        links = graph_links.load(graph_links.links_path())
    except (graph_store.Unusable, sqlite3.Error, OSError, ValueError):
        return None, none
    if not links.repos:  # no file at all reads as no links
        return None, none
    links = graph_links.restricted(links, graph_workspace.linked_ids())
    return graph_links.http_gated(links, graph_workspace.allowed_calls()), ""


def _siblings_unless(in_run: bool, here: str):
    """The context a flow walk runs in (K9d): `graph_workspace.siblings(here)`, whose value is the opener that lets the
    walk follow a declared call into a sibling's store, or, inside a run, a context whose value is None (a run reads
    only its own pinned index)."""
    import contextlib

    from agentflow import graph_workspace

    return contextlib.nullcontext(None) if in_run else graph_workspace.siblings(here)


def _graph_flow(conn, repo: Path, args: argparse.Namespace, commit: str, snapshot: Path | None,
                at: GraphAt | None) -> tuple[list[str], int]:
    """What `graph flow` prints: the outline (or `--json`) of the walk from the target, or, for a target that is no node
    or more than one, `graph diagram`'s `error:` lines (text even with `--json`) and exit 1. Links come from the run's
    pinned file inside a run and from the gated live links outside one."""
    from agentflow import graph_report, graph_walk, graph_workspace, pack

    found = graph_walk.resolve(conn, "flow", args.target)
    refused = _target_error_lines(found)
    if refused:
        return refused, 1
    in_run = snapshot is not None or "AGENTFLOW_RUN" in os.environ
    if in_run:
        links = _impact_links(repo, snapshot)[0]
    else:
        links = _diagram_links(repo)[0]  # off or unusable: the flow has no link nodes
    here = at.member if at is not None else graph_workspace.member_id(pack.checkout_root(repo))
    with _siblings_unless(in_run, here) as opener:  # K9d: a walk follows a declared call into a sibling's store
        sub = graph_walk.flow(conn, found, args.depth, args.max_nodes, links, here, direction=args.direction,
                              all_edges=args.all_edges, why=args.why, include_tests=args.include_tests,
                              siblings=opener)
    if args.json:
        return [_graph_json(graph_report.flow_json(sub, args.target, commit))], 0
    return graph_report.flow_lines(sub, args.target, commit), 0


def _graph_diagram(repo: Path, args: argparse.Namespace, at: GraphAt | None = None) -> int:
    """`graph diagram <view>`: a Mermaid diagram (or `--json`) of the live index, read-only. `repos` reads only the
    gated links; the other views read this repository's store even when `graph.enabled` has since been turned off, and
    `flow` adds the link nodes when the links are on. A refusal is one `error:` line, text even with `--json`. Every
    printed line goes through `printable`. With `at`, its store and checkout are read and no pack is."""
    import sqlite3

    from agentflow import graph_diagram, graph_report, graph_store, graph_walk, graph_workspace, pack
    from agentflow.doctor import printable

    def emit(sub) -> int:
        d = graph_diagram.build(sub, args.max_nodes, target=getattr(args, "target", ""))
        text = json.dumps(graph_diagram.as_json(d), indent=2) if args.json else graph_diagram.mermaid(d)
        print("\n".join(printable(line) for line in text.splitlines()))
        return 0

    view = args.diagram_view
    if len(getattr(args, "expand", ())) > graph_walk.EXPAND_MAX:  # a usage error, before any store is opened
        print(f"error: expand may be sent at most {graph_walk.EXPAND_MAX} times", file=sys.stderr)
        return 2
    try:
        if view == "repos":
            links, why = _diagram_links(repo)
            if links is None:
                print(f"error: {why}")
                return 1
            return emit(graph_walk.repos(links, graph_workspace.allowed_calls()))
        if at is not None:
            conn = graph_store.open_read(at.store, checkout=at.repo)
        else:
            conn = graph_store.open_read(graph_store.path_for(pack.state_dir(repo)), checkout=pack.checkout_root(repo))
        try:
            if not graph_store.meta(conn).get("commit"):
                print(graph_report.NO_INDEX)
                return 1
            if view == "domain":
                try:
                    args.target.encode("utf-8")  # no entity has a lone surrogate in its name
                except UnicodeEncodeError:
                    print(f"error: {graph_walk.NO_ENTITY}")
                    return 1
            found = graph_walk.resolve(conn, view, args.target) if args.target or view not in ("module", "domain") else None
            if view == "domain" and isinstance(found, graph_walk.Missing):  # the fixed text, never the typed one
                print(f"error: {graph_walk.NO_ENTITY}")
                return 1
            refused = _target_error_lines(found)
            if refused:
                print("\n".join(refused))
                return 1
            if view == "module":
                expand = tuple(getattr(args, "expand", ()))
                if expand:
                    if found is not None and found.node is not None:
                        print(f"error: {graph_walk.EXPAND_DIR_TEXT}")
                        return 1
                    if not all(graph_walk.expand_held(conn, value) for value in expand):
                        print(f"error: {graph_walk.EXPAND_HELD_TEXT}")
                        return 1
                return emit(graph_walk.module(conn, found, args.depth, args.max_nodes, expand=expand))
            if view == "domain":
                return emit(graph_walk.domain(conn, found, args.max_nodes, why=getattr(args, "why", False)))
            if view == "trace":
                return emit(graph_walk.trace(conn, found, args.max_nodes))
            links, _ = _diagram_links(repo)  # off or unusable: the flow has no link nodes
            here = at.member if at is not None else graph_workspace.member_id(pack.checkout_root(repo))
            with _siblings_unless("AGENTFLOW_RUN" in os.environ, here) as opener:
                sub = graph_walk.flow(conn, found, args.depth, args.max_nodes, links, here,
                                      direction=getattr(args, "direction", "out"), siblings=opener)
            return emit(sub)
        finally:
            conn.close()
    except (graph_store.Unusable, sqlite3.Error, TypeError, ValueError, OverflowError):
        print(graph_report.NO_INDEX)  # a store that opens but cannot be read is no index, never a traceback
        return 1


def _graph_impact(conn, repo: Path, args: argparse.Namespace, commit: str, snapshot: Path | None,
                  at: GraphAt | None = None) -> tuple[list[str], int]:
    """What `graph impact` prints: the changed paths (`--path`, else the tracked paths that differ from `--base`, which
    is the index's commit by default), the files here that use them (from the store) and the rows other repositories
    hold on them (from the links). Exit 1 only when `--base` is refused or git cannot diff it. With `at`, git runs in
    its checkout and its member is the provider."""
    import dataclasses

    from agentflow import graph_git, graph_impact, graph_report, graph_store

    here_dir = at.repo if at is not None else Path.cwd()
    base = args.base if args.base is not None else commit
    if not graph_git.is_commit(here_dir, base):
        if args.base is None:
            return ["error: the commit the index was built at is not in this repository: run `agentflow graph build`"], 1
        return ["error: --base must be the full id of a commit this repository has (not a branch, tag or short id)"], 1
    paths = sorted(set(args.path)) if args.path else graph_git.changed_paths(here_dir, base)
    if paths is None:
        return [f"error: git could not list the paths that differ from {graph_report.sha12(base)}"], 1
    cut = max(len(paths) - graph_impact.PATHS_MAX, 0)
    paths = paths[:graph_impact.PATHS_MAX]
    used = [graph_impact.Here(*row) for row in graph_store.importers(conn, paths, graph_impact.JSON_CAP)]
    limit = graph_impact.JSON_CAP + 1  # one more than `--json` shows: "and N more"
    routes = graph_store.routes_at(conn, paths, limit)
    capped = len(routes) >= min(limit, graph_store.ROUTES_MAX)  # the read stopped at its cap: "and at least N more"
    links, provider, off = _impact_links(repo, snapshot, at)
    caps = {"rows_cap": graph_impact.JSON_CAP, "repos_cap": graph_impact.JSON_CAP} if args.json else {}
    result = dataclasses.replace(graph_impact.impact(paths, used, links, provider, commit=commit, off=off, routes=routes,
                                                     routes_capped=capped, **caps), paths_more=cut)
    if args.json:
        return [_graph_json(graph_report.impact_json(result))], 0
    return graph_report.impact_lines(result), 0


def _why_nodes(conn, target) -> list[str]:
    """The node ids `graph why` explains for `target`: itself when it is a file, a doc or a context node, else (a
    symbol, a section) the file or doc at its path."""
    from agentflow import graph_store

    if target.kind in ("file", "doc", "item", "lesson", "run", "answer", "pr") or target.path.startswith("/"):
        return [target.id]
    files = [n.id for n in graph_store.nodes_at(conn, target.path) if n.kind in ("file", "doc")]
    return files or [target.id]


def _graph_member(repo: Path):
    """The workspace's member whose main checkout holds `repo` (`pack.checkout_root`: a linked worktree is its
    main checkout's), or None."""
    from agentflow import graph_workspace, pack

    here = pack.checkout_root(repo)
    for member in graph_workspace.members()[0]:
        if pack.checkout_root(member.path) == here:
            return member
    return None


def _graph_relink(focus: str | None) -> tuple[list[str], bool]:
    """The lines of one relink (of the pairs `focus` is on, or every pair) and whether it failed. A busy links file
    is a line that is not a failure; any other error is one error line, never an exception."""
    from agentflow import graph_build, graph_links, graph_report, graph_store, graph_workspace
    from agentflow.doctor import printable

    try:
        return graph_report.relink_lines(graph_workspace.relink(focus)), False
    except graph_links.LinksBusy:
        return ["links: another process is updating the links: run the build again to relink"], False
    except (graph_build.BuildError, graph_store.Unusable) as exc:
        return [f"error: links: {printable(exc)}"], True
    except Exception as exc:
        return [f"error: links: {type(exc).__name__}: {printable(exc)}"], True


def _graph_build_here(repo: Path, args: argparse.Namespace, cfg, why: Exception | None) -> int:
    """`graph build` in one repository. A pack with `graph.enabled` builds as before. Otherwise, with the user's
    `workspace.graph` on and the checkout in the workspace, it builds (a pack that has it off, or no pack, from the
    engine's settings); else it says why not. A linked repository is relinked afterwards."""
    from agentflow import graph_build, graph_report, graph_store, graph_workspace, pack
    from agentflow.doctor import printable

    key = graph_workspace.enabled()
    member = _graph_member(repo) if key else None
    if member is not None:  # a member's store may not land in another member's tree or over its store
        refused = graph_workspace.refusal_at(member, graph_store.path_for(pack.state_dir(repo)))
        if refused is not None:
            print(f"error: {printable(refused)}")
            return 1
    try:
        if cfg is not None and cfg.graph.enabled:
            result = graph_build.build(repo, cfg, full=args.full)
        elif member is None:  # before `build`, which would otherwise be the first to touch the state dir
            print(graph_report.OFF if why is None else f"error: {printable(why)}")
            return 1
        else:
            settings = graph_build.Settings.of(cfg) if cfg is not None else graph_workspace.settings_for(member)
            result = graph_build.build_with(repo, settings, full=args.full)
    except graph_build.BuildError as exc:
        print(f"error: {printable(exc)}")
        return 1
    print("\n".join(graph_report.build_lines(result)))
    if not key:
        return 0
    if member is None or not member.linked:
        return 0
    lines, failed = _graph_relink(member.id)
    print("\n".join(lines))
    return 1 if failed else 0


def _graph_all(args: argparse.Namespace) -> int:
    """`graph build --all` and `graph status --all`: each indexed repository of the workspace in turn (a block each,
    headed as `_run_all` does), then the links. A repository that fails is one error line and does not stop the
    others. It is not `_run_all`: it includes the repositories with no pack when `workspace.graph` is on."""
    import time

    from agentflow import graph_build, graph_links, graph_refresh_run, graph_report, graph_store, graph_workspace
    from agentflow.doctor import printable

    building = args.graph_command == "build"
    for given, why in ((args.chdir, "-C: it runs in each repository of your workspace"),
                       (getattr(args, "config", None), "--config: each repository uses its own pack"),
                       (getattr(args, "json", False), "--json: it prints one block for each repository")):
        if given:
            print(f"error: --all cannot be combined with {why}")
            return 1
    placed, notes = graph_workspace.placements()
    found = [place.member for place in placed]
    if not found:
        if _workspace_or_error() is None:
            return 1
        print("graph: no repository in the workspace is indexed")
        return 0
    if not any(member.indexed for member in found):
        print("graph: no repository in the workspace is indexed")
        return 0
    failed = False
    first = True
    shown_lines: list[str] = []
    if not building:  # the last refresh pass, before the first block; none when there is no well-formed status file
        if fresh := graph_report.refresh_lines(graph_refresh_run.read_status(), time.time()):
            print("\n".join(fresh))
            first = False  # the first block follows after a blank line
    for place in placed:
        member = place.member
        if not member.indexed:
            continue
        print(("" if first else "\n") + f"== {printable(member.label)} (-C {shlex.quote(printable(member.path))}) ==")
        first = False
        try:
            if building and place.note is not None:  # nothing is built where it would land in another member
                print(f"error: {printable(place.note)}")
                failed = True
            elif building:
                result = graph_build.build_with(member.path, graph_workspace.settings_for(member), full=args.full,
                                                store=place.store)
                print("\n".join(graph_report.build_lines(result)))
            else:
                shown = _graph_read(member.path, args)
                if shown is None:
                    print(graph_report.NO_INDEX)
                    failed = True
                else:
                    print("\n".join(shown[0]))
                    failed = failed or bool(shown[1])
        except graph_build.BuildError as exc:
            print(f"error: {printable(exc)}")
            failed = True
        except Exception as exc:  # one repository's failure is one line, never the end of the others
            print(f"error: {printable(member.label)}: {type(exc).__name__}: {printable(exc)}")
            failed = True
    if graph_workspace.enabled():
        print()
        if building:
            lines, bad = _graph_relink(None)
            failed = failed or bad
        else:
            try:
                lines = graph_report.links_status_lines(graph_links.load(graph_links.links_path()), time.time())
            except (graph_store.Unusable, OSError):
                lines = ["links: the links file cannot be read: run `agentflow graph build --all`"]
        if not building:  # each `workspace.calls` line of the user file, with what it resolved to
            lines = [*lines, *graph_report.calls_lines(graph_workspace.call_lines())]
        print("\n".join(lines))
        shown_lines = lines
    for note in notes[:graph_report.NOTES_SHOWN]:
        line = f"note: {printable(note)}"
        if line not in shown_lines:  # the relink repeats the notes the members gave
            print(line)
    return 1 if failed else 0


PROPOSAL_ID = re.compile(r"[0-9a-f]{6}")


def _graph_links(args: argparse.Namespace) -> int:
    """`graph links propose` prints the links file's proposals the user's `workspace.calls` does not declare yet;
    `graph links confirm` appends the named ones to the user file (`config_edit.append_calls`) and nothing else: it
    opens no sibling store, runs no relink and takes no refresh lock (Decision 66). Both refuse in any agent session,
    before anything is read. The links file is untrusted: its proposals were checked by `graph_links.load`."""
    import dataclasses
    import sqlite3
    from collections import Counter

    from agentflow import config_edit, graph_links, graph_pin, graph_report, graph_store, graph_workspace
    from agentflow.doctor import printable

    cmd, confirm = args.links_command, args.links_command == "confirm"
    for name in (graph_pin.ENV, "AGENTFLOW_RUN"):
        if name in os.environ:
            print(f"error: graph links {cmd} cannot run inside an agentflow run ({name} is set)")
            return 2
    if confirm and not all(PROPOSAL_ID.fullmatch(n) for n in args.ids):
        print("error: graph links confirm: an id is six lowercase hex digits, as `graph links propose` prints it")
        return 2
    unknown = "error: graph links confirm: an id is not among the current proposals (`graph links propose` lists them); nothing written"
    as_json = not confirm and args.json

    def nothing(sentence: str) -> int:
        if confirm:
            print(unknown)
            return 2
        print(json.dumps(graph_report.propose_json(graph_topology.EMPTY)) if as_json else sentence)
        return 0

    from agentflow import graph_topology

    if not graph_workspace.enabled():
        return nothing(graph_report.NO_PROPOSALS_OFF)
    try:
        links = graph_links.load(graph_links.links_path())
    except (graph_store.Unusable, sqlite3.Error, OSError, ValueError):
        print("error: the links file cannot be read: run `agentflow graph build --all` to make it again")
        return 1
    if not links.repos:  # no file at all reads as no links
        return nothing(graph_report.NO_PROPOSALS_NO_LINKS)
    declared = {(line.consumer, line.provider) for line in graph_workspace.call_lines()}
    top = links.topology
    top = dataclasses.replace(top, proposals=tuple(p for p in top.proposals if (p.consumer, p.provider) not in declared))
    if not confirm:
        print(json.dumps(graph_report.propose_json(top)) if as_json else "\n".join(graph_report.propose_lines(top)))
        return 0
    held = Counter(p.n for p in top.proposals)
    by_id = {p.n: f"{p.consumer} -> {p.provider}" for p in top.proposals}
    if any(held[n] != 1 for n in args.ids):  # absent, or two pairs hold it: nothing is written
        print(unknown)
        return 2
    try:
        added, already = config_edit.append_calls([by_id[n] for n in args.ids])
    except config_edit.EditError as exc:
        print(f"error: {printable(exc)}")
        return 1
    for line in added:
        print(f"added: {printable(line)}")
    for line in already:
        print(f"already there: {printable(line)}")
    print("links follow at the next relink: agentflow graph build --all")
    return 0


def cmd_graph(args: argparse.Namespace, at: GraphAt | None = None) -> int:
    """`graph build` indexes the base branch; `status`, `query`, `show`, `why`, `impact`, `flow` and `card` read what
    it built, even when `graph.enabled` has since been turned off. Inside a run (`AGENTFLOW_GRAPH_SNAPSHOT` set) they
    read the run's pinned snapshot. `build` refuses in any agent session: `AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN`
    present, even empty (the runner never sets either in its own process: its pin calls `graph_build.build`). Every
    store byte and every message is printed through `printable`;
    the `--json` views go through `json.dumps`, which writes every control and non-ASCII character as an escape.
    `build` and `status` take `--all` (`_graph_all`); with the user's `workspace.graph` on, `build` also works in a
    repository whose pack has the graph off or that has no pack. With `at` (the MCP server's `repo` argument) the read
    subcommands read that repository's store with no pack, no `_find_repo()` and no snapshot; `build` returns 1 unrun."""
    from agentflow import graph_pin, graph_report
    from agentflow.doctor import printable
    from agentflow.pack import PackError

    if args.graph_command == "links":  # before any repository is looked for: it reads the user's files only
        return _graph_links(args)
    if at is not None:
        if args.graph_command == "build":
            print("error: graph build cannot run for another repository")
            return 1
        if args.graph_command == "diagram":
            return _graph_diagram(at.repo, args, at)
        found = _graph_read(at.repo, args, None, at)
        if found is None:
            print(graph_report.NO_INDEX)
            return 1
        print("\n".join(found[0]))
        return found[1]
    every = getattr(args, "graph_all", False)
    if args.graph_command in ("build", "diagram") or every:  # `status --all` and `diagram` read live files: never in a run
        for name in (graph_pin.ENV, "AGENTFLOW_RUN"):
            if name in os.environ:
                print(f"error: graph {args.graph_command}{' --all' if every and args.graph_command != 'build' else ''} "
                      f"cannot run inside an agentflow run ({name} is set)")
                return 1
    if getattr(args, "graph_all", False):
        return _graph_all(args)
    cfg, why = None, None
    try:
        repo = _find_repo()
        try:
            # inside a run, `impact` reads only the pinned files, so it reads no pack: `--config` is not opened
            if not (args.graph_command == "impact" and graph_pin.ENV in os.environ):
                cfg = _load_cfg(args)
        except PackError as exc:
            if args.graph_command != "build":
                raise
            why = exc  # `build` may still build a repository with no pack (workspace.graph)
    except _human_errors() as exc:
        print(f"error: {printable(exc)}")
        return 1
    if args.graph_command == "build":
        return _graph_build_here(repo, args, cfg, why)
    if args.graph_command == "diagram":  # never inside a run (refused above), so it reads the live store, not a pin
        return _graph_diagram(repo, args)
    try:
        snapshot = graph_pin.env_snapshot(repo, os.environ)
    except ValueError as exc:  # a refused value is an error, never a fall back to the live store
        print(f"error: {printable(exc)}")
        return 1
    if args.graph_command == "impact" and snapshot is None and graph_pin.ENV in os.environ:
        # present but empty: this is a run, whose pinned files are the only ones impact reads
        print(f"error: graph impact: {graph_pin.ENV} is set but empty, so it names no pinned index (the live files are not read in a run)")
        return 1
    found = _graph_read(repo, args, snapshot)
    if found is None:
        print(graph_report.NO_INDEX)
        return 1
    lines, code = found
    print("\n".join(lines))
    return code


def cmd_graph_mcp(args: argparse.Namespace) -> int:
    """`graph mcp`: serve the graph's six read-only tools over MCP on stdio until EOF. The repository is resolved once,
    here (after `-C`); with none, one `error:` line goes to stderr and nothing is read. Not refused inside a run: each
    tool then reads the run's pinned snapshot through `cmd_graph`. It writes no file."""
    from agentflow import graph_mcp
    from agentflow.doctor import printable

    try:
        repo = _find_repo()
    except _human_errors() as exc:
        print(f"error: {printable(exc)}", file=sys.stderr)
        return 1
    code = graph_mcp.serve(repo, args.config, sys.stdin.buffer, sys.stdout.buffer, sys.stderr)
    try:
        sys.stdout.buffer.flush()
    except (BrokenPipeError, ValueError):
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())  # the interpreter's exit flush stays quiet
    return code


def add_graph(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    """Declare `graph` and its subcommands on `sub` (flow.py's `build_parser` calls it, last); return the `graph` parser."""
    from agentflow.graph_model import NODE_KINDS
    from agentflow.graph_walk import DIRECTIONS

    gph = sub.add_parser("graph", help="the knowledge graph of the base branch's code and docs: build, status, query, show, why, "
                                       "flow, card")
    gph_sub = gph.add_subparsers(dest="graph_command", required=True)

    def _graph_arg(parser: argparse.ArgumentParser, with_json: bool = True) -> None:
        if with_json:
            parser.add_argument("--json", action="store_true", help="print the data as JSON")
        parser.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
        parser.set_defaults(func=cmd_graph)

    gph_build = gph_sub.add_parser("build", help="index the base branch's commit; later builds parse only what changed")
    gph_build.add_argument("--full", action="store_true", help="index every file again, keeping nothing of the last build")
    gph_build.add_argument("--all", dest="graph_all", action="store_true",
                           help="build each indexed repository of your workspace, then link them (workspace.graph)")
    _graph_arg(gph_build, with_json=False)
    gph_status = gph_sub.add_parser("status", help="the indexed commit, its counts and its languages")
    gph_status.add_argument("--all", dest="graph_all", action="store_true",
                            help="each indexed repository of your workspace, then the links between them")
    _graph_arg(gph_status)
    gph_query = gph_sub.add_parser("query", help="search the index for nodes by name, path and text")
    gph_query.add_argument("text", metavar="TEXT", help="the words to look for")
    gph_query.add_argument("--kind", choices=NODE_KINDS, help="only nodes of this kind")
    gph_query.add_argument("--limit", type=_graph_number(1, 50), default=10, metavar="N",
                           help="most hits to show, 1 to 50 (default 10)")
    _graph_arg(gph_query)
    gph_show = gph_sub.add_parser("show", help="one node (by id or file path) and the nodes linked to it")
    gph_show.add_argument("target", metavar="TARGET", help="a node id, or a file path")
    gph_show.add_argument("--depth", type=_graph_number(1, 3), default=1, metavar="N",
                          help="how many links away to follow, 1 to 3 (default 1)")
    _graph_arg(gph_show)
    gph_why = gph_sub.add_parser("why", help="what explains a file or a symbol: the docs, runs, items, specs, decisions and PRs")
    gph_why.add_argument("target", metavar="TARGET", help="a file path or a node id (a symbol is taken as its file)")
    _graph_arg(gph_why)
    gph_impact = gph_sub.add_parser("impact", help="the users of a change: files here, and rows in the workspace's other repositories")
    gph_impact.add_argument("--base", metavar="COMMIT",
                            help="the full id of the commit to diff against (default: the commit the index was built at)")
    gph_impact.add_argument("--path", action="append", type=_graph_path, metavar="PATH",
                            help="a changed path, repeatable (default: the tracked paths that differ from --base)")
    _graph_arg(gph_impact)
    gph_flow = gph_sub.add_parser("flow", help="what a route, symbol or file calls, stores and renders (or, with --direction in, "
                                               "what reaches it), as an outline")
    gph_flow.add_argument("target", metavar="TARGET", help="a node id, a path, a name or an item id")
    gph_flow.add_argument("--direction", choices=DIRECTIONS, default="out",
                          help="out: what the target uses; in: what reaches it (default out)")
    gph_flow.add_argument("--depth", type=_graph_number(1, 8), default=4, metavar="N",
                          help="how many hops to follow, 1 to 8 (default 4)")
    gph_flow.add_argument("--max-nodes", dest="max_nodes", type=_graph_number(1, 300), default=60, metavar="N",
                          help="most nodes to show, 1 to 300 (default 60); the rest is counted as `more`")
    gph_flow.add_argument("--all-edges", dest="all_edges", action="store_true",
                          help="also follow the `inherits` and `references` edges a walk leaves out by default")
    gph_flow.add_argument("--why", action="store_true", help="add each node's pointers to the docs, items and runs that explain it")
    gph_flow.add_argument("--include-tests", dest="include_tests", action="store_true",
                          help="list the tests that reach the walk (always listed with --direction in)")
    _graph_arg(gph_flow)
    gph_card = gph_sub.add_parser("card", help="the repository on one page: its entry points, entities, packages and tests")
    _graph_arg(gph_card)
    gph_diagram = gph_sub.add_parser("diagram", help="a Mermaid diagram of the index: repos, module, domain, flow or trace")
    diagram_sub = gph_diagram.add_subparsers(dest="diagram_view", required=True)
    for view, summary in (("repos", "the workspace's repositories and the links between them"),
                          ("module", "a file or directory (or the whole repository), and what imports, tests and is imported by it"),
                          ("domain", "the entities and tables of the repository, or one entity and what reaches it"),
                          ("flow", "a route, symbol or file, and what it calls and imports, outward"),
                          ("trace", "a backlog item, spec or run, down to the files its PRs touched")):
        view_parser = diagram_sub.add_parser(view, help=summary)
        if view in ("module", "domain"):
            view_parser.add_argument("target", metavar="TARGET", nargs="?", default="",
                                     help="a node id, a path, a name or an item id (default: the whole repository)"
                                     if view == "module" else "an entity, table or node id (default: every entity)")
        elif view != "repos":
            view_parser.add_argument("target", metavar="TARGET", help="a node id, a path, a name or an item id")
        if view == "module":
            view_parser.add_argument("--expand", action="append", default=[], type=_graph_path, metavar="DIR",
                                     help="open this directory into its own children (a directory target; at most 8 times)")
        if view == "domain":
            view_parser.add_argument("--why", action="store_true",
                                     help="add each node's pointers to the docs, items and runs that explain it")
        if view in ("module", "flow"):
            view_parser.add_argument("--depth", type=_graph_number(1, 3 if view == "module" else 8),
                                     default=1 if view == "module" else 4, metavar="N",
                                     help="how many hops to follow, 1 to 3 (default 1)" if view == "module"
                                     else "how many hops to follow, 1 to 8 (default 4)")
        if view == "flow":
            view_parser.add_argument("--direction", choices=DIRECTIONS, default="out",
                                     help="out: what the target uses; in: what reaches it (default out)")
        view_parser.add_argument("--max-nodes", dest="max_nodes", type=_graph_number(1, 300), default=60, metavar="N",
                                 help="most nodes to draw, 1 to 300 (default 60); the rest is one 'and N more' node")
        _graph_arg(view_parser)
    gph_links = gph_sub.add_parser("links", help="the workspace.calls lines the index proposes: propose, confirm")
    links_sub = gph_links.add_subparsers(dest="links_command", required=True)
    links_propose = links_sub.add_parser("propose", help="the proposed `workspace.calls` lines, each with its evidence, "
                                                         "and the cluster names that matched no repository")
    links_propose.add_argument("--json", action="store_true", help="print the data as JSON")
    links_propose.set_defaults(func=cmd_graph)
    links_confirm = links_sub.add_parser("confirm", help="add the named proposals to your user config's workspace.calls")
    links_confirm.add_argument("ids", metavar="N", nargs="+", help="a proposal's id, as `graph links propose` prints it")
    links_confirm.set_defaults(func=cmd_graph)
    gph_mcp = gph_sub.add_parser("mcp", help="serve the graph's read-only tools over MCP on stdio")
    gph_mcp.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    gph_mcp.set_defaults(func=cmd_graph_mcp)
    return gph
