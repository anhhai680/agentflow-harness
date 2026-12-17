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
import getpass
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path

# The repo root goes on sys.path so `agentflow.*` imports work when this file runs as a script.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def repo_root(start: Path) -> Path:
    """The main checkout containing `start`, even when `start` is inside a linked worktree."""
    from agentflow.pack import main_checkout

    return main_checkout(start)


def _find_repo() -> Path:
    """The main checkout holding the working directory: the one place the CLI looks for the pack."""
    from agentflow.config import ConfigError

    try:
        return repo_root(Path.cwd())
    except (subprocess.CalledProcessError, OSError):
        raise ConfigError("", "not inside a git checkout") from None


def _pack_config() -> Path:
    """The repository's pack: `<main checkout>/.agentflow/config.yaml` (`PackError` when there is none)."""
    from agentflow.pack import pack_config

    return pack_config(_find_repo())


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
    from agentflow import doctor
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
    checks = [*extra, *doctor.run_checks(cfg, repo)]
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


def _load_cfg(args: argparse.Namespace):
    from agentflow.config import load_config

    return load_config(Path(args.config) if getattr(args, "config", None) else _pack_config())


def _print_retro_due(cfg, repo: Path) -> None:
    """One line when a retro is due (`retro.due`); nothing otherwise, and never an error."""
    from datetime import UTC, datetime

    from agentflow.retro import due_or_none

    reason = due_or_none(repo, cfg, datetime.now(UTC))
    if reason:
        print(f"Retro due: {reason} → agentflow retro")


def _print_usage_wait(cfg) -> None:
    """`next`'s last line while the usage window holds new runs; nothing otherwise, and never an error."""
    from agentflow.module_queue import usage_hold

    reason = usage_hold(cfg)
    if reason:
        print(f"usage: {reason}; new runs wait")


def _print_usage_note(cfg, from_phase: str | None = None) -> None:
    """One line before a run starts when a window governs it (soft or above), as the run then waits at its first
    phase (`from_phase`, else the pack's first), unless that phase ships, which the soft mark never holds (the hard
    mark still holds its sessions). A hold that comes only from runs waiting to go first prints nothing: the run's
    own gate waits for them. Never an error."""
    import time

    from agentflow import governor
    from agentflow.pipeline import _holds_ship

    try:
        usage = governor.current_usage(cfg)
        if usage.governor in ("observe", "off"):
            return
        now = time.time()
        windows = governor.WindowFile().read()["windows"].get(governor.account_of(cfg), {})
        found = governor.verdict(usage, windows, now)
        if found.level in ("soft", "hard"):
            first = cfg.phases.get(from_phase or next(iter(cfg.phases)))
            ships = found.level == "soft" and first is not None and _holds_ship(first.steps)
            print(f"note: {governor.describe(found, usage, now)}; "
                  + ("the run's first phase ships, so it is not held" if ships else "the run waits at its first phase"))
    except Exception:
        pass


def _by(args: argparse.Namespace) -> str:
    return args.by or getpass.getuser()


def _human_errors() -> tuple[type[Exception], ...]:
    from agentflow.config import ConfigError
    from agentflow.events import EventError
    from agentflow.forge import HostError
    from agentflow.gitops import GitError
    from agentflow.hitl import NotWaiting
    from agentflow.pack import PackError
    from agentflow.pipeline import RunLocked
    from agentflow.run_control import ControlError
    from agentflow.slots import SlotsFull
    from agentflow.state import RunNotFound

    return (RunNotFound, NotWaiting, EventError, ConfigError, PackError, ValueError, GitError, HostError, RunLocked,
            ControlError, SlotsFull)


def _money(value: float | None) -> str:
    return "-" if value is None else f"${value:.2f}"


def _spend(state: dict) -> str:
    """The run's spend: finished sessions plus the live cost of sessions still running (as the dashboard shows),
    then `/ soft · hard` budget, or `/ budget` for a run started before the soft budget."""
    budget, soft = state["budget_usd"], state.get("soft_budget_usd")
    live = sum(float(row.get("spend") or 0.0) for row in (state.get("agents") or {}).values())
    limits = (f" / {_money(soft)} · {_money(budget)}" if soft and budget else f" / {_money(budget)}" if budget else "")
    return _money(float(state["spend_usd"] or 0.0) + live) + limits


def _table(rows: list[list[str]]) -> list[str]:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return [("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row))).rstrip() for row in rows]


def _print_run_detail(run) -> None:
    from agentflow.state import OPEN_HOLDS, display_status

    st = run.state
    print(f"run:      {run.id}")
    print(f"lane: {st['pipeline']}  params: {json.dumps(st['params'], ensure_ascii=False)}")
    print(f"status:   {display_status(run)}")
    task = f"  task {st['task']['n']}/{st['task']['of']}" if st["task"] else ""
    print(f"where:    phase {st['phase'] or '-'}  step {st['step'] or '-'}{task}")
    print(f"spend:    {_spend(st)}")
    if isinstance(st.get("slot"), int) and not isinstance(st["slot"], bool):
        print(f"slot:     {st['slot']}")
    for label, value in (("branch", st["branch"]), ("worktree", st["worktree"]), ("pr", st["pr_url"])):
        if value:
            note = ""
            removed = st.get("worktree_removed")
            if label == "worktree" and removed:
                freed = removed.get("freed_bytes")
                size = f", {freed / 1048576:.1f} MB freed" if isinstance(freed, int) and not isinstance(freed, bool) else ""
                note = f" (worktree removed {removed.get('at')}{size})"
            print(f"{label}:".ljust(10) + str(value) + note)
    if st.get("hold"):
        hold = st["hold"]
        until = "" if hold["reason"] in OPEN_HOLDS else f" until {hold['until']}"
        print(f"held:     {hold['reason']}{until}, step {hold['key']}")
    if st["waiting"]:
        w = st["waiting"]
        print(f"waiting:  {w['kind']} {w['key']} since {w['since']}")
        if w["summary"]:
            print(f"          {w['summary']}")
    if st["refine"]:
        print(f"refine:   {st['refine']['phase']} round {st['refine']['round']}: {st['refine']['note']}")
    if st["failure"]:
        print(f"failure:  {st['failure']}")
    if st["steps"]:
        print("steps:")
        for key, row in st["steps"].items():
            print(f"  {key}  {row['status']}")


def _print_last_pass(repo: Path) -> None:
    """The verdict lines of the last `sync-prs` pass, when there is one. The file is advice written by an earlier
    process, so each value is shown as plain, short text."""
    from agentflow import pr_sync_run

    last = pr_sync_run.last_pass(repo)
    rows = [row for row in (last or {}).get("prs", []) if isinstance(row, dict)]
    if not rows:
        return

    def text(value: object) -> str:
        return re.sub(r"[^\x20-\x7e]", "?", str(value))[:200]

    print(f"\nLast sync-prs pass ({text((last or {}).get('at', ''))}):")
    for row in rows:
        tail = f" -> {text(row['record'])} {text(row.get('status') or '')}" if row.get("record") else ""
        print(f"  {text(row.get('url', ''))} {text(row.get('verdict', ''))} {text(row.get('reason', ''))}{tail}")


def cmd_status(args: argparse.Namespace) -> int:
    from agentflow.state import display_status, find_run, list_runs

    if args.watch:
        from agentflow.views import board, board_table

        return _watch(args, lambda cfg, repo: board_table(board(repo, cfg)))
    try:
        repo = _find_repo()
        if args.run:
            _print_run_detail(find_run(repo, args.run))
            return 0
        runs = list_runs(repo)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    if not runs:
        print("No runs yet.")
        return 0
    rows = [["RUN", "LANE", "PHASE", "STEP", "STATUS", "SPEND"]]
    for run in runs:
        st = run.state
        rows.append([run.id, str(st["pipeline"]), st["phase"] or "-", st["step"] or "-", display_status(run), _spend(st)])
    print("\n".join(_table(rows)))
    _print_last_pass(repo)
    try:
        _print_retro_due(_load_cfg(args), repo)
    except _human_errors():  # status needs no pack: with none there is no reminder
        pass
    return 0


def cmd_inbox(args: argparse.Namespace) -> int:
    from agentflow.config import PR_SYNC_PIPELINE, RETRO_PIPELINE
    from agentflow.hitl import inbox_items
    from agentflow.park import radius_line

    try:
        items = inbox_items(_find_repo())
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    if not items:
        print("Nothing is waiting on you.")
        return 0
    for item in items:
        kind = f"parked ({item['stop_kind']})" if item["kind"] == "parked" and item.get("stop_kind") else item["kind"]
        print(f"{item['run_id']}  {kind}  {item['key']}  since {item['since']}")
        if item["summary"]:
            print(f"  {item['summary']}")
        for q in item["questions"]:
            print(f"  {q['id']}: {q['question']}")
        if item["inbox_path"]:
            print(f"  file: {item['inbox_path']}")
        if item.get("pipeline") == RETRO_PIPELINE:  # a retro is never resumed: cancel it and run another
            print(f"  agentflow cancel {item['run_id']}    then    agentflow retro")
        elif item.get("pipeline") == PR_SYNC_PIPELINE and item["kind"] != "parked":
            print(f"  keeps {item['source_run']} · {item['url']} mergeable")
            print(f"  agentflow approve {item['run_id']} {item['key']}    |    agentflow retry {item['run_id']} {item['key']}"
                  f"    |    agentflow reject {item['run_id']} {item['key']} --note \"...\"")
        elif item["kind"] == "phase_approval":
            print(f"  agentflow approve {item['run_id']} {item['phase']}    |    agentflow reject {item['run_id']} {item['phase']} --note \"...\"")
        elif item["kind"] == "parked":
            if item.get("blast_radius"):
                print(f"  Blast radius: {radius_line(item['blast_radius'])}")
            if item["questions"]:
                print(f"  agentflow answer {item['run_id']} --key {item['key']}")
            else:
                note = ' --note "..."' if item.get("stop_kind") == "blocked_repeat" else ""  # refused without one
                print(f"  agentflow approve {item['run_id']} {item['key']}{note}    |    agentflow pause {item['run_id']}, "
                      f"then agentflow retry {item['run_id']} {item['key']}")
        elif item["questions"]:
            print(f"  agentflow answer {item['run_id']}")
        else:
            print(f"  agentflow approve {item['run_id']} {item['key']}    |    agentflow reject {item['run_id']} {item['key']} --note \"...\"")
    return 0


def _parse_sets(pairs: list[str]) -> dict[str, str]:
    answers = {}
    for pair in pairs:
        qid, sep, value = pair.partition("=")
        if not sep or not qid.strip():
            raise ValueError(f"--set expects q1=answer, got {pair!r}")
        answers[qid.strip()] = value
    return answers


def _ask_interactively(run, key: str, waiting: dict) -> dict[str, str]:
    from agentflow.hitl import parse_answers

    path = run.inbox_path(key)
    done = parse_answers(path) if path.exists() else {}
    collected: dict[str, str] = {}
    for q in waiting["questions"]:
        if done.get(q["id"]):
            continue
        print(f"\n{q['id']}: {q['question']}")
        for ref in q.get("evidence", []):
            print(f"  see {ref}")
        for opt in q.get("options", []):
            print(f"  {opt['key']}: {opt['label']}{' (recommended)' if opt.get('recommended') else ''}")
        try:
            reply = input("Answer (an option key or free text, empty to skip): ")
        except EOFError:
            break
        if reply.strip():
            collected[q["id"]] = reply
    return collected


def cmd_answer(args: argparse.Namespace) -> int:
    from agentflow.hitl import NotWaiting, answer, parse_answers, pending_item
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        waiting = pending_item(run, args.key)
        if waiting is None:
            raise NotWaiting(f"{run.id} is not waiting for answers" + (f" on {args.key!r}" if args.key else ""))
        answers = _parse_sets(args.set) if args.set else _ask_interactively(run, waiting["key"], waiting)
        complete = answer(run, waiting["key"], answers, _by(args), record=args.record)
        pending = [qid for qid, text in parse_answers(run.inbox_path(waiting["key"])).items() if not text]
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    if not complete:
        print(f"Recorded, still waiting on: {', '.join(pending)}.")
        return 0
    print(f"Answers recorded for {run.id} {waiting['key']}.")
    try:
        return _after_answer(run, waiting["key"], args)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


def _after_answer(run, key: str, args: argparse.Namespace) -> int:
    """D13: continue the run; when the answered checkpoint ends its phase, offer that phase's approval."""
    from agentflow.hitl import approve
    from agentflow.pipeline import RunOptions, advance

    if args.no_continue:
        return _continue(run, args)
    cfg = _run_cfg(run, args)
    offer = _approval_offer(cfg, run, key)
    if offer is None:
        return _continue(run, args, cfg)
    try:
        approve_now = input(f"Approve {offer} now? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        approve_now = False
    if not approve_now:
        return _continue(run, args, cfg)
    problem = _preflight(cfg)
    if problem:
        print(f"error: {problem}")
        return 1
    status = advance(run, cfg, RunOptions())  # clears the checkpoint and raises the approval; no agent runs
    run.refresh()
    waiting = run.state["waiting"]
    if status != "awaiting_approval" or waiting is None or waiting.get("phase") != offer:
        _report(run, status)
        return 0
    approve(run, offer, _by(args))
    print(f"approved {offer} for {run.id}.")
    return _continue(run, args, cfg)


def _approval_offer(cfg, run, key: str) -> str | None:
    """The phase to offer approving when `key` is an answers checkpoint that ends a phase with an approval."""
    from agentflow.pipeline import needs_approval

    name = key.split("/")[0]
    phase = cfg.phases.get(name)
    if phase is None or not phase.steps:
        return None
    last = phase.steps[-1]
    if last.type != "checkpoint" or key != f"{name}/{last.id}":
        return None
    return name if needs_approval(phase) else None


def cmd_approve(args: argparse.Namespace) -> int:
    from agentflow.config import ConfigError
    from agentflow.hitl import approve
    from agentflow.pack import PackError
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        cfg = None
        if args.budget is None and (run.state["waiting"] or {}).get("kind") == "budget_exceeded":
            try:  # a plain approve of the hard budget adds one soft budget, the pack's `run_budget_usd`
                cfg = _run_cfg(run, args)
            except (ConfigError, PackError):
                cfg = None  # the run's own soft budget instead; continuing reports the config error
        if args.constraint:  # its refusals read the pack's constraint gates; a config error is reported, not skipped
            cfg = _run_cfg(run, args)
        approve(run, args.target, _by(args), budget=args.budget, hold=args.no_continue, note=args.note,
                budget_step=cfg.defaults.run_budget_usd if cfg is not None else None,
                constraint=args.constraint, cfg=cfg)
        print(f"approved {args.target} for {run.id}.")
        return _continue(run, args, cfg)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


def cmd_reject(args: argparse.Namespace) -> int:
    from agentflow.hitl import reject
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        reject(run, args.target, _by(args), args.note)
        if run.refresh()["status"] == "cancelled":  # a pr_sync record: ended, the pull request left alone
            print(f"rejected {args.target} for {run.id}: the record ended; its pull request is left alone until a "
                  "person pushes to it.")
            return 0
        print(f"rejected {args.target} for {run.id}: refine round {run.state['refine']['round']} recorded.")
        return _continue(run, args)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


# --------------------------------------------------------------------------- running


PARAM_FLAGS = ("module", "topic", "issue", "log", "task", "slice", "alert", "advisory", "package", "manifest")


def _run_cfg(run, args: argparse.Namespace):
    """The config a run continues with: `--config`, else the one it was started with when that is still
    trusted (`config_trust`), else the repository's pack."""
    from agentflow.config import load_config
    from agentflow.config_trust import pin_hosts, run_config_path

    return pin_hosts(run, load_config(run_config_path(run, getattr(args, "config", None))))


def _preflight(cfg) -> str | None:
    """A message when an enabled agent's command cannot be found, before anything is created."""
    for name, spec in cfg.agents.items():
        if spec.enabled and shutil.which(spec.command[0]) is None:
            return (f"agent {name!r}: command {spec.command[0]!r} was not found on PATH "
                    f"(agents.{name}.command in {cfg.path})")
    return None


def _report(run, status: str) -> None:
    run.refresh()
    waiting = run.state["waiting"]
    if status == "awaiting_approval" and waiting:
        phase = waiting["phase"]
        print(f"{run.id} is waiting for {waiting['key']}. Review: {run.inbox_path(waiting['key'])}")
        print(f"  agentflow approve {run.id} {phase}    |    agentflow reject {run.id} {phase} --note \"...\"")
    elif status == "waiting_human" and waiting:
        print(f"{run.id} is waiting on {waiting['key']} ({waiting['kind']}): {waiting['summary']}")
        how = f"agentflow answer {run.id}" if waiting["questions"] else f"agentflow approve {run.id} {waiting['key']}"
        print(f"  see {run.inbox_path(waiting['key'])}, then `{how}`")
    elif status == "done":
        print(f"{run.id} is done." + (f" Pull request: {run.state['pr_url']}" if run.state["pr_url"] else ""))
    else:
        print(f"{run.id} is {status}.")


def _spawn_resume(run, args: argparse.Namespace) -> None:
    """Continue the run in a background process (`--detach`), logging to `runs/<run>/runner.log`."""
    from agentflow.run_control import spawn_resume

    log = spawn_resume(run, getattr(args, "config", None))
    print(f"{run.id} goes on in the background; log: {log}")


def _survive_hangup(run) -> None:
    """Keep a foreground runner going when its terminal closes, with its output in `runs/<run>/runner.log`.

    Agents run in their own sessions, so a runner killed by the hangup would leave one working unwatched
    and outside the budget."""
    from agentflow import platform_compat, safeio

    def hangup(_signum, _frame) -> None:
        with safeio.open_append(run.dir / "runner.log") as log:
            os.dup2(log.fileno(), 1)
            os.dup2(log.fileno(), 2)
    for signum in platform_compat.hangup_signals():
        signal.signal(signum, hangup)


def _continue(run, args: argparse.Namespace, cfg=None, recorded: bool = True) -> int:
    """D13: after a human action, run on in the foreground (`--detach`: background; `--no-continue`: stop). A runner
    already working on the run takes what was `recorded` up itself (a parked stop settled while it builds); a plain
    resume records nothing, so it goes on to `advance`, which refuses a live runner."""
    from agentflow.config import PR_SYNC_PIPELINE
    from agentflow.events import lock_state
    from agentflow.pipeline import RunOptions, advance

    if recorded and lock_state(run.dir) == "live":
        print(f"recorded; the runner working on {run.id} picks it up")
        return 0
    if getattr(args, "no_continue", False):
        print(f"Continue the run with `agentflow resume {run.id}`.")
        if run.state["status"] == "ready":
            print(f"Or finish it here with `agentflow resume {run.id} --mark-done`.")
        return 0
    cfg = cfg or _run_cfg(run, args)
    problem = _preflight(cfg)
    if problem:
        print(f"error: {problem}")
        return 1
    if getattr(args, "detach", False):
        _spawn_resume(run, args)
        return 0
    _note_changed_layers(run, cfg)
    _survive_hangup(run)
    if run.state.get("pipeline") == PR_SYNC_PIPELINE:  # never advanced by the phase loop: its own loop goes on
        from agentflow import pr_sync_run

        pr_sync_run.resume_record(cfg, run)
        return 0
    _report(run, advance(run, cfg, RunOptions()))
    return 0


def _note_changed_layers(run, cfg) -> None:
    """One line naming the config layer files that changed since the run started: the run goes on with the current
    files (`config_trust` decides which pack file is trusted, by its own hash)."""
    from agentflow.config_trust import changed_layers

    changed = changed_layers(run, cfg)
    if changed:
        print(f"note: config layer files changed since {run.id} started: {', '.join(map(str, changed))}; "
              "the run goes on with the files as they are now.")


def _parse_new_module(text: str | None) -> dict | None:
    """`--new-module`: a JSON object of exactly `module` (a slug), `responsibility` (text) and `deps` (slugs).
    It is checked as a shape and only ever reaches a markdown file, never a shell."""
    if text is None:
        return None
    from agentflow.module_queue import _MODULE_ID

    def bad(why: str) -> ValueError:
        return ValueError(f"--new-module {why}")

    try:
        data = json.loads(text)
    except ValueError as exc:
        raise bad(f"is not JSON: {exc}") from exc
    if not isinstance(data, dict) or set(data) != {"module", "responsibility", "deps"}:
        raise bad("must be an object with exactly module, responsibility and deps")
    deps = data["deps"]
    if not isinstance(data["module"], str) or not _MODULE_ID.fullmatch(data["module"]):
        raise bad("module must be a lowercase slug")
    if not isinstance(data["responsibility"], str) or not data["responsibility"].strip() or "\0" in data["responsibility"]:
        raise bad("responsibility must be non-empty text")
    if not isinstance(deps, list) or not all(isinstance(d, str) and _MODULE_ID.fullmatch(d) for d in deps):
        raise bad("deps must be a list of module slugs")
    return data


def cmd_run(args: argparse.Namespace) -> int:
    from agentflow.pipeline import RunOptions, StartRefused, advance, dry_run, start, start_refusal

    params = {flag: getattr(args, flag) for flag in PARAM_FLAGS if getattr(args, flag)}
    try:
        new_module = _parse_new_module(args.new_module)
        if not params:
            raise ValueError("run needs one of --module, --topic, --issue, --log, --task, --alert or --advisory")
        cfg = _load_cfg(args)
        opts = RunOptions(from_phase=args.from_phase, to_phase=args.to_phase,
                          model_overrides=_parse_models(args.model, cfg.phases), dry_run=args.dry_run,
                          detach=args.detach, new_module=new_module)
        repo = _find_repo()
        refusal = start_refusal(cfg, repo, params)  # a parked repository costs no agent time, not even `--dry-run`
        if refusal is not None:
            raise StartRefused(refusal)
        if args.dry_run:
            dry_run(cfg, repo, args.lane, params, opts)
            return 0
        problem = _preflight(cfg)
        if problem:
            print(f"error: {problem}")
            return 1
        _print_usage_note(cfg, args.from_phase)
        run = start(cfg, repo, args.lane, params, opts)
        for event in run.events.read():
            if event["type"] == "intake_warning":
                print(f"warning: {event['text']}")
        print(f"Started {run.id} in {run.state['worktree']} on {run.state['branch']}.")
        if args.detach:
            _spawn_resume(run, args)
            return 0
        _survive_hangup(run)
        _report(run, advance(run, cfg, opts))
    except StartRefused as exc:
        print(exc.line, file=sys.stderr)
        return 2
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    from agentflow.hitl import refuse_retro
    from agentflow.run_control import mark_done
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        refuse_retro(run)
        if args.mark_done:
            mark_done(run, _by(args))
        return _continue(run, args, recorded=False)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


def _parse_models(pairs: list[str], phases: dict) -> dict[str, str]:
    overrides = {}
    for pair in pairs:
        phase, sep, model = pair.partition("=")
        if not sep or not model.strip():
            raise ValueError(f"--model expects <phase>=<model>, got {pair!r}")
        if phase.strip() not in phases:
            raise ValueError(f"--model names an unknown phase {phase.strip()!r}; known: {', '.join(sorted(phases))}")
        overrides[phase.strip()] = model.strip()
    return overrides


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


def _watch(args: argparse.Namespace, build) -> int:
    """Re-render `build(cfg, repo)` on every change to the runs, sending due reminders once a minute."""
    from agentflow.hitl import remind_due
    from agentflow.views import runs_signature, watch

    try:
        cfg = _load_cfg(args)
        repo = _find_repo()
        watch(lambda: build(cfg, repo), lambda: runs_signature(repo),
              out=lambda text: print("\x1b[H\x1b[2J" + text, flush=True), remind=lambda: remind_due(cfg, repo))
    except KeyboardInterrupt:
        return 0
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    return 0


def cmd_agents(args: argparse.Namespace) -> int:
    from agentflow.views import agents_table, agents_view

    if args.watch:
        return _watch(args, lambda cfg, repo: agents_table(agents_view(repo, cfg)))
    try:
        print(agents_table(agents_view(_find_repo(), _load_cfg(args))))
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    return 0


def cmd_metrics(args: argparse.Namespace) -> int:
    """Time and cost by phase, bucket and model · effort: one run, or every run started in a date range."""
    import json as _json
    from datetime import date

    from agentflow.state import find_run
    from agentflow.views import metrics_csv, metrics_table, metrics_view

    try:
        repo, cfg = _find_repo(), _load_cfg(args)
        if args.run:
            view = metrics_view(repo, cfg, run_id=find_run(repo, args.run).id)
        else:
            view = metrics_view(repo, cfg, args.lane,
                                date.fromisoformat(args.date_from) if args.date_from else None,
                                date.fromisoformat(args.date_to) if args.date_to else None, all_time=args.all)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    if args.json:
        print(_json.dumps(view, indent=2))
    elif args.csv:
        print(metrics_csv(view), end="")
    else:
        print(metrics_table(view))
    return 0


def cmd_scorecard(args: argparse.Namespace) -> int:
    """The finished runs' signals against a frozen baseline; `--freeze` writes the baseline."""
    import json as _json
    from datetime import UTC, date, datetime

    from agentflow import reverts_run
    from agentflow.config import check_lane
    from agentflow.scorecard import freeze, scorecard_table, scorecard_view

    try:
        repo, cfg = _find_repo(), _load_cfg(args)
        if args.lane is not None:
            check_lane(cfg, args.lane)
        date_from = date.fromisoformat(args.date_from) if args.date_from else None
        date_to = date.fromisoformat(args.date_to) if args.date_to else None
        now = datetime.now(UTC)
        full_suite = tuple(cfg.gate_sets.get("verify") or ())
        if args.replace and not args.freeze:
            raise ValueError("--replace goes with --freeze")
        if args.freeze:
            data = freeze(repo, args.lane, date_from, date_to, args.replace, now, full_suite=full_suite)
            print(f"froze the baseline of {', '.join(data['lanes']) or 'no lanes'}")
            return 0
        rates = reverts_run.rates(repo, cfg, now, [args.lane] if args.lane else None)
        view = scorecard_view(repo, args.lane, date_from, date_to, now, full_suite=full_suite, cfg=cfg,
                              revert_rate=rates)
    except FileExistsError as exc:
        print(f"error: {exc}")
        return 1
    except (*_human_errors(), OSError) as exc:
        print(f"error: {exc}")
        return 1
    print(_json.dumps(view, indent=2) if args.json else scorecard_table(view))
    return 0


def cmd_lessons(args: argparse.Namespace) -> int:
    """Every lesson, with its target signal before and after the runs that carried it."""
    import json as _json

    from agentflow.views import lessons_table, lessons_view

    try:
        repo, cfg = _find_repo(), _load_cfg(args)
        view = lessons_view(repo, cfg)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    print(_json.dumps(view, indent=2) if args.json else lessons_table(view))
    return 0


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


def cmd_retry(args: argparse.Namespace) -> int:
    from agentflow.run_control import retry
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        key = retry(run, args.key, _by(args), reason=args.reason)
        print(f"retrying {key} for {run.id}.")
        return _continue(run, args)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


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


def _user_file_shown() -> str:
    """The user config file's path, printable, for a line that tells the user to edit it."""
    from agentflow import layers
    from agentflow.doctor import printable

    try:
        return printable(layers.user_config_path())
    except RuntimeError:  # no home directory
        return "your user config file"


def _dashboard_notes(plan) -> None:
    """What a workspace dashboard says before it serves: an unusable user file, a start repository that is not live
    or not in the workspace, and a workspace that holds nothing. Every name, entry and reason is printable."""
    from agentflow import dashboard
    from agentflow.doctor import printable
    from agentflow.repo_context import usable

    if plan.user_error:
        print(f"warning: {printable(plan.user_error)}")
    repos = {ctx.id: ctx for ctx in plan.contexts}
    start = repos.get(plan.prefer) if plan.prefer is not None else None
    if start is not None and not usable(start):
        shown = repos.get(dashboard.choose_default(repos, plan.prefer, None) or "")
        instead = (f"showing {printable(shown.name)} instead" if shown is not None
                   else "no repository is live to show instead")
        reason = start.error or dashboard.NOT_LIVE.get(start.state, start.state)
        print(f"warning: {printable(start.name)} is not live: {printable(reason)}; {instead}")
    if plan.left_out is not None:
        print(f"note: {printable(plan.left_out)} is not in your workspace and is not served; add its folder to "
              f"workspace.roots in {_user_file_shown()}")
    if plan.contexts or plan.user_error:
        return
    if plan.user.workspace.roots or plan.user.workspace.repos:
        for skip in plan.skipped:
            print(f"skipped {printable(skip.entry)}: {printable(skip.reason)}")
        print(f"no repositories found: workspace.roots and workspace.repos in {_user_file_shown()} lead to no "
              "repository; the dashboard is open without one")
    else:
        print(f"no repositories yet: set workspace.roots in {_user_file_shown()}; the dashboard is open without one")


def cmd_dashboard(args: argparse.Namespace) -> int:
    """Serve the repository it starts in (no workspace, or `--config`), or every repository of the user's workspace
    from any directory."""
    import errno
    import secrets

    from agentflow import dashboard
    from agentflow.config import ConfigError
    from agentflow.doctor import printable
    from agentflow.repo_context import plan_start

    try:
        start: Path | None = _find_repo()
    except ConfigError:  # not inside a git checkout: a workspace dashboard needs none
        start = None
    config = Path(args.config).resolve() if args.config else None
    token = secrets.token_urlsafe(32)
    try:
        plan = plan_start(start, config)
        if not plan.workspace:
            if plan.user_error:  # the user file's workspace can't be read; this repository's pack loaded anyway
                print(f"warning: {printable(plan.user_error)}")
            cfg = plan.contexts[0].cfg
            # the flag or the pack's port, range-checked: a port past 65535 would reach the bind as an OverflowError
            port = dashboard.port_of({"port": args.port if args.port is not None
                                      else int(cfg.dashboard.get("port", 7788))})
            dashboard.serve(start, cfg, str(cfg.dashboard.get("host", "127.0.0.1")), port, token, config=config)
        else:
            port = dashboard.port_of({"port": args.port} if args.port is not None else plan.user.dashboard)
            _dashboard_notes(plan)
            dashboard.serve_workspace(plan.contexts, plan.user, str(plan.user.dashboard.get("host", "127.0.0.1")),
                                      port, token, prefer=plan.prefer, user_error=plan.user_error,
                                      skipped=plan.skipped)
    except OSError as exc:
        hint = "; another dashboard may be running; use --port 0" if exc.errno == errno.EADDRINUSE else ""
        print(f"error: {exc}{hint}")
        return 1
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1
    return 0


def _continue_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-continue", action="store_true",
                        help="only record (an approved phase rests as ready); continue later with `agentflow resume`")
    parser.add_argument("--detach", action="store_true", help="continue the run in the background")
    parser.add_argument("--config", help="path to a config.yaml (default: the one the run started with)")


def _graph_path(text: str) -> str:
    """A repository-relative path for `graph impact --path`: no empty, absolute or `..` part and no control character.
    It is only compared with stored paths, never opened."""
    import posixpath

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


def _workspace_or_error():
    """The user's `RepoSet`, or None after printing why there is none."""
    from agentflow import layers, repo_set

    try:
        return repo_set.from_user_config()
    except (repo_set.NoWorkspace, layers.LayerError) as exc:
        print(f"error: {exc}")
        return None


def _host_line(path: Path) -> str | None:
    """The `host:` line of the repository at `path` (its forge and tracker, and why it is parked); None when its pack
    cannot be read: the command's own error says so."""
    from agentflow.config import load_config
    from agentflow.pack import pack_config
    from agentflow.repo_context import host_line, parked_line

    try:
        cfg = load_config(pack_config(path))
        return host_line(cfg.hosts, parked_line(cfg, path))
    except Exception:  # a header line must never end the loop
        return None


def _run_all(args: argparse.Namespace) -> int:
    """`--all`: the command's own function, once in each live repository of the workspace. It is not a refactor of
    any command: the working directory is the repository, and a command that fails prints its own error and counts
    toward the exit code without stopping the others."""
    from agentflow.doctor import printable

    for given, why in ((args.chdir, "-C: it runs in each repository of your workspace"),
                       (getattr(args, "config", None), "--config: each repository uses its own pack"),
                       (getattr(args, "watch", False), "--watch: a live view shows one repository"),
                       (getattr(args, "run", None), "a run id: a run belongs to one repository")):
        if given:
            print(f"error: --all cannot be combined with {why}")
            return 1
    found = _workspace_or_error()
    if found is None:
        return 1
    start = Path.cwd()
    failed = False
    for n, repo in enumerate(found.repos):
        if n:
            print()
        print(f"== {printable(repo.name)} (-C {shlex.quote(printable(repo.path))}) ==")
        if repo.state != "live":
            print("not set up: no .agentflow/config.yaml here (run agentflow init in it)")
            continue
        try:
            os.chdir(repo.path)
            line = _host_line(repo.path)
            if line:
                print(printable(line))
            if args.func(argparse.Namespace(**{**vars(args), "all_repos": False})):
                failed = True
        except Exception as exc:  # one repository's failure is one line, never the end of the others
            print(f"error: {printable(repo.name)}: {type(exc).__name__}: {printable(exc)}")
            failed = True
        finally:
            os.chdir(start)
    if found.skipped:
        print()
    for skip in found.skipped:
        print(f"skipped {printable(skip.entry)}: {printable(skip.reason)}")
    return 1 if failed else 0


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
