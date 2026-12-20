#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyyaml>=6"]
# ///
"""agentflow: run the lanes of the repository's pack (.agentflow/config.yaml) headlessly.

Usage: agentflow <command>   (see `--help`; `bin/agentflow` runs this file)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import traceback
from pathlib import Path

# The repo root goes on sys.path so `agentflow.*` imports work when this file runs as a script.
if (_ROOT := str(Path(__file__).resolve().parents[1])) not in sys.path:
    sys.path.insert(0, _ROOT)
from agentflow.cli_context import (_by, _find_repo, _host_line, _human_errors, _load_cfg, _pack_config,
                                   _run_all, _workspace_or_error, repo_root)
from agentflow.graph_cli import _graph_number, _graph_path, cmd_graph, cmd_graph_mcp
from agentflow.run_cli import (PARAM_FLAGS, _parse_models, _preflight, _run_cfg, cmd_answer, cmd_approve, cmd_reject,
                               cmd_resume, cmd_retry, cmd_run)
from agentflow.views_cli import (_print_retro_due, _print_usage_wait, _table, cmd_agents, cmd_dashboard, cmd_inbox,
                                 cmd_lessons, cmd_metrics, cmd_scorecard, cmd_status)
__all__ = ["_host_line", "repo_root"]  # re-exported: other modules and tests reach them as `flow.<name>`


def _print_validation(cfg, repo: Path, config_path: Path) -> int:
    """Print every issue `validate` finds and the summary lines; 1 when there is an error, else 0."""
    from agentflow.config_validate import deprecation_notes, validate
    from agentflow.guards import settings_coverage
    from agentflow.pack_fix import shown

    issues = validate(cfg, repo) + settings_coverage(cfg, repo) + deprecation_notes(cfg)
    for issue in issues:  # escaped: a prompt's file name comes from the repository
        print(shown(f"{issue.level} {issue.path}: {issue.message}") + (" (fixable)" if issue.fixable else ""))
    errors = sum(1 for i in issues if i.level == "error")
    if not errors:
        warnings = sum(1 for i in issues if i.level == "warning")
        print(f"ok: {config_path.name} is valid ({warnings} warnings)")
    fixable = sum(1 for i in issues if i.fixable)
    if fixable:
        print(f"{fixable} fixable: run agentflow validate --fix")
    return 1 if errors else 0


def _fix_pack(cfg, repo: Path, config_path: Path, dry_run: bool) -> int:
    """`validate --fix`: print each fix, apply them (unless `dry_run`), then validate again. The pack's prompts are
    `pack_fix`'s; the backlog file's done items are `backlog.fix_done`'s."""
    from agentflow import backlog, pack_fix

    try:
        pack_fix.check_pack(repo)
    except pack_fix.FixRefused as exc:
        print(f"error {pack_fix.shown(str(exc))}")
        return 1
    found = pack_fix.findings(config_path)
    for fix in found.fixes:
        print(pack_fix.render(fix, repo), end="")
    for skip in found.skipped:
        print(f"skipped {pack_fix.shown(os.path.relpath(skip.path, repo))}: {skip.reason}")
    done = backlog.fix_done(cfg, repo, dry_run)  # the backlog file's items that their runs finished
    for line in done:
        print(pack_fix.shown(line))
    backlog_files = 1 if any(not line.startswith("skipped ") for line in done) else 0
    if dry_run:
        code = _print_validation(cfg, repo, config_path)
        print(f"dry run: {len(found.fixes) + backlog_files} files would change; nothing written")
        return code
    applied, skipped = pack_fix.apply(found.fixes)
    for skip in skipped:
        print(f"skipped {pack_fix.shown(os.path.relpath(skip.path, repo))}: {skip.reason}")
    print(f"fixed {len(applied) + backlog_files} files")
    return _print_validation(cfg, repo, config_path)


def cmd_validate(args: argparse.Namespace) -> int:
    from agentflow.config import ConfigError, load_config
    from agentflow.pack import PackError

    if args.dry_run and not args.fix:
        print("agentflow validate: error: --dry-run needs --fix", file=sys.stderr)
        raise SystemExit(2)
    if args.fix and args.config:
        print("error validate --fix works only on the repository's own pack")
        return 1
    try:
        repo = _find_repo()
        config_path = Path(args.config) if args.config else _pack_config()
        cfg = load_config(config_path)
    except ConfigError as exc:
        where = f"{exc.path}: " if exc.path else ""
        print(f"error {where}{exc.message}")
        return 1
    except PackError as exc:
        print(f"error {exc}")
        return 1
    if args.fix:
        return _fix_pack(cfg, repo, config_path, args.dry_run)
    return _print_validation(cfg, repo, config_path)


def cmd_config_show(args: argparse.Namespace) -> int:
    """The pack file as written, or (`--effective`) every leaf of the layered config with the layer it came from."""
    from agentflow.config import ConfigError, load_config
    from agentflow.layers import rows
    from agentflow.pack import PackError

    try:
        config_path = Path(args.config) if args.config else _pack_config()
        if not args.effective:
            sys.stdout.write(config_path.read_text(encoding="utf-8"))
            return 0
        cfg = load_config(config_path)
    except ConfigError as exc:
        where = f"{exc.path}: " if exc.path else ""
        print(f"error {where}{exc.message}")
        return 1
    except (PackError, OSError) as exc:
        print(f"error {exc}")
        return 1
    prefix = args.effective if isinstance(args.effective, str) else ""
    for dotted, value, layer in rows(cfg.merged, cfg.layer_origins):
        if prefix and dotted != prefix and not dotted.startswith(prefix + "."):
            continue
        print(f"{dotted}: {json.dumps(value, ensure_ascii=False, default=str)}  [{layer}]")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """Check the tools and logins a run needs; exit 1 when any check fails."""
    from agentflow import doctor, user_seed
    from agentflow.config import ConfigError
    from agentflow.pack import PackError

    try:
        repo = _find_repo()
        config_path = Path(args.config) if args.config else _pack_config()
        cfg, extra = doctor.load_checked(config_path)
    except ConfigError as exc:
        where = f"{exc.path}: " if exc.path else ""
        print(f"error {where}{exc.message}")
        return 1
    except (PackError, RuntimeError) as exc:
        print(f"error {exc}")
        return 1
    checks = [*user_seed.doctor_rows(repo), *extra, *doctor.run_checks(cfg, repo)]
    print(doctor.render(checks))
    return 1 if any(c.status == "fail" for c in checks) else 0


def cmd_init(args: argparse.Namespace) -> int:
    """Write a sparse pack for this repository; with `--baseline`, run its gates once on the base branch first."""
    from agentflow import doctor, init
    from agentflow.config import ConfigError

    try:
        repo = _find_repo()
        here = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=Path.cwd(), capture_output=True, text=True)
        if here.returncode == 0 and here.stdout.strip() and Path(here.stdout.strip()).resolve() != repo:
            print(f"init: this is a linked worktree; the pack goes into the main checkout, {repo}")
        return init.init(repo, starter=args.starter, run_baseline=args.baseline, out=sys.stdout)
    except ConfigError as exc:
        print(f"error: init: {doctor.printable(exc.message)}")
    except Exception as exc:  # init's own failure, never a run's: say so, and that no run is involved
        print(f"error: init stopped on an unexpected {type(exc).__name__}: {doctor.printable(exc)}")
    return 1


_VERDICT_MARK = {"run": "\u2713 run", "skip": "\u2013 skip", "ask": "? ask"}


def _explain_row(line, indent: str) -> str:
    if line.verdict == "approval":
        return f"{indent}\u23f8 {line.key}"
    mark = _VERDICT_MARK[line.verdict]
    if line.key == line.phase:
        label = f"{line.phase}: {mark}"
    else:
        label = f"{mark}  {line.key.split('/', 1)[1]}"
    model = f"  [{line.agent + ': ' if line.agent else ''}{line.model}]" if line.model else ""  # the agent only for a step that sets `agent:`
    reason = f" ({line.reason})" if line.reason else ""
    return f"{indent}{label}{model}{reason}"


def cmd_explain(args: argparse.Namespace) -> int:
    from agentflow.conditions import explain, make_ctx, plan_warnings
    from agentflow.pipeline import start_refusal

    params = {k: v for k, v in (("module", args.module), ("topic", args.topic), ("issue", args.issue),
                                ("alert", args.alert), ("advisory", args.advisory)) if v}  # only named: explain calls no `gh`
    try:
        if not params:
            raise ValueError("explain needs --module <id>, --topic <text>, --issue <ref>, --alert <n> or --advisory <id>")
        cfg = _load_cfg(args)
        overrides = _parse_models(args.model, cfg.phases)
        repo = _find_repo()
        refusal = start_refusal(cfg, repo, params)  # explain answers for a run: a run that would be refused says so
        if refusal is not None:
            print(refusal, file=sys.stderr)
            return 2
        ctx = make_ctx(cfg, repo, args.lane, params)
        lines = explain(cfg, args.lane, ctx, overrides, args.profile)
        warnings = plan_warnings(ctx)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    print(f"explain {args.lane} {json.dumps(params, ensure_ascii=False)}")
    for line in lines:
        print(_explain_row(line, "" if line.key == line.phase else "  "))
    for warning in warnings:
        print(f"warning: {warning}")
    return 0


def cmd_next(args: argparse.Namespace) -> int:
    from agentflow.module_queue import format_answer, next_step

    try:
        cfg, repo = _load_cfg(args), _find_repo()
        print(format_answer(next_step(cfg, repo)))
        _print_retro_due(cfg, repo)
        _print_usage_wait(cfg)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    return 0


def cmd_queue(args: argparse.Namespace) -> int:
    from agentflow.module_queue import QueueBusy, module_lane, run_queue, spawn_feature_run

    try:
        if args.max_parallel < 1:
            raise ValueError(f"--max-parallel must be at least 1, got {args.max_parallel}")
        if args.interval <= 0:
            raise ValueError(f"--interval must be above 0, got {args.interval}")
        cfg = _load_cfg(args)
        repo = _find_repo()
        if cfg.work_source is not None and cfg.work_source.kind == "backlog" and args.include_specs:
            print("note: --include-specs is ignored: a backlog pack starts the items its file marks `ready`")
        if cfg.work_source is not None and cfg.work_source.kind == "specs" and not args.include_specs:
            from agentflow import work_source

            # every spec file is a module here, finished or not: starting them all must be asked for
            print(f"error: this pack's work source is its spec files: {len(work_source.items(cfg, repo))} modules "
                  "are listed; pass --include-specs to queue them")
            return 1
        problem = _preflight(cfg)
        if problem:
            print(f"error: {problem}")
            return 1
        lane = module_lane(cfg)
        if lane is None:
            raise ValueError("dashboard.backlog.module_lane is not set in config.yaml: the queue does not know which lane runs a module")
        config = Path(args.config).resolve() if args.config else None
        return run_queue(cfg, repo, args.max_parallel,
                         lambda module: spawn_feature_run(repo, module, lane=lane, config=config),
                         once=args.once, interval=args.interval, log=lambda message: print(message, flush=True))
    except QueueBusy as exc:
        print(f"error: {exc}")
        return 1
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


def cmd_retro(args: argparse.Namespace) -> int:
    """Learn from the runs that ended since the last retro (or `--since`): one agent session over a digest, then a
    draft pull request that changes only the lessons file. `--dry-run` prints the digest and the prompt and creates
    nothing. The exit code is 1 when the retro stopped for a human (or failed), 0 otherwise."""
    from datetime import UTC, datetime

    from agentflow.retro import run_retro
    from agentflow.state import Run

    try:
        cfg, repo = _load_cfg(args), _find_repo()
        if cfg.retro_step is None:
            print("error: this pack has no retro step (`retro_step: null`): remove that line to use `agentflow retro`")
            return 1
        if not args.dry_run:
            problem = _preflight(cfg)
            if problem:
                print(f"error: {problem}")
                return 1
        outcome = run_retro(repo, cfg, args.since, args.dry_run, datetime.now(UTC))
        print(outcome.message)
        if outcome.pr_url:
            print(f"Pull request: {outcome.pr_url}")
        if outcome.refused:
            return 1
        if outcome.run_id is None:
            return 0
        return 0 if Run.load(repo, outcome.run_id).state["status"] == "done" else 1
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


def cmd_ask(args: argparse.Namespace) -> int:
    """Answer a question about the repository from the base branch's knowledge graph: one metered, read-only
    session, its claims checked against the index. Exit 2 means it was refused and nothing was created (the line
    is on stderr). Never inside an agentflow run: an ask starts a session of its own."""
    from agentflow import ask_run, graph_pin
    from agentflow.doctor import printable

    for name in (graph_pin.ENV, "AGENTFLOW_RUN"):  # present, even when empty: this process is inside a run
        if name in os.environ:
            print("ask is refused inside an agentflow run", file=sys.stderr)
            return ask_run.REFUSED_EXIT
    try:
        cfg, repo = _load_cfg(args), _find_repo()
    except _human_errors() as exc:
        print(f"error: {printable(exc)}")
        return 1
    return ask_run.run_ask(cfg, repo, args.question, as_json=args.json)


def cmd_sync_prs(args: argparse.Namespace) -> int:
    """One pass over the finished runs' ready pull requests: each one GitHub calls conflicting gets the target
    merged in and pushed (`ci.keep_mergeable`). Exit 2 means it was refused (the line is on stderr): never inside an
    agentflow run, whose own session must not start syncs of other runs' branches."""
    from agentflow import graph_pin, pr_sync_run
    from agentflow.doctor import printable

    for name in (graph_pin.ENV, "AGENTFLOW_RUN"):  # present, even when empty: this process is inside a run
        if name in os.environ:
            print("sync-prs is refused inside an agentflow run", file=sys.stderr)
            return 2
    try:
        cfg, repo = _load_cfg(args), _find_repo()
    except _human_errors() as exc:
        print(f"error: {printable(exc)}")
        return 1
    return pr_sync_run.run_pass(cfg, repo, dry_run=args.dry_run, as_json=args.json)


def cmd_backlog(args: argparse.Namespace) -> int:
    """`backlog done <module>` marks a module finished by hand; `backlog undone <module>` takes that mark off, or
    (with none) vetoes the origin evidence or closed issue that says it is done. With a `backlog` work source those
    two edit the file instead, and `list`, `add` and `set` read and edit it. Nothing here commits."""
    from agentflow import backlog, claims, work_source
    from agentflow.backlog_file import EditRefused

    verb = args.backlog_command
    code = 0
    try:
        cfg, repo = _load_cfg(args), _find_repo()
        if verb in ("done", "undone") and work_source.kind(cfg) == "backlog":
            lines = backlog.set_status(cfg, repo, args.module, "done" if verb == "done" else "ready")
        elif verb == "done":
            lines = backlog.mark_done(cfg, repo, args.module, _by(args))
        elif verb == "undone":
            lines = backlog.mark_not_done(cfg, repo, args.module, _by(args))
        elif verb == "list":
            if work_source.kind(cfg) != "backlog":
                raise backlog.Invalid(backlog.NEEDS_BACKLOG.format(noun=work_source.noun(cfg)))
            held, note = claims.survey(cfg, repo)  # origin, live: a list must not show a stale claim
            if held is None:
                print(f"warning: {note}", file=sys.stderr)
            shown = [v for v in backlog.backlog_view(cfg, repo, held or {}) if args.all or v["state"] != "dropped"]
            lines = [json.dumps(shown)] if args.json else [
                f"{v['id']}  {v['state']}  {v['title']}" + (f"  {v['detail']}" if v["claim"] else "") for v in shown]
        elif verb == "import":
            from agentflow import backlog_import

            if args.source == "azure-boards":
                lines, notes, code = backlog_import.run_boards(cfg, repo, args.dry_run)
            else:
                lines, notes, code = backlog_import.run(cfg, repo, args.dry_run)
            for note in notes:
                print(note, file=sys.stderr)
        elif verb == "release":
            lines = backlog.release_item(cfg, repo, args.id, work_item=args.work_item)
        elif verb == "add":
            lines = backlog.add_item(
                cfg, repo, args.id, spec=args.spec, title=args.title, lane=args.lane or "", status=args.status,
                depends_on=args.depends_on or "", issue=args.issue, notes=args.notes or "")
        else:
            lines = backlog.set_item(cfg, repo, args.id, args.pairs)
        for line in lines:
            print(line)
        return code
    except (backlog.Refused, EditRefused, OSError, *_human_errors()) as exc:
        print(f"error: {exc}")
        return 1


# --------------------------------------------------------------------------- run control and live views


def cmd_pause(args: argparse.Namespace) -> int:
    from agentflow.run_control import pause
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        pause(run, _by(args))
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    print(f"{run.id} paused: a live agent finishes its step, then the run stops. `agentflow resume {run.id}` continues it.")
    return 0


def cmd_cancel(args: argparse.Namespace) -> int:
    from agentflow.run_control import cancel
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        killed = cancel(run, _by(args), cfg=_load_cfg(args) if args.config else None)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    stopped = f"; stopped agent PID(s) {', '.join(map(str, killed))}" if killed else ""
    print(f"{run.id} cancelled{stopped}.")
    skipped = _cancel_skipped(run)
    for item in skipped:
        print(f"not signalled: PID {item.get('pid')} ({item.get('reason')})")
    if any("has no configured command" in str(item.get("reason")) for item in skipped):
        print("warning: no config could be loaded to match agent processes, so live agents were not signalled; "
              "stop them yourself or pass --config <path>.")
    return 0


def _cancel_skipped(run) -> list[dict]:
    """The `{pid, reason}` rows of the run's `run_cancelled` event: agent PIDs `cancel` would not signal."""
    run.refresh()
    for event in reversed(list(run.events.read())):
        if event.get("type") == "run_cancelled":
            return [i for i in event.get("skipped") or [] if isinstance(i, dict)]
    return []


def cmd_archive(args: argparse.Namespace) -> int:
    from agentflow.run_control import archive
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        archive(run, _by(args))
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    print(f"{run.id} archived; its card moves to Done.")
    return 0


def cmd_attach(args: argparse.Namespace) -> int:
    from agentflow.run_control import attach
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        code = attach(run, _run_cfg(run, args))
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    print(f"Session closed (exit {code}). Continue the run with `agentflow resume {run.id}`.")
    return 0


def _continue_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-continue", action="store_true",
                        help="only record (an approved phase rests as ready); continue later with `agentflow resume`")
    parser.add_argument("--detach", action="store_true", help="continue the run in the background")
    parser.add_argument("--config", help="path to a config.yaml (default: the one the run started with)")


def _since_date(text: str):
    """`--since YYYY-MM-DD` as midnight UTC of that day."""
    from datetime import UTC, datetime

    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a date: use YYYY-MM-DD")
    try:
        return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{text!r} is not a date: {exc}") from None


def build_parser() -> argparse.ArgumentParser:
    from agentflow.config import ROUTE_PROFILES

    parser = argparse.ArgumentParser(prog="agentflow", description="Run the repo's agent workflow, from idea to ship.")
    parser.add_argument("-C", dest="chdir", metavar="PATH", help="run as if started in PATH (like `git -C`)")
    sub = parser.add_subparsers(dest="command", required=True)
    ini = sub.add_parser("init", help="write a sparse pack for this repository from what it holds (base branch, "
                                      "starter, gates, docs); runs no gate unless you pass --baseline")
    ini.add_argument("--starter", help="the starter to build on (default: picked from the repository's manifests)")
    ini.add_argument("--baseline", action="store_true",
                     help="run the detected gates once on the base branch, in a throwaway worktree, and mark a gate "
                          "that fails there `baseline: red`")
    ini.set_defaults(func=cmd_init)

    doc = sub.add_parser("doctor", help="check this machine can run the pack: agent CLIs and logins, gh, the remote, "
                                        "Docker, the state dir and each gate's programs")
    doc.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    doc.add_argument("--all", dest="all_repos", action="store_true",
                     help="run once for every repository of your workspace (`workspace.roots` in your user config)")
    doc.set_defaults(func=cmd_doctor)

    check = sub.add_parser("validate", help="check config.yaml: skills, prompts, conditions, references")
    check.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    check.add_argument("--fix", action="store_true",
                       help="repair what validate marks (fixable) in .agentflow/prompts/; never commits")
    check.add_argument("--dry-run", action="store_true", help="with --fix: print the changes and write nothing")
    check.set_defaults(func=cmd_validate)

    conf = sub.add_parser("config", help="show the pack file, or the effective config with each value's layer")
    conf_sub = conf.add_subparsers(dest="config_command", required=True)
    show = conf_sub.add_parser("show", help="print the pack file as written; --effective: the merged layers")
    show.add_argument("--effective", nargs="?", const=True, default=False, metavar="PREFIX",
                      help="every value after the engine defaults, the pack and your user file are merged, as "
                           "`<key>: <JSON>  [<layer>]`; a PREFIX (e.g. `defaults` or `agents.claude`) shows only its keys")
    show.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    show.set_defaults(func=cmd_config_show)

    status = sub.add_parser("status", help="list runs with phase, step, status and spend, or show one run")
    status.add_argument("run", nargs="?", help="a run id (or a part of it that matches one run)")
    status.add_argument("--watch", action="store_true", help="a live board in the terminal (Ctrl-C ends it)")
    status.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    status.add_argument("--all", dest="all_repos", action="store_true",
                        help="run once for every repository of your workspace (`workspace.roots` in your user config)")
    status.set_defaults(func=cmd_status)

    agents = sub.add_parser("agents", help="every agent process running now, across runs")
    agents.add_argument("--watch", action="store_true", help="refresh on every new event (Ctrl-C ends it)")
    agents.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    agents.add_argument("--all", dest="all_repos", action="store_true",
                        help="run once for every repository of your workspace (`workspace.roots` in your user config)")
    agents.set_defaults(func=cmd_agents)

    inbox = sub.add_parser("inbox", help="every run waiting on a human, with its questions")
    inbox.add_argument("--all", dest="all_repos", action="store_true",
                       help="run once for every repository of your workspace (`workspace.roots` in your user config)")
    inbox.set_defaults(func=cmd_inbox)

    ans = sub.add_parser("answer", help="answer the questions a run is waiting on")
    ans.add_argument("run")
    ans.add_argument("--set", action="append", default=[], metavar="Q=ANSWER", help="answer one question; repeat for more")
    ans.add_argument("--by", help="who is answering (default: the current user)")
    ans.add_argument("--key", help="answer a parked step's questions (default: what the run waits on)")
    ans.add_argument("--record", action="store_true",
                     help="write the answers into the spec as a decision (a spec_gap answer always is)")
    _continue_flags(ans)
    ans.set_defaults(func=cmd_answer)

    app = sub.add_parser("approve", help="approve a phase (plan or plan_approved) or clear an inner checkpoint")
    app.add_argument("run")
    app.add_argument("target")
    app.add_argument("--by", help="who is approving (default: the current user)")
    app.add_argument("--note", help="what to tell the agent an approved stop resumes (what changed, what to do)")
    app.add_argument("--budget", type=float, help="set the run's hard budget (USD); without it, approving a hard-budget "
                                                  "stop allows the spend so far plus one soft budget (run_budget_usd)")
    app.add_argument("--constraint", action="store_true",
                     help="lift a constraint gate (guardrails.constraint_override) as a person: the runner writes the "
                          "override commit with your name in the pack's human-only trailer")
    _continue_flags(app)
    app.set_defaults(func=cmd_approve)

    rej = sub.add_parser("reject", help="send a phase back for a refine round with a note")
    rej.add_argument("run")
    rej.add_argument("target")
    rej.add_argument("--note", required=True, help="what to change")
    rej.add_argument("--by", help="who is rejecting (default: the current user)")
    _continue_flags(rej)
    rej.set_defaults(func=cmd_reject)

    run = sub.add_parser("run", help="start the workflow for a lane; it stops for a human after each phase with needs_approval: true")
    run.add_argument("lane", help="the kind of work, which selects the workflow's steps: feature, bug, vuln, eval or design")
    flag_help = {"advisory": "a GHSA or CVE id: the vuln lane reads it from GitHub's advisory database (with --package, "
                             "--manifest)",
                 "package": "with --advisory: the package the run upgrades", "manifest": "with --advisory: the "
                 "manifest that pins the package, a file at project.fork_from"}
    for flag in PARAM_FLAGS:
        if flag == "issue":  # `--work-item` is the same parameter; giving both is an argument error
            issue_flags = run.add_mutually_exclusive_group()
            issue_flags.add_argument("--issue", help="the run's issue (an Azure Boards work item number or AB#N, on a Boards tracker)")
            issue_flags.add_argument("--work-item", dest="issue", help="an Azure Boards work item number: an alias of --issue")
            continue
        run.add_argument(f"--{flag}", help=flag_help.get(flag, f"the run's {flag}"))
    run.add_argument("--from", dest="from_phase", help="start at this phase instead of the first")
    run.add_argument("--to", dest="to_phase", help="end the run once this phase is approved")
    run.add_argument("--model", action="append", default=[], metavar="PHASE=MODEL", help="override one phase's model")
    run.add_argument("--new-module", help="a module not in the capability map yet, as JSON "
                     '{"module": ..., "responsibility": ..., "deps": [...]}: the run adds its row first')
    run.add_argument("--dry-run", action="store_true", help="print the agent and gate commands; create and call nothing")
    run.add_argument("--detach", action="store_true", help="run in the background after starting")
    run.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    run.set_defaults(func=cmd_run)

    res = sub.add_parser("resume", help="continue a run from where it stopped")
    res.add_argument("run")
    res.add_argument("--mark-done", action="store_true",
                     help="on a ready run: skip the remaining phases and go straight to the last one, which opens the draft PR")
    res.add_argument("--by", help="who is marking the run done (default: the current user)")
    res.add_argument("--detach", action="store_true", help="continue in the background")
    res.add_argument("--config", help="path to a config.yaml (default: the one the run started with)")
    res.set_defaults(func=cmd_resume)

    exp = sub.add_parser("explain", help="show what a lane would run now, from files and git (no agent calls)")
    exp.add_argument("lane")
    exp.add_argument("--module", help="a capability-map module id")
    exp.add_argument("--topic", help="a design topic")
    exp.add_argument("--issue", help="a bug or issue reference")
    exp.add_argument("--alert", help="a Dependabot alert number (the vuln lane); explain does not read it")
    exp.add_argument("--advisory", help="a GHSA or CVE id (the vuln lane); explain does not read it")
    exp.add_argument("--model", action="append", default=[], metavar="PHASE=MODEL", help="override one phase's model")
    exp.add_argument("--profile", choices=ROUTE_PROFILES,
                     help="show the steps this route profile skips (one of the pack's route.profiles)")
    exp.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    exp.set_defaults(func=cmd_explain)

    nxt = sub.add_parser("next", help="the lane, stage and next skill for the repo as it stands now")
    nxt.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    nxt.add_argument("--all", dest="all_repos", action="store_true",
                     help="run once for every repository of your workspace (`workspace.roots` in your user config)")
    nxt.set_defaults(func=cmd_next)

    blg = sub.add_parser("backlog", help="the Backlog: mark a module finished by hand, or list and edit backlog.yml")
    blg_sub = blg.add_subparsers(dest="backlog_command", required=True)

    def _config_arg(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
        parser.set_defaults(func=cmd_backlog)

    for verb, text in (("done", "mark a module done by hand (refused while it has a live run); with a backlog file, "
                                "set its status to done"),
                       ("undone", "remove a module's hand mark, or with none, ignore the origin evidence or closed "
                                  "issue that says it is done; with a backlog file, set its status to ready")):
        one = blg_sub.add_parser(verb, help=text)
        one.add_argument("module", help="a module id from the work source")
        one.add_argument("--by", help="who is marking it (default: the current user)")
        _config_arg(one)
    lst = blg_sub.add_parser("list", help="the backlog file's items and their states")
    lst.add_argument("--json", action="store_true", help="print the items as JSON")
    lst.add_argument("--all", action="store_true", help="include dropped items")
    _config_arg(lst)
    add = blg_sub.add_parser("add", help="append an item to the backlog file (in the working tree; nothing is committed)")
    add.add_argument("id", nargs="?", help="the item id (with --spec, taken from the spec's file name)")
    add.add_argument("--title", help="one line (with --spec, the spec's first '# ' heading)")
    add.add_argument("--lane")
    add.add_argument("--status", default="backlog", help="backlog (default), ready, done or dropped")
    add.add_argument("--depends-on", help="comma-separated item ids")
    add.add_argument("--issue", help="a GitHub issue number")
    add.add_argument("--spec", help="a spec file inside the repository")
    add.add_argument("--notes")
    _config_arg(add)
    imp = blg_sub.add_parser("import", help="write backlog.yml from the capability map or spec files, the form cards and "
                                            "the done marks (nothing is committed; the config is not edited)")
    imp.add_argument("--from", dest="source", choices=["azure-boards"], default=None,
                     help="import the Azure Boards work items the Backlog syncs, as items appended to backlog.yml "
                          "(without it: the capability map or spec files)")
    imp.add_argument("--dry-run", action="store_true", help="print the file (stdout) and the notes (stderr); write nothing")
    _config_arg(imp)
    st = blg_sub.add_parser("set", help="edit an item of the backlog file: set <id> key=value... (nothing is committed)")
    st.add_argument("id")
    st.add_argument("pairs", nargs="*", metavar="key=value",
                    help="title, lane, status, spec, plan, depends_on (comma list), issue, notes; empty clears a key")
    _config_arg(st)

    rel = blg_sub.add_parser("release", help="free the claim on an item on origin, whoever holds it (a stale or "
                                             "unreadable one too)")
    which = rel.add_mutually_exclusive_group(required=True)
    which.add_argument("id", nargs="?", help="the item id")
    which.add_argument("--work-item", help="an Azure Boards work item number or AB#N: free its claim (azure_boards "
                                           "tracker only)")
    _config_arg(rel)

    que = sub.add_parser("queue", help="start modules in capability-map order as their dependencies merge")
    que.add_argument("--max-parallel", type=int, default=2, help="runs live at once (default 2)")
    que.add_argument("--once", action="store_true", help="tick one time and exit (for cron and tests)")
    que.add_argument("--interval", type=float, default=30.0, help="seconds between ticks (default 30)")
    que.add_argument("--include-specs", action="store_true",
                     help="with work_source specs, queue every spec file's module (refused without it)")
    que.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    que.set_defaults(func=cmd_queue)

    met = sub.add_parser("metrics", help="where runs spent time and money: by phase, wait, model and effort")
    met.add_argument("run", nargs="?", help="one run (default: every run started in the date range)")
    met.add_argument("--lane", help="only this lane's runs")
    met.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="runs started on or after (default: the 1st of this month)")
    met.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="runs started on or before (default: today)")
    met.add_argument("--all", action="store_true", help="every run, whenever it started")
    shape = met.add_mutually_exclusive_group()
    shape.add_argument("--json", action="store_true", help="the full data as JSON")
    shape.add_argument("--csv", action="store_true", help="one row per run, phase, model and effort")
    met.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    met.set_defaults(func=cmd_metrics)

    sco = sub.add_parser("scorecard", help="the finished runs' signals against a frozen baseline, conformance first")
    sco.add_argument("--lane", help="only this lane")
    sco.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="runs that ended on or after")
    sco.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="runs that ended on or before")
    sco.add_argument("--json", action="store_true", help="the full data as JSON")
    sco.add_argument("--freeze", action="store_true", help="record the baseline from the finished runs in range")
    sco.add_argument("--replace", action="store_true", help="with --freeze: replace a baseline that already exists")
    sco.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    sco.set_defaults(func=cmd_scorecard)

    les = sub.add_parser("lessons", help="each lesson's target signal before and after the runs that carried it")
    les.add_argument("--json", action="store_true", help="the full data as JSON")
    les.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    les.set_defaults(func=cmd_lessons)

    ret_o = sub.add_parser("retro", help="learn from the runs that ended since the last retro: a draft PR that "
                                         "changes only the lessons file")
    ret_o.add_argument("--since", type=_since_date, metavar="YYYY-MM-DD",
                       help="read the runs that ended after this day (default: since the last retro that finished)")
    ret_o.add_argument("--dry-run", action="store_true", help="print the digest and the prompt; create nothing")
    ret_o.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    ret_o.set_defaults(func=cmd_retro)

    ask_o = sub.add_parser("ask", help="answer a question about the repository from its knowledge graph: one "
                                       "read-only session, its claims checked against the index")
    ask_o.add_argument("question", help="what to ask (1 to 2000 characters)")
    ask_o.add_argument("--json", action="store_true", help="the answer and its checked claims as JSON")
    ask_o.set_defaults(func=cmd_ask)

    sync_o = sub.add_parser("sync-prs", help="one pass that keeps each finished run's ready pull request mergeable: "
                                             "brings the target in when GitHub says it conflicts (`ci.keep_mergeable`)")
    sync_o.add_argument("--dry-run", action="store_true", help="say what each pull request would get; change nothing")
    sync_o.add_argument("--json", action="store_true", help="the verdicts as JSON")
    sync_o.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    sync_o.set_defaults(func=cmd_sync_prs)

    pau = sub.add_parser("pause", help="stop a run before its next step (a live agent finishes its step)")
    pau.add_argument("run")
    pau.add_argument("--by", help="who is pausing (default: the current user)")
    pau.set_defaults(func=cmd_pause)

    can = sub.add_parser("cancel", help="end a run and stop its live agents")
    can.add_argument("run")
    can.add_argument("--by", help="who is cancelling (default: the current user)")
    can.add_argument("--config", help="path to a config.yaml (default: the one the run started with)")
    can.set_defaults(func=cmd_cancel)

    arc = sub.add_parser("archive", help="file a finished run away as old data: its card moves to Done")
    arc.add_argument("run")
    arc.add_argument("--by", help="who is archiving (default: the current user)")
    arc.set_defaults(func=cmd_archive)

    ret = sub.add_parser("retry", help="run a step again in a fresh session (default: the failed step), then go on")
    ret.add_argument("run")
    ret.add_argument("key", nargs="?", help="the step key to retry (default: the run's failed step)")
    ret.add_argument("--by", help="who is retrying (default: the current user)")
    ret.add_argument("--reason", metavar="TEXT", help="why the step is retried; recorded for the run's lessons")
    _continue_flags(ret)
    ret.set_defaults(func=cmd_retry)

    att = sub.add_parser("attach", help="open the waiting step's agent session interactively in its worktree")
    att.add_argument("run")
    att.add_argument("--config", help="path to a config.yaml (default: the one the run started with)")
    att.set_defaults(func=cmd_attach)

    das = sub.add_parser("dashboard", help="the local Kanban board and Agents view (127.0.0.1, token-protected)")
    das.add_argument("--port", type=int, help="the port (default: dashboard.port; 0 picks a free one)")
    das.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    das.set_defaults(func=cmd_dashboard)

    wks = sub.add_parser("workspace", help="the repositories of your workspace (`workspace` in your user config)")
    wks_sub = wks.add_subparsers(dest="workspace_command", required=True)
    wks_list = wks_sub.add_parser("list", help="the roots, each repository found there and what was skipped")
    wks_list.add_argument("--json", action="store_true", help="print the repositories and the skipped entries as JSON")
    wks_list.set_defaults(func=cmd_workspace_list)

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
    return parser


def cmd_workspace_list(args: argparse.Namespace) -> int:
    """The roots, every repository found (live, or not set up) and each entry that was skipped."""
    from agentflow import layers
    from agentflow.doctor import printable

    found = _workspace_or_error()
    if found is None:
        return 1
    if args.json:
        print(json.dumps({
            "repos": [{"id": r.id, "name": r.name, "path": str(r.path), "state": r.state} for r in found.repos],
            "skipped": [{"entry": s.entry, "reason": s.reason} for s in found.skipped],
        }, ensure_ascii=False, indent=2))
        return 0
    for label, entries in (("roots", found.settings.roots), ("repos", found.settings.repos),
                           ("exclude", found.settings.exclude)):
        if entries:
            print(f"{label}:")
            for entry in entries:
                print(f"  {printable(entry)}")
    if found.settings.depth != layers.DEFAULT_WORKSPACE_DEPTH:
        print(f"depth: {found.settings.depth}")
    rows = [[printable(r.name), "live" if r.state == "live" else "not set up", printable(r.path)] for r in found.repos]
    if rows:
        print("\n".join(_table(rows)))
    for skip in found.skipped:
        print(f"skipped {printable(skip.entry)}: {printable(skip.reason)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.chdir and not getattr(args, "all_repos", False):
        try:
            os.chdir(args.chdir)
        except OSError as exc:
            print(f"error: -C {args.chdir}: {exc.strerror or exc}")
            return 1
    try:
        return _run_all(args) if getattr(args, "all_repos", False) else args.func(args)
    except Exception as exc:  # anything the commands do not turn into a message themselves
        traceback.print_exc(file=sys.stderr)
        print(f"error: the runner stopped on an unexpected {type(exc).__name__}: {exc}. A run it was working on "
              "is marked `error` (event `runner_error`): fix the cause, then `agentflow resume <run>`.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
