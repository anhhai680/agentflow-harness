"""Part of `config_validate`: the checks of gates, lanes, phases and the effort, context, graph, verify, guardrail and usage sections."""
from __future__ import annotations

import posixpath
import re
import string
from dataclasses import replace

from agentflow import feature_map, gitops, integrations, layers, pack, vuln_setup
from agentflow.gate_select import LOCKFILES, cycle
from agentflow.guards import has_bash_allow_rule
from agentflow.vuln import SEVERITIES as VULN_SEVERITIES
from agentflow.config import (
    ADVISORY_CLEARED, ADVISORY_FLOOR_ID, ADVISORY_PRESENT, APPROVAL_PHASE_KEYS, ASK_PIPELINE, Affected, BASELINES,
    CONSTRAINT_KEYS, CONTEXT_SLOT, CONTEXT_TOKENS, ENFORCE_MODES, FLOOR_ID, FLOOR_IDS, GATE_LABEL, GRAPH_EXCLUDE_MAX,
    GRAPH_FILE_KB, GRAPH_SHARES, GRAPH_TIMEOUT_S, IssuePolicy, KNOWN_EFFORT_LEVELS, PARALLEL_KEYS, PARALLEL_MAX,
    PHASE_KEYS, PRECEDENT_AGE_DAYS, PREFLIGHT_KEYS, PR_SYNC_PIPELINE, Phase, QUEUE_KEYS, RETRO_PIPELINE,
    SLOTS_KEYS, SLOTS_MAX, SLOT_TOKEN, Step, TRAILER_NAME, USAGE_GOVERNORS, USAGE_KEYS, VERIFY_EVIDENCE,
    WATCHDOG_KEYS, WATCHDOG_MAX_MIN, _finite, _join, for_lane, has_ci_step,
    parse_evidence, unquoted_paths_word,
)
from agentflow.config_validate_rules import (
    _graph_pattern_problem, _label_problem, _lane_step_ids, _same_label, _walk_steps,
)
from agentflow.vuln_policy import MAJOR_PATHS, PIN_MODES, SHELL_FAILURE_EXITS, VULN_SOURCES


class _LaneChecks:
    def gate_definitions(self) -> None:
        confirmed = self.cfg.raw.get("gates_confirmed")
        if confirmed is not None and not isinstance(confirmed, bool):
            self.error("gates_confirmed", "gates_confirmed must be true or false")
        elif confirmed is not True:
            self.add("warning", "gates_confirmed", "detected or inherited gates are a proposal: check `gates` and "
                     "`gate_sets`, then set `gates_confirmed: true`")
        setup_gates = set(self.cfg.gate_sets.get("setup") or [])
        for name, gate in self.cfg.gates.items():
            path = f"gates.{name}"
            if gate.cwd is not None and (posixpath.isabs(gate.cwd) or ".." in gate.cwd.split("/")):
                self.error(_join(path, "cwd"), "cwd must be a path inside the repository: relative, with no `..` part")
            if gate.agent_check and (gate.cwd is not None or "\n" in gate.run.strip() or "`" in gate.run):
                self.error(_join(path, "agent_check"), "an agent check runs from the worktree root as one line, exactly "
                           "as written: drop `cwd` and keep `run` to one line with no backtick, or turn agent_check off")
            for key in ("group", "resource"):
                value = getattr(gate, key)
                if value is not None and GATE_LABEL.fullmatch(value) is None:
                    self.error(_join(path, key), f"{key} is a name of 1-40 letters, digits, `_`, `.` or `-`")
            if gate.group is not None and name in setup_gates:
                self.add("warning", _join(path, "group"), "setup gates start things in order; drop `group`")
            declared = (self.cfg.raw.get("gates") or {}).get(name)
            if isinstance(declared, dict) and "inputs" in declared and declared["inputs"] is not None:
                bad = [p for p in gate.inputs if not isinstance(p, str) or not p.strip() or posixpath.isabs(p)
                       or ".." in p.split("/")]
                if not gate.inputs or bad:
                    self.error(_join(path, "inputs"), "inputs is a non-empty list of globs, each a relative path "
                               "inside the repository with no `..` part")
            if gate.affected is not None:
                self.affected(gate.affected, _join(path, "affected"))
            if gate.timeout_min is not None and (not _finite(gate.timeout_min) or gate.timeout_min <= 0):
                self.error(_join(path, "timeout_min"), "timeout_min must be a positive number of minutes")
            if gate.report is not None:
                parts = [p for p in gate.report.split("/") if p not in ("", ".")]  # `./.git/x` and `a//b` spell paths too
                if (not gate.report.strip() or posixpath.isabs(gate.report) or ".." in parts or not parts
                        or parts[0].lower() == ".git"):  # a case-insensitive file system reads `.GIT` as `.git`
                    self.error(_join(path, "report"), "report must be a file inside the gate's directory: relative, "
                               "with no `..` part and not under `.git`")
                elif gate.affected is None:
                    self.add("warning", _join(path, "report"), "report is read only to start a fix round from the failed "
                             "tests of an `affected` run: add `affected`, or drop `report`")
            if gate.baseline is None:
                continue
            if gate.baseline not in BASELINES:
                self.error(_join(path, "baseline"), f"baseline must be one of {', '.join(BASELINES)}")
            elif gate.baseline == "red":
                self.add("warning", _join(path, "baseline"),
                         f"`{name}` failed on `{self.cfg.project.base_branch}` when the pack was set up: "
                         "fix it and remove `baseline`, or delete the gate")
        if any(gate.inputs for gate in self.cfg.gates.values()):  # a pack that opted in: the gates left out run every time
            for member in self.cfg.gate_sets.get("verify") or []:
                gate = self.cfg.gates.get(member)
                if gate is not None and not gate.inputs:
                    self.add("warning", f"gates.{member}", f"`{member}` has no `inputs`, so it runs again after every change")
        if not self.cfg.gate_sets.get("verify"):
            self.error("gate_sets.verify", "every pack declares the gates a diff must pass: state them under "
                       "`gates:` and list them in `gate_sets.verify` (a `starter:` can supply them)")
        for name, members in self.cfg.gate_sets.items():
            for i, member in enumerate(members):
                if member not in self.cfg.gates:
                    self.error(f"gate_sets.{name}[{i}]", f"'{member}' is not a defined gate")
        self.gate_needs()
        self.lockfiles_set()

    def gate_needs(self) -> None:
        """`gates.<name>.needs` names other gates of the same `group` (groups run at the same time), with no cycle."""
        gates = self.cfg.gates
        for name, gate in gates.items():
            path = f"gates.{name}.needs"
            for need in gate.needs:
                if need == name:
                    self.error(path, f"`{name}` needs itself")
                elif need not in gates:
                    self.error(path, f"'{need}' is not a defined gate")
                elif gates[need].group != gate.group:
                    self.error(path, f"`{need}` is in another `group`, and groups run at the same time: give both gates "
                               "the same `group`, or none")
        # A gate that needs itself is reported above; left in, it would hide any other cycle.
        loop = cycle({n: replace(g, needs=tuple(x for x in g.needs if x != n)) for n, g in gates.items()})
        if loop:
            self.error(f"gates.{loop[0]}.needs", f"`needs` goes in a cycle: {' -> '.join(loop)}")

    def lockfiles_set(self) -> None:
        """`gate_sets.lockfiles`, the frozen installs: each member says which files it reads, and only the vuln lane
        runs the set."""
        members = self.cfg.gate_sets.get(LOCKFILES)
        if members is None:
            return
        path = f"gate_sets.{LOCKFILES}"
        for member in members:
            gate = self.cfg.gates.get(member)
            if gate is not None and not gate.inputs:
                self.error(path, f"`{member}` has no `inputs`: a lockfile gate runs only when a file it reads changed")
        if "vuln" not in self.cfg.lanes:
            self.add("warning", path, "only the vuln lane runs this set, and `vuln` is not in `lanes`")

    def affected(self, affected: Affected, path: str) -> None:
        """`affected.run` is a non-empty command whose placeholders are `{paths}` and `{slot}` (`{{` and `}}` are braces);
        `affected.paths` is a non-empty list of relative globs with no `..` part."""
        run = affected.run
        try:
            fields = [(name, spec, conversion) for _, name, spec, conversion in string.Formatter().parse(run)
                      if name is not None]
        except ValueError:
            fields = None
        if not run.strip() or fields is None or any(f not in (("paths", "", None), ("slot", "", None)) for f in fields):
            self.error(_join(path, "run"), "affected.run is a non-empty command whose only placeholders are `{paths}` "
                       "and `{slot}`; write a literal brace as `{{` or `}}`")
        elif not unquoted_paths_word(run):
            self.error(_join(path, "run"), "`{paths}` must be its own unquoted word: not inside quotes, "
                       "`$(...)` or `${...}`, never after a backslash or a here-document, in a template with no "
                       "backtick, `$'...'`, `$[`, `((`, comment `#` or line continuation after anything but a blank, "
                       "with its quotes and substitutions balanced, so "
                       "each file name stays one inert argument")
        bad = [p for p in affected.paths if not isinstance(p, str) or not p.strip() or posixpath.isabs(p)
               or ".." in p.split("/")]
        if not affected.paths or bad:
            self.error(_join(path, "paths"), "affected.paths is a non-empty list of globs, each a relative path "
                       "inside the repository with no `..` part")

    def bug_lane(self) -> None:
        """The bug lane's red/green check runs the regression test only when a Bash allow rule covers it."""
        if "bug" not in self.cfg.lanes or has_bash_allow_rule(self.repo):
            return
        program = "<test runner>"
        for member in self.cfg.gate_sets.get("verify") or []:
            gate = self.cfg.gates.get(member)
            words = gate.run.split() if gate else []
            if words:
                program = words[0]
                break
        self.add("warning", "lanes", "the bug lane's red/green check runs the regression test only when a Bash allow "
                 f"rule in .claude/settings.json covers it: add a narrow rule such as `Bash({program} *)`")

    def vuln_lane(self) -> None:
        """A pack with the `vuln` lane must hold the steps its two expectations run on: one that says
        `expect: advisory_present` (the probe before the patch) and one that says `expect: advisory_cleared` (after)."""
        if "vuln" not in self.cfg.lanes:
            return
        if self.cfg.hosts.forge == "azure_repos":
            self.error("lanes", integrations.AZURE_VULN_LANE)
        found: set[str | None] = set()

        def walk(steps: list[Step]) -> None:
            for step in steps:
                if not step.lanes or "vuln" in step.lanes:
                    found.add(step.expect)
                walk(step.steps)

        for phase in self.cfg.phases.values():
            walk(phase.steps)
        if not {ADVISORY_PRESENT, ADVISORY_CLEARED} <= found:
            self.error("lanes", "the vuln lane needs its advisory_red and patch steps (steps for the vuln lane with "
                       f"`expect: {ADVISORY_PRESENT}` and `expect: {ADVISORY_CLEARED}`); see playbook §14")

    def phases(self) -> None:
        cfg = self.cfg
        for name, phase in cfg.phases.items():
            path = f"phases.{name}"
            raw = cfg.raw["phases"][name]
            for key in raw:
                if key in APPROVAL_PHASE_KEYS:
                    self.error(_join(path, key), "use `needs_approval: true|false` to say whether a human approves this phase")
                elif key not in PHASE_KEYS:
                    self.error(_join(path, key), "unknown phase key")
            if not isinstance(raw.get("needs_approval"), bool):
                self.error(_join(path, "needs_approval"), "every phase says `needs_approval: true` or `false`")
            if "resolve" in raw and not isinstance(raw["resolve"], bool):
                self.error(_join(path, "resolve"), "resolve must be true or false")
            if phase.resolve and cfg.resolve_step is None:
                self.error(_join(path, "resolve"), "`resolve: true` needs a top-level `resolve_step`")
            if phase.approval_note is not None:
                self.approval_note(phase, _join(path, "approval_note"))
            self.phase_model(phase, path)
            if phase.skip_if is not None:
                self.condition(phase.skip_if, _join(path, "skip_if"))
            self.steps(phase.steps)
        if cfg.record_step is not None:
            self.step(cfg.record_step, {cfg.record_step.id})
        if cfg.resolve_step is not None:
            self.step(cfg.resolve_step, {cfg.resolve_step.id})
        if cfg.retro_step is not None:
            self.step(cfg.retro_step, {cfg.retro_step.id})
        self.reconcile_placement()
        self.reconcile_steps()
        self.reconcile_order()

    def reconcile_placement(self) -> None:
        """`reconciles: true` goes on a step at the top level of a phase: nested in a group, a `review`, `fix` or
        `sync`, or on `record_step`, `resolve_step` or `retro_step`, it would never be the phase's reconcile step."""
        cfg = self.cfg

        def nested(step: Step) -> list[Step]:
            below = [*step.steps, *(s for s in (step.review, step.fix, step.sync) if s is not None)]
            return [inner for child in below for inner in (child, *nested(child))]

        for phase in cfg.phases.values():
            for top in phase.steps:
                for step in nested(top):
                    if step.reconciles:
                        self.error(_join(step.path, "reconciles"),
                                   "a reconciles step must be at the top level of a phase's `steps`")
        for step in (cfg.record_step, cfg.resolve_step, cfg.retro_step):
            if step is not None and step.reconciles:
                self.error(_join(step.path, "reconciles"), "only a step in a phase's `steps` can reconcile")

    def reconcile_steps(self) -> None:
        """A reconcile step edits the artifact its review found fault with, so it is an agent step that writes."""
        for phase in self.cfg.phases.values():
            for step in phase.steps:
                if not step.reconciles:
                    continue
                path = _join(step.path, "reconciles")
                if step.type != "agent":
                    self.error(path, "a reconciles step must be an agent step")
                if step.role == "review":
                    self.error(path, "a reconciles step edits the artifact, so it cannot have `role: review`")
                if not step.output:
                    self.error(path, "a reconciles step needs an `output`: the artifact it may change")
                if step.commit is not True:
                    self.error(path, "a reconciles step needs `commit: true`")
                if step.gates:
                    self.error(path, "a reconciles step runs no `gates`: it edits one document and runs no commands, "
                                     "and the caches a gate writes would stop it as output outside its artifact")

    def reconcile_order(self) -> None:
        """Per lane: at most one reconcile step in a phase, before the steps that block on findings. And the two
        warnings that mean the step never runs, or that an approval phase has nothing to settle its findings."""
        cfg = self.cfg
        for name, phase in cfg.phases.items():
            path = f"phases.{name}"
            reconciling = [s for s in phase.steps if s.reconciles]
            blocking_any = any(s.blocks_on_findings for s in _walk_steps(phase.steps))
            for lane in cfg.lanes:
                steps = for_lane(phase.steps, lane)
                found = [s for s in steps if s.reconciles]
                if len(found) > 1:
                    self.error(_join(found[1].path, "reconciles"),
                               f"lane '{lane}' has {len(found)} reconciles steps in phase '{name}': at most one")
                for i, step in enumerate(steps):
                    if step.reconciles and any(s.blocks_on_findings for s in steps[:i]):
                        self.error(_join(step.path, "reconciles"),
                                   f"in lane '{lane}' this step comes after a `blocks_on_findings` step: "
                                   "put it before the steps it reconciles")
            if reconciling and not blocking_any:
                self.add("warning", _join(reconciling[0].path, "reconciles"),
                         f"phase '{name}' has no `blocks_on_findings` step, so its reconciles step never runs")
            if phase.needs_approval is True and blocking_any and not reconciling:
                self.add("warning", path, f"phase '{name}' needs approval and has `blocks_on_findings` steps but no "
                                          "reconciles step: its findings go straight to the human")

    def lanes(self) -> None:
        """`retro`, `ask` and `pr_sync` are the engine's own pipelines (`RETRO_PIPELINE`, `ASK_PIPELINE`,
        `PR_SYNC_PIPELINE`): a lane of that name would make its runs read as retros, asks or syncs, which no digest
        reads and no lesson counts, and a phase of that name would own the pipeline's stops."""
        for name, what in ((RETRO_PIPELINE, "retro"), (ASK_PIPELINE, "ask"), (PR_SYNC_PIPELINE, "pr_sync")):
            for i, lane in enumerate(self.cfg.lanes):
                if lane == name:
                    self.error(f"lanes[{i}]", f"`{name}` is the engine's {what} pipeline, not a lane: "
                               "give this lane another name")
            if name in self.cfg.phases:  # the step key is `<name>/<name>`: it would read as this phase's
                self.error(f"phases.{name}", f"`{name}` is the engine's {what} pipeline, so no phase "
                           "may take its name: give this phase another name")

    def approval_note(self, phase: Phase, path: str) -> None:
        note = phase.approval_note
        if not isinstance(note, dict) or "when" not in note or "human_skill" not in note:
            self.error(path, "approval_note needs `when` (a condition) and `human_skill`")
            return
        self.condition(note["when"], _join(path, "when"))
        if note["human_skill"] not in self.cfg.guardrails.user_only_skills:
            self.error(_join(path, "human_skill"), f"'{note['human_skill']}' is not in guardrails.user_only_skills")

    def phase_model(self, phase: Phase, path: str) -> None:
        agent_name = phase.agent or self.cfg.defaults.agent
        agent = self.cfg.agents.get(agent_name)
        if agent is None:
            self.error(_join(path, "agent"), f"agent '{agent_name}' is not defined")
        elif not agent.enabled:
            where = "model" if phase.model is not None else "agent"
            self.error(_join(path, where), f"agent '{agent_name}' is disabled, so this phase cannot run on it")
        if isinstance(phase.model, dict) and "default" not in phase.model:
            self.error(_join(path, "model"), "a model map by role needs a `default`")

    def effort(self) -> None:
        effort = self.cfg.effort
        for i, level in enumerate(effort.allowed):
            if level not in KNOWN_EFFORT_LEVELS:
                self.error(f"effort.allowed[{i}]", f"unknown effort level '{level}'")
        if any(level not in KNOWN_EFFORT_LEVELS for level in effort.allowed):
            self.error("effort.allowed", f"allowed levels must be within {', '.join(KNOWN_EFFORT_LEVELS)}")
        floor = KNOWN_EFFORT_LEVELS.index("medium")
        if effort.allowed and all(level in KNOWN_EFFORT_LEVELS for level in effort.allowed) and not any(
                KNOWN_EFFORT_LEVELS.index(level) >= floor for level in effort.allowed):
            self.error("effort.allowed", "needs a level at or above medium: define, plan, review and debug steps never run at low")
        if effort.default not in effort.allowed:
            self.error("effort.default", f"default '{effort.default}' is not in effort.allowed")

    def context(self) -> None:
        ctx = self.cfg.context
        window = ctx.context_window_tokens
        if isinstance(window, bool) or not (window == "auto" or isinstance(window, int) and 100_000 <= window <= 1_000_000):
            self.error("context.context_window_tokens", "must be `auto` or a number of tokens from 100000 to 1000000 (Claude Code's auto-compact window)")
        if ctx.max_compactions < 1:
            self.error("context.max_compactions", "must be at least 1: a session that compacted this often is replaced by a fresh one")
        if not 1 <= ctx.autocompact_pct <= 100:
            self.error("context.autocompact_pct", "must be a percentage from 1 to 100")
        if not 1 <= ctx.rollover_pct <= 100:
            self.error("context.rollover_pct", "must be a percentage from 1 to 100")
        elif ctx.rollover_pct <= ctx.autocompact_pct:
            self.error("context.rollover_pct", f"must be above autocompact_pct ({ctx.autocompact_pct}): the rollover is the safety net behind the auto-compact")
        lines = ctx.resume_gate_lines
        if isinstance(lines, bool) or not 10 <= lines <= 1000:
            self.error("context.resume_gate_lines", "must be a whole number of lines from 10 to 1000")
        elif lines > ctx.gate_output_lines:
            self.add("warning", "context.resume_gate_lines", f"is above context.gate_output_lines ({ctx.gate_output_lines}): "
                     "only the gate's tail is kept, so a fix prompt never carries more than that")

    def memory(self) -> None:
        mem = self.cfg.memory
        for key, low, high, note in (("lessons_max_tokens", 0, 4000, " (0 turns lessons off)"),
                                     ("digest_tokens", 1000, 50000, ""),
                                     ("retro_every_days", 0, 90, " (0 means manual only)"),
                                     ("context_max_tokens", *CONTEXT_TOKENS, " (0 turns the context pack off)")):
            value = getattr(mem, key)
            if isinstance(value, bool) or not low <= value <= high:
                self.error(f"memory.{key}", f"must be from {low} to {high}{note}")
        self.lessons()

    def graph(self) -> None:
        pol = self.cfg.graph
        low, high = GRAPH_FILE_KB
        if isinstance(pol.max_file_kb, bool) or not low <= pol.max_file_kb <= high:
            self.error("graph.max_file_kb", f"must be a whole number of KB from {low} to {high}")
        low, high = GRAPH_TIMEOUT_S
        if isinstance(pol.build_timeout_s, bool) or not low <= pol.build_timeout_s <= high:
            self.error("graph.build_timeout_s", f"must be a whole number of seconds from {low} to {high}")
        low, high = PRECEDENT_AGE_DAYS
        if isinstance(pol.precedent_max_age_days, bool) or not low <= pol.precedent_max_age_days <= high:
            self.error("graph.precedent_max_age_days", f"must be a whole number of days from {low} to {high}")
        if pol.share == "all":
            self.error("graph.share", "`all` is not built yet: use `none` or `interface`")
        elif pol.share not in GRAPH_SHARES:
            self.error("graph.share", "must be `none` or `interface`")
        if len(pol.exclude) > GRAPH_EXCLUDE_MAX:
            self.error("graph.exclude", f"must hold at most {GRAPH_EXCLUDE_MAX} patterns")
        for i, pattern in enumerate(pol.exclude):
            problem = _graph_pattern_problem(pattern)
            if problem:
                self.error(f"graph.exclude[{i}]", problem)
        self.step_head_context()

    def verify(self) -> None:
        """`verify.evidence`, `verify.ci_checks` and `verify.ci_paths`. `evidence: ci` is an error with no named
        check to wait for, and a warning for each lane that has no `ci` step to wait in (it keeps the local suite)."""
        pol = self.cfg.verify
        if not isinstance(pol.evidence, str) or pol.evidence not in VERIFY_EVIDENCE:
            self.error("verify.evidence", f"must be one of {', '.join(VERIFY_EVIDENCE)}")
            return
        named = [name for name in pol.ci_checks if name.strip()]
        if pol.evidence == "ci":
            if not named:
                self.error("verify.ci_checks", "evidence: ci needs at least one non-empty check name to wait for")
            for lane in self.cfg.lanes:
                if not has_ci_step(self.cfg, lane):
                    self.add("warning", "verify.evidence",
                             f"verify.evidence is ci, but lane {lane!r} has no `ci` step: its runs keep the full "
                             "local suite")
        elif pol.ci_checks:
            self.add("warning", "verify.ci_checks", "ci_checks is ignored while verify.evidence is local")
        if not pol.ci_paths:
            self.add("warning", "verify.ci_paths",
                     "ci_paths is empty: only the engine's workflow paths force the full local suite")
        self.feature_map(pol.feature_map)

    def feature_map(self, value: str) -> None:
        """`verify.feature_map`: a path inside the repository, read from the base branch's commit. An unsafe path is
        an error; a map that is not committed there, or holds no usable feature, is a warning."""
        if not value:
            return
        if (value[0] in "/\\" or re.match(r"[A-Za-z]:", value) or ".." in value.replace("\\", "/").split("/")):
            self.error("verify.feature_map", "must be a path inside the repository: relative, with no drive and no "
                       "`..` segment")
            return
        root = pack.checkout_root(self.repo)
        base = self.cfg.project.fork_from
        commit = gitops.commit_at(root, base) or gitops.commit_at(root, "HEAD")
        if commit is None:
            return
        raw = gitops.read_blob(root, commit, value, feature_map.MAP_MAX)
        if raw is None:
            self.add("warning", "verify.feature_map", f"{value} is not a file on {base}: verify's prompt lists no "
                     "feature and `proven` has none to account for")
            return
        if not feature_map.parse(raw.decode("utf-8", errors="replace"), value):
            self.add("warning", "verify.feature_map", f"{value} has no feature in it: verify's prompt lists none")

    def step_head_context(self) -> None:
        """With the graph on and the context pack on, a pack's own `_step_head.md` needs a `{context}` line, or no step
        gets the pack: the slot lives in the step head, and a pack copy replaces the engine's."""
        if not self.cfg.graph.enabled or self.cfg.memory.context_max_tokens <= 0:
            return
        file = pack.prompt_path(self.cfg.path, "_step_head.md")
        if file is None or file.parent == pack.ENGINE_PROMPTS:
            return
        try:
            text = file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return  # `templates` reports an unreadable prompt
        if not CONTEXT_SLOT.search(text):
            self.add("warning", "prompts._step_head.md", "the pack's `_step_head.md` has no `{context}` line, so no step "
                     "gets the context pack: add `{context}` on its own line after `{lessons}`")

    def issue_policy(self) -> None:
        pol = self.cfg.issues
        if _label_problem(pol.in_progress_label):
            self.error("issues.in_progress_label", "must be at most 50 characters with no newline and no comma, and "
                       "not start with `-` (`\"\"` turns the label and the start comment off)")
        if not isinstance(pol.comment, bool):
            self.error("issues.comment", "must be true or false")
        for i, name in enumerate(pol.epic_labels):
            if not name.strip() or len(name) > 50 or "\n" in name:
                self.error("issues.epic_labels", f"entry {i} must be a non-empty one-line label of at most 50 characters "
                           "(`[]` means no issue is an epic)")
        self.issue_sync(pol)

    def preflight(self) -> None:
        """`preflight.enabled` is checked as it loads; a key that is not one of this block's is a typo."""
        block = self.cfg.raw.get("preflight")
        for key in block if isinstance(block, dict) else ():
            if key not in PREFLIGHT_KEYS:
                self.error(f"preflight.{key}", "unknown preflight key")

    def guardrails(self) -> None:
        """`guardrails.constraint_override`: the `trailer` and the `gates` a person's `approve --constraint` lifts, both or
        neither. The trailer is a trailer name that `guardrails.reject_trailers` lists, so the runner refuses it from
        every agent and every other commit; each gate is one of `gates`. A key that is not one of the block's is a typo."""
        block = self.cfg.raw.get("guardrails")
        override = block.get("constraint_override") if isinstance(block, dict) else None
        if not isinstance(override, dict) or not override:
            return
        path = "guardrails.constraint_override"
        for key in override:
            if key not in CONSTRAINT_KEYS:
                self.error(f"{path}.{key}", f"unknown constraint_override key (one of {', '.join(CONSTRAINT_KEYS)})")
        trailer, gates = self.cfg.guardrails.constraint_trailer, self.cfg.guardrails.constraint_gates
        if not trailer:
            self.error(f"{path}.trailer", "missing: the override needs the trailer it writes and the gates it lifts")
        elif not TRAILER_NAME.fullmatch(trailer):
            self.error(f"{path}.trailer", "must be a trailer name: letters, digits and '-', at most 64 characters")
        elif trailer not in self.cfg.guardrails.reject_trailers:
            self.error(f"{path}.trailer", f"{trailer} is not in guardrails.reject_trailers: a trailer only a person "
                       "writes must be one the runner refuses from agents")
        if not gates:
            self.error(f"{path}.gates", "missing: the override needs the trailer it writes and the gates it lifts")
        for gate in gates:
            if gate not in self.cfg.gates:
                self.error(f"{path}.gates", f"{gate}: not a gate in `gates`")

    def watchdog(self) -> None:
        """`watchdog.no_progress_min`: 0 (off) or a finite number of minutes up to a day; a key that is not one of this
        block's is a typo. `read_only_idle_min` follows the same rule, and has no effect above a non-zero
        `no_progress_min`."""
        minutes = self.cfg.watchdog.no_progress_min
        if not _finite(minutes) or not 0 <= minutes <= WATCHDOG_MAX_MIN:
            self.error("watchdog.no_progress_min", "no_progress_min must be 0 (off) or a finite number of minutes, "
                       f"at most {WATCHDOG_MAX_MIN} (a day)")
        quiet = self.cfg.watchdog.read_only_idle_min
        if not _finite(quiet) or not 0 <= quiet <= WATCHDOG_MAX_MIN:
            self.error("watchdog.read_only_idle_min", "read_only_idle_min must be 0 (no shorter limit) or a finite "
                       f"number of minutes, at most {WATCHDOG_MAX_MIN} (a day)")
        elif _finite(minutes) and 0 < minutes < quiet:
            self.add("warning", "watchdog.read_only_idle_min", f"read_only_idle_min ({quiet:g}) is above no_progress_min "
                     f"({minutes:g}), so it has no effect: a read-only session already ends at no_progress_min")
        block = self.cfg.raw.get("watchdog")
        for key in block if isinstance(block, dict) else ():
            if key not in WATCHDOG_KEYS:
                self.error(f"watchdog.{key}", "unknown watchdog key")

    def parallel(self) -> None:
        """`parallel`: `max_subagents` is a whole number from 1 (off) to `PARALLEL_MAX`, `serial_paths` a list of
        non-empty globs and `risk_veto` a boolean; any other key is a typo. Read from the text, so a value the dataclass smoothed over is still
        named. Waves are on only above 1, and then two things that make them a no-op or a wrong fit are warned."""
        raw = self.cfg.raw.get("parallel")
        block = raw if isinstance(raw, dict) else {}
        count = block.get("max_subagents", 1)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= PARALLEL_MAX:
            self.error("parallel.max_subagents", f"max_subagents must be a whole number from 1 (off) to at most "
                       f"{PARALLEL_MAX}")
        paths = block.get("serial_paths", [])
        if not isinstance(paths, list) or not all(isinstance(item, str) and item.strip() for item in paths):
            self.error("parallel.serial_paths", "serial_paths must be a list of non-empty path globs")
        if not isinstance(block.get("risk_veto", True), bool):
            self.error("parallel.risk_veto", "risk_veto must be true or false")
        for key in block:
            if key not in PARALLEL_KEYS:
                self.error(f"parallel.{key}", f"unknown parallel key; known: {', '.join(PARALLEL_KEYS)}")
        if self.cfg.parallel.max_subagents <= 1:
            return
        build = self.cfg.phases.get("build")
        agent = (build.agent if build is not None else None) or self.cfg.defaults.agent
        if agent != "claude":
            self.add("warning", "parallel.max_subagents", f"waves need the claude agent, and the build phase runs on "
                     f"'{agent}': its tasks are built one at a time")
        own = self.cfg.path.parent / "prompts" / "plan.md"
        if own.is_file():
            try:
                text = own.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                return  # `templates` already says it is not UTF-8 text
            if "Parallel group" not in text:
                self.add("warning", "prompts/plan.md", "plans written with this prompt never form a wave: it does not "
                         "ask for a `Parallel group` line on a task (see the engine's plan.md)")

    def slots(self) -> None:
        """`slots.count` is a whole number from 1 (off) to `SLOTS_MAX`, `queue.human_slot` a whole number of 0 or more
        (the Form caps it lower, which is the Form's choice, not a rule); any other key of either block is a typo.
        Read from the text, so a value the dataclass smoothed over is still named. With slots on, two things that
        make them pointless are warned: nothing uses `{slot}`, and the queue keeps every slot free."""
        raw = self.cfg.raw.get("slots")
        block = raw if isinstance(raw, dict) else {}
        count = block.get("count", 1)
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= SLOTS_MAX:
            self.error("slots.count", f"count must be a whole number from 1 (off) to at most {SLOTS_MAX}")
        for key in block:
            if key not in SLOTS_KEYS:
                self.error(f"slots.{key}", f"unknown slots key; known: {', '.join(SLOTS_KEYS)}")
        raw = self.cfg.raw.get("queue")
        block = raw if isinstance(raw, dict) else {}
        human = block.get("human_slot", 1)
        if isinstance(human, bool) or not isinstance(human, int) or human < 0:
            self.error("queue.human_slot", "human_slot must be a whole number of 0 or more")
        for key in block:
            if key not in QUEUE_KEYS:
                self.error(f"queue.{key}", f"unknown queue key; known: {', '.join(QUEUE_KEYS)}")
        if self.cfg.slots.count <= 1:
            return
        templates = list(self.cfg.defaults.env.values())
        for gate in self.cfg.gates.values():
            templates.append(gate.run)
            if gate.affected is not None:
                templates.append(gate.affected.run)
        if not any(SLOT_TOKEN.search(text) for text in templates if isinstance(text, str)):
            self.add("warning", "slots.count", "slots are on but nothing uses {slot}: put it in a `defaults.env` "
                     "value, a gate's `run` or its `affected.run`, or every run shares the same ports and databases")
        if self.cfg.queue.human_slot >= self.cfg.slots.count:
            self.add("warning", "queue.human_slot", f"human_slot ({self.cfg.queue.human_slot}) is not below "
                     f"slots.count ({self.cfg.slots.count}), so `agentflow queue` never starts a run")

    def usage(self) -> None:
        """`usage.governor`: `on`, `observe` or `off` (a bare `off` loads as `off` and warns, since YAML turns it into
        a bool); the marks are fractions of a window, finite, and the soft mark of the 5-hour window sits below its
        hard one; a key that is not one of this block's is a typo."""
        raw = self.cfg.raw.get("usage")
        block = raw if isinstance(raw, dict) else {}
        mode = block.get("governor")
        if isinstance(mode, bool):
            self.add("warning", "usage.governor", f'governor is a bare {"on" if mode else "off"}, which YAML reads as a '
                     f'boolean: quote it ("{"on" if mode else "off"}") so it reads as the mode')
        elif mode is not None and mode not in USAGE_GOVERNORS:
            self.error("usage.governor", 'governor must be "on", "observe" or "off"')
        use = self.cfg.usage
        if not _finite(use.five_hour_hard) or not 0 < use.five_hour_hard <= 1:
            self.error("usage.five_hour_hard", "five_hour_hard must be at most 1, and above 0")
        if not _finite(use.five_hour_soft) or not 0 < use.five_hour_soft < use.five_hour_hard:
            self.error("usage.five_hour_soft", "five_hour_soft must be above 0 and below five_hour_hard")
        if not _finite(use.seven_day_soft) or not 0 < use.seven_day_soft <= 1:
            self.error("usage.seven_day_soft", "seven_day_soft must be above 0 and at most 1")
        for key in block:
            if key not in USAGE_KEYS:
                self.error(f"usage.{key}", "unknown usage key")

    def vuln(self) -> None:
        """`vuln`: where the vuln lane's alerts come from, how severe, which gate probes for the advisory, which
        files count as dependency files (the PR names changes outside them), whether the pushed head's dependency
        review gates the ready PR (`dependency_review`, a vuln-lane check) and whether a patch of a transitive package
        must be pinned (`transitive_pin`), which major bumps take the full path (`major_path`); and each gate's `ok_exit`
        and `found_exit`, which only a probe reads."""
        pol = self.cfg.vuln
        if pol.source not in VULN_SOURCES:
            self.error("vuln.source", "must be `dependabot`, or `\"\"` for no alert intake")
        if pol.min_severity not in VULN_SEVERITIES:
            self.error("vuln.min_severity", f"must be one of {', '.join(VULN_SEVERITIES)}")
        if pol.probe and pol.probe not in self.cfg.gates:
            self.error("vuln.probe", f"{pol.probe!r} is not a gate; known: {', '.join(self.cfg.gates) or 'none'}")
        if self.cfg.hosts.forge == "azure_repos":
            if pol.sync:
                self.error("vuln.sync", integrations.AZURE_VULN_SYNC)
            if pol.dependency_review:
                self.error("vuln.dependency_review", integrations.AZURE_VULN_REVIEW)
        if pol.sync:
            missing = [(what, add) for what, add, absent in (
                ("vuln.source `dependabot`", vuln_setup.SOURCE, pol.source != "dependabot"),
                ("`vuln` in lanes", vuln_setup.LANE, "vuln" not in self.cfg.lanes),
                ("a vuln.probe gate", vuln_setup.PROBE, not pol.probe)) if absent]
            if missing:
                self.error("vuln.sync", "is on, but the Backlog cannot start an alert without "
                           f"{' and '.join(w for w, _ in missing)}; add {' and '.join(a for _, a in missing)}")
        if pol.dependency_review and "vuln" not in self.cfg.lanes:
            self.error("vuln.dependency_review", "is on, but only a run of the `vuln` lane reviews its dependencies, "
                       "and `vuln` is not in lanes")
        raw = self.cfg.raw.get("vuln")
        if isinstance(raw, dict) and raw.get("transitive_pin") is False:
            self.add("warning", "vuln.transitive_pin", 'is a bare off, which YAML reads as a boolean: quote it ("off") '
                     "so it reads as the mode")
        elif pol.transitive_pin not in PIN_MODES:
            self.error("vuln.transitive_pin", 'must be `required` or `"off"`')
        origin = layers.origin_of(self.cfg.layer_origins, "vuln.transitive_pin")
        if "vuln" not in self.cfg.lanes and origin not in (None, "engine"):
            self.add("warning", "vuln.transitive_pin", "is set, but only a run of the `vuln` lane checks the pin, and "
                     "`vuln` is not in `lanes`")
        if pol.major_path not in MAJOR_PATHS:
            self.error("vuln.major_path", "must be `by_risk` or `full`")
        origin = layers.origin_of(self.cfg.layer_origins, "vuln.major_path")
        if "vuln" not in self.cfg.lanes and origin not in (None, "engine"):
            self.add("warning", "vuln.major_path", "is set, but only a run of the `vuln` lane takes this path, and "
                     "`vuln` is not in `lanes`")
        for key in ("dependency_files", "forbid"):
            for i, glob in enumerate(getattr(pol, key)):
                if not glob.strip():
                    self.error(f"vuln.{key}", f"entry {i} is empty: each is a glob of repository paths")
        for name, gate in self.cfg.gates.items():
            path = f"gates.{name}"
            if not gate.ok_exit:
                self.error(_join(path, "ok_exit"), "needs at least one exit code: a clean scan that found nothing")
            for key in ("ok_exit", "found_exit"):
                for code in getattr(gate, key):
                    if not 0 <= code <= 255 or code in SHELL_FAILURE_EXITS:
                        self.error(_join(path, key), f"{code} is not an exit code a scanner can report: use 0 to 255, "
                                   "not 126 or 127 (the shell's 'cannot run' and 'not found')")
            shared = sorted(set(gate.ok_exit) & set(gate.found_exit))
            if shared:
                self.error(_join(path, "found_exit"), f"{', '.join(map(str, shared))} is also in ok_exit: a code means "
                           "either 'found nothing' or 'found something'")

    def issue_sync(self, pol: IssuePolicy) -> None:
        """`issues.sync_label`, `sync_lane`, `lane_labels`: which open issues the Backlog shows and their lanes."""
        if _label_problem(pol.sync_label):
            self.error("issues.sync_label", "must be at most 50 characters with no newline and no comma, and "
                       "not start with `-` (`\"\"` turns the sync off)")
        elif pol.sync_label and pol.in_progress_label and _same_label(pol.sync_label, pol.in_progress_label):
            self.error("issues.sync_label", "must differ from issues.in_progress_label, or every synced issue "
                       "would read as taken")
        for name in pol.lane_labels:
            if not name.strip() or _label_problem(name):
                self.error(f"issues.lane_labels.{name}", "an issue label of at most 50 characters with no newline "
                           "and no comma, not starting with `-`")
        if not pol.sync_label:
            return
        lanes = self.cfg.lanes
        if pol.sync_lane not in lanes:
            self.error("issues.sync_lane", f"{pol.sync_lane!r} is not a lane; known: {', '.join(lanes)}")
        for name, lane in pol.lane_labels.items():
            if lane not in lanes:
                self.add("warning", f"issues.lane_labels.{name}",
                         f"{lane!r} is not a lane of this pack, so issues labelled {name!r} use issues.sync_lane")
        block = self.cfg.dashboard.get("backlog")
        block = block if isinstance(block, dict) else {}
        module_lane = block.get("module_lane")
        if not module_lane:
            self.add("warning", "issues.sync_label", "dashboard.backlog.module_lane is not set, so a synced issue "
                     "starts a plain `--issue` run; a lane that needs a module will not work")
            return
        targets = {pol.sync_lane, *(lane for lane in pol.lane_labels.values() if lane in lanes)}
        mapped = self.cfg.work_source is not None and self.cfg.work_source.kind == "capability_map"
        if module_lane in targets and mapped and not isinstance(block.get("module_row"), dict):
            self.error("issues.sync_label", f"a synced issue in the module_lane {module_lane!r} adds a row to the "
                       "capability map, which needs dashboard.backlog.module_row")

    def policy(self) -> None:
        """`policy`: the mode, and each obligation's `when`, `lanes` and evidence, read from the text of the config
        (an item that does not parse is not in the dataclass). An engine default that cannot hold in this pack's
        workflow is an error that says how to switch it off, since the pack, not the engine, owns the workflow."""
        cfg = self.cfg
        pol = cfg.policy
        if pol.enforce not in ENFORCE_MODES:
            self.error("policy.enforce", f"must be one of {', '.join(ENFORCE_MODES)}")
        raw = cfg.raw.get("policy")
        entries = raw.get("obligations") if isinstance(raw, dict) and isinstance(raw.get("obligations"), dict) else {}
        for key in pol.disabled:
            where = f"policy.obligations.{key}"
            if key == FLOOR_ID:
                self.add("warning", where, f"{FLOOR_ID} cannot be removed: it is the obligation `gates:verify`, and it stays")
            elif key == ADVISORY_FLOOR_ID:
                self.add("warning", where, f"{ADVISORY_FLOOR_ID} cannot be removed: it is the vuln lane's obligation "
                         "`expect:advisory_cleared`, and it stays")
            else:
                self.add("warning", where, f"the obligation '{key}' is switched off (`null`), so no run shows evidence for it")
        for floor in FLOOR_IDS:
            if floor in entries:
                self.add("warning", f"policy.obligations.{floor}",
                         f"{floor} cannot be removed or changed: this entry is ignored")
        lane_steps: dict[str, set[str]] = {}
        for lane in cfg.lanes:
            lane_steps[lane] = _lane_step_ids([s for phase in cfg.phases.values() for s in phase.steps], lane)
        for key, ob in pol.obligations.items():
            if key in FLOOR_IDS:
                continue
            where = f"policy.obligations.{key}"
            entry = entries.get(key)
            if not isinstance(entry, dict):
                continue
            engine = cfg.layer_origins.get(("policy", "obligations", key)) == "engine"
            off = f"; set policy.obligations.{key}: null to switch it off" if engine else ""
            for unknown in entry:
                if unknown not in ("require", "when", "lanes"):
                    self.error(_join(where, str(unknown)), "unknown obligation key; an obligation has `require`, `when` and `lanes`")
            if not engine:
                for lane in ob.lanes:
                    if lane not in cfg.lanes:
                        self.error(_join(where, "lanes"), f"unknown lane '{lane}'; known: {', '.join(cfg.lanes)}")
            applicable = [lane for lane in (ob.lanes or tuple(cfg.lanes)) if lane in cfg.lanes]
            if ob.when is not None and applicable:  # an obligation of a lane the pack lacks never reads its `when`
                self.condition(ob.when, _join(where, "when"))
            items = entry.get("require")
            if not isinstance(items, list) or not items:
                self.error(_join(where, "require"), "needs at least one evidence item such as `step:verify`")
                continue
            for i, text in enumerate(items):
                at = f"{where}.require[{i}]"
                evidence = parse_evidence(text) if isinstance(text, str) else None
                if evidence is None:
                    self.error(at, f"'{text}' is not evidence: use gates:<set>, step:<id>, done:<id>, approval:<phase>, expect:red_then_green, expect:advisory_cleared or expect:transitive_pinned")
                elif evidence.kind == "gates" and evidence.arg not in cfg.gate_sets:
                    self.error(at, f"'{evidence.arg}' is not a gate set{off}")
                elif evidence.kind in ("step", "done") and applicable and not any(evidence.arg in lane_steps[lane] for lane in applicable):
                    self.error(at, f"no step '{evidence.arg}' in the workflow of {', '.join(applicable)}{off}")
                elif evidence.kind == "approval" and applicable:
                    phase = cfg.phases.get(evidence.arg)
                    if phase is None or not phase.needs_approval:
                        # an engine default only warns: Settings can turn a phase's approval off, and the pack can then
                        # switch the obligation off in the file; a pack-written one is an error
                        self.add("warning" if engine else "error", at,
                                 f"'{evidence.arg}' is not a phase with needs_approval: true{off}")
