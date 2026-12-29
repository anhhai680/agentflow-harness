"""The read-only commands (`status`, `inbox`, `agents`, `metrics`, `scorecard`, `lessons`, `dashboard`), the `--watch`
loop and their printers: they print what `views`, `metrics`, `scorecard`, `hitl` and `repo_context` compute.
`flow.py`'s parser dispatches here, and its `next` and `workspace list` reuse `_print_retro_due`, `_print_usage_wait`
and `_table`; this module never imports `flow`."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from agentflow.cli_context import _find_repo, _human_errors, _load_cfg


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


def add_status(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    status = sub.add_parser("status", help="list runs with phase, step, status and spend, or show one run")
    status.add_argument("run", nargs="?", help="a run id (or a part of it that matches one run)")
    status.add_argument("--watch", action="store_true", help="a live board in the terminal (Ctrl-C ends it)")
    status.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    status.set_defaults(func=cmd_status)
    return status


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


def add_inbox(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    inbox = sub.add_parser("inbox", help="every run waiting on a human, with its questions")
    inbox.set_defaults(func=cmd_inbox)
    return inbox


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


def add_agents(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    agents = sub.add_parser("agents", help="every agent process running now, across runs")
    agents.add_argument("--watch", action="store_true", help="refresh on every new event (Ctrl-C ends it)")
    agents.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    agents.set_defaults(func=cmd_agents)
    return agents


def cmd_metrics(args: argparse.Namespace) -> int:
    """Time and cost by phase, bucket and model · effort: one run, or every run started in a date range."""
    import json as _json

    from agentflow.state import find_run
    from agentflow.untrusted import iso_date
    from agentflow.views import metrics_csv, metrics_table, metrics_view

    try:
        repo, cfg = _find_repo(), _load_cfg(args)
        if args.run:
            view = metrics_view(repo, cfg, run_id=find_run(repo, args.run).id)
        else:
            view = metrics_view(repo, cfg, args.lane,
                                iso_date(args.date_from) if args.date_from else None,
                                iso_date(args.date_to) if args.date_to else None, all_time=args.all)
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


def add_metrics(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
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
    return met


def cmd_scorecard(args: argparse.Namespace) -> int:
    """The finished runs' signals against a frozen baseline; `--freeze` writes the baseline."""
    import json as _json
    from datetime import UTC, datetime

    from agentflow import reverts_run
    from agentflow.config import check_lane
    from agentflow.scorecard import freeze, scorecard_table, scorecard_view
    from agentflow.untrusted import iso_date

    try:
        repo, cfg = _find_repo(), _load_cfg(args)
        if args.lane is not None:
            check_lane(cfg, args.lane)
        date_from = iso_date(args.date_from) if args.date_from else None
        date_to = iso_date(args.date_to) if args.date_to else None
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


def add_scorecard(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    sco = sub.add_parser("scorecard", help="the finished runs' signals against a frozen baseline, conformance first")
    sco.add_argument("--lane", help="only this lane")
    sco.add_argument("--from", dest="date_from", metavar="YYYY-MM-DD", help="runs that ended on or after")
    sco.add_argument("--to", dest="date_to", metavar="YYYY-MM-DD", help="runs that ended on or before")
    sco.add_argument("--json", action="store_true", help="the full data as JSON")
    sco.add_argument("--freeze", action="store_true", help="record the baseline from the finished runs in range")
    sco.add_argument("--replace", action="store_true", help="with --freeze: replace a baseline that already exists")
    sco.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    sco.set_defaults(func=cmd_scorecard)
    return sco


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


def add_lessons(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    les = sub.add_parser("lessons", help="each lesson's target signal before and after the runs that carried it")
    les.add_argument("--json", action="store_true", help="the full data as JSON")
    les.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    les.set_defaults(func=cmd_lessons)
    return les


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


def add_dashboard(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    das = sub.add_parser("dashboard", help="the local Kanban board and Agents view (127.0.0.1, token-protected)")
    das.add_argument("--port", type=int, help="the port (default: dashboard.port; 0 picks a free one)")
    das.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    das.set_defaults(func=cmd_dashboard)
    return das
