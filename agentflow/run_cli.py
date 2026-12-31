"""The commands that start a run (`run`) or continue one after a human acts (`answer`, `approve`, `reject`, `resume`,
`retry`), with their shared tail `_continue`. Each command declares its own flags in an `add_<command>` function that
`flow.py`'s `build_parser` calls, and `flow.py`'s `queue`, `retro`, `attach`
and `explain` reuse `_preflight`, `_run_cfg` and `_parse_models`; this module never imports `flow`."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys

from agentflow import accept_cli, agent_program
from agentflow.cli_context import _by, _find_repo, _human_errors, _load_cfg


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
        if not accept_cli.settle(run, args):
            return 1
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


def _continue_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--no-continue", action="store_true",
                        help="only record (an approved phase rests as ready); continue later with `agentflow resume`")
    parser.add_argument("--detach", action="store_true", help="continue the run in the background")
    parser.add_argument("--config", help="path to a config.yaml (default: the one the run started with)")


def add_answer(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    ans = sub.add_parser("answer", help="answer the questions a run is waiting on")
    ans.add_argument("run")
    ans.add_argument("--set", action="append", default=[], metavar="Q=ANSWER", help="answer one question; repeat for more")
    ans.add_argument("--by", help="who is answering (default: the current user)")
    ans.add_argument("--key", help="answer a parked step's questions (default: what the run waits on)")
    ans.add_argument("--record", action="store_true",
                     help="write the answers into the spec as a decision (a spec_gap answer always is)")
    accept_cli.add_flags(ans)
    _continue_flags(ans)
    ans.set_defaults(func=cmd_answer)
    return ans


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
        if not accept_cli.settle(run, args, cfg):  # accepted commits are recorded before the approval
            return 1
        approve(run, args.target, _by(args), budget=args.budget, hold=args.no_continue, note=args.note,
                budget_step=cfg.defaults.run_budget_usd if cfg is not None else None,
                constraint=args.constraint, cfg=cfg)
        print(f"approved {args.target} for {run.id}.")
        return _continue(run, args, cfg)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


def add_approve(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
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
    accept_cli.add_flags(app)
    _continue_flags(app)
    app.set_defaults(func=cmd_approve)
    return app


def cmd_reject(args: argparse.Namespace) -> int:
    from agentflow.hitl import reject
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        if not accept_cli.settle(run, args):
            return 1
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


def add_reject(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    rej = sub.add_parser("reject", help="send a phase back for a refine round with a note")
    rej.add_argument("run")
    rej.add_argument("target")
    rej.add_argument("--note", required=True, help="what to change")
    rej.add_argument("--by", help="who is rejecting (default: the current user)")
    accept_cli.add_flags(rej)
    _continue_flags(rej)
    rej.set_defaults(func=cmd_reject)
    return rej


# --------------------------------------------------------------------------- running


PARAM_FLAGS = ("module", "topic", "issue", "log", "task", "slice", "alert", "advisory", "package", "manifest")


def _run_cfg(run, args: argparse.Namespace):
    """The config a run continues with: `--config`, else the one it was started with when that is still
    trusted (`config_trust`), else the repository's pack."""
    from agentflow.config import load_config
    from agentflow.config_trust import pin_hosts, run_config_path

    return pin_hosts(run, load_config(run_config_path(run, getattr(args, "config", None))))


def _preflight(cfg) -> str | None:
    """A message when an enabled agent's command cannot be found or started, before anything is created."""
    for name, spec in cfg.agents.items():
        if spec.enabled and shutil.which(spec.command[0]) is None:
            return (f"agent {name!r}: command {spec.command[0]!r} was not found on PATH "
                    f"(agents.{name}.command in {cfg.path})")
        if spec.enabled and (refused := agent_program.unstartable(name, spec.command[0])):
            return f"agent {name!r}: {refused[0]}; {refused[1]} (in {cfg.path})"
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
              "the run goes on with the files as they are now, its gates as committed at the last commit it took in.")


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
    if args.all_alerts:
        params["all_alerts"] = True
    try:
        new_module = _parse_new_module(args.new_module)
        if not params:
            raise ValueError("run needs one of --module, --topic, --issue, --log, --task, --alert, --all-alerts or --advisory")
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


def add_run(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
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
    run.add_argument("--all-alerts", action="store_true", help="one vuln run for every open Dependabot alert")
    run.add_argument("--from", dest="from_phase", help="start at this phase instead of the first")
    run.add_argument("--to", dest="to_phase", help="end the run once this phase is approved")
    run.add_argument("--model", action="append", default=[], metavar="PHASE=MODEL", help="override one phase's model")
    run.add_argument("--new-module", help="a module not in the capability map yet, as JSON "
                     '{"module": ..., "responsibility": ..., "deps": [...]}: the run adds its row first')
    run.add_argument("--dry-run", action="store_true", help="print the agent and gate commands; create and call nothing")
    run.add_argument("--detach", action="store_true", help="run in the background after starting")
    run.add_argument("--config", help="path to a config.yaml (default: the repository's .agentflow/config.yaml)")
    run.set_defaults(func=cmd_run)
    return run


def cmd_resume(args: argparse.Namespace) -> int:
    from agentflow.hitl import refuse_retro
    from agentflow.run_control import mark_done
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        refuse_retro(run)
        if not accept_cli.settle(run, args):
            return 1
        if args.mark_done:
            mark_done(run, _by(args))
        return _continue(run, args, recorded=False)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


def add_resume(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    res = sub.add_parser("resume", help="continue a run from where it stopped")
    res.add_argument("run")
    res.add_argument("--mark-done", action="store_true",
                     help="on a ready run: skip the remaining phases and go straight to the last one, which opens the draft PR")
    res.add_argument("--by", help="who is marking the run done (default: the current user)")
    accept_cli.add_flags(res)
    res.add_argument("--detach", action="store_true", help="continue in the background")
    res.add_argument("--config", help="path to a config.yaml (default: the one the run started with)")
    res.set_defaults(func=cmd_resume)
    return res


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


def cmd_retry(args: argparse.Namespace) -> int:
    from agentflow.run_control import retry
    from agentflow.state import find_run

    try:
        run = find_run(_find_repo(), args.run)
        if not accept_cli.settle(run, args):
            return 1
        key = retry(run, args.key, _by(args), reason=args.reason)
        print(f"retrying {key} for {run.id}.")
        return _continue(run, args)
    except _human_errors() as exc:
        print(f"error: {exc}")
        return 1


def add_retry(sub: argparse._SubParsersAction) -> argparse.ArgumentParser:
    ret = sub.add_parser("retry", help="run a step again in a fresh session (default: the failed step), then go on")
    ret.add_argument("run")
    ret.add_argument("key", nargs="?", help="the step key to retry (default: the run's failed step)")
    ret.add_argument("--by", help="who is retrying (default: the current user)")
    ret.add_argument("--reason", metavar="TEXT", help="why the step is retried; recorded for the run's lessons")
    accept_cli.add_flags(ret)
    _continue_flags(ret)
    ret.set_defaults(func=cmd_retry)
    return ret
