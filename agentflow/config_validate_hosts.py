"""Part of `config_validate`: the checks of route, lessons, approval, autonomy, merge doors, hitl, overlays, dashboard and the integrations."""
from __future__ import annotations

import posixpath
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentflow import (
    backlog_file, boards_sync, github_auth, integrations, integrations_run, layers, lessons, pack, power_rules,
    precedent, retro, reverts, reverts_run, signals, work_source,
)
from agentflow.auto_merge import MERGE_METHODS
from agentflow.hitl import PARKABLE
from agentflow.config import (
    APPROVAL_MODES, AUTONOMY_KEYS, BACKLOG_FIELDS, BACKLOG_KEYS, CI_KEYS, CI_LISTS, CI_OPTIONAL, CI_TEXT,
    CI_WATCH_MAX_H, ConfigError, FLOOR_BLOCKING, NEVER_AUTO, NEVER_RESOLVED, PHASE_APPROVAL_KEYS, PRECEDENT_MODES,
    QUESTION_KINDS, RAMP_SAMPLES_MAX, RAMP_SAMPLES_MIN, RESIDUAL_MODES, ROUTE_MODES, ROUTE_PROFILES,
    ROUTE_PROFILE_KEYS, _all_text, _finite, _holds_finish, _join, _read_mapping, backlog_path, boards_epic_types_ok,
    boards_state_ok, boards_tag_ok, boards_types_ok, early_pr_written, for_lane, speculation_shape,
)
from agentflow.step_agent import speculation_writes
from agentflow.config_validate_rules import _find_keys, _keychain_problem, _lane_finish_syncs, _same_label, _walk_steps


class _HostChecks:
    def route(self) -> None:
        """`route`: read from the text of the config, so a value the dataclass had to smooth over (an unknown key, a
        round count of 0) is still named. A profile may not remove what an obligation needs as evidence."""
        cfg = self.cfg
        raw = cfg.raw.get("route")
        if not isinstance(raw, dict):
            return
        mode = raw.get("mode", "off")
        if mode not in ROUTE_MODES:
            hint = " (quote it: YAML reads a bare `off` as false)" if mode is False else ""
            self.error("route.mode", f"must be one of {', '.join(ROUTE_MODES)}{hint}")
        for lane in cfg.route.lanes:
            if lane not in cfg.lanes:
                self.error("route.lanes", f"unknown lane '{lane}'; known: {', '.join(cfg.lanes)}")
        profiles = raw.get("profiles")
        if mode in ("observe", "on") and not profiles:
            self.add("warning", "route.profiles",
                     "route.mode is on but route.profiles is empty: every profile runs the full route")
        if not isinstance(profiles, dict):
            return
        route_lanes = [lane for lane in cfg.route.lanes if lane in cfg.lanes]
        # what an obligation that covers a route lane needs: step ids, and phases whose approval it requires
        needed_steps: dict[str, str] = {}
        needed_phases: dict[str, str] = {}
        for ob in cfg.policy.obligations.values():
            if ob.lanes and not any(lane in ob.lanes for lane in route_lanes):
                continue
            for evidence in ob.require:
                if evidence.kind in ("step", "done"):
                    needed_steps.setdefault(evidence.arg, ob.id)
                elif evidence.kind == "approval":
                    needed_phases.setdefault(evidence.arg, ob.id)
        for name, entry in profiles.items():
            where = f"route.profiles.{name}"
            if name not in ROUTE_PROFILES:
                self.error(where, f"a profile is one of {', '.join(ROUTE_PROFILES)}")
            if not isinstance(entry, dict):
                continue
            for key in entry:
                if key not in ROUTE_PROFILE_KEYS:
                    self.error(_join(where, str(key)), f"unknown profile key; a profile has {', '.join(ROUTE_PROFILE_KEYS)}")
            if "skip" in entry:
                self._route_skip(_join(where, "skip"), entry["skip"], route_lanes, needed_steps, needed_phases)
            if "doubt_rounds" in entry:
                rounds = entry["doubt_rounds"]
                if not isinstance(rounds, dict):
                    self.error(_join(where, "doubt_rounds"), "doubt_rounds maps a phase to the most doubt rounds it gets")
                    rounds = {}
                for phase, count in rounds.items():
                    at = _join(_join(where, "doubt_rounds"), str(phase))
                    if phase not in cfg.phases:
                        self.error(at, f"'{phase}' is not a phase; known: {', '.join(cfg.phases)}")
                    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
                        self.error(at, "rounds must be a whole number, 1 or more: the engine floor keeps at least one round")
            if "per_task_review" in entry and not isinstance(entry["per_task_review"], bool):
                self.error(_join(where, "per_task_review"), "per_task_review must be true or false")
            if "wave_review" in entry and not isinstance(entry["wave_review"], bool):
                self.error(_join(where, "wave_review"), "wave_review must be true or false")

    def _route_skip(self, where: str, skip: Any, route_lanes: list[str], needed_steps: dict[str, str],
                    needed_phases: dict[str, str]) -> None:
        """One profile's `skip` list: each entry names a top-level step of a phase that is not, and holds no (nested or
        `review`) step that is, a `finish`, `ci` or `foreach` step or an obligation's `step:<id>` evidence, and no
        phase an approval is required for is left empty."""
        cfg = self.cfg
        if not isinstance(skip, list):
            self.error(where, "skip is a list of `<phase>/<id>` entries")
            return
        skipped: dict[str, set[str]] = {}
        for entry in skip:
            phase_name, sep, step_id = entry.partition("/") if isinstance(entry, str) else ("", "", "")
            if not sep or not phase_name or not step_id:
                self.error(where, f"'{entry}' is not `<phase>/<id>`")
                continue
            phase = cfg.phases.get(phase_name)
            if phase is None:
                self.error(where, f"'{entry}': '{phase_name}' is not a phase; known: {', '.join(cfg.phases)}")
                continue
            step = next((s for s in phase.steps if s.id == step_id), None)
            if step is None:
                self.error(where, f"'{entry}': no step '{step_id}' in {phase_name}; a profile skips a top-level step")
                continue
            # the step and all it holds (a group's or repeat's steps, a `review`): `step:<id>` evidence matches any
            walked = list(_walk_steps([step]))
            ends = next((s for s in walked if s.type in ("finish", "ci")), None)
            build = next((s for s in walked if s.foreach), None)
            needed = next((s for s in walked if s.id in needed_steps), None)
            if ends is not None:
                held = f"the `{ends.type}` step" if ends is step else f"it holds the `{ends.type}` step {ends.id}, which"
                self.error(where, f"skipping {entry} is refused: {held} ends every run")
            elif build is not None:
                held = "a `foreach` step is" if build is step else f"it holds the `foreach` step {build.id}, which is"
                self.error(where, f"skipping {entry} is refused: {held} the build itself, which a "
                           "profile trims by `per_task_review`")
            elif needed is not None:
                self.error(where, f"skipping {entry} drops the obligation {needed_steps[needed.id]}")
            else:
                skipped.setdefault(phase_name, set()).add(step_id)
        for phase_name, ids in skipped.items():
            if phase_name not in needed_phases:
                continue
            for lane in route_lanes:
                walked = {s.id for s in for_lane(cfg.phases[phase_name].steps, lane)}
                if walked and walked <= ids:
                    self.error(where, f"skipping {', '.join(f'{phase_name}/{i}' for i in sorted(ids))} drops the "
                               f"obligation {needed_phases[phase_name]}: nothing of {phase_name} would run for {lane}")
                    break

    def lessons(self) -> None:
        """The pack's lessons file (beside the config): each malformed entry, unknown phase and unknown target is
        a warning, since a bad entry is only left out of prompts. A passed `review_by` is never one, so the date
        cannot turn a clean `validate` red."""
        where = pack.LESSONS_FILE
        found, problems = lessons.read(self.cfg.path.parent / posixpath.basename(where), "L")
        for problem in problems:
            self.add("warning", "lessons", f"{where}: {problem}")
        for lesson in found:
            for phase in lesson.applies:
                if phase not in self.cfg.phases:
                    self.add("warning", "lessons", f"{where}: {lesson.id} applies to {phase!r}, which is not a phase")
            if lesson.target is not None and signals.parse_target(lesson.target) is None:
                self.add("warning", "lessons", f"{where}: {lesson.id} target {lesson.target!r} is not a signal key")
        self.lesson_checks(found, where)

    def lesson_checks(self, found: list, where: str) -> None:
        """A lesson's `check` names an item of the backlog file. Only a `backlog` pack has one, and a file that
        could not be read adds nothing here: `backlog_source` reports it."""
        path = backlog_path(self.cfg.work_source)
        if path is None or not any(lesson.check for lesson in found):
            return
        items, problems = backlog_file.read(Path(self.repo) / path)
        if any(p.level == "error" and p.where == backlog_file.FILE for p in problems):
            return
        ids = {item.id for item in items}
        for lesson in found:
            if lesson.check and lesson.check not in ids:
                self.add("warning", "lessons", f"{where}: {lesson.id} check {lesson.check!r} names no item of {path}")

    def approval(self) -> None:
        cfg = self.cfg
        for key in cfg.phase_approval:
            if key not in PHASE_APPROVAL_KEYS:
                self.error(f"phase_approval.{key}", "phase approval cannot be skipped or changed: only refine_prompt and show are configurable")
        refine = cfg.phase_approval.get("refine_prompt")
        if refine is not None:
            self.prompt(refine, "phase_approval.refine_prompt")
        for name in cfg.checkpoints:
            if str(name).endswith("_approved"):
                self.error(f"checkpoints.{name}", "a phase approval cannot be configured as a checkpoint")
        for path in _find_keys(cfg.raw, "auto_if"):
            self.error(path, "auto_if is not allowed: a phase's `needs_approval` says whether a human approves it")

    def autonomy(self) -> None:
        cfg = self.cfg
        for key in cfg.autonomy:
            if key not in AUTONOMY_KEYS:
                self.error(f"autonomy.{key}", "unknown autonomy key")
        if not isinstance(cfg.autonomy.get("answer_recommended", False), bool):
            self.error("autonomy.answer_recommended", "answer_recommended must be true or false")
        human = cfg.autonomy.get("human_question_kinds", [])
        if not isinstance(human, list) or any(kind not in QUESTION_KINDS for kind in human):
            self.error("autonomy.human_question_kinds",
                       f"human_question_kinds must be a list of question kinds: {', '.join(QUESTION_KINDS)}")
        precedent = cfg.autonomy.get("precedent", "off")
        if not isinstance(precedent, str) or precedent not in PRECEDENT_MODES:
            hint = " (quote it: YAML reads a bare `off` as false)" if precedent is False else ""
            self.error("autonomy.precedent", f"precedent must be off, observe or auto{hint}")
        else:
            self.precedent_mode(precedent)
        self.non_blocking_severities()
        residual =cfg.autonomy.get("residual_findings", "human")
        if not isinstance(residual, str) or residual not in RESIDUAL_MODES:
            self.error("autonomy.residual_findings", f"residual_findings must be one of {', '.join(RESIDUAL_MODES)}")
        if "finding_rounds" in cfg.autonomy:
            rounds = cfg.autonomy["finding_rounds"]
            if not isinstance(rounds, int) or isinstance(rounds, bool) or rounds < 1:
                self.error("autonomy.finding_rounds", "finding_rounds must be a whole number, 1 or more: "
                           "automatic refinement of blocking findings is an engine floor and cannot be switched off")
        self.ramp()
        kinds = cfg.autonomy.get("resolve_kinds", {})
        if not isinstance(kinds, dict):
            self.error("autonomy.resolve_kinds", "resolve_kinds maps a stop kind to its attempts per step")
            kinds = {}
        for kind, attempts in kinds.items():
            if kind in NEVER_RESOLVED:
                self.error(f"autonomy.resolve_kinds.{kind}", f"a {kind} stop is always a human's")
            if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 1:
                self.error(f"autonomy.resolve_kinds.{kind}", "attempts must be a whole number of at least 1")
        for key in CI_KEYS:
            value = cfg.ci.get(key)
            if key in CI_TEXT or key in CI_LISTS or key == "max_revert_rate":  # the last is checked in auto_merge()
                continue
            if value is None and key in CI_OPTIONAL:  # a pack that writes its own `ci` block may leave it out: off
                continue
            if value is None and any(step.type == "ci" for phase in cfg.phases.values() for step in phase.steps):
                self.error(f"ci.{key}", "a ci step needs this setting")
            elif value is not None and (not _finite(value) or value < 0):
                self.error(f"ci.{key}", "must be a finite number, 0 or more")
            elif key == "watch_max_h" and value > CI_WATCH_MAX_H:
                self.error("ci.watch_max_h", f"watch_max_h is hours of watching pending checks: at most {CI_WATCH_MAX_H}")
        for key in cfg.ci:
            if key not in CI_KEYS:
                self.error(f"ci.{key}", "unknown ci key")
        self.early_pr_after()
        self.auto_merge()
        self.keep_mergeable()

    def keep_mergeable(self) -> None:
        """`ci.keep_mergeable`: not a list is an error; a lane the pack lacks, `vuln`, or one with no finish sync, a
        warning."""
        listed = self.cfg.ci.get("keep_mergeable")
        if listed is None:
            return
        if not isinstance(listed, list) or any(not isinstance(lane, str) for lane in listed):
            self.error("ci.keep_mergeable", "keep_mergeable must be a list of lane names")
            return
        for lane in listed:
            if lane not in self.cfg.lanes:
                self.add("warning", "ci.keep_mergeable",
                         f"{lane!r} is not a lane of this pack, so its PRs are never kept mergeable; "
                         f"known: {', '.join(self.cfg.lanes)}")
            elif lane == "vuln":
                self.add("warning", "ci.keep_mergeable",
                         "`sync-prs` skips its PRs for 'vuln', whose fix it cannot check: resolve their conflicts by hand")
            elif not _lane_finish_syncs(self.cfg, lane):
                self.add("warning", "ci.keep_mergeable",
                         f"{lane!r} has no finish step with a `sync:` step, so its conflicts could only stop for a person")

    def auto_merge(self) -> None:
        """`ci.auto_merge` and `ci.merge_method`: one error per key; a lane the pack lacks is only a warning."""
        ci = self.cfg.ci
        listed = ci.get("auto_merge")
        if listed is not None:
            if not isinstance(listed, list) or any(not isinstance(lane, str) for lane in listed):
                self.error("ci.auto_merge", "auto_merge must be a list of lane names")
            else:
                for lane in listed:
                    if lane not in self.cfg.lanes:
                        self.add("warning", "ci.auto_merge",
                                 f"{lane!r} is not a lane of this pack, so it never auto-merges; "
                                 f"known: {', '.join(self.cfg.lanes)}")
                if "feature" in listed:
                    self.add("warning", "ci.auto_merge",
                             "feature changes behaviour no person has seen yet: list it only once its revert rate "
                             "is eligible; its runs merge only when every door passes")
                known = [lane for lane in listed if lane in self.cfg.lanes]
                if known:
                    for rate in reverts_run.rates(self.repo, self.cfg, datetime.now(UTC), known).values():
                        if rate.verdict != reverts.ELIGIBLE:
                            self.add("warning", "ci.auto_merge",
                                     f"{reverts.detail(rate)}: its runs only mark their PRs ready")
        method = ci.get("merge_method")
        if method is not None and method not in MERGE_METHODS:
            self.error("ci.merge_method", f"merge_method must be one of {', '.join(MERGE_METHODS)}")
        rate = ci.get("max_revert_rate")
        if rate is not None and (isinstance(rate, bool) or not _finite(rate) or not 0 <= rate <= 1):
            self.error("ci.max_revert_rate", "max_revert_rate must be a number from 0 to 1")
        globs = ci.get("auto_merge_exclude")
        if globs is not None and (not isinstance(globs, list)
                                  or any(not isinstance(g, str) or not g for g in globs)):
            self.error("ci.auto_merge_exclude", "auto_merge_exclude must be a list of path globs (non-empty strings)")

    def ramp(self) -> None:
        """`autonomy.speculate`, `autonomy.approvals` and `autonomy.ramp_samples`: one error per key path."""
        cfg = self.cfg
        names = list(cfg.phases)
        listed = cfg.autonomy.get("speculate", [])
        if not isinstance(listed, list) or any(not isinstance(name, str) for name in listed):
            self.error("autonomy.speculate", "speculate must be a list of phase names")
            listed = []
        for name in listed:
            if name not in cfg.phases:
                self.error("autonomy.speculate", f"{name}: not a phase ({', '.join(names)})")
                continue
            at = names.index(name)
            if at == 0:
                self.error("autonomy.speculate", f"{name}: the first phase has no approval before it to wait for")
                continue
            before = names[at - 1]
            if not cfg.phases[before].needs_approval:
                self.error("autonomy.speculate", f"{name}: the phase before it, {before}, does not need an approval")
                continue
            reason = speculation_shape(cfg.phases[name]) or speculation_writes(cfg, cfg.phases[name])
            if reason:
                self.error("autonomy.speculate", f"{name}: {reason}")
        modes = cfg.autonomy.get("approvals", {})
        if not isinstance(modes, dict):
            self.error("autonomy.approvals", f"approvals maps a phase to a mode: {', '.join(APPROVAL_MODES)}")
            modes = {}
        for name, mode in modes.items():
            where = f"autonomy.approvals.{name}"
            if name not in cfg.phases:
                self.error(where, f"not a phase ({', '.join(names)})")
            elif not cfg.phases[name].needs_approval:
                self.error(where, "only a phase with needs_approval: true has an approval to ramp")
            elif mode not in APPROVAL_MODES:
                self.error(where, f"a mode is one of {', '.join(APPROVAL_MODES)}")
            elif mode == "auto" and name in NEVER_AUTO:
                self.error(where, f"the approval of {name} is never auto: it is always a person's")
        if "ramp_samples" in cfg.autonomy:
            samples = cfg.autonomy["ramp_samples"]
            if (not isinstance(samples, int) or isinstance(samples, bool)
                    or not RAMP_SAMPLES_MIN <= samples <= RAMP_SAMPLES_MAX):
                self.error("autonomy.ramp_samples", "ramp_samples must be a whole number, "
                           f"{RAMP_SAMPLES_MIN} to {RAMP_SAMPLES_MAX}")

    def hitl(self) -> None:
        """`hitl.park_independent` and `hitl.digest` (bools), `hitl.park_kinds` (stops a plan task may park, none of
        them a run's) and `hitl.record_decisions` (where each kind of answer is kept)."""
        hitl = self.cfg.hitl
        record = hitl.get("record_decisions", {})
        if not isinstance(record, dict):
            self.add("warning", "hitl.record_decisions",
                     "record_decisions maps a question kind to record_step or commit_body; nothing is recorded")
        for kind, where in record.items() if isinstance(record, dict) else ():
            if where not in ("record_step", "commit_body"):
                self.add("warning", f"hitl.record_decisions.{kind}",
                         f"{where}: must be record_step or commit_body; this answer is not recorded")
        if not isinstance(hitl.get("park_independent", False), bool):
            self.error("hitl.park_independent", "park_independent must be true or false")
        if not isinstance(hitl.get("digest", False), bool):
            self.error("hitl.digest", "digest must be true or false")
        kinds = hitl.get("park_kinds", [])
        if not isinstance(kinds, list) or any(not isinstance(kind, str) for kind in kinds):
            self.error("hitl.park_kinds", f"park_kinds must be a list of stop kinds: {', '.join(PARKABLE)}")
            return
        for kind in kinds:
            if kind not in PARKABLE:
                self.error("hitl.park_kinds", f"{kind}: not a stop a task can park (one of {', '.join(PARKABLE)})")

    def early_pr_after(self) -> None:
        """`ci.early_pr_after`: empty, or a phase that comes before the phase holding the `finish` step, since the
        draft pull request it opens early is the one `finish` audits and updates."""
        if not early_pr_written(self.cfg):  # the engine's rule, not the pack's word: it is never an error
            return
        after = self.cfg.ci.get("early_pr_after")
        if after is None or after == "":
            return
        names = list(self.cfg.phases)
        if not isinstance(after, str) or after not in self.cfg.phases:
            self.error("ci.early_pr_after", f"must be empty or a phase in `phases`: {', '.join(names)}")
            return
        holding = [index for index, phase in enumerate(self.cfg.phases.values()) if _holds_finish(phase.steps)]
        if not holding or names.index(after) >= holding[0]:
            self.error("ci.early_pr_after", "the early draft pull request opens after this phase, so it must come "
                       "before the phase that holds the `finish` step")

    def precedent_mode(self, mode: str) -> None:
        """The rows of `autonomy.precedent` for a known `mode`. Only `auto` reads the finished runs' logs."""
        if mode == "off":
            return
        if mode == "auto":
            lanes = self.cfg.ci.get("auto_merge") or []
            if lanes:
                self.error("autonomy.precedent", "precedent: auto needs a person to review every PR; "
                           f"ci.auto_merge lists {', '.join(str(lane) for lane in lanes)}")
        if not self.cfg.graph.enabled:
            self.add("warning", "autonomy.precedent",
                     f"precedent: {mode} has nothing to read while graph.enabled is false")
        if mode == "auto":
            try:
                logs = []
                for run in retro.finished_runs(self.repo, None):
                    try:
                        logs.append(run.events.read())
                    except lessons.RUN_ERRORS:
                        continue  # an unreadable log counts for nothing
            except lessons.RUN_ERRORS:
                logs = []
            warning = precedent.evidence_warning(*precedent.evidence(logs))
            if warning:
                self.add("warning", "autonomy.precedent", warning)

    def non_blocking_severities(self) -> None:
        """The floor: `critical`, `high`, `medium`, an empty severity and a missing one always block."""
        if "non_blocking_severities" not in self.cfg.autonomy:
            return
        path = "autonomy.non_blocking_severities"
        listed = self.cfg.autonomy["non_blocking_severities"]
        if not isinstance(listed, list) or not all(isinstance(name, str) for name in listed):
            self.error(path, "non_blocking_severities must be a list of severity names (strings)")
            return
        refused = {*FLOOR_BLOCKING, "", "none", "null"}
        for name in listed:
            if name.strip().lower() in refused:
                self.error(path, f"'{name}' always blocks (engine floor: {', '.join(FLOOR_BLOCKING)}, an empty or "
                                 "missing severity) and cannot be listed as non-blocking")

    def overlays(self) -> None:
        for name, overlay in self.cfg.overlays.items():
            skills = overlay.get("add_skills", {}) if isinstance(overlay, dict) else {}
            for stage, skill in skills.items():
                self.skill(skill, f"overlays.{name}.add_skills.{stage}")

    def dashboard(self) -> None:
        if self.cfg.dashboard.get("host") != "127.0.0.1":
            self.error("dashboard.host", "the dashboard binds 127.0.0.1 only")
        refresh = self.cfg.dashboard.get("board_refresh_s")
        if "board_refresh_s" in self.cfg.dashboard and (not _finite(refresh) or not 0.5 <= refresh <= 60):
            self.error("dashboard.board_refresh_s", "must be a finite number of seconds, from 0.5 to 60")
        cap = self.cfg.dashboard.get("artifact_max_kb")
        if "artifact_max_kb" in self.cfg.dashboard and (
                not isinstance(cap, int) or isinstance(cap, bool) or not 16 <= cap <= 8192):
            self.error("dashboard.artifact_max_kb", "must be a whole number of KB, from 16 to 8192")
        shown = self.cfg.dashboard.get("done_shown")
        if "done_shown" in self.cfg.dashboard and (
                not isinstance(shown, int) or isinstance(shown, bool) or not 1 <= shown <= 1000):
            self.error("dashboard.done_shown", "must be a whole number from 1 to 1000")
        if "inbox_legacy" in self.cfg.dashboard and not isinstance(self.cfg.dashboard["inbox_legacy"], bool):
            self.error("dashboard.inbox_legacy", "must be true or false")
        if "backlog" in self.cfg.dashboard:
            self.backlog(self.cfg.dashboard["backlog"])

    def power(self) -> None:
        """`power`: the two personal keep-awake keys. The shape is checked wherever the block came from; a pack that
        sets either gets a warning, because only the user file is read for it."""
        block = self.cfg.merged.get("power")
        if block is not None and not isinstance(block, dict):
            self.error("power", "must be a mapping")
        elif isinstance(block, dict):
            for key in power_rules.policy_from(block)[1]:
                self.error(key, power_rules.KEY_RULES[key])
        for key in power_rules.KEY_RULES:
            self.personal_in_pack(key)

    def workspace(self) -> None:
        """`workspace`: personal lists of repositories, the run cap, the merged digest and the cross-repository graph
        (`workspace.graph`). The shape is checked
        wherever the block came from; a pack that sets any key (`layers.WORKSPACE_KEYS`) gets a warning, because only
        the user file is read for it."""
        try:
            layers.workspace_settings(self.cfg.merged.get("workspace"))
        except layers.LayerError as exc:
            self.error(exc.path, exc.message)
        for key in layers.WORKSPACE_KEYS:
            self.personal_in_pack(f"workspace.{key}")

    def personal_in_pack(self, path: str) -> None:
        """A warning when a pack (or a starter) sets the personal key `path`: only the user file is read for it."""
        origin = layers.origin_of(self.cfg.layer_origins, path)
        if origin is not None and (origin == "project" or origin.startswith("starter")):
            try:
                where = f"({layers.user_config_path()})"
            except RuntimeError:  # no home directory to name
                where = "file"
            self.add("warning", path, "is a personal setting and is ignored in a pack; set it in your user "
                     f"config {where}")

    def integrations(self) -> None:
        """The host switches, `forge.host`, `tracker.kind`, `azure_boards.project` and `azure_devops.connections`
        (issue-156, slice A2). Shapes are checked whatever the switches say; a PAT-shaped string in the pack or the
        user file is an error with every switch off too, and its message names the key, never the value."""
        cfg = self.cfg
        for key in ("github.enabled", "azure_devops.enabled", "azure_devops.connections"):
            self.personal_in_pack(key)
        try:
            layers.switch_values(cfg.merged)
        except layers.LayerError as exc:
            self.error(exc.path, exc.message)
        if not any(getattr(cfg.switches, name) for name in integrations.HOSTS):
            self.error("github.enabled", integrations.BOTH_OFF)
        if not cfg.switches.github and not integrations.hub_on(cfg.hosts, cfg.switches):
            text = ("GitHub is off: the vuln lane, GitHub issue cards, the Dependabot sync and residual findings filed "
                    "as GitHub issues are off here, so `issues.*` and `vuln.*` are not checked.")
            if cfg.hosts.forge in integrations.GITLAB_KINDS:  # GitLab has its own issues, and their keys are checked
                text = "GitHub is off: the vuln lane and the Dependabot sync are off here, so `vuln.*` is not checked."
            self.add("note", "github.enabled", text)
        self.host_keys()
        user = self.user_connections()
        azure = cfg.merged.get("azure_devops")
        if isinstance(azure, dict):
            for path, message in integrations.parse_connections(azure.get("connections"))[1]:
                self.error(path, message)
        self.connection_for_repo()
        self.ghe()
        self.gitlab()
        if cfg.switches.azure_devops:
            self.keychain_tool(user)
            self.az_tool(user)
        self.github_token()
        self.pat_values()
        if cfg.hosts.tracker == "azure_boards":
            if cfg.issues.sync_label:
                self.add("note", "issues.sync_label", integrations.NOTE_NO_CARDS)
            self.boards_keys()
            if cfg.switches.azure_devops:  # D16: the sync keys are not checked while Azure DevOps is off
                self.boards_sync_keys()
                self.boards_finding_type()
        self.claim_ref_on_azure_repos()
        # ci.auto_merge and ci.keep_mergeable are allowed on Azure Repos (A5); the vuln keys are checked beside `vuln`

    def host_keys(self) -> None:
        merged = self.cfg.merged
        for block, name, allowed in (("forge", "host", integrations.FORGES), ("tracker", "kind", integrations.TRACKERS)):
            found = merged.get(block)
            value = found.get(name, "auto") if isinstance(found, dict) else "auto"
            if not isinstance(value, str) or (value != "auto" and value not in allowed):
                self.error(f"{block}.{name}", f"must be one of {', '.join(('auto', *allowed))}")
        boards = merged.get("azure_boards")
        project = boards.get("project", "") if isinstance(boards, dict) else ""
        if not isinstance(project, str):
            self.error("azure_boards.project", "must be text")
        elif project and (len(project) > 64 or not project.isprintable() or "/" in project or "\\" in project
                          or ".." in project):
            self.error("azure_boards.project", "must be 1 to 64 characters with no control character, slash, "
                       "backslash or '..'")

    def boards_keys(self) -> None:
        """The four `azure_boards` policy keys (issue-160), read raw from the merged layers and checked only for an
        Azure Boards tracker; the loader keeps a bad value's default so a GitHub pack never fails to load."""
        block = self.cfg.merged.get("azure_boards")
        if not isinstance(block, dict):
            return
        tag = block.get("in_progress_tag")
        if tag is not None and not boards_tag_ok(tag):
            self.error("azure_boards.in_progress_tag", "must be text of at most 100 characters with no ';', no "
                       "control character and no leading or trailing space")
        elif tag == "" and self.cfg.backlog.claims:
            self.error("azure_boards.in_progress_tag", "must not be empty while backlog.claims is on: on Azure "
                       "Boards the tag is the claim")
        if block.get("epic_types") is not None and not boards_epic_types_ok(block["epic_types"]):
            self.error("azure_boards.epic_types", "must be a list of at most 20 distinct names, each 1 to 128 "
                       "characters with no control character")
        if block.get("state_on_start") is not None and not boards_state_ok(block["state_on_start"]):
            self.error("azure_boards.state_on_start", 'must be "" or 1 to 128 characters with no control character')
        complete = block.get("complete_on_merge")
        if complete is not None and not isinstance(complete, bool):
            self.error("azure_boards.complete_on_merge", "must be true or false")

    def boards_finding_type(self) -> None:
        """`azure_boards.finding_type` (issue-162), read raw from the merged layers: the work item type a residual
        finding is filed as. The loader keeps the default for a bad value; no network call is made here."""
        block = self.cfg.merged.get("azure_boards")
        if not isinstance(block, dict) or "finding_type" not in block:
            return
        value = block["finding_type"]
        if not isinstance(value, str) or not value or boards_sync.type_problem(value):
            self.error("azure_boards.finding_type", "must be a work item type name of 1 to 128 characters with no "
                       "control character")

    def claim_ref_on_azure_repos(self) -> None:
        """D4 (issue-161): backlog claims on an Azure Repos forge live on a branch, since Azure Repos is not known to
        keep `refs/agentflow/claims` over git."""
        cfg = self.cfg
        if (cfg.hosts.forge == "azure_repos" and cfg.switches.azure_devops and cfg.backlog.claims
                and work_source.kind(cfg) == "backlog" and cfg.backlog.claim_ref != "branch"):
            self.error("backlog.claim_ref", "must be branch on an Azure Repos forge: Azure Repos is not known to keep "
                       "refs/agentflow/claims over git (proposal §7b)")

    def boards_sync_keys(self) -> None:
        """The seven sync keys (issue-161), read raw from the merged layers: the query's filters, the work item types,
        `sync_tag` and the two lane maps. Nothing here makes a network call."""
        block = self.cfg.merged.get("azure_boards")
        if not isinstance(block, dict):
            return
        why = "cannot be used in a query: "
        for key, check in (("area_path", boards_sync.path_problem), ("team", boards_sync.name_problem),
                           ("iteration", boards_sync.path_problem)):
            value = block.get(key)
            if value is None or value == "" or (key == "iteration" and value == boards_sync.CURRENT_ITERATION):
                continue
            problem = check(value)
            if problem:
                self.error(f"azure_boards.{key}", why + problem)
        types = block.get("types")
        if types is not None and not boards_types_ok(types):
            self.error("azure_boards.types", "must be a list of 1 to 20 distinct names, each 1 to 128 characters with "
                       "no control character")
        tag = block.get("sync_tag", "")
        tag = "" if tag is None else tag
        if not isinstance(tag, str) or (tag != "*" and boards_sync.tag_problem(tag)):
            self.error("azure_boards.sync_tag", "must be \"\", \"*\" or a tag: text of at most 100 characters with no "
                       "';', no control character and no leading or trailing space")
            tag = ""
        elif tag not in ("", "*") and _same_label(tag, self.cfg.azure_boards.in_progress_tag):
            self.error("azure_boards.sync_tag", "must differ from azure_boards.in_progress_tag, or every synced work "
                       "item would read as taken")
        lanes_of: dict[str, dict[str, str]] = {}
        for key, noun, check, label in (
                ("type_lanes", "type names", boards_sync.type_problem, "a work item type name of 1 to 128 characters "
                 "with no control character"),
                ("tag_lanes", "tags", boards_sync.tag_problem, "a tag of at most 100 characters with no ';', no "
                 "control character and no leading or trailing space")):
            value = block.get(key)
            if value is None:
                continue
            if not _all_text(value) or len(value) > boards_sync.LANES_MAX:
                self.error(f"azure_boards.{key}", f"must be a mapping of at most {boards_sync.LANES_MAX} work item "
                           f"{noun} to lane names")
                continue
            lanes_of[key] = {}
            for name, lane in value.items():
                if not name or check(name):
                    self.error(f"azure_boards.{key}.{name}", label)
                else:
                    lanes_of[key][name] = lane
        if tag:
            self.boards_sync_lanes(lanes_of)

    def boards_sync_lanes(self, lanes_of: dict[str, dict[str, str]]) -> None:
        """With `azure_boards.sync_tag` set: the lanes a synced work item can start in."""
        cfg = self.cfg
        lanes = cfg.lanes
        sync_lane = cfg.issues.sync_lane
        if sync_lane not in lanes:
            self.error("issues.sync_lane", f"{sync_lane!r} is not a lane; known: {', '.join(lanes)}")
        targets = {sync_lane}
        # The sync is on by its engine default (D2): the engine's own lane map entries and the missing module_lane are
        # not the pack's doing, so they are not warned about; the `issues.sync_lane` error above still is (D9).
        origins = cfg.layer_origins
        engine_tag = layers.origin_of(origins, "azure_boards.sync_tag") == "engine"
        for key, what in (("type_lanes", "of type"), ("tag_lanes", "tagged")):
            for name, lane in lanes_of.get(key, {}).items():
                # the exact leaf, not `origin_of`: a lane map name may hold a '.', which a dotted path cannot spell
                if engine_tag and origins.get(("azure_boards", key, name)) == "engine":
                    continue
                if lane in lanes:
                    targets.add(lane)
                else:
                    self.add("warning", f"azure_boards.{key}.{name}", f"{lane!r} is not a lane of this pack, so work "
                             f"items {what} {name!r} use issues.sync_lane")
        block = cfg.dashboard.get("backlog")
        block = block if isinstance(block, dict) else {}
        module_lane = block.get("module_lane")
        if not module_lane:
            if not engine_tag:
                self.add("warning", "azure_boards.sync_tag", "dashboard.backlog.module_lane is not set, so a synced "
                         "work item starts a plain --issue run; a lane that needs a module will not work")
            return
        mapped = cfg.work_source is not None and cfg.work_source.kind == "capability_map"
        if module_lane in targets and mapped and not isinstance(block.get("module_row"), dict):
            self.error("azure_boards.sync_tag", f"a synced work item in the module_lane {module_lane!r} adds a row to "
                       "the capability map, which needs dashboard.backlog.module_row")

    def user_connections(self) -> list:
        """The user file's valid connections, the ones a run would use; none when the user file cannot be read (the
        config load reports that)."""
        try:
            raw = layers.load_user_settings().azure_devops.get("connections")
        except layers.LayerError:
            return []
        return integrations.parse_connections(raw)[0]

    def connection_for_repo(self) -> None:
        """The error for a parked repository, with the one fixed line, or for an `azure_boards` project that no
        connection serves, or that two serve."""
        hosts = self.cfg.hosts
        boards_project = ""
        if hosts.forge == "github" and hosts.tracker == "azure_boards":
            block = self.cfg.merged.get("azure_boards")
            found = block.get("project") if isinstance(block, dict) else None
            boards_project = found if isinstance(found, str) else ""
            if not boards_project:
                self.error("azure_boards.project", "must name the Azure DevOps project of a repository whose "
                           "tracker is azure_boards")
        try:
            parked = integrations_run.parked(self.cfg, self.repo)
        except layers.LayerError as exc:
            self.error(exc.path, exc.message)
            return
        if parked is None:
            return
        if parked.line == integrations.NO_GHE_CONNECTION_LINE:
            self.error("github_enterprise.connections", parked.line)
        elif parked.line == integrations.NO_GITLAB_CONNECTION_LINE.get(parked.host):
            self.error(f"{parked.host}.connections", parked.line)
        elif parked.line != integrations.NO_CONNECTION_LINE:
            self.error(f"{parked.host}.enabled", parked.line)
        elif hosts.forge == "github" and not boards_project:
            return  # the unset project above is the report
        elif hosts.forge == "github":
            try:  # an `azure_repos` match can't tie: `parse_connections` refuses two with one organization and project
                integrations.match_project(self.user_connections(), boards_project)
            except integrations.Tie as tie:
                first, second = tie.indexes
                self.error("azure_devops.connections", f"azure_devops.connections[{first}] and "
                           f"azure_devops.connections[{second}] both match azure_boards.project; remove one")
                return
            self.error("azure_devops.connections", parked.line)
        else:
            self.error("azure_devops.connections", parked.line)

    def keychain_tool(self, conns: list) -> None:
        problem = _keychain_problem("env:NAME or file")
        if not problem:
            return
        for conn in conns:
            if conn.token == "keychain":
                self.error(f"azure_devops.connections[{conn.index}].token", f"token: {problem}")

    def az_tool(self, conns: list) -> None:
        if shutil.which("az") is not None:
            return
        for conn in conns:
            if conn.token == integrations.AZ_CLI:
                self.add("warning", f"azure_devops.connections[{conn.index}].token",
                         "token: az_cli needs the Azure CLI (`az`) on PATH, and it is missing; "
                         "install it, or use keychain, file or env:NAME")
    def github_token(self) -> None:
        """`github.token` (issue-177): a user-only source name. A pack or starter that sets it is an error (the
        message never carries the value); the user file's value must be a source `github_auth.SOURCE` accepts, and
        `keychain` needs the platform's tool while GitHub is on."""
        origin = layers.origin_of(self.cfg.layer_origins, "github.token")
        if origin is not None and (origin == "project" or origin.startswith("starter")):
            self.error("github.token", "is a personal setting a pack may never hold; put it in Your settings (your "
                       "user config)")
        try:
            value = layers.load_user_settings().github.get("token")
        except layers.LayerError:  # reported by the layers' own check
            return
        if value is None:
            return
        if not isinstance(value, str) or not github_auth.SOURCE.fullmatch(value):
            self.error("github.token", "must be one of keychain, file, gh, none or env:NAME (NAME in "
                       "[A-Z_][A-Z0-9_]{0,63})")
            return
        if value == "keychain" and self.cfg.switches.github:
            problem = _keychain_problem("env:NAME, file or gh")
            if problem:
                self.error("github.token", f"github.token: {problem}")

    def pat_values(self) -> None:
        """An error for every PAT-shaped string in the pack file and in the user file."""
        files: list[Path] = [self.cfg.path]
        try:
            user_path = layers.load_user_settings().path
        except layers.LayerError:
            user_path = None
        if user_path is not None:
            files.append(user_path)
        for file in files:
            try:
                data = _read_mapping(file)
            except (ConfigError, OSError, ValueError, RecursionError):
                continue
            for key in integrations.pat_shaped(data):
                self.error(key, "looks like an Azure DevOps personal access token; a token never goes in a config "
                           "file (use token: keychain, env:NAME or file)")

    def backlog(self, block: Any) -> None:
        """`dashboard.backlog`: which lane runs a map module, each lane's New task fields, a new module's row."""
        path = "dashboard.backlog"
        if not isinstance(block, dict):
            self.error(path, "must be a mapping")
            return
        for key in block:
            if key not in BACKLOG_KEYS:
                self.error(f"{path}.{key}", f"unknown key; known: {', '.join(BACKLOG_KEYS)}")
        lanes = self.cfg.lanes
        if "sync_base" in block and not isinstance(block["sync_base"], bool):
            self.error(f"{path}.sync_base", "must be true or false")
        module_lane = block.get("module_lane")
        if module_lane is not None and module_lane not in lanes:
            self.error(f"{path}.module_lane", f"{module_lane!r} is not a lane; known: {', '.join(lanes)}")
        row = block.get("module_row")
        if row is not None:
            headers = {str(k).strip().lower() for k in row} if isinstance(row, dict) else set()
            if (not isinstance(row, dict) or not all(isinstance(v, str) for v in row.values())
                    or not {"module id", "depends on"} <= headers):
                self.error(f"{path}.module_row", "must map column headers to cell templates (text), "
                           "including the `Module id` and `Depends on` columns")
        labels = block.get("lane_labels")
        if labels is not None and not isinstance(labels, dict):
            self.error(f"{path}.lane_labels", "must map a lane to the words the dashboard shows for it")
        elif labels:
            for lane, label in labels.items():
                where = f"{path}.lane_labels.{lane}"
                if lane not in lanes:
                    self.error(where, f"{lane!r} is not a lane; known: {', '.join(lanes)}")
                elif not isinstance(label, str) or not label.strip():
                    self.error(where, "must be text")
        tasks = block.get("new_task")
        if tasks is None:
            return
        # a new spec file, or a new backlog item, has no row
        specs = self.cfg.work_source is not None and self.cfg.work_source.kind in ("specs", "backlog")
        mapped = self.cfg.work_source is not None and self.cfg.work_source.kind == "capability_map"
        if not isinstance(tasks, dict):
            self.error(f"{path}.new_task", "must map a lane to its form fields")
            return
        for lane, fields in tasks.items():
            where = f"{path}.new_task.{lane}"
            if lane not in lanes:
                self.error(where, f"{lane!r} is not a lane; known: {', '.join(lanes)}")
            elif not isinstance(fields, list) or not all(isinstance(f, str) for f in fields):
                self.error(where, "must be a list of form fields")
            elif unknown := [f for f in fields if f not in BACKLOG_FIELDS]:
                self.error(where, f"unknown field {', '.join(unknown)}; known: {', '.join(BACKLOG_FIELDS)}")
            elif not [f for f in fields if f != "after"]:
                self.error(where, "needs a field to fill in besides `after`")
            elif "new_module" in fields and specs and lane != module_lane:
                self.error(where, "`new_module` belongs to the module_lane")
            elif "new_module" in fields and not specs and (lane != module_lane or not isinstance(row, dict)):
                self.error(where, "`new_module` belongs to the module_lane and needs dashboard.backlog.module_row")
            elif ("issue" in fields and lane == module_lane and mapped and not isinstance(row, dict)):
                self.error(where, "an `issue` card in the module_lane adds a row to the capability map, which needs "
                           "dashboard.backlog.module_row")
