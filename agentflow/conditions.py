"""Named conditions, prompt placeholders and `agentflow explain`.

A condition is evaluated by the runner from files and git, never by a model. It comes out
`True`, `False` or `None` (unknown, with an `on_unknown` policy). A condition is a name from
`config.yaml`'s `conditions:` block, or an inline `{check: ...}` / `{all|any|not: ...}`.
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentflow import finished, forge, integrations, pack, platform_compat, route, sources, vuln_bump, work_source
from agentflow.config import ON_UNKNOWN_VALUES, Config, Phase, Step, check_lane, for_lane, resolve_model
from agentflow.doubt import RECONCILE_ONLY
from agentflow.forge import HostError
from agentflow.gitops import changed_files
from agentflow.guards import path_matches
from agentflow.state import SLUG_PARAMS, slugify

if TYPE_CHECKING:
    from agentflow.state import Run

COMMAND_TIMEOUT_S = 60
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_LABEL_ONLY = re.compile(r"^\*\*[^*]+\*\*:?$")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")
_DONE_STEP_STATUSES = ("done", "unchanged")


@dataclass
class Ctx:
    repo: Path
    cfg: Config
    values: dict[str, str]
    base_ref: str = "origin/main"
    run: Run | None = None


@dataclass
class CondResult:
    value: bool | None
    reason: str
    on_unknown: str | bool = "ask_human"


# --------------------------------------------------------------------------- context and fmt


def make_ctx(cfg: Config, repo: Path, pipeline: str, params: dict, run: Run | None = None) -> Ctx:
    """The placeholder values every prompt and condition can use, as strings."""
    repo = Path(repo)
    docs = cfg.project.docs
    module = str(params.get("module") or "")
    today = str(params.get("date") or date.today().isoformat())
    slug_source = ""
    for name in SLUG_PARAMS:
        value = params.get(name)
        if value not in (None, ""):
            slug_source = Path(str(value)).stem if name == "log" else str(value)
            break
    slug = slugify(slug_source) or slugify(pipeline)
    key = vuln_bump.plan_key(pipeline, module, slug)  # a vuln run has no module: its plan is `<date>-vuln-<slug>.md`
    plan = sources.find_plan(repo / docs["plans"], key or module)
    spec =f"{docs['specs']}/{cfg.project.spec_file.format(module=module)}" if module else ""
    if module and work_source.kind(cfg) == "backlog":  # an item that names a spec says where it is
        spec = work_source.item_spec(cfg, repo, module, _fork(run)) or spec
    values = {
        "module": module,
        "module_pkg": module.replace("-", "_"),
        "lane": pipeline,
        "spec": spec,
        "plan": plan.relative_to(repo).as_posix() if plan else "",
        "plan_target": (f"{docs['plans']}/{today}-{module}-{slug}.md" if module
                        else f"{docs['plans']}/{today}-{key}.md" if key else ""),
        "idea": docs.get("idea") or "",
        "capability_map": (cfg.work_source.path if cfg.work_source is not None
                           and cfg.work_source.kind == "capability_map" else ""),
        "topic": str(params.get("topic") or ""),
        "issue": str(params.get("issue") or ""),
        "run": run.id if run else "",
        "date": today,
        "slug": slug,
        "pin_mode": "off" if cfg.vuln.transitive_pin == "off" else "required",  # as the runner reads the setting
    }
    return Ctx(repo=repo, cfg=cfg, values=values, run=run)


def _fork(run: Run | None) -> tuple[Path, object] | None:
    """`(main checkout, commit)` of `run`, where its backlog file is read: the commit is the runner's newest backlog
    commit (`state.backlog_sha`), so an item its first commit appended is found, else its fork commit
    (`state.base_sha`); None with no run."""
    return None if run is None else (pack.checkout_root(run.repo),
                                     run.state.get("backlog_sha") or run.state.get("base_sha"))


def fmt(template: str, ctx_or_values: Ctx | dict[str, Any]) -> str:
    """Replace `{name}` for known names only. Everything else stays verbatim and nothing raises."""
    values = ctx_or_values.values if isinstance(ctx_or_values, Ctx) else ctx_or_values

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        return str(values[name]) if name in values else match.group(0)

    return _PLACEHOLDER.sub(replace, template)


def skill_text(cfg: Config, repo: Path, name: object) -> str | None:
    """The body of skill `name`'s `SKILL.md` (the repository's, else the engine's bundled one), or None.

    `repo` is the main checkout: a run's worktree holds what an agent wrote, so it is never a source of skill text.
    The text goes through `normalise_skill`."""
    file = pack.skill_file(repo, cfg.project.skills_dir, name)
    if file is None:
        return None
    try:
        return normalise_skill(file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def normalise_skill(text: str) -> str:
    """A `SKILL.md`'s body: a UTF-8 BOM and `\\r\\n` normalised away, and a frontmatter block (a first line `---` and a
    later line `---`) dropped; a file whose frontmatter never closes is all body."""
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    lines = text.split("\n")
    if lines[0].rstrip() == "---":
        for number, line in enumerate(lines[1:], start=1):
            if line.rstrip() == "---":
                return "\n".join(lines[number + 1:]).lstrip("\n")
    return text


# --------------------------------------------------------------------------- helpers


def _word(value: bool | None) -> str:
    return "unknown" if value is None else str(value).lower()


def _list(value: Any) -> list[str]:
    if value is None:
        return []
    return [str(v) for v in value] if isinstance(value, list) else [str(value)]


def _path(spec: dict, key: str, ctx: Ctx) -> str:
    return fmt(str(spec.get(key) or ""), ctx).strip()


def _read_text(spec: dict, key: str, ctx: Ctx) -> tuple[str | None, str, str]:
    """`(text, relative_path, problem)`: `text` is None when the file is not there."""
    rel = _path(spec, key, ctx)
    if not rel:
        return None, rel, "no file"
    target = ctx.repo / rel
    if not target.is_file():
        return None, rel, f"{rel} is missing"
    return target.read_text(encoding="utf-8"), rel, ""


def _regex(pattern: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"bad pattern {pattern!r}: {exc}") from exc


# --------------------------------------------------------------------------- checks

Check = Callable[[dict, Ctx], tuple[bool | None, str]]


def _file_exists(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    rel = _path(spec, "path", ctx)
    if not rel:
        return False, "no path"
    found = (ctx.repo / rel).exists()
    return found, f"{rel} {'exists' if found else 'is missing'}"


def _grep(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    text, rel, problem = _read_text(spec, "file", ctx)
    if text is None:
        return False, problem
    raw = spec.get("pattern")
    if isinstance(raw, list):
        regex = re.compile("|".join(re.escape(str(k)) for k in raw) or "(?!)", re.IGNORECASE)
    else:
        regex = _regex(str(raw))
    for number, line in enumerate(text.splitlines(), start=1):
        if regex.search(line):
            return True, f"pattern found in {rel} at line {number}"
    return False, f"pattern not found in {rel}"


def _section_items(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    text, rel, problem = _read_text(spec, "file", ctx)
    if text is None:
        return False, problem
    section = _regex(str(spec.get("section", "")))
    stops = [_regex(p) for p in _list(spec.get("stop_at"))]
    nones = [_regex(p) for p in _list(spec.get("none_patterns"))]
    match_text = fmt(str(spec["match"]), ctx).strip() if spec.get("match") else ""
    wanted = re.compile(re.escape(match_text), re.IGNORECASE) if match_text else None
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if section.search(line)), None)
    if start is None:
        return None, f"no section matching {spec.get('section')} in {rel}"
    open_items = resolved = 0
    after_stop = False
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        stripped = line.strip()
        if not stripped:
            continue
        if not after_stop and any(p.search(stripped) for p in stops):
            after_stop = True
        if wanted and not wanted.search(stripped):
            continue
        if after_stop:
            resolved += bool(_LIST_ITEM.match(line))
        elif (
            (_LIST_ITEM.match(line) or stripped.startswith("#") or stripped.endswith("?"))
            and not _LABEL_ONLY.match(stripped)
            and not any(p.search(stripped) for p in nones)
        ):
            open_items += 1
    minimum = int(spec.get("min", 1))
    return open_items >= minimum, f"{open_items} open items, {resolved} resolved"


def _status_line(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    rel = _path(spec, "file", ctx)
    if not rel or not (ctx.repo / rel).is_file():
        return False, f"{rel or 'no file'} is missing"
    status = sources.spec_status(ctx.repo / rel, str(spec["approved"]), str(spec["pending"]))
    if status == "approved":
        return True, f"{rel} status line says approved"
    if status == "pending":
        return False, f"{rel} has an amendment pending approval"
    return None, f"{rel} has no status line"


def _changed_paths(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    files = changed_files(ctx.repo, ctx.base_ref)
    if files is None:
        return None, f"cannot diff against {ctx.base_ref}"
    globs = _list(spec.get("globs"))
    hits = [p for p in files if any(path_matches(p, g) for g in globs)]
    if hits:
        return True, f"{len(hits)} changed paths match, e.g. {hits[0]}"
    return False, f"none of {len(files)} changed paths match"


def _plan_file(spec: dict, ctx: Ctx) -> tuple[list[sources.PlanTask] | None, str]:
    rel = _path(spec, "file", ctx)
    if not rel or not (ctx.repo / rel).is_file():
        return None, "no plan file"
    return sources.parse_plan(ctx.repo / rel), rel


def _plan_tasks(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    tasks, rel = _plan_file(spec, ctx)
    if tasks is None:
        return None, rel
    n = len(tasks)
    maximum, minimum = spec.get("max"), spec.get("min")
    ok = (maximum is None or n <= int(maximum)) and (minimum is None or n >= int(minimum))
    bounds = ", ".join(f"{k} {v}" for k, v in (("min", minimum), ("max", maximum)) if v is not None)
    return ok, f"{n} task{'' if n == 1 else 's'}" + (f" ({bounds})" if bounds else "")


def _plan_unchecked(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    tasks, rel = _plan_file(spec, ctx)
    if tasks is None:
        return False, rel
    unchecked = [t for t in tasks if t.open]
    return bool(unchecked), f"{len(unchecked)} of {len(tasks)} tasks unchecked"


def _merged_heads(ctx: Ctx) -> set[str]:
    return forge.for_repo(ctx.repo, ctx.cfg).merged_branches(ctx.repo, 200)


def _merge_unknown(ctx: Ctx, exc: HostError) -> str:
    """Why "is it merged?" is unknown. A GitLab repository never runs `gh`, so its reason does not name it."""
    return str(exc) if ctx.cfg.hosts.forge in integrations.GITLAB_KINDS else f"gh failed: {exc}"


def _modules_done(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    """Whether every module the run's module depends on (in the pack's work source) is done: recorded done by the
    last assessment or by hand (`finished.recorded`, whatever the reason), else with a merged pull request. `gh` is
    asked only about the dependencies not recorded. With `backlog` the file decides `FILE_SAYS` itself, as
    `module_queue.cached_entries` does: a dependency whose `status` is `done` is done whether or not an assessment has
    recorded it, and a recorded `FILE_SAYS` the file no longer says is not; in a run the file is read at its fork
    commit (`work_source.items_at`), never from its worktree."""
    module = ctx.values.get("module", "")
    backlog = work_source.kind(ctx.cfg) == "backlog"
    if backlog and ctx.run is not None:
        nodes: list = [i for i in work_source.items_at(ctx.cfg, *_fork(ctx.run)) if i.status != "dropped"]
    else:
        nodes = work_source.items(ctx.cfg, ctx.repo)
    node = next((n for n in nodes if n.id == module), None)
    if node is None:
        return None, f"module '{module}' is not in the {work_source.noun(ctx.cfg)}"
    if not node.deps:
        return True, f"{module} has no dependencies"
    done = finished.recorded(ctx.repo, hand_marks=work_source.hand_marks(ctx.cfg))
    if backlog:
        for other in nodes:
            if getattr(other, "status", "") == "done":
                done[other.id] = finished.FILE_SAYS
            elif done.get(other.id) == finished.FILE_SAYS:
                del done[other.id]
    missing = [dep for dep in node.deps if dep not in done]
    if not missing:
        return True, "done: " + ", ".join(f"{dep} ({done[dep]})" for dep in node.deps)
    try:
        heads = _merged_heads(ctx)
    except HostError as exc:
        return None, _merge_unknown(ctx, exc)
    template = ctx.cfg.project.branch.replace("{lane}", "feature")
    unmerged = [
        dep
        for dep in missing
        if not any(re.fullmatch(re.escape(template.replace("{slug}", dep)) + r"(-\d+)?", h) for h in heads)
    ]
    if unmerged:
        return False, f"not merged yet: {', '.join(unmerged)}"
    return True, f"merged: {', '.join(missing)}" + "".join(f"; done: {dep} ({done[dep]})" for dep in node.deps
                                                             if dep in done)


def _gate_passed(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    name = str(spec.get("gate", ""))
    if ctx.run is None:
        return None, "no run to read gate results from"
    entries = [e for rows in ctx.run.state["gates"].values() for e in rows if e.get("gate") == name]
    if not entries:
        return None, f"gate {name} has not run"
    last = entries[-1]
    if last.get("skipped"):
        return None, f"gate {name} was skipped"
    return bool(last.get("passed")), f"gate {name} {'passed' if last.get('passed') else 'failed'}"


def _branch_merged(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    branch = _path(spec, "branch", ctx) or ctx.values.get("branch", "")
    if not branch:
        return None, "no branch to look for"
    try:
        merged = forge.for_repo(ctx.repo, ctx.cfg).branch_merged(ctx.repo, branch)
    except HostError as exc:
        return None, _merge_unknown(ctx, exc)
    return merged, f"{branch} {'is merged' if merged else 'has no merged pull request'}"


def _result_signal(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    if ctx.run is None:
        return None, "no run to read a result from"
    key = str(spec.get("step") or "")
    if not key:
        done = [k for k, row in ctx.run.state["steps"].items() if row.get("status") in _DONE_STEP_STATUSES]
        if not done:
            return None, "no step has finished yet"
        key = done[-1]
    path = ctx.run.result_path(key)
    if not path.is_file():
        return None, f"{key} wrote no result.json"
    try:
        node: Any = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None, f"{key}'s result.json is not valid JSON"
    dotted = str(spec.get("signal", ""))
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False, f"{dotted} is absent from {key}'s result"
        node = node[part]
    if "equals" in spec:
        return node == spec["equals"], f"{dotted} is {node!r} in {key}'s result"
    return bool(node), f"{dotted} is {node!r} in {key}'s result"


def _command(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    command = fmt(str(spec.get("run", "")), ctx)
    args, shell = platform_compat.shell_command(command)
    try:
        proc = subprocess.run(
            args, shell=shell, cwd=ctx.repo, capture_output=True, stdin=subprocess.DEVNULL, timeout=COMMAND_TIMEOUT_S
        )
    except subprocess.TimeoutExpired:
        return None, f"`{command}` timed out after {COMMAND_TIMEOUT_S} s"
    return proc.returncode == 0, f"`{command}` exit {proc.returncode}"


def _lane(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    lane, wanted = ctx.values.get("lane"), spec.get("is")
    return lane == wanted, f"this run's lane is {lane}, not {wanted}" if lane != wanted else f"this run's lane is {lane}"


def _refine_round(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    refine = (ctx.run.state.get("refine") if ctx.run is not None else None) or {}
    if refine:
        return True, f"refine round {refine.get('round')} of {refine.get('phase')}"
    return False, "not in a refine round"


def _vuln_major_bump(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    """Despite its name, true only for "a major bump that needs the full path" (`vuln_bump.path_from_events`, with
    `vuln.major_path`). Auto-merge asks `vuln_bump.from_events` instead, so it still refuses every major bump."""
    events = ctx.run.events.read() if ctx.run is not None else []
    verdict = vuln_bump.path_from_events(events, ctx.cfg.vuln.major_path)
    if verdict is None:
        return None, "no triage yet"
    return verdict.full, verdict.reason


def _vuln_transitive_pin(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    """Whether the run's fix must pin a transitive package in `resolutions` (`pin_lane.current_rule`)."""
    if ctx.run is None or not any(e.get("type") == "triage_rendered" for e in ctx.run.events.read()):
        return None, "no triage yet"
    from agentflow import pin_lane  # `pin_lane` reads through `gates` and `hitl`, which this module stays clear of

    rule = pin_lane.current_rule(ctx.cfg, ctx.run)
    if rule is not None and rule.mode == "required":
        return True, f"the bump of {rule.package} must be pinned in resolutions"
    return False, "no resolutions pin is required"


def _security_path_resolved(spec: dict, ctx: Ctx) -> tuple[bool | None, str]:
    """Whether the run recorded that an agent resolved a security-overlay path in a merge of the target branch
    (`sync_lane`: a `security_path_resolved_by_agent` event). False with no run or no such event."""
    events = [e for e in ctx.run.events.read() if e.get("type") == "security_path_resolved_by_agent"] if ctx.run else []
    if not events:
        return False, "no security path was resolved by an agent in a merge of the target branch"
    paths = sorted({str(p) for e in events for p in e.get("paths") or []})
    return True, f"an agent resolved a security path in a merge of the target branch: {', '.join(paths)}"


BUILTIN_CONDITIONS: dict[str, dict] = {
    # a name an engine default (an obligation's `when`) uses in every pack, even one whose own `conditions` replace the
    # engine's; a pack's condition of the same name wins
    "security_path_resolved_by_agent": {"check": "security_path_resolved", "on_unknown": False},
    "transitive_pin": {"check": "vuln_transitive_pin", "on_unknown": False},
}

CHECKS: dict[str, Check] = {
    "file_exists": _file_exists,
    "grep": _grep,
    "section_items": _section_items,
    "status_line": _status_line,
    "changed_paths": _changed_paths,
    "plan_tasks": _plan_tasks,
    "plan_unchecked": _plan_unchecked,
    "modules_done": _modules_done,
    "gate_passed": _gate_passed,
    "branch_merged": _branch_merged,
    "result_signal": _result_signal,
    "command": _command,
    "lane": _lane,
    "refine_round": _refine_round,
    "vuln_major_bump": _vuln_major_bump,
    "vuln_transitive_pin": _vuln_transitive_pin,
    "security_path_resolved": _security_path_resolved,
}


# --------------------------------------------------------------------------- evaluate


def _apply_on_unknown(result: CondResult, policy: Any) -> CondResult:
    if policy not in ON_UNKNOWN_VALUES:
        raise ValueError(f"on_unknown must be one of {list(ON_UNKNOWN_VALUES)}, got {policy!r}")
    if result.value is None and isinstance(policy, bool):
        return CondResult(policy, f"{result.reason} (unknown, treated as {_word(policy)})", policy)
    if result.value is None:
        return CondResult(None, result.reason, policy)
    return result


def _first_unknown(results: list[CondResult]) -> str | bool:
    return next((r.on_unknown for r in results if r.value is None), "ask_human")


def evaluate(cfg: Config, cond: str | dict, ctx: Ctx, _stack: tuple[str, ...] = ()) -> CondResult:
    """Evaluate a named condition or an inline check/composition to true, false or unknown."""
    if isinstance(cond, str):
        spec = cfg.conditions.get(cond) or BUILTIN_CONDITIONS.get(cond)
        if spec is None:
            raise ValueError(f"undefined condition '{cond}'")
        if cond in _stack:
            raise ValueError(f"condition cycle: {' -> '.join((*_stack, cond))}")
        inner = evaluate(cfg, spec, ctx, (*_stack, cond))
        return CondResult(inner.value, f"{cond} = {_word(inner.value)}: {inner.reason}", inner.on_unknown)
    if not isinstance(cond, dict):
        raise ValueError(f"a condition is a name or a mapping, got {cond!r}")
    if "check" in cond:
        name = str(cond["check"])
        if name not in CHECKS:
            raise ValueError(f"unknown check '{name}'")
        value, reason = CHECKS[name](cond, ctx)
        result = CondResult(value, reason)
    elif "not" in cond:
        inner = evaluate(cfg, cond["not"], ctx, _stack)
        value = None if inner.value is None else not inner.value
        result = CondResult(value, f"not ({inner.reason})", inner.on_unknown)
    elif "any" in cond or "all" in cond:
        kind = "any" if "any" in cond else "all"
        decider = kind == "any"  # `any` stops at True, `all` stops at False
        results: list[CondResult] = []
        for member in cond[kind]:
            member_result = evaluate(cfg, member, ctx, _stack)
            results.append(member_result)
            if member_result.value is decider:
                break
        reasons = "; ".join(r.reason for r in results)
        if results[-1].value is decider:
            result = CondResult(decider, f"{kind}: {reasons}")
        elif any(r.value is None for r in results):
            result = CondResult(None, f"{kind}: {reasons}", _first_unknown(results))
        else:
            result = CondResult(not decider, f"{kind}: {reasons}")
    else:
        raise ValueError("a condition needs one of check, all, any or not")
    if "on_unknown" in cond:
        result = _apply_on_unknown(result, cond["on_unknown"])
    return result


def paths_read(cfg: Config, cond: str | dict | None, ctx: Ctx, _stack: tuple[str, ...] = ()) -> set[str]:
    """The files a condition's checks read (their `path`/`file`), with placeholders filled in."""
    if isinstance(cond, str):
        if cond not in cfg.conditions or cond in _stack:
            return set()
        return paths_read(cfg, cfg.conditions[cond], ctx, (*_stack, cond))
    if not isinstance(cond, dict):
        return set()
    if "check" in cond:
        return {path for key in ("path", "file") if (path := _path(cond, key, ctx))}
    if "not" in cond:
        return paths_read(cfg, cond["not"], ctx, _stack)
    found: set[str] = set()
    for member in cond.get("all") or cond.get("any") or []:
        found |= paths_read(cfg, member, ctx, _stack)
    return found


# --------------------------------------------------------------------------- explain


@dataclass
class ExplainLine:
    phase: str
    key: str
    verdict: str  # run | skip | ask | approval
    reason: str
    model: str | None = None
    agent: str | None = None  # set only for a step that names its own `agent:`


def _step_verdict(cfg: Config, step: Step, ctx: Ctx) -> tuple[str, str]:
    """`(verdict, reason)` from the step's `when` and `unless`. A `reconciles` step is skipped: it runs only in a
    reconcile round, which `explain` never shows."""
    if step.reconciles:
        return "skip", RECONCILE_ONLY
    reasons: list[str] = []
    if step.when is not None:
        result = evaluate(cfg, step.when, ctx)
        if result.value is False:
            return "skip", result.reason
        if result.value is None:
            return "ask", result.reason
        reasons.append(result.reason)
    if step.unless is not None:
        result = evaluate(cfg, step.unless, ctx)
        if result.value is True:
            return "skip", result.reason
        if result.value is None:
            return "ask", result.reason
        reasons.append(result.reason)
    return "run", "; ".join(reasons)


def _model_for(cfg: Config, phase: Phase, step: Step, role: str | None, overrides: dict[str, str]) -> str:
    return resolve_model(cfg, phase, step, role or "build", overrides)[0]


def review_label(step: Step) -> str:
    """What `explain` and the plan view call a step's `review:`: under `finish` and `ci` it is the late review."""
    return "late review" if step.type in ("finish", "ci") else "per-task review"


def _explain_steps(
    cfg: Config, phase: Phase, steps: list[Step], prefix: str, ctx: Ctx, overrides: dict[str, str],
    profile: str | None = None,
) -> list[ExplainLine]:
    lines: list[ExplainLine] = []
    skip = cfg.route.profiles[profile].skip if profile is not None else ()
    for step in for_lane(steps, ctx.values["lane"]):
        key = f"{prefix}/{step.id}"
        # a top-level step: a reconcile step keeps its own check first, and no profile skips finish, ci or foreach
        if key in skip and not step.reconciles and route.skippable(step):
            verdict, reason = "skip", f"route profile {profile}"
        else:
            verdict, reason = _step_verdict(cfg, step, ctx)
        model = _model_for(cfg, phase, step, step.role, overrides) if step.type == "agent" else None
        lines.append(ExplainLine(phase.name, key, verdict, reason, model, step.agent or None))
        if verdict == "skip":
            continue
        if step.review is not None:
            review_model = _model_for(cfg, phase, step.review, step.review.role or "review", overrides)
            lines.append(ExplainLine(phase.name, f"{key}/review", verdict, review_label(step), review_model))
        if step.steps:
            lines.extend(_explain_steps(cfg, phase, step.steps, key, ctx, overrides))
        if step.foreach == "plan_task":
            lines.extend(_explain_waves(cfg, phase, key, ctx, model))
    return lines


def _explain_waves(cfg: Config, phase: Phase, key: str, ctx: Ctx, model: str | None) -> list[ExplainLine]:
    """The waves a `foreach: plan_task` step would build from the plan's `**Parallel group:**` lines, one line each.
    None with waves off, on an agent other than claude, or with no plan to read: `explain` is then what it was."""
    from agentflow import overlays, waves  # overlays imports this module

    cap = cfg.parallel.max_subagents
    if cap <= 1 or (phase.agent or cfg.defaults.agent) != "claude":
        return []
    rel = ctx.values.get("plan") or ""
    if not rel:
        return []
    try:
        tasks = sources.parse_plan(ctx.repo / rel)
    except (OSError, UnicodeDecodeError):
        return []
    security = {t.n for t in tasks if overlays.touches_security(cfg, waves.declared_paths(t))}
    predicted = waves.predict_waves(tasks, cap, cfg.parallel.serial_paths, security)
    return [
        ExplainLine(phase.name, f"{key}/wave-{i}", "run", f"wave-{i}: tasks {', '.join(map(str, members))}", model)
        for i, members in enumerate(predicted, start=1)
    ]


def explain(cfg: Config, lane: str, ctx: Ctx, overrides: dict[str, str] | None = None,
            profile: str | None = None) -> list[ExplainLine]:
    """What a run of `lane` would do right now, from files and git. Never calls an agent.

    Every phase gets a line under its own name (`run`, `skip` or `ask`); a phase that is not
    skipped lists the steps of this lane and, unless it is the workflow's last phase, the
    `<phase>_approved` stop. With `profile` (a name in `route.profiles`), each step that route profile
    skips is shown as a `skip` with the reason `route profile <name>`, whatever `route.mode` says.
    """
    check_lane(cfg, lane)
    if profile is not None and profile not in cfg.route.profiles:
        defined = f"defined: {', '.join(cfg.route.profiles)}" if cfg.route.profiles else "route.profiles defines none"
        raise ValueError(f"no route profile {profile!r} in route.profiles; {defined}")
    overrides = overrides or {}
    names = list(cfg.phases)
    lines: list[ExplainLine] = []
    for index, name in enumerate(names):
        phase = cfg.phases[name]
        verdict, reason = "run", ""
        if phase.skip_if is not None:
            result = evaluate(cfg, phase.skip_if, ctx)
            verdict = "skip" if result.value is True else "ask" if result.value is None else "run"
            reason = result.reason
        if not for_lane(phase.steps, lane):
            verdict, reason = "skip", f"no steps for lane {lane}"
        lines.append(ExplainLine(name, name, verdict, reason, None))
        if verdict == "skip":
            continue
        step_lines = _explain_steps(cfg, phase, phase.steps, name, ctx, overrides, profile)
        lines.extend(step_lines)
        ran = any(line.verdict in ("run", "ask") for line in step_lines)
        if ran and phase.needs_approval:
            why = "a human approves the finished workflow" if index == len(names) - 1 else "a human approves this phase before the next one"
            lines.append(ExplainLine(name, f"{name}_approved", "approval", why, None))
    return lines


def first_phase_with_work(cfg: Config, lane: str, ctx: Ctx) -> str | None:
    """The first phase a run of `lane` would do anything in right now, or None when it would skip them all.

    It uses the verdicts `explain` gives and the runner follows, so a phase with nothing left, such as `define`
    for a finished spec, is passed over just as a run would pass it. It stops at its answer, so the conditions
    of later phases, which may call git, are not evaluated."""
    for name, phase in cfg.phases.items():
        skip = evaluate(cfg, phase.skip_if, ctx).value if phase.skip_if is not None else False
        if skip is True:
            continue
        lines = _explain_steps(cfg, phase, phase.steps, name, ctx, {})
        if skip is None or any(line.verdict != "skip" for line in lines):
            return name
    return None


def forbidden_plan_files(cfg: Config, tasks: list[sources.PlanTask]) -> dict[int, list[str]]:
    """Open plan tasks that name a path `guardrails.forbidden_paths` refuses, by task number. No agent session in a
    run can write such a file, so a human has to (or the plan has to drop it)."""
    patterns = cfg.guardrails.forbidden_paths
    found = {}
    for task in tasks:
        if task.open and (paths := sources.forbidden_task_files(
                task, lambda path: any(path_matches(path, pattern) for pattern in patterns))):
            found[task.n] = paths
    return found


def plan_warnings(ctx: Ctx) -> list[str]:
    """Plan tasks that look too big for one session, or that need a file no agent may write."""
    rel = ctx.values.get("plan", "")
    if not rel:
        return []
    warnings: list[str] = []
    tasks = sources.parse_plan(ctx.repo / rel)
    for task in tasks:
        warnings.extend(sources.task_size_warnings(task))
    for n, paths in forbidden_plan_files(ctx.cfg, tasks).items():
        warnings.append(f"Task {n} names {', '.join(paths)}, which `guardrails.forbidden_paths` refuses in a run: "
                        "a human must make that change")
    return warnings
