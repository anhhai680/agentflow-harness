"""Part of `config_validate`: the checks of conditions, steps and the project, paths, work-source, skills and agent sections."""
from __future__ import annotations

import math
import os
import posixpath
import re
import subprocess
from pathlib import Path, PurePosixPath
from typing import Any

from agentflow import backlog_file, finished, gitops, module_queue, pack, pack_fix, work_source
from agentflow.conditions import BUILTIN_CONDITIONS
from agentflow.config import (
    AGENT_RULE_MAX_BYTES, BACKLOG_POLICY_KEYS, BRIEF_FILES, BUILTIN_CHECKS, CACHE_TTLS, CLAIM_REFS,
    CLAIM_STALE_H_MAX, CLAIM_STEP_ID, DEFAULT_AGENT_RULES, DEFAULT_BACKLOG_FILE, DOC_CHECK_NAMES, EXPECT_VALUES,
    GATE_TIERS, GOVERNOR_STEP_ID, ON_FAIL_VALUES, ON_UNKNOWN_VALUES, PERMISSION_FLAGS, PERMISSION_MODES,
    PROMPT_PLACEHOLDERS, READ_ONLY_FLAGS, REMOVED_DEFAULTS, REQUIRED_DOCS, ROUTE_STEP_ID, RUNNER_FLAGS,
    SIZER_STEP_ID, SKILLS_MAP_KEYS, STEP_TYPES, Step, WORK_SOURCE_KINDS, _ENV_PATTERN, _PLACEHOLDER,
    _engine_cap_roles, _is_int, _join, brief_files, brief_partial, memory_blockers, rules_path_problem,
)
from agentflow.config_validate_rules import _all_step_ids, _bad_source_path, _condition_names, _find_cycle


class _StepChecks:
    # ---- conditions

    def condition(self, value: Any, path: str, named: bool = False) -> None:
        """Check a condition reference: a defined name, or an inline check/all/any/not."""
        if isinstance(value, str):
            if value not in self.cfg.conditions and value not in BUILTIN_CONDITIONS:
                self.error(path, f"undefined condition '{value}'")
            return
        if not isinstance(value, dict):
            self.error(path, "a condition is a name or a mapping with check, all, any or not")
            return
        if "check" in value:
            if value["check"] not in BUILTIN_CHECKS:
                self.error(_join(path, "check"), f"unknown check '{value['check']}'")
            if value["check"] == "modules_done" and "from" in value:
                self.error(_join(path, "from"), "modules_done reads work_source")
        elif "all" in value or "any" in value:
            key = "all" if "all" in value else "any"
            members = value[key]
            if not isinstance(members, list) or not members:
                self.error(_join(path, key), f"`{key}` needs a non-empty list of conditions")
            else:
                for i, member in enumerate(members):
                    self.condition(member, f"{path}.{key}[{i}]")
        elif "not" in value:
            self.condition(value["not"], _join(path, "not"))
        else:
            self.error(path, "a condition needs one of check, all, any or not")
        if named and "on_unknown" in value and value["on_unknown"] not in ON_UNKNOWN_VALUES:
            self.error(_join(path, "on_unknown"), "on_unknown must be ask_human, agent, true or false")

    def conditions(self) -> None:
        for name, value in self.cfg.conditions.items():
            self.condition(value, f"conditions.{name}", named=True)
        graph = {name: sorted(_condition_names(value)) for name, value in self.cfg.conditions.items()}
        reported: set[str] = set()
        for name in graph:
            cycle = _find_cycle(graph, name)
            if cycle and cycle[0] not in reported:
                reported.update(cycle)
                self.error(f"conditions.{cycle[0]}", f"condition cycle: {' -> '.join(cycle)}")

    # ---- steps

    def skill(self, skill: Any, path: str) -> None:
        if not isinstance(skill, str):
            self.error(path, "skill must be a name")
        elif skill in self.cfg.guardrails.user_only_skills:
            self.error(path, f"'{skill}' is a user-only skill: only the human runs it")
        elif pack.SKILL_NAME.fullmatch(skill) is None or skill in (".", ".."):
            self.error(path, f"'{skill}' is not a skill name: a skill is a directory name, not a path")
        elif pack.skill_file(self.repo, self.cfg.project.skills_dir, skill) is None:
            self.error(path, f"skill '{skill}' has no {self.cfg.project.skills_dir}/{skill}/SKILL.md "
                             "and no bundled skill of that name")

    def prompt(self, prompt: Any, path: str) -> None:
        if not isinstance(prompt, str) or pack.prompt_path(self.cfg.path, prompt) is None:
            self.error(path, f"prompt template '{prompt}' is not in the pack's prompts/ or the engine's")

    def steps(self, steps: list[Step]) -> None:
        """Validate one step list (a phase) and everything nested in it."""
        self.unique_ids(steps, set())
        ids = _all_step_ids(steps)
        self._walk(steps, ids)

    def unique_ids(self, steps: list[Step], seen: set[str]) -> None:
        """Step ids are unique across the whole phase: nested `steps:` and `review` included."""
        for step in steps:
            if step.id in seen:
                self.error(_join(step.path, "id"), f"duplicate step id '{step.id}'")
            elif SIZER_STEP_ID.fullmatch(step.id):
                self.error(_join(step.path, "id"), f"step id '{step.id}' is reserved: the runner's effort sizers "
                                                   "use `size` and `size-<n>`")
            elif step.id == ROUTE_STEP_ID:
                self.error(_join(step.path, "id"), f"step id '{step.id}' is reserved: the runner's triage of a run "
                                                   f"uses `<phase>/{ROUTE_STEP_ID}`")
            elif step.id == GOVERNOR_STEP_ID:
                self.error(_join(step.path, "id"), f"step id '{step.id}' is reserved: the runner's usage governor "
                                                   f"uses `<phase>/{GOVERNOR_STEP_ID}`")
            elif step.id == CLAIM_STEP_ID:
                self.error(_join(step.path, "id"), f"step id '{step.id}' is reserved: the stop of a lost backlog "
                                                   f"claim uses `<phase>/{CLAIM_STEP_ID}`")
            seen.add(step.id)
            if step.review is not None:
                self.unique_ids([step.review], seen)
            self.unique_ids(step.steps, seen)

    def _walk(self, steps: list[Step], phase_ids: set[str]) -> None:
        for step in steps:
            self.step(step, phase_ids)

    def templates(self) -> None:
        """Every `{placeholder}` in every prompt template must be a known key."""
        for file in pack.prompt_files(self.cfg.path).values():
            try:
                text = file.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                self.error(pack.prompt_label(self.cfg.path, file), "is not UTF-8 text")
                continue
            label = pack.prompt_label(self.cfg.path, file)
            names = list(dict.fromkeys(_PLACEHOLDER.findall(text)))
            for name in names:
                if name not in PROMPT_PLACEHOLDERS:
                    self.error(label, f"unknown placeholder '{{{name}}}'")
            brief_file = label in {f"prompts/{name}" for name in BRIEF_FILES}
            outside = brief_partial(file.name, text)[1] if brief_file else []
            if outside and self.cfg.context.run_brief:
                shown = ", ".join(f"{{{name}}}" for name in outside)
                self.add("warning", label, f"holds {shown}, which a run's brief cannot fill: sessions of this pack "
                                           "get no brief (the whole prompt is sent every time). Move step-specific "
                                           "lines into the step's own template, or set context.run_brief: false")

    def brief_overrides(self) -> None:
        """While `context.run_brief` is on, a pack override of `_preamble.md` or `_result.md` must be committed: a
        run's brief reads it from the run's fork commit (`lanes.build_brief`), and gives no brief while that commit
        has none it can read."""
        if not self.cfg.context.run_brief:
            return
        own = [name for name in BRIEF_FILES
               if pack.prompt_path(self.cfg.path, name) == self.cfg.path.parent / "prompts" / name]
        if not own:
            return
        root = pack.checkout_root(self.repo)
        head = gitops.commit_at(root, "HEAD")
        if head is None:
            return
        for name in own:
            if gitops.read_blob(root, head, f".agentflow/prompts/{name}", AGENT_RULE_MAX_BYTES) is None:
                self.add("warning", f"prompts/{name}", "is not committed at HEAD (or can't be read there): run "
                         "sessions get no brief until it is committed (the brief reads it from the run's fork commit)")

    def prompt_drift(self) -> None:
        """The pack's prompt overrides that hold text the engine retired, or copy an engine prompt unchanged."""
        for issue in pack_fix.findings(self.cfg.path).issues:
            if issue not in self.issues:
                self.issues.append(issue)

    def brief(self, files: list[str], prompt: str | None, path: str, skill: Any = None) -> None:
        """A brief goes in the prompt at `{brief}`: a missing file, a `{brief}` with no file, or a file with no
        `{brief}` would each lose it silently. A step with no `brief:` whose skill resolves (`pack.skill_file`)
        has the skill's text as its brief, so a `{brief}` is used then."""
        for name in files:
            if not (self.repo / name).is_file():
                self.error(path, f"brief '{name}' is not a file in this repository")
        template = pack.prompt_path(self.cfg.path, prompt) if prompt else None
        if template is None:
            if files:
                self.error(path, "a brief needs a prompt template with a {brief} placeholder")
            return
        used = "{brief}" in template.read_text(encoding="utf-8")
        label = pack.prompt_label(self.cfg.path, template)
        if used and not files:
            if pack.skill_file(self.repo, self.cfg.project.skills_dir, skill) is None:
                self.error(path, f"{label} has a {{brief}} placeholder, so this step must name the file")
        elif files and not used:
            self.error(path, f"{label} has no {{brief}} placeholder, so this brief would never be sent")

    def step(self, step: Step, phase_ids: set[str]) -> None:
        p = step.path
        self.brief(step.brief, step.prompt, _join(p, "brief"), step.skill)
        for name in step.task_briefs.values():
            if not (self.repo / name).is_file():
                self.error(_join(p, "task_briefs"), f"brief '{name}' is not a file in this repository")
        if step.type not in STEP_TYPES:
            self.error(_join(p, "type"), f"unknown step type '{step.type}'")
        if step.skill is not None:
            self.skill(step.skill, _join(p, "skill"))
        elif step.type == "agent" and step.tdd:
            self.error(p, "an agent step maps to one skill: name it, or set `tdd: false` for a step no skill owns")
        if step.prompt is not None:
            self.prompt(step.prompt, _join(p, "prompt"))
        if step.role is not None and step.role not in self.roles:
            self.error(_join(p, "role"), f"role '{step.role}' is in no agent's models map")
        for key in ("when", "unless"):
            value = getattr(step, key)
            if value is not None:
                self.condition(value, _join(p, key))
        if step.repeat is not None:
            self.repeat(step.repeat, _join(p, "repeat"))
        for i, branch in enumerate(step.next or []):
            self.branch(branch, f"{p}.next[{i}]", phase_ids)
        if step.gates is not None:
            self.gates(step.gates, _join(p, "gates"))
        for name in step.checks:
            if name not in DOC_CHECK_NAMES:
                self.error(_join(p, "checks"), f"'{name}' is not a doc check ({', '.join(DOC_CHECK_NAMES)})")
        if step.checks:
            for key in ("idea", "decisions"):
                if not self.cfg.project.docs.get(key):
                    self.error(_join(p, "checks"), f"doc checks read project.docs.{key}, which this pack does not set")
        if step.expect is not None and step.expect not in EXPECT_VALUES:
            self.error(_join(p, "expect"), f"expect must be one of {', '.join(EXPECT_VALUES)}")
        if step.on_fail is not None and step.on_fail not in ON_FAIL_VALUES:
            self.error(_join(p, "on_fail"), f"on_fail must be one of {', '.join(ON_FAIL_VALUES)}")
        if step.gates_first and (step.type != "agent" or not step.gates):
            self.error(_join(p, "gates_first"), "gates_first needs an agent step with `gates`")
        if not isinstance(step.gate_tier, str) or step.gate_tier not in GATE_TIERS:
            self.error(_join(p, "gate_tier"), f"gate_tier must be one of {', '.join(GATE_TIERS)}")
        elif step.gate_tier == "affected" and not step.gates:
            self.error(_join(p, "gate_tier"), "gate_tier: affected needs a step with `gates`")
        if step.max_turns is not None and (not isinstance(step.max_turns, int) or isinstance(step.max_turns, bool)
                                           or step.max_turns < 1):
            self.error(_join(p, "max_turns"), "max_turns must be a whole number of turns, 1 or more")
        if step.commit not in (True, False, "per_task"):
            self.error(_join(p, "commit"), "commit must be true, false or per_task")
        for lane in step.lanes:
            if lane not in self.cfg.lanes:
                self.error(_join(p, "lanes"), f"lane '{lane}' is not in `lanes`")
        if step.type == "group" and not step.steps:
            self.error(_join(p, "steps"), "a group needs at least one step")
        if step.type == "checkpoint":
            for label in (step.id, step.name):
                if isinstance(label, str) and label.endswith("_approved"):
                    self.error(p, f"'{label}' looks like a phase approval; a phase approval cannot be configured")
        if step.small_plan is not None:
            self.small_plan(step.small_plan, _join(p, "small_plan"))
        if step.batch is not None:
            self.batch(step.batch, _join(p, "batch"), step)
        if step.review is not None:
            self.step(step.review, phase_ids)
        if step.type == "ci" and step.fix is None:
            self.error(_join(p, "fix"), "a ci step needs `fix`, the session that fixes a failed check")
        if step.fix is not None:
            if step.type != "ci":
                self.error(_join(p, "fix"), "only a ci step has `fix`")
            self.step(step.fix, phase_ids)
        if step.sync is not None:
            if step.type != "finish":
                self.error(_join(p, "sync"), "only a finish step has `sync`")
            self.step(step.sync, phase_ids)
        if step.human_paths and step.type == "finish":
            self.error(_join(p, "human_paths"), "`human_paths` belongs on the `sync` session, not on `finish`")
        self._walk(step.steps, phase_ids)

    def repeat(self, repeat: Any, path: str) -> None:
        if not isinstance(repeat, dict):
            self.error(path, "repeat must be a mapping with until and max_rounds")
            return
        rounds = repeat.get("max_rounds")
        if not isinstance(rounds, int) or isinstance(rounds, bool) or rounds < 1:
            self.error(_join(path, "max_rounds"), "repeat needs max_rounds, a whole number of at least 1")
        if "until" not in repeat:
            self.error(_join(path, "until"), "repeat needs `until`, a condition")
        else:
            self.condition(repeat["until"], _join(path, "until"))

    def branch(self, branch: Any, path: str, phase_ids: set[str]) -> None:
        if not isinstance(branch, dict):
            self.error(path, "a branch is a mapping with when and goto")
            return
        if "when" in branch:
            self.condition(branch["when"], _join(path, "when"))
        goto = branch.get("goto")
        if goto not in phase_ids:
            self.error(_join(path, "goto"), f"goto '{goto}' is not a step of this phase")

    def gates(self, gates: Any, path: str) -> None:
        names = [gates] if isinstance(gates, str) else gates
        if not isinstance(names, list):
            self.error(path, "gates is a gate-set name or a list of gate names")
            return
        for name in names:
            if name not in self.cfg.gates and name not in self.cfg.gate_sets:
                self.error(path, f"'{name}' is neither a gate nor a gate set")

    def small_plan(self, small: Any, path: str) -> None:
        if not isinstance(small, dict):
            self.error(path, "small_plan must be a mapping")
            return
        if "when" in small:
            self.condition(small["when"], _join(path, "when"))
        if "skill" in small:
            self.skill(small["skill"], _join(path, "skill"))
        if "prompt" in small:
            self.prompt(small["prompt"], _join(path, "prompt"))
            self.brief(brief_files(small.get("brief"), _join(path, "brief")), small["prompt"], _join(path, "brief"),
                       small.get("skill"))

    def batch(self, batch: Any, path: str, step: Step) -> None:
        if not isinstance(batch, dict):
            self.error(path, "batch must be a mapping")
            return
        if step.foreach != "plan_task":
            self.error(path, "only a `foreach: plan_task` step has `batch`")
        for key, low in (("max_tasks", 2), ("max_files", 0)):
            value = batch.get(key)
            if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < low):
                self.error(_join(path, key), f"{key} must be a whole number of at least {low}")
        if "prompt" in batch:
            self.prompt(batch["prompt"], _join(path, "prompt"))

    # ---- sections

    def project(self) -> None:
        docs = self.cfg.project.docs
        for key in REQUIRED_DOCS:
            if not isinstance(docs.get(key), str) or not docs[key].strip():
                self.error(f"project.docs.{key}", f"project.docs.{key} is required: the directory of the {key}")
        for key in ("idea", "decisions", "glossary"):
            if key in docs and not isinstance(docs[key], str):
                self.error(f"project.docs.{key}", "must be a path")
        if "capability_map" in docs:
            self.error("project.docs.capability_map", "the module list moved to `work_source: {kind: capability_map, "
                       "path: ...}`; nothing reads project.docs.capability_map")
        spec_file = self.cfg.project.spec_file
        if "{module}" not in spec_file or "/" in spec_file:
            self.error("project.docs.spec_file", "spec_file is a file name holding {module}, such as '{module}.md'")
        else:
            try:
                spec_file.format(module="m")
            except (KeyError, IndexError, ValueError, AttributeError) as exc:
                self.error("project.docs.spec_file", f"spec_file cannot be filled in ({type(exc).__name__}: {exc}): "
                           "{module} is its only placeholder; write a literal brace as {{ or }}")
        try:
            re.compile(self.cfg.project.done_status, re.IGNORECASE)
        except re.error as exc:
            self.error("project.docs.done_status", f"project.docs.done_status is not a valid regex ({exc}): it is "
                       "matched against each line of a spec's header")
        worktrees_dir = self.cfg.project.worktrees_dir
        if worktrees_dir is not None and (posixpath.normpath(worktrees_dir.strip() or ".") == "."
                                          or posixpath.isabs(worktrees_dir)
                                          or ".." in posixpath.normpath(worktrees_dir).split("/")):
            self.error("project.worktrees_dir", "worktrees_dir is a directory inside the repository, relative to its "
                       "root and without '..'; leave it unset to keep worktrees in the state dir")
        skills_dir = self.cfg.project.skills_dir
        if skills_dir in ("", ".") or posixpath.isabs(skills_dir) or ".." in skills_dir.split("/"):
            self.error("project.skills_dir", "skills_dir is a directory inside the repository holding "
                       "<skill>/SKILL.md, relative to its root and without '..'")
        self.agent_rules()

    def agent_rules(self) -> None:
        """`project.agent_rules`: a list of repository paths; while `context.run_brief` is on, a warning for each
        reason the brief could not carry the rules at `HEAD` of the main checkout."""
        raw = self.cfg.raw.get("project", {}).get("agent_rules")
        if raw is None:
            raw = list(DEFAULT_AGENT_RULES)
        if not isinstance(raw, list):
            self.error("project.agent_rules", "agent_rules is a list of file paths relative to the repository root")
            return
        refused = False
        for i, entry in enumerate(raw):
            problem = rules_path_problem(entry)
            if problem:
                refused = True
                self.error("project.agent_rules", f"entry {i} {problem}: it is a path inside the repository, read "
                           "from the run's fork commit")
        if refused or not self.cfg.context.run_brief:
            return
        root = pack.checkout_root(self.repo)
        head = gitops.commit_at(root, "HEAD")
        if head is None:
            return
        tail = "run sessions will let Claude load its own memory files instead"
        # The bounded, proven listing the brief uses: a crafted tree can name billions of paths from a few KB.
        tree = gitops.verified_tree_paths(root, head)
        if tree is None:
            self.add("warning", "project.agent_rules",
                     f"could not list the tree at HEAD within limits (or verification failed): {tail}")
            return
        rules = [PurePosixPath(entry).as_posix() for entry in raw]
        for rule in rules:
            if rule != DEFAULT_AGENT_RULES[0] and rule not in tree:  # left out; the brief carries the rest
                self.add("warning", "project.agent_rules", f"{rule} is not committed at HEAD: the brief leaves it out")
        listed = set(tree)
        texts: dict[str, str | None] = {}

        # The same reads as `brief.read_rules`, through the same hardened reader and cap: a symlink is followed once
        # inside the repository, so its target's text is what the import check below sees.
        def read(rule: str) -> str | None:
            if rule not in listed:
                return None
            if rule not in texts:
                data = gitops.read_blob(root, head, rule, AGENT_RULE_MAX_BYTES)
                texts[rule] = None if data is None else data.decode("utf-8", errors="replace")
            return texts[rule]

        for rule in dict.fromkeys(rules):
            if rule in listed and read(rule) is None:
                self.add("warning", "project.agent_rules", f"{rule} is not a regular file of at most "
                         f"{AGENT_RULE_MAX_BYTES} bytes at HEAD (nor a symlink to one inside the repository and "
                         f"outside .agentflow), or its object failed verification: {tail}")
        for reason in memory_blockers(tree, read, rules):
            self.add("warning", "project.agent_rules", f"{reason}: {tail}")

    def paths(self) -> None:
        """`paths.state_dir`: a path; a state dir inside the checkout that git doesn't ignore is a warning, since
        every run would then show up in `git status` and could be committed."""
        block = self.cfg.raw.get("paths")
        if block is None:
            return
        if not isinstance(block, dict):
            self.error("paths", "must be a mapping")
            return
        value = block.get("state_dir")
        if value is None:
            return
        if not isinstance(value, str) or not value.strip():
            self.error("paths.state_dir", "state_dir must be a path")
            return
        root = pack.checkout_root(self.repo)
        target = pack.resolve_state_dir(value, root)
        if not target.is_relative_to(root):
            return
        relative = target.relative_to(root).as_posix()
        try:
            ignored = subprocess.run(["git", "check-ignore", "-q", f"{relative}/"], cwd=root, capture_output=True)
        except OSError:  # no git to ask: cannot tell whether it is ignored, so say nothing
            return
        if ignored.returncode != 0:
            self.add("warning", "paths.state_dir",
                     f"the state dir {relative}/ is inside the repository and git does not ignore it: "
                     "add it to .gitignore, or leave paths.state_dir unset for a state dir outside the repository")

    def work_source(self) -> None:
        """`work_source:`: `capability_map` or `backlog` at a path inside the repository, or `specs`, which takes no
        path and reads `project.docs.specs`. What a `backlog` file holds is `backlog_source`'s."""
        ws = self.cfg.work_source
        if ws is None:
            return
        if ws.kind not in WORK_SOURCE_KINDS:
            self.error("work_source.kind", "the work source kinds are capability_map, specs and backlog")
        if ws.kind == "specs":
            self.specs_source()
            return
        path = ws.path.strip()
        if _bad_source_path(path):
            self.error("work_source.path", "path is a file inside the repository, relative to its root and without '..'")

    def specs_source(self) -> None:
        """A `specs` work source whose Backlog would be empty without a word: a `path` it never reads, a specs
        directory it cannot list, or no lane to run its modules in."""
        if self.cfg.work_source is not None and self.cfg.work_source.path.strip():
            self.error("work_source.path", "specs reads project.docs.specs; remove path")
        specs = self.cfg.project.docs.get("specs")
        if isinstance(specs, str) and specs.strip():
            target = Path(self.repo) / specs
            try:
                inside = target.resolve().is_relative_to(Path(self.repo).resolve())
            except (OSError, RuntimeError):  # a symlink loop on the way (RuntimeError on Python 3.12)
                inside = False
            if posixpath.isabs(specs) or ".." in posixpath.normpath(specs).split("/"):
                self.error("project.docs.specs", "a specs work source lists project.docs.specs: a directory inside "
                           "the repository, relative to its root and without '..'")
            elif target.is_symlink() or not inside:
                self.error("project.docs.specs", "a specs work source does not list a symlinked directory or one "
                           "outside the repository")
            elif target.exists() and not target.is_dir():
                self.error("project.docs.specs", "a specs work source lists project.docs.specs, which is not a "
                           "directory")
        block = self.cfg.dashboard.get("backlog")
        if not (isinstance(block, dict) and block.get("module_lane")):
            self.add("warning", "dashboard.backlog.module_lane",
                     "a specs work source lists modules only for the module_lane")

    def backlog_source(self) -> None:
        """A `backlog` work source: what `backlog_file.read` says about the file, then each item against the pack and
        the repository. An issue's path is the file's name and the problem's `where` (`backlog.yml items[1].lane`)."""
        ws = self.cfg.work_source
        if ws is None or ws.kind != "backlog":
            return
        repo = Path(self.repo)
        name = ws.path.strip() or DEFAULT_BACKLOG_FILE

        def at(where: str) -> str:
            if where == backlog_file.FILE:
                return name
            if where == "work_source.path":  # not the file's own: a path that leaves the repository
                return where
            return f"{name} {where}"

        found, problems = work_source.indexed(self.cfg, repo)
        for problem in problems:
            # `work_source` already reports a path that is absolute or has `..`; a symlink that leaves the repository is new
            if problem.where != "work_source.path" or not _bad_source_path(ws.path.strip()):
                self.add(problem.level, at(problem.where), problem.message)
        module_lane = module_queue.module_lane(self.cfg)
        if module_lane is None:
            self.add("warning", "dashboard.backlog.module_lane",
                     "a backlog work source starts items only in the module_lane")
        lanes = self.cfg.lanes
        by_id = {item.id: item for _, item in found}
        first_issue: dict[int, int] = {}
        deps = {item.id: list(item.deps) for _, item in found}
        done = None
        for pos, item in found:
            where = f"items[{pos}]"
            if item.lane and item.lane not in lanes:
                self.error(at(f"{where}.lane"), f"{item.lane!r} is not a lane; known: {', '.join(lanes)}")
            elif item.lane and module_lane is not None and item.lane != module_lane:
                self.add("warning", at(f"{where}.lane"), f"runs in {item.lane}: B1 starts module_lane items only")
            for dep in item.deps:
                if dep not in by_id:
                    self.error(at(f"{where}.depends_on"), f"{dep!r} is not an item of the file")
                elif by_id[dep].status == "dropped":
                    self.add("warning", at(f"{where}.depends_on"), f"{dep!r} is dropped, so {item.id} waits on it for good")
            ring = module_queue._cycle_through(item.id, deps)
            if ring is not None and item.id == min(ring[:-1]):  # one error per cycle: on its smallest id
                self.error(at(f"{where}.depends_on"), f"depends_on makes a cycle: {' -> '.join(ring)}")
            for key in ("spec", "plan"):
                value = getattr(item, key)
                if value:
                    self._backlog_path(at(f"{where}.{key}"), value)
            if item.issue is not None:
                if item.issue in first_issue:
                    self.error(at(f"{where}.issue"), f"issue #{item.issue} is also on items[{first_issue[item.issue]}]")
                else:
                    first_issue[item.issue] = pos
            if item.status in ("backlog", "ready"):
                if done is None:
                    try:
                        done = finished.recorded(repo, hand_marks=False)  # a backlog file has no marks
                    except (OSError, ValueError):
                        done = {}
                if item.id in done:
                    self.add("warning", at(f"{where}.status"),
                             f"{item.id} is done by its runs ({done[item.id]}) but the file says {item.status}: "
                             f"agentflow backlog set {item.id} status=done", fixable=True)  # backlog.fix_done
        for rel in work_source.skipped(self.cfg, repo):
            self.add("warning", name, f"{rel} is not on the backlog: agentflow backlog add --spec {rel}, "
                     "or list it in backlog.ignore_specs")

    def _backlog_path(self, path: str, value: str) -> None:
        """One item's `spec` or `plan`: an error for a symlink (itself or a directory on the way) or a path that
        resolves outside the repository, a warning for a file that is not there yet. Nothing is read."""
        why = backlog_file.path_problem(Path(self.repo), value)  # the rule a run applies to `{spec}` too
        if why is not None:
            self.error(path, f"{value} {why}")
        elif not os.path.lexists(Path(self.repo) / value):
            self.add("warning", path, f"{value} does not exist")

    def backlog_policy(self) -> None:
        """`backlog:`, read from the text of the config (the dataclass keeps only the strings of a list): `ignore_specs`
        is a list of one-line globs, relative to `project.docs.specs`, without `..` or a leading `/`."""
        block = self.cfg.raw.get("backlog")
        if block is None:
            return
        if not isinstance(block, dict):
            self.error("backlog", "must be a mapping")
            return
        for key in block:
            if key not in BACKLOG_POLICY_KEYS:
                self.error(f"backlog.{key}", f"unknown key; known: {', '.join(BACKLOG_POLICY_KEYS)}")
        claims = block.get("claims")
        if claims is not None and not isinstance(claims, bool):
            self.error("backlog.claims", "must be true or false")
        ref = block.get("claim_ref")
        if ref is not None and ref not in CLAIM_REFS:
            self.error("backlog.claim_ref", f"must be one of: {', '.join(CLAIM_REFS)}")
        stale = block.get("claim_stale_h")
        if stale is not None and not (_is_int(stale) and 1 <= stale <= CLAIM_STALE_H_MAX):
            self.error("backlog.claim_stale_h", f"must be a whole number of hours, 1 to {CLAIM_STALE_H_MAX}")
        globs = block.get("ignore_specs")
        if globs is None:
            return
        path = "backlog.ignore_specs"
        if not isinstance(globs, list):
            self.error(path, "must be a list of globs under project.docs.specs")
            return
        for n, glob in enumerate(globs):
            if not isinstance(glob, str) or not glob.strip():
                self.error(f"{path}[{n}]", "must be a non-empty glob")
            elif "\n" in glob or "\r" in glob or len(glob) > 200:
                self.error(f"{path}[{n}]", "must be one line of at most 200 characters")
            elif glob.startswith("/") or "\\" in glob or ".." in glob.split("/"):
                self.error(f"{path}[{n}]", "is relative to project.docs.specs: no leading '/', backslash or '..'")

    def skills_map(self) -> None:
        """`skills.map`: the skill `agentflow next` names for each kind of step; each one is in `skills_dir` or bundled."""
        block = self.cfg.raw.get("skills")
        if block is None:
            return
        for key in block:
            if key != "map":
                self.error(f"skills.{key}", "unknown key; known: map")
        for key, skill in ((block.get("map") or {}) if isinstance(block.get("map"), dict) else {}).items():
            if key not in SKILLS_MAP_KEYS:
                self.error(f"skills.map.{key}", f"unknown key; known: {', '.join(SKILLS_MAP_KEYS)}")
            else:
                self.skill(skill, f"skills.map.{key}")

    def removed_defaults(self) -> None:
        for key, why in REMOVED_DEFAULTS.items():
            if key in (self.cfg.raw.get("defaults") or {}):
                self.error(f"defaults.{key}", f"defaults.{key} was removed: {why}. Delete the key")

    def env_inherit(self) -> None:
        inherit = self.cfg.defaults.env_inherit
        for index, pattern in enumerate(inherit.drop):
            if not _ENV_PATTERN.fullmatch(pattern):
                self.error(f"defaults.env_inherit.drop[{index}]",
                           "drop holds variable names or globs (letters, digits, `_`, `*`, `?`, `[]`), at most 128 characters")
        for index, rel in enumerate(inherit.drop_dotenv):
            parts = rel.split("/")
            if not rel or rel.startswith("/") or ".." in parts or "\0" in rel or "\\" in rel:
                self.error(f"defaults.env_inherit.drop_dotenv[{index}]",
                           "drop_dotenv holds repository-relative file paths: no leading `/`, no `..`")

    def budgets(self) -> None:
        soft, hard = self.cfg.defaults.run_budget_usd, self.cfg.defaults.run_budget_hard_usd
        sound = True
        for key, value, what in (("run_budget_usd", soft, "the soft limit, which only notifies"),
                                 ("run_budget_hard_usd", hard, "the hard limit, where the run stops")):
            if isinstance(value, bool) or not math.isfinite(value) or not value > 0:
                self.error(f"defaults.{key}", f"{key} ({what}) must be a finite positive number of USD")
                sound = False
        if sound and hard < soft:
            self.error("defaults.run_budget_hard_usd",
                       f"run_budget_hard_usd ({hard}) is below run_budget_usd ({soft}): the hard limit, where the run "
                       f"stops, must be at least the soft limit, which only notifies")

    def agents(self) -> None:
        defaults = self.cfg.defaults.agent
        spec = self.cfg.agents.get(defaults)
        if spec is None:
            self.error("defaults.agent", f"agent '{defaults}' is not defined")
        elif not spec.enabled:
            self.error("defaults.agent", f"agent '{defaults}' is disabled")
        if not self.cfg.defaults.task_budget_usd >= 0:
            self.error("defaults.task_budget_usd", "task_budget_usd must be 0 (off) or a positive number of USD")
        self.budgets()
        self.env_inherit()
        if not self.cfg.defaults.gate_timeout_min > 0:
            self.error("defaults.gate_timeout_min", "gate_timeout_min must be a positive number of minutes")
        for name, agent in self.cfg.agents.items():
            path = f"agents.{name}"
            if agent.effort_arg and not any("{effort}" in arg for arg in agent.effort_arg):
                self.error(_join(path, "effort_arg"), "effort_arg must contain {effort}: every call passes its level")
            # `command` past the program goes on every argv as `base_args` does, so the same flags are refused there
            for key, args in (("command", agent.command[1:]), ("base_args", agent.base_args), ("effort_arg", agent.effort_arg)):
                for arg in args:
                    flag = re.split(r"[=\s]", str(arg), maxsplit=1)[0]
                    if flag in PERMISSION_FLAGS:
                        self.error(_join(path, key), f"'{arg}' is not allowed: tool rules come from .claude/settings*.json")
                    elif flag in RUNNER_FLAGS:
                        self.error(_join(path, key), f"'{arg}' is not allowed: the runner sets it from "
                                   f"`{RUNNER_FLAGS[flag]}`")
                    elif key != "effort_arg" and agent.read_only_roles and flag in READ_ONLY_FLAGS:
                        self.error(_join(path, key), f"'{arg}' is not allowed while `read_only_roles` is not empty: "
                                   "the runner sets it for a read-only call, and a copy here could widen it")
            if agent.permission_mode is not None and agent.permission_mode not in PERMISSION_MODES:
                self.error(_join(path, "permission_mode"),
                           f"unknown permission_mode '{agent.permission_mode}': use one of {', '.join(PERMISSION_MODES)}")
        self.claude_session()
        self.read_only_roles()
        self.caps()

    def caps(self) -> None:
        """`max_turns_by_role`, `session_budget_usd` and `bash_output_chars`: ranges, and roles the agent has."""
        def turns_ok(v: Any) -> bool:
            return isinstance(v, int) and not isinstance(v, bool) and v >= 0

        def usd_ok(v: Any) -> bool:
            return (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                    and (v == 0 or 0.01 <= v <= 1000))

        for name, agent in self.cfg.agents.items():
            path = f"agents.{name}"
            for key, values, ok, what in (
                ("max_turns_by_role", agent.max_turns_by_role, turns_ok, "a whole number of turns, 0 or more (0 = no cap)"),
                ("session_budget_usd", agent.session_budget_usd, usd_ok, "0 (no cap) or a number of USD from 0.01 to 1000"),
            ):
                for role, value in values.items():
                    if not ok(value):
                        self.error(_join(path, key), f"{key}.{role} must be {what}")
                    if role not in agent.models:
                        hint = (f"if you removed that model, also set `{key}.{role}: null` (the engine's defaults name "
                                f"the role)" if role in _engine_cap_roles(name, key)
                                else "check the role's name (a role here must be one `models` names)")
                        self.error(_join(path, key), f"role '{role}' is not in `agents.{name}.models`: {hint}")
            chars = agent.bash_output_chars
            if isinstance(chars, bool) or (chars != 0 and not 1000 <= chars <= 1_000_000):
                self.error(_join(path, "bash_output_chars"),
                           "bash_output_chars must be 0 (the CLI's own cap) or a whole number from 1000 to 1000000")

    def read_only_roles(self) -> None:
        """`agents.<name>.read_only_roles`: roles the agent's `models` map has, that no editing step of the agent holds;
        the runner enforces them only for the claude agent."""
        cfg = self.cfg
        for name, agent in cfg.agents.items():
            path = _join(f"agents.{name}", "read_only_roles")
            for role in agent.read_only_roles:
                if role not in agent.models:
                    self.error(path, f"role '{role}' is not in `agents.{name}.models`")
            if agent.read_only_roles and name != "claude":
                self.add("warning", path, "only the claude agent's calls are read-only: this has no effect on "
                         f"`{name}`")

        def edits(step: Step) -> str | None:
            for key in ("commit", "reconciles", "fix_loop", "output", "expect", "gates"):
                if getattr(step, key):
                    return key
            return None

        def walk(step: Step, agent_name: str) -> None:
            agent = cfg.agents.get(agent_name)
            if agent is not None and step.role is not None and step.role in agent.read_only_roles:
                key = edits(step)
                if key is not None:
                    self.error(step.path, f"role '{step.role}' is in `agents.{agent_name}.read_only_roles` but the step "
                               f"edits the tree (`{key}`): give it another role, or drop the role from the list")
            for inner in (*step.steps, *(s for s in (step.review, step.fix, step.sync) if s is not None)):
                walk(inner, agent_name)

        for phase in cfg.phases.values():
            for step in phase.steps:
                walk(step, phase.agent or cfg.defaults.agent)
        for step in (cfg.record_step, cfg.resolve_step, cfg.retro_step):
            if step is not None:
                walk(step, cfg.defaults.agent)

    def claude_session(self) -> None:
        """`cache_ttl`, `lean` and `user_settings` are read by the claude agent alone."""
        claude = self.cfg.agents.get("claude")
        if claude is not None and claude.cache_ttl not in CACHE_TTLS:
            self.error("agents.claude.cache_ttl", f"cache_ttl must be one of {', '.join(CACHE_TTLS)}")
        for name, block in (self.cfg.raw.get("agents") or {}).items():
            if name == "claude" or not isinstance(block, dict):
                continue
            for key in ("cache_ttl", "lean", "user_settings"):
                if key in block:
                    self.add("warning", f"agents.{name}.{key}", f"only the claude agent reads `{key}`")
            for key in ("max_turns_by_role", "session_budget_usd", "bash_output_chars"):
                if key in block:
                    self.add("warning", f"agents.{name}.{key}", "only the claude agent's calls are capped: this has "
                             f"no effect on `{name}`")
        if claude is None:
            return
        if claude.lean and (self.repo / ".mcp.json").is_file():
            self.add("warning", "agents.claude.lean", "lean runs don't load the project's `.mcp.json`: name its servers "
                     "with `--mcp-config` in `agents.claude.base_args`, or set `lean: false`")
        review = (self.cfg.overlays.get("security") or {}).get("review_agent")
        if (not claude.user_settings and isinstance(review, str) and review
                and not (self.repo / ".claude" / "agents" / f"{review}.md").is_file()):
            self.add("warning", "overlays.security.review_agent", f"with `user_settings: false` a run loads only the "
                     f"project's agents, and `.claude/agents/{review}.md` is not in the repository: add it, or set "
                     "`agents.claude.user_settings: true`")
