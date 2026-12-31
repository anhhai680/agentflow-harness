"""The prompt builders: a step's prompt (`build_prompt`) and a fresh session's run brief (`build_brief`).

Not a pure rule module: it reads prompt and skill files, git and today's date.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from pathlib import Path, PurePosixPath

from agentflow import brief as brief_mod
from agentflow import lessons as lessons_mod
from agentflow import doubt, gitops, graph_lane, overlays, pack, sources, speculation, verification, waves
from agentflow.conditions import Ctx, fmt, skill_text
from agentflow.config import BRIEF_PLACEHOLDERS, EFFORT_BLOCK, PREAMBLE_SLOT, Config, Step, brief_partial
from agentflow.gates import agent_checks
from agentflow.gitops import GitError, changed_since
from agentflow.state import Run, workspaces_root
from agentflow.step_state import Mode

PREAMBLE = "_preamble.md"
RESULT = "_result.md"
STEP_HEAD = "_step_head.md"
DEFAULT_TEMPLATE = "step.md"
DEFAULT_REFINE = "refine.md"
DEFAULT_ROLE = "build"
EMPTY_SLOT = re.compile(r"^\{(run_facts|code_map|lessons|context)\}\n\n", re.MULTILINE)  # a step head slot, dropped whole when empty
CODE_MAP_LEAD = ("Earlier sessions of this run found where this code lives. Open it at the line given instead of "
                 "searching for it, and check a signature before you rely on it.")
SKILL_LINE = re.compile(r"\b([Uu])se the `([\w.:-]+)` skill")
SKILL_HEADING = re.compile(r"#{1,6}[ \t]+.*`\{skill\}`")
SKILL_BLOCK = ("## The `{skill}` skill\n\nIts full text follows, so you already have it: do not load it.\n\n{brief}")
SKILL_POINTER_BLOCK = "## The `{skill}` skill\n\n{brief}"  # the skill is in the session's brief: `{brief}` points there
FULL_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
BRIEF_DIR = "brief"  # under the run's directory (the runs root, which no agent edits): `<phase>-<role>-<digest12>.md`
BRIEF_REASON_MAX = 300
SELF_CHECKS_NONE = ("Do not run the linters, type checkers or other quality gates yourself: the runner's build gates "
                    "run them right after you, and a failure comes back to this session with its output.")
SELF_CHECKS = ("Before you write the result, run each of these checks once, after your last edit. They are the runner's "
               "own build gates for this step: run them from the worktree root exactly as written, one Bash call per "
               "line.\n\n```sh\n{commands}\n```\n\nFix what they report and run the failing one again. If one is "
               "denied, skip it and say so in your summary: do not stop as `blocked` for it. Do not run any other gate "
               "or the whole suite: the runner runs every build gate right after you, and a failure comes back to this "
               "session with its output.")
HANDOFF_LINE = "Read the handoff from the earlier phases first: `{handoff}`."
# What a read-only session (`agents.claude.read_only_roles`) is told, `{read_only_note}` in a prompt: it ends the prompt
# when the template has no slot. Only a session's first prompt carries it; a resumed turn's session already has it.
READ_ONLY_NOTE = (
    "## This session is read-only\n\n"
    "You can read files, search, run `git diff`, `log`, `show`, `status` and `blame`, and write your result file. "
    "Editing the code, running tests, linters or builds, and other commands are denied here by design. A denial is "
    "expected: do not stop as `blocked` for it and do not rephrase the command; carry on with what you can read, and "
    "write your result. Do not write `{progress}`: a read-only step leaves it to the steps that change the code. Judge "
    "whether a test is real by reading it and the code it covers."
)


# --------------------------------------------------------------------------- prompts


def template(cfg: Config, name: str) -> str:
    file = pack.prompt_path(cfg.path, name)
    if file is None:
        raise FileNotFoundError(f"prompt '{name}' is not in the pack's prompts/ or the engine's")
    return file.read_text(encoding="utf-8")


def _self_checks(cfg: Config, step: Step, worktree: Path) -> str:
    """The build prompts' `{self_checks}`: the step's `agent_check` gates for the implementer to run, or today's
    "run none" sentence when it has none."""
    gates = agent_checks(cfg, step.gates, worktree)
    if not gates:
        return SELF_CHECKS_NONE
    return SELF_CHECKS.format(commands="\n".join(gate.run.strip() for gate in gates))


def step_values(cfg: Config, step: Step, ctx: Ctx, extra: dict) -> dict[str, str]:
    """Placeholder values for one step: the run's context, the step's paths, then `extra`.

    The paths are absolute and inside the run's agent workspace (`workspace.py`), the copies the runner
    refreshes before every call: the agent works in another directory and may write nowhere else."""
    values = dict(ctx.values)
    values["step_id"] = step.id
    run = ctx.run
    if run is not None:
        values["run"] = run.id
        agent_dir = run.agent_dir
    else:
        agent_dir = workspaces_root(ctx.repo) / values.get("run", "run")
    values["run_dir"] = str(agent_dir)
    values["progress"] = str(agent_dir / "progress.md")
    values["handoff"] = str(agent_dir / "handoff.md")
    values["questions"] = str(agent_dir / "questions.md")
    values["run_facts"] = _run_facts(run)
    values["code_map"] = _code_map(run)
    values["graph_cmd"] = graph_lane.graph_cmd(run) if cfg.graph.enabled else ""
    worktree = Path(run.state.get("worktree") or ctx.repo) if run is not None else ctx.repo
    values["self_checks"] = _self_checks(cfg, step, worktree)
    values["parallel_candidates"] = _parallel_candidates(cfg, ctx, worktree)
    values.update({name: str(value) for name, value in extra.items()})
    return values


def _parallel_candidates(cfg: Config, ctx: Ctx, worktree: Path) -> str:
    """The note on ungrouped plan tasks that could share a `**Parallel group:**`, for the plan's doubt review. `""`
    with waves off (`parallel.max_subagents` of 1), when the run has no plan file yet or the file can't be read."""
    if cfg.parallel.max_subagents <= 1:
        return ""
    rel = ctx.values.get("plan") or ctx.values.get("plan_target") or ""
    if not rel:
        return ""
    try:
        tasks = sources.parse_plan(worktree / rel)
    except (OSError, UnicodeDecodeError):
        return ""
    return waves.candidates_text(waves.candidates(tasks, cfg.parallel.serial_paths))


def _run_facts(run: Run | None) -> str:
    """What earlier resolver sessions of the run found, as a section of the prompt; "" when there is nothing."""
    facts = [str(f.get("text")) for f in (run.state.get("facts") or []) if f.get("text")] if run is not None else []
    if not facts:
        return ""
    lines = "\n".join(f"- {fact}" for fact in facts)
    return ("## What this run already found\n\nEarlier sessions of this run established these. Check one before "
            f"relying on it; do not diagnose it again.\n\n{lines}")


def _code_map(run: Run | None) -> str:
    """The code earlier sessions of the run mapped, as a section of the prompt; "" when there is nothing."""
    notes = [str(c.get("text")) for c in (run.state.get("code_map") or []) if c.get("text")] if run is not None else []
    if not notes:
        return ""
    return "## Code this run has mapped\n\n" + CODE_MAP_LEAD + "\n\n" + "\n".join(f"- {note}" for note in notes)


def lessons(cfg: Config, repo: Path, phase: str | None, today: date) -> lessons_mod.Selection:
    """The lessons a step of `phase` carries (engine lessons, then the pack's from the main checkout holding
    `repo`). With `memory.lessons_max_tokens` at 0 nothing is read."""
    if cfg.memory.lessons_max_tokens <= 0:
        return lessons_mod.select([], phase, today, 0)
    return lessons_mod.select(lessons_mod.load(repo), phase, today, cfg.memory.lessons_max_tokens)


def refine_values(ctx: Ctx, rec: dict) -> dict[str, str]:
    refine = (ctx.run.state.get("refine") if ctx.run is not None else None) or {}
    return {
        "refine_round": str(refine.get("round", "")),
        "refine_note": str(refine.get("note", "")),
        "previous_summary": str(rec.get("result") or "(no summary recorded)"),
        "refine_artifacts": _phase_artifacts(ctx, rec.get("phase")),
    }


def _phase_artifacts(ctx: Ctx, phase: str | None) -> str:
    """The files the phase has changed so far (committed or not), one `- path` line each, without what a phase walked
    behind its approval committed (`speculation.walked_paths`), which is not this phase's to refine."""
    run = ctx.run
    row = (run.state["phases"].get(phase) or {}) if run is not None and phase else {}
    sha = row.get("start_sha")
    if not sha:
        return "(not recorded)"
    worktree = Path(run.state.get("worktree") or ctx.repo)
    try:
        paths = changed_since(worktree, sha)
    except GitError as exc:
        return f"(could not list them: {exc})"
    hidden = set(speculation.walked_paths(run.events.read(), str(phase), worktree))
    return "\n".join(f"- `{path}`" for path in paths if path not in hidden) or "(none yet)"


def read_file_skills(text: str, skills_dir: str, inlined: frozenset[str] = frozenset(),
                      resolve: Callable[[str], str] | None = None) -> str:
    """For agents that cannot load skills by name: point them at the skill file in `skills_dir` instead, or at the
    path `resolve` gives for the name. A skill in `inlined` has its text in the prompt already, so its line stays."""

    def replace(match: re.Match[str]) -> str:
        if match.group(2) in inlined:
            return match.group(0)
        read = "Read" if match.group(1) == "U" else "read"
        path = resolve(match.group(2)) if resolve is not None else f"{skills_dir}/{match.group(2)}/SKILL.md"
        return f"{read} `{path}` and follow it"

    return SKILL_LINE.sub(replace, text)


def skill_path(repo: Path, skills_dir: str) -> Callable[[str], str]:
    """The path a self-contained prompt's skill line names (`build_prompt`): a bundled skill's file in the engine, by
    its absolute path; a repository skill, or a name that resolves to nothing, `<skills_dir>/<name>/SKILL.md`."""

    def resolve(name: str) -> str:
        found = pack.skill_file(repo, skills_dir, name)
        if found is not None and pack.is_bundled(found):
            return str(found)
        return f"{skills_dir}/{name}/SKILL.md"

    return resolve


def _drop_skill_section(body: str, keep: bool = False) -> str:
    """`body` for a step with no skill: the sections headed by the step's skill (`## The `{skill}` skill`) go, or,
    with `keep` (the step has a brief), only their heading is renamed, so no empty `` skill`` is ever shown."""
    kept: list[str] = []
    skipping = False
    for line in body.split("\n"):
        if line.startswith("#"):
            skipping = SKILL_HEADING.match(line) is not None
            if skipping and keep:
                kept.append(line[:len(line) - len(line.lstrip("#"))] + " The brief")
                skipping = False
                continue
        if not skipping:
            kept.append(line)
    return "\n".join(kept).rstrip()


def _inlined_skill(cfg: Config, step: Step, checkout: Path, body: str) -> str | None:
    """The text of the step's skill when its prompt carries it, else None: a step with no configured `brief:` whose
    skill resolves has the skill's text as its brief. Not when the template (`body`) names a skill of the repository
    itself without a `{brief}` slot (a pack's own wording, which tells the agent to load it). A bundled skill is never
    loadable by name, so it is always carried. Whether the step continues a session that has the text is the caller's
    to check: a session's brief holds the skill whatever the task."""
    if not step.skill or step.brief:
        return None
    found = pack.skill_file(checkout, cfg.project.skills_dir, step.skill)
    owned = found is not None and not pack.is_bundled(found) and f"`{step.skill}` skill" in body
    if "{brief}" in body or not owned:
        return skill_text(cfg, checkout, step.skill)
    return None


def _brief_pointer(skill: str | None, files: bool) -> str:
    """What stands at `{brief}` for the text a session's brief holds: the skill named, the `brief:` files, or both."""
    if skill and files:
        return (f"The `{skill}` skill's full text and the step's brief files are in your system prompt: follow them, "
                "do not load them.")
    if skill:
        return f"The `{skill}` skill's full text is in your system prompt: follow it, do not load it."
    return "The step's brief files are in your system prompt: follow them, do not load them."


def build_prompt(cfg: Config, step: Step, ctx: Ctx, rec: dict, extra: dict, mode: Mode,
                 brief: dict | None = None, self_contained: bool = False, card: bool = False, context: str = "") -> str:
    """`_preamble.md` + `_step_head.md` + the step's template (after the refine template in a refine round) +
    `_result.md`.

    The preamble's effort check is always stripped (a pack's own `_preamble.md` copy may still hold it): the
    runner sizes every step before it starts. Placeholders are filled in one pass over the joined text, so
    values that hold braces go in verbatim.

    With `brief` (the session's pin, `build_brief`), the preamble and `_result.md` are in the session's system prompt
    and are left out, and so are the skill and the `brief:` files when the pin says the brief holds them: `{brief}`
    then points there. `step.task_brief` always stays in the prompt.

    With `self_contained` (a call with no skills listing: `Executor._self_contained`), a line that tells the agent to
    use a skill by name points at its file instead, as `skill_loading: read_file` does: the step template's and the
    overlay's lines, before placeholders are filled. The step's own carried skill keeps its line.

    With `card` (a wave member's card: its parent session reports the result for it), `_result.md` is left out and the
    rest is built as for a fresh session with no brief pin.

    `context` is the step's context pack (`graph_lane`), at `{context}` in the step head; empty, its slot goes whole.
    """
    values = step_values(cfg, step, ctx, {})
    preamble = EFFORT_BLOCK.sub("", template(cfg, PREAMBLE))
    values["lessons"] = lessons(cfg, ctx.repo, extra.get("phase"), date.today()).text.rstrip("\n")
    values["context"] = context.rstrip("\n")
    # A doubt reviewer judges the artifact on its own: no code map and no handoff, the author's account of the work.
    # The flag and role are tested first, so every other step's prompt is built exactly as before.
    doubter = (step.blocks_on_findings and step.role == "review" and extra.get("phase") is not None
               and doubt.is_doubt_reviewer(cfg, str(extra["phase"]), step, str(ctx.values.get("lane") or "")))
    if doubter:
        values["code_map"] = ""  # before the slot is dropped, so it goes whole
    preamble = PREAMBLE_SLOT.sub("", preamble)
    step_head = template(cfg, STEP_HEAD)
    step_head = EMPTY_SLOT.sub(lambda m: "" if not values[m.group(1)] else m.group(0), step_head)
    body = template(cfg, step.prompt or DEFAULT_TEMPLATE).strip()
    # The first prompt of a session carries the skill (`_inlined_skill`), a continuation not: its session has the text.
    inlined = None if step.continuation else _inlined_skill(cfg, step, ctx.repo, body)
    in_system = inlined is not None and bool(brief and brief.get("skill"))  # the session's brief holds the skill
    files_in_system = bool(brief and brief.get("files") and step.brief)  # ... or its `brief:` files
    skill_brief = None if in_system else inlined
    files = list(dict.fromkeys([*([] if files_in_system else step.brief), *step.task_brief]))
    briefs = [skill_brief] if skill_brief is not None else []
    briefs.extend((ctx.repo / name).read_text(encoding="utf-8") for name in files)
    pointer = (_brief_pointer(step.skill if in_system else None, files_in_system)
               if in_system or files_in_system else "")
    if "{brief}" not in body:
        if skill_brief is not None:
            body = f"{body}\n\n{SKILL_BLOCK}"
        elif in_system:
            body = f"{body}\n\n{SKILL_POINTER_BLOCK}"
    if not step.skill:  # no skill to name in a `## The `{skill}` skill` heading
        body = _drop_skill_section(body, keep=bool(briefs or pointer))
    elif step.continuation and not briefs and not pointer:  # the session holds the skill's text: no empty section
        body = _drop_skill_section(body)
    if step.skill and f"`{step.skill}` skill" not in body:
        if skill_brief is not None:
            line = f"Use the `{step.skill}` skill: its full text is in this prompt, so do not load it."
        elif in_system:
            line = f"Use the `{step.skill}` skill: its full text is in your system prompt, so do not load it."
        else:
            line = f"Use the `{step.skill}` skill."
        body = f"{line}\n\n{body}"
    extra_skills = overlays.skill_lines(cfg, ctx, str(rec.get("role") or step.role or DEFAULT_ROLE), body,
                                        security=bool(extra.get(overlays.SECURITY_EXTRA)))
    if extra_skills:
        body = f"{body}\n\n{extra_skills}"
    if extra.get("gate_evidence") and "{gate_evidence}" not in body:  # a `gates_first` template that has no slot
        body = f"{body}\n\n{{gate_evidence}}"
    if extra.get("features") and "{features}" not in body:  # a pack's own verify prompt that has no slot for it
        body = f"{body}\n\n{{features}}"
    if extra.get("read_only_note") and "{read_only_note}" not in body:  # a template that has no slot for it
        body = f"{body}\n\n{{read_only_note}}"
    values["brief"] = "\n\n".join([pointer, *briefs] if pointer else briefs)
    values["skill"] = step.skill or ""
    values["base_ref"] = ctx.base_ref
    values["earlier_findings"] = ""
    values["gate_evidence"] = ""
    values["features"] = ""
    values["read_only_note"] = ""
    # The result file and the events are read only when the template asks for it.
    values["verification"] = (verification.render_prompt(*verification.read_story(ctx.run),
                                                         verification.stale_sha(ctx.run.events.read()))
                              if ctx.run is not None and "{verification}" in body else "")
    if ctx.run is not None and ctx.run.handoff_path().exists() and not doubter:
        body = f"{HANDOFF_LINE}\n\n{body}"
    if mode == "refine":
        refine = template(cfg, cfg.phase_approval.get("refine_prompt") or DEFAULT_REFINE).strip()
        body = f"{refine}\n\nThe step as it was first given:\n\n{body}"
    if mode == "refine" or (ctx.run is not None and ctx.run.state.get("refine")):  # a step can first run in a refine round
        values.update(refine_values(ctx, rec))
    values["in_brief"] = ""  # reserved (`config.PROMPT_PLACEHOLDERS`): always empty for now
    values.update({name: str(value) for name, value in extra.items()})
    if brief:
        parts: tuple[str, ...] = (step_head, body)
    elif card:
        parts = (preamble, step_head, body)
    else:
        parts = (preamble, step_head, body, template(cfg, RESULT))
    text = "\n\n".join(part.strip() for part in parts)
    agent = cfg.agents.get(rec.get("agent") or cfg.defaults.agent)
    if self_contained or (agent is not None and agent.skill_loading == "read_file"):
        carried = (skill_brief is not None or in_system) and step.skill
        if self_contained and step.skill and not carried:  # its `SKILL.md` as a `brief:` file carries it too
            own = PurePosixPath(cfg.project.skills_dir, step.skill, "SKILL.md")
            carried = any(PurePosixPath(name) == own for name in (*step.brief, *step.task_brief)) and step.skill
        text = read_file_skills(text, cfg.project.skills_dir, frozenset({step.skill}) if carried else frozenset(),
                                 resolve=skill_path(ctx.repo, cfg.project.skills_dir) if self_contained else None)
    return fmt(text, values) + "\n"


# --------------------------------------------------------------------------- the run brief


def build_brief(cfg: Config, run: Run, phase_name: str, step: Step, role: str, body: str,
                values: dict[str, str]) -> tuple[str, dict] | str:
    """The run brief of a fresh session of `step` (`brief.py`): `(text, pin)`, or why it has none.

    Everything taken from the repository is read in the main checkout at the run's fork commit (`state.base_sha`),
    through `gitops.read_blob`, never from a working tree: the rules (`project.agent_rules`), a pack override of
    `_preamble.md` or `_result.md` (`.agentflow/prompts/<name>`), the repository's skill and the step's `brief:` files.
    The engine's prompts and bundled skills come from the engine's files. `body` (the step's template) decides only
    whether the skill is carried (`_inlined_skill`), and `values` fill only `config.BRIEF_PLACEHOLDERS`, so two steps of
    a phase and role get the same brief. The pin is `{path, sha256, rules, skill, files, phase, role}`, plus
    `rules_fallback` (why) when the rules are not carried and Claude loads its own memory files."""
    try:
        return _assemble_brief(cfg, run, phase_name, step, role, body, values)
    except (OSError, ValueError, UnicodeError) as exc:
        return f"the brief could not be built: {exc}"[:BRIEF_REASON_MAX]


def _assemble_brief(cfg: Config, run: Run, phase_name: str, step: Step, role: str, body: str,
                 values: dict[str, str]) -> tuple[str, dict] | str:
    checkout = pack.checkout_root(run.repo)
    raw = run.state.get("base_sha")
    base = raw if isinstance(raw, str) and FULL_SHA.fullmatch(raw) else None
    listing: list[list[str] | None] = []

    def tree() -> list[str] | None:  # the proven listing at `base`, read at most once
        if not listing:
            listing.append(gitops.verified_tree_paths(checkout, base) if base else None)
        return listing[0]

    partials: dict[str, str] = {}
    for name in (PREAMBLE, RESULT):
        raw_text = _brief_partial(cfg, checkout, base, name)
        if raw_text is None:
            return "prompt override not at base_sha"
        partials[name], outside = brief_partial(name, raw_text)  # the same reading `validate` warns from
        if outside:
            return f"prompt override holds {{{outside[0]}}}"
    preamble, result = partials[PREAMBLE], partials[RESULT]
    fill = {name: str(values[name]) for name in BRIEF_PLACEHOLDERS if name in values}

    rules, carries = brief_mod.read_rules(checkout, base, cfg.project.agent_rules)
    docs: list[brief_mod.Doc] = []
    skill_in = files_in = False
    if step.skill and _inlined_skill(cfg, step, checkout, body) is not None:
        owned = _repo_skill(cfg, checkout, base, step.skill, tree)
        found = (brief_mod.read_skill(checkout, base, cfg.project.skills_dir, step.skill, owned)
                 if owned is not None else None)
        if found is not None:  # else the skill stays in the prompt, as without a brief
            docs.append(found)
            skill_in = True
    if step.brief:
        found_files = brief_mod.read_brief_files(checkout, base, step.brief)
        if found_files is not None:  # else they stay in the prompt
            docs.extend(found_files)
            files_in = True
    text = brief_mod.render(rules=rules, base_sha=base or "", preamble=fmt(preamble, fill), skill=docs,
                            result=fmt(result, fill))
    if len(text) > brief_mod.BRIEF_MAX_CHARS:
        return f"brief over {brief_mod.BRIEF_MAX_CHARS} chars"
    pin: dict = {"path": str(run.dir / BRIEF_DIR / brief_mod.file_name(phase_name, role, text)),
                 "sha256": brief_mod.digest(text), "rules": carries, "skill": skill_in, "files": files_in,
                 "phase": phase_name, "role": role}
    if not carries:
        pin["rules_fallback"] = _rules_fallback(cfg, base, tree)
    return text, pin


def _brief_partial(cfg: Config, checkout: Path, base: str | None, name: str) -> str | None:
    """`_preamble.md` or `_result.md` for a brief: the pack's override as the fork commit holds it (None when it holds
    none it can read), else the engine's own. A live pack prompt is never read."""
    own = Path(cfg.path).parent / "prompts" / name
    if pack.prompt_path(Path(cfg.path), name) == own:
        data = gitops.read_blob(checkout, base, f".agentflow/prompts/{name}", brief_mod.BRIEF_FILE_MAX_BYTES) \
            if base else None
        return None if data is None else data.decode("utf-8").replace("\r\n", "\n")
    return (pack.ENGINE_PROMPTS / name).read_text(encoding="utf-8")


def _repo_skill(cfg: Config, checkout: Path, base: str | None, name: str, tree) -> bool | None:
    """Whether skill `name` is the repository's own, from the fork commit's proven tree (None when that can't be
    proven: the skill then stays in the prompt). With no fork commit the brief carries no repository skill, so a
    skill the checkout has that the engine does not bundle reads as the repository's (and is left out)."""
    if base is None:
        found = pack.skill_file(checkout, cfg.project.skills_dir, name)
        return found is not None and not pack.is_bundled(found)
    listed = tree()
    if listed is None:
        return None
    return "/".join((*PurePosixPath(cfg.project.skills_dir).parts, name, "SKILL.md")) in listed


def _rules_fallback(cfg: Config, base: str | None, tree) -> str:
    """Why `read_rules` did not carry the rules, as far as the runner can tell without reading them again."""
    if base is None:
        return "no base_sha"
    if not cfg.project.agent_rules:
        return "project.agent_rules is empty"
    if tree() is None:
        return "the tree at base_sha could not be proven"
    return "a memory file the brief cannot carry, or a rules file that cannot be read at base_sha"
