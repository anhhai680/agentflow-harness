"""Changing `config.yaml` from the dashboard's Settings page, keeping the file's comments and layout.

Two ways in, both through `propose` (check, nothing written) and `save` (check, then write):
- the form sends `changes`: `[{"key": ["defaults", "step_timeout_min"], "value": 60}, ...]`. A key must be a
  field of `form_fields` and its value must have that field's kind. Each change becomes an edit of the file's
  text at the value's place (found from PyYAML's node marks), so comments, anchors and the flow or block style
  around it stay as they are. A mapping is changed key by key; a key left out of a new mapping is removed.
- the YAML tab sends the whole `text`.

Either way the new text must parse, load (`load_config`) and validate (`validate` + `settings_coverage`, as
`agentflow validate` does) with no errors, and leave the protected settings (`PROTECTED`) exactly as they were.
Those decide which shell commands the runner runs and what fences its agents in (gates, guardrails, conditions,
an agent's command line, the environment of every session), so a dashboard token never becomes a way to change
them: they are changed in the file, in git, where a pull request shows it. A form edit is also checked to parse
back to exactly the intended data, so a text edit that went wrong is refused instead of written.

Every proposal carries the SHA-256 of the text it was made from (`base_sha256`). A save whose base is not the
file's current content is refused (`Conflict`), so two tabs, or a tab and an editor, never overwrite each other.
The file is replaced atomically (a temporary file in the same folder, then `os.replace`), never through a symlink.

The user's own file (`layers.user_config_path()`) has a second, narrower way in: `user_form_fields`,
`propose_user` and `save_user`, for the page's Your settings. It takes form changes only (no whole text), and only
to the personal keys of `USER_FIELD_KEYS`; `hitl.notify` (it runs commands), `agents.*.user_settings` (it widens
what an agent reads) and `dashboard.host` are never on it. Clearing a field (`null`) removes the key, so the pack or
the engine decides again. The same text edits keep the file's comments and anchors, the same SHA-256 check refuses
a stale base, and the rest of the file is held: once every allow-listed key is taken out, the old and the new text
parse to the same data. A new `workspace.roots` entry must be a folder that exists. The candidate text must load as
the user file (`layers.load_user_settings`) and with every live repository's pack that loads with the file on disk
(`load_config(..., user_file=...)`), and there `validate` must find no error at a key that had none with the file on
disk; an error names that repository. A symlink, a hardlink, anything that is
not a regular file, or a symlinked `agentflow` folder is never read through or written: the form shows why, read
only. A new file is created private (`0o600`), in a folder made by `safeio.ensure_dir`.
"""

from __future__ import annotations

import copy
import difflib
import errno
import hashlib
import math
import os
import re
import stat
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from agentflow import integrations, layers, platform_compat, repo_set, safeio
from agentflow.auto_merge import MERGE_METHODS
from agentflow.config import (
    CACHE_TTLS, CLAIM_REFS, CLAIM_STALE_H_MAX, KNOWN_EFFORT_LEVELS, PRICE_KEYS, QUESTION_KINDS, RESIDUAL_MODES, ROUTE_MODES, Config,
    ConfigError, Issue, load_config, _LITERAL_AT,
)
from agentflow.config_validate import validate
from agentflow.layers import PHASE_FREE_KEYS
from agentflow.vuln import SEVERITIES as VULN_SEVERITIES

__all__ = ["USER_FIELD_KEYS", "Conflict", "EditError", "Proposal", "Refused", "boards_section_on", "form_fields", "propose",
           "propose_user", "read", "read_user", "save", "save_user", "user_form_fields", "user_sha256"]

MAX_TEXT = layers.MAX_CONFIG_BYTES
MERGE_TAG = "tag:yaml.org,2002:merge"
_NULL_TAG = "tag:yaml.org,2002:null"
AGENT_FREE_KEYS = ("enabled", "models", "max_turns", "prices", "cache_ttl", "lean", "user_settings", "read_only_roles",
                  "max_turns_by_role", "session_budget_usd", "bash_output_chars")  # what a page may change in an `agents.<name>` block
_PROTECTED_KEYS = (  # top-level blocks and dotted keys: commands, fences, and paths or refs the runner reads or writes
    "version", "engine", "gates", "gates_confirmed", "gate_sets", "guardrails", "conditions", "overlays", "project",
    "phase_approval", "record_step", "resolve_step", "retro_step", "paths", "defaults.env", "defaults.env_inherit", "context.autocompact_env", "context.progress_file",
    "hitl.notify", "dashboard.host", "work_source", "skills", "starter", "policy",
    "route.lanes", "route.profiles", "autonomy.approvals", "autonomy.ramp_samples", "autonomy.precedent",
    "vuln.source", "vuln.probe", "vuln.forbid", "vuln.dependency_review", "workspace", "graph.share",
    "ci.auto_merge", "ci.keep_mergeable", "ci.max_revert_rate", "ci.auto_merge_exclude", "verify", "forge.host", "tracker.kind", "azure_boards.project",
    "azure_boards.in_progress_tag", "github.token", "lanes",
)
PROTECTED = (
    *_PROTECTED_KEYS,
    "agents.<name> (all but enabled, models, max_turns, prices, cache_ttl, lean, user_settings, read_only_roles, "
    "max_turns_by_role, session_budget_usd, bash_output_chars)",
    "phases.<name> (all but needs_approval, resolve, model, agent)",
)
_LOCK = threading.Lock()


class EditError(Exception):
    """A change that cannot be made as asked."""


class Conflict(EditError):
    """The file changed since the page read it."""


class Refused(EditError):
    """A change to a setting the page may not change."""


@dataclass
class Proposal:
    base_sha256: str
    text: str
    diff: str
    issues: list[Issue] = field(default_factory=list)
    repos: tuple[list[str], list[str]] | None = None  # a user-file proposal: the repositories a scan key adds, drops

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.level == "error"]

    @property
    def changed(self) -> bool:
        return bool(self.diff)

    def as_dict(self) -> dict:
        out = {"base_sha256": self.base_sha256, "sha256": sha256(self.text), "diff": self.diff,
               "changed": self.changed, "ok": not self.errors,
               "issues": [{"level": i.level, "path": i.path, "message": i.message} for i in self.issues]}
        if self.repos is not None:
            out["repos_added"], out["repos_dropped"] = self.repos
        return out


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read(path: Path) -> tuple[str, str]:
    """`(text, sha256)` of the config file, refusing a symlink."""
    path = Path(path)
    if path.is_symlink():
        raise EditError(f"{path} is a symlink; the dashboard edits only a regular file")
    if path.stat().st_size > MAX_TEXT:
        raise EditError(f"{path.name} is larger than {MAX_TEXT} bytes; fix it in git")
    text = path.read_text(encoding="utf-8")
    return text, sha256(text)


# --------------------------------------------------------------------------- the form's fields

# (section, key, label, kind, extra). A key whose parent block is missing from the file is left out of the form.
_INT = {"kind": "int", "min": 0}
_POS = {"kind": "int", "min": 1}
_NUM = {"kind": "number", "min": 0}
_PCT = {"kind": "int", "min": 1, "max": 100}

_SECTIONS: list[tuple[str, str, list[tuple[tuple[str, ...], str, dict]]]] = [
    ("Run defaults", "A running run picks these up when its next phase starts; the budgets are set when a run starts.", [
        (("defaults", "agent"), "Default agent", {"kind": "enum", "options": "@agents"}),
        (("defaults", "step_timeout_min"), "Step timeout (min)", _POS),
        (("defaults", "gate_timeout_min"), "Gate timeout (min)", {"kind": "number", "min": 0, "exclusive_min": True}),
        (("defaults", "fix_attempts"), "Fix attempts per gate failure", _INT),
        (("defaults", "run_budget_usd"), "Soft budget (USD, new runs): notify only",
         {"kind": "number", "min": 0, "exclusive_min": True}),
        (("defaults", "run_budget_hard_usd"), "Hard budget (USD, new runs): the run stops for approval",
         {"kind": "number", "min": 0, "exclusive_min": True}),
        (("defaults", "task_budget_usd"), "Budget per plan task (USD, 0 = off)", {"kind": "number", "min": 0}),
    ]),
    ("Recovery", "How long the runner keeps trying on its own after an outage or a failed call.", [
        (("recovery", "give_up_h"), "Give up after (h)", _NUM),
        (("recovery", "failed_attempts"), "Failed attempts", _POS),
    ]),
    ("Environment", "Checks that keep a run from waiting on the machine.", [
        (("preflight", "enabled"), "Check the machine before a run starts", {"kind": "bool"}),
        (("watchdog", "no_progress_min"), "End a session with no progress after (min, 0 = off)",
         {"kind": "number", "min": 0, "max": 1440}),
        (("watchdog", "read_only_idle_min"),
         "End a read-only session that is quiet with no tool running after (min, 0 = as above)",
         {"kind": "number", "min": 0, "max": 1440}),
    ]),
    ("Parallel build", "Plan tasks that can be built at the same time by one session's sub-agents.", [
        (("parallel", "max_subagents"), "Plan tasks a wave builds at once (1 = off, at most 6)",
         {"kind": "int", "min": 1, "max": 6}),
        (("parallel", "serial_paths"), "Paths that never go in a wave", {"kind": "list"}),
        (("parallel", "risk_veto"), "A task the plan sizer flagged risky never joins a wave", {"kind": "bool"}),
    ]),
    ("Several runs at once", "Slots give each live run its own number for ports and databases ({slot}); the queue "
                             "leaves some for you.", [
        (("slots", "count"), "Slots (1 = off, at most 16)", {"kind": "int", "min": 1, "max": 16}),
        (("queue", "human_slot"), "Slots the queue keeps free for a run you start",
         {"kind": "int", "min": 0, "max": 16}),
    ]),
    ("Usage window", "When runs stop starting new work because the plan's usage window is nearly spent; the soft mark "
                     "is your headroom.", [
        (("usage", "governor"), "Governor", {"kind": "enum", "options": ["on", "observe", "off"]}),
        (("usage", "five_hour_soft"), "5-hour soft mark: no new run or phase above it",
         {"kind": "number", "min": 0, "max": 1, "exclusive_min": True}),
        (("usage", "five_hour_hard"), "5-hour hard mark: no new session above it",
         {"kind": "number", "min": 0, "max": 1, "exclusive_min": True}),
        (("usage", "seven_day_soft"), "7-day soft mark: no new run or phase above it",
         {"kind": "number", "min": 0, "max": 1, "exclusive_min": True}),
        (("usage", "finish_first"), "Held runs go again closest to finish first", {"kind": "bool"}),
    ]),
    ("Effort", "How the runner sizes each step's reasoning effort.", [
        (("effort", "sizing"), "Size each step before it starts", {"kind": "bool"}),
        (("effort", "default"), "Level when sizing is off or fails", {"kind": "enum", "options": list(KNOWN_EFFORT_LEVELS)}),
        (("effort", "allowed"), "Levels a step may run at", {"kind": "list", "options": list(KNOWN_EFFORT_LEVELS)}),
    ]),
    ("Context", "When sessions compact or roll over.", [
        (("context", "autocompact_pct"), "Auto-compact at (%)", _PCT),
        (("context", "rollover_pct"), "Roll over at (%)", _PCT),
        (("context", "max_rollovers"), "Max rollovers", _INT),
        (("context", "max_compactions"), "Max compactions per session", _POS),
        (("context", "context_window_tokens"), "Context window (tokens)", {"kind": "int", "min": 100000}),
        (("context", "default_window_tokens"), "Default window (tokens)", _POS),
        (("context", "gate_output_lines"), "Gate output lines", _POS),
        (("context", "run_brief"), "Stable text in a cached system prompt (run brief)", {"kind": "bool"}),
        (("context", "resume_gate_lines"), "Gate lines in a fix prompt", {"kind": "int", "min": 10, "max": 1000}),
    ]),
    ("Memory", "What runs learn from earlier runs.", [
        (("memory", "lessons_max_tokens"), "Lessons per prompt (tokens, 0 = off)", {"kind": "int", "min": 0, "max": 4000}),
        (("memory", "context_max_tokens"), "Context pack per prompt (tokens, 0 = off)", {"kind": "int", "min": 0, "max": 4000}),
        (("memory", "digest_tokens"), "Retro digest size (tokens)", {"kind": "int", "min": 1000, "max": 50000}),
        (("memory", "retro_every_days"), "Days between retros (0 = manual only)", {"kind": "int", "min": 0, "max": 90}),
    ]),
    ("Knowledge graph", "The index of this repository's code and docs (`agentflow graph`).", [
        (("graph", "enabled"), "Index this repository", {"kind": "bool"}),
        (("graph", "exclude"), "Patterns left out (`.gitignore` syntax)", {"kind": "list"}),
        (("graph", "max_file_kb"), "Largest file parsed (KB)", {"kind": "int", "min": 1, "max": 4096}),
        (("graph", "build_timeout_s"), "Build at a run's start (seconds)", {"kind": "int", "min": 1, "max": 600}),
        (("graph", "precedent_max_age_days"), "Oldest run answer cited as a precedent (days)",
         {"kind": "int", "min": 1, "max": 3650}),
    ]),
    ("Issues", "What a run started from an issue does on GitHub.", [
        (("issues", "in_progress_label"), "In-progress label (empty = off)", {"kind": "text", "allow_empty": True}),
        (("issues", "comment"), "Comment when a run starts", {"kind": "bool"}),
        (("issues", "epic_labels"), "Epic labels (these get Refs, never Closes)", {"kind": "list"}),
        (("issues", "sync_label"), "Sync open issues with this label to Backlog (* = every open issue, empty = off)",
         {"kind": "text", "allow_empty": True}),
        (("issues", "sync_lane"), "Lane for a synced issue no lane label matches", {"kind": "enum", "options": "@lanes"}),
        (("issues", "lane_labels"), "Lane by issue label (first match wins)", {"kind": "map", "value_kind": "text"}),
    ]),
    # `Azure Boards` (`_BOARDS_SECTION`) follows "Issues" on a Boards repository only
    ("Vulnerabilities", "How the vuln lane takes alerts and which files count as dependency files.", [
        (("vuln", "min_severity"), "Lowest severity taken (lower alerts are refused)",
         {"kind": "enum", "options": list(VULN_SEVERITIES)}),
        (("vuln", "sync"), "Open alerts become Backlog cards", {"kind": "bool"}),
        (("vuln", "dependency_files"), "Dependency files (globs; changes outside them are named in the PR)", {"kind": "list"}),
    ]),
    ("Autonomy", "What the runner settles by itself before a human hears of it.", [
        (("autonomy", "non_blocking_severities"), "Non-blocking severities", {"kind": "list"}),
        (("autonomy", "finding_rounds"), "Finding rounds", _POS),
        (("autonomy", "residual_findings"), "Medium and high findings left after the rounds",
         {"kind": "enum", "options": list(RESIDUAL_MODES)}),
        (("autonomy", "answer_recommended"), "Take recommended answers", {"kind": "bool"}),
        (("autonomy", "human_question_kinds"), "Question kinds only a human answers",
         {"kind": "list", "options": list(QUESTION_KINDS)}),
        (("autonomy", "revert_forbidden"), "Forbidden-path reverts per step", _INT),
        (("autonomy", "resolve_kinds"), "Resolver sessions per stop kind", {"kind": "map", "value_kind": "int", "min": 1}),
        (("autonomy", "speculate"), "Phases run while the approval before them waits", {"kind": "list"}),
        (("checkpoints",), "Who answers each inner checkpoint", {"kind": "map", "value_kind": "enum", "options": ["human", "runner"]}),
    ]),
    ("Route", "How much ceremony a run's route gets, sized at its start.", [
        (("route", "mode"), "Route profiles", {"kind": "enum", "options": list(ROUTE_MODES)}),
    ]),
    ("CI", "The `ci` step in ship.", [
        (("ci", "poll_s"), "Poll every (s)", _POS),
        (("ci", "appear_min"), "Checks must appear within (min)", _NUM),
        (("ci", "timeout_min"), "Pending timeout (min)", _NUM),
        (("ci", "fix_rounds"), "Fix rounds", _INT),
        (("ci", "sync_rounds"), "Sync rounds", _INT),
        (("ci", "rerun_rounds"), "Rerun rounds", _INT),
        (("ci", "watch_max_h"), "Watch pending checks after the timeout for (h, 0 = stop)",
         {"kind": "number", "min": 0, "max": 720}),
        (("ci", "early_pr_after"), "Open the draft PR after phase (unset = after verify, or at finish with no verify phase; empty = at finish)",
         {"kind": "text", "allow_empty": True}),
        (("ci", "merge_method"), "Auto-merge method", {"kind": "enum", "options": list(MERGE_METHODS)}),
    ]),
    ("Human in the loop", "Reminders and parking.", [
        (("hitl", "remind_after_h"), "Remind after (h)", _NUM),
        (("hitl", "park_independent"), "Park a stopped task and go on", {"kind": "bool"}),
        (("hitl", "park_kinds"), "Stops that park a task", {"kind": "list"}),
        (("hitl", "digest"), "One digest line instead of a notification per stop", {"kind": "bool"}),
    ]),
    ("Dashboard", "The page reads these at once; a new port needs a dashboard restart.", [
        (("dashboard", "port"), "Port (restart)", {"kind": "int", "min": 0, "max": 65535}),
        (("dashboard", "show_done_days"), "Show done cards for (days, 0 = always)", _INT),
        (("dashboard", "done_shown"), "Done cards shown before Show all", {"kind": "int", "min": 1, "max": 1000}),
        (("dashboard", "board_refresh_s"), "Refresh the Board at most every (s)", {"kind": "number", "min": 0.5, "max": 60}),
        (("dashboard", "artifact_max_kb"), "Largest spec, plan or diff the page loads (KB)", {"kind": "int", "min": 16, "max": 8192}),
        (("dashboard", "inbox_legacy"), "Also show the old Needs-human list at the bottom of the Board", {"kind": "bool"}),
        (("dashboard", "agents", "show_exited_min"), "Show exited agents for (min)", _INT),
        (("dashboard", "agents", "idle_warn_min"), "Warn when idle for (min)", _INT),
    ]),
    ("Backlog", "Where Backlog cards come from, and claims on origin.", [
        (("dashboard", "backlog", "sync_base"), "Fast-forward the base branch", {"kind": "bool"}),
        (("dashboard", "backlog", "module_lane"), "Lane for map modules", {"kind": "enum", "options": "@lanes"}),
        (("dashboard", "backlog", "lane_labels"), "Lane labels", {"kind": "map", "value_kind": "text"}),
        (("backlog", "ignore_specs"), "Spec files that are not backlog items (globs under the specs folder)",
         {"kind": "list"}),
        (("backlog", "claims"), "Claim an item on origin when a run starts it (on an Azure Boards tracker, a run "
         "from a work item claims it on the work item)", {"kind": "bool"}),
        (("backlog", "claim_ref"), "Where a claim lives on origin (it must be branch on an Azure Repos forge)", {"kind": "enum", "options": list(CLAIM_REFS)}),
        (("backlog", "claim_stale_h"), "Show a claim as stale after (h)", {"kind": "int", "min": 1, "max": CLAIM_STALE_H_MAX}),
    ]),
]

_BOARDS_TEXT = {"kind": "text", "allow_empty": True}
_BOARDS_SECTION: tuple[str, str, list[tuple[tuple[str, ...], str, dict]]] = (
    "Azure Boards", "Which Azure Boards work items the Backlog shows, and what a run does to its work item.", [
        (("azure_boards", "sync_tag"),
         "Sync work items with this tag to Backlog (* = every item of the types below, empty = off)", _BOARDS_TEXT),
        (("azure_boards", "iteration"),
         "Iteration (@CurrentIteration = the team's current sprint, empty = every iteration)", _BOARDS_TEXT),
        (("azure_boards", "team"), "Team (empty = the project's default team)", _BOARDS_TEXT),
        (("azure_boards", "area_path"), "Area path (empty = the whole project)", _BOARDS_TEXT),
        (("azure_boards", "types"), "Work item types the Backlog shows", {"kind": "list"}),
        (("azure_boards", "type_lanes"), "Lane by work item type", {"kind": "map", "value_kind": "text"}),
        (("azure_boards", "tag_lanes"), "Lane by work item tag (beats the type's)", {"kind": "map", "value_kind": "text"}),
        (("azure_boards", "epic_types"), "Epic types (these get a mention, never a close)", {"kind": "list"}),
        (("azure_boards", "state_on_start"), "State a work item moves to when a run starts (empty = leave it)",
         _BOARDS_TEXT),
        (("azure_boards", "complete_on_merge"), "A merged PR completes the work item", {"kind": "bool"}),
        (("azure_boards", "finding_type"), "Work item type a residual review finding is filed as", {"kind": "text"}),
    ])


def boards_section_on(cfg: Config) -> bool:
    """Whether the form shows the Azure Boards section: Azure DevOps is on and this repository's tracker is Azure Boards."""
    return bool(cfg.switches.azure_devops and cfg.hosts.tracker == "azure_boards")


def _is_reference(key: tuple[str, ...], value: Any) -> bool:
    """A string starting with `@` points at another key, unless the loader keeps it as written for this key."""
    return isinstance(value, str) and value.startswith("@") and value not in _LITERAL_AT.get(".".join(key), ())


# (group id, title, the section titles it holds, in display order). Every `Agent: <name>` section joins "agents" ahead of
# its listed ones and `Phases` joins "approvals" first (`_group_of`), because neither title is fixed.
_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("runs", "Runs", ("Run defaults", "Recovery", "Environment")),
    ("agents", "Agents and models", ("Effort", "Context")),
    ("approvals", "Approvals and autonomy", ("Autonomy",)),
    ("hitl", "Human in the loop", ("Human in the loop",)),
    ("throughput", "Throughput", ("Parallel build", "Several runs at once", "Usage window", "Route")),
    ("memory", "Memory and graph", ("Memory", "Knowledge graph")),
    ("github", "GitHub", ("Issues", "Azure Boards", "CI", "Vulnerabilities")),
    ("dashboard", "Dashboard and backlog", ("Dashboard", "Backlog")),
)
_USER_GROUPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("workspace", "Workspace", ("Workspace", "Across repositories")),
    ("runs", "Runs", ("Budgets", "Usage window", "Reminders")),
    ("models", "Models", ("Models",)),
    ("dashboard", "Dashboard", ("Dashboard",)),
    ("integrations", "Integrations", ("Integrations",)),
)
_RESERVED_IDS = frozenset({"protected", "yaml"})  # the page's own tabs
_NOT_ID = re.compile(r"[^a-z0-9]+")


def section_id(title: str) -> str:
    """A section's id: its title lowercased, each run of characters outside `[a-z0-9]` turned into `-`, the `-` at
    both ends stripped (`Agent: my_agent` -> `agent-my-agent`). Making ids unique is `_arrange`'s job."""
    return _NOT_ID.sub("-", title.lower()).strip("-")


def _group_of(title: str, groups: Sequence[tuple[str, str, tuple[str, ...]]]) -> tuple[str, int]:
    """The id of the group that holds the section `title` and its rank there. `Agent: <name>` heads "agents" and
    `Phases` heads "approvals" (rank -1, so a stable sort keeps the agents in catalog order). A title no group
    names is a bug (`KeyError`)."""
    ids = {gid for gid, _, _ in groups}
    if title.startswith("Agent: ") and "agents" in ids:
        return "agents", -1
    if title == "Phases" and "approvals" in ids:
        return "approvals", -1
    for gid, _, titles in groups:
        if title in titles:
            return gid, titles.index(title)
    raise KeyError(title)


def _arrange(sections: list[dict], groups: Sequence[tuple[str, str, tuple[str, ...]]]) -> tuple[list[dict], list[dict]]:
    """`sections` in display order (by group, then rank, then catalog order), each stamped with its `group` and a
    unique `id` (`section_id`, then `-2`, `-3` ... in display order when it is taken or reserved), and the groups
    that hold a section as `{"id", "title"}`. One call is one namespace."""
    order = {gid: i for i, (gid, _, _) in enumerate(groups)}
    ranked = sorted(((*_group_of(s["title"], groups), s) for s in sections), key=lambda item: (order[item[0]], item[1]))
    taken = set(_RESERVED_IDS)
    arranged = []
    for gid, _, section in ranked:
        base = section_id(section["title"])
        sid, n = base, 1
        while sid in taken:
            n += 1
            sid = f"{base}-{n}"
        taken.add(sid)
        arranged.append({**section, "group": gid, "id": sid})
    held = {s["group"] for s in arranged}
    return arranged, [{"id": gid, "title": title} for gid, title, _ in groups if gid in held]


def _get(data: Any, key: tuple[str, ...]) -> tuple[bool, Any]:
    for part in key:
        if not isinstance(data, dict) or part not in data:
            return False, None
        data = data[part]
    return True, data


@dataclass
class _Layers:
    """The file as written and the layered config it makes: the form shows the effective values (`merged`) and
    writes only into the project file (`project`)."""
    project: dict                                  # the pack file as written
    merged: dict                                   # every layer merged, before `@` resolution (`Config.merged`)
    origins: dict[tuple[str, ...], str]            # each leaf of `merged`: its layer (`Config.layer_origins`)
    below: dict = field(default_factory=dict)      # the layers below the project merged, as they apply to it
    user_path: Path | None = None                  # the user's own file, when it sets anything
    comments: dict[tuple[str, ...], str] = field(default_factory=dict)  # each key's line comment, any layer's
    below_origins: dict[tuple[str, ...], str] = field(default_factory=dict)  # each leaf of `below`: its layer
    without_user: dict | None = None               # engine + starter + pack merged, no user file (when one sets keys)


_RANK = {"engine": 0, "project": 2, "user": 3}  # a starter (`starter:<name>`) sits between the engine and the pack


def _layers(path: Path, text: str) -> _Layers:
    """The layered view of the pack at `path`, whose text is `text`. A user file the pack refuses is left out; a
    pack that does not load at all falls back to the file alone, as the form was before the layers."""
    try:  # every walk below copies each alias out: refuse an unbounded file before any of them
        project = layers.parse_config(text) or {}
    except layers.ConfigRefused as refused:
        raise EditError(f"{path.name} {refused}; fix it in git") from refused
    project = project if isinstance(project, dict) else {}
    comments = _comments(text)
    try:
        cfg = load_config(path)
    except ConfigError:
        try:  # a user file that does not load against this pack: the engine and the pack still do
            cfg = load_config(path, user=False)
        except ConfigError:
            return _Layers(project, project, {key: "project" for key in layers.leaf_keys(project)}, comments=comments)
    stack = layers.base_layers(cfg.merged.get("starter"))  # the engine defaults, then the pack's starter
    below, below_origins = layers.merge(stack)
    if layers.owns_workflow(project):  # the pack writes the whole workflow: none of the engine's applies to it
        for key in layers.WORKFLOW_KEYS:
            below.pop(key, None)
        below_origins = {leaf: origin for leaf, origin in below_origins.items() if leaf[0] not in layers.WORKFLOW_KEYS}
    user_path = layers.user_config_path() if "user" in cfg.layer_origins.values() else None
    without_user = None
    if user_path is not None:  # D14: what the pack alone gives, for the row of a value the user file overrides
        try:
            without_user = load_config(path, user=False).merged
        except ConfigError:  # the pack loads only with the user file, which the page reports elsewhere
            pass
    every: dict[tuple[str, ...], str] = {}
    for layer in stack:  # bottom-up: a higher layer's comment on the same key wins
        every.update(_comments(layer.path.read_text(encoding="utf-8")))
    every.update(comments)
    if user_path is not None:
        try:
            every.update(_comments(user_path.read_text(encoding="utf-8")))
        except OSError:
            pass
    return _Layers(project, cfg.merged, cfg.layer_origins, below, user_path, every, below_origins, without_user)


def _under(origins: dict[tuple[str, ...], str], key: tuple[str, ...]) -> list[str]:
    return [origin for leaf, origin in origins.items() if leaf[:len(key)] == key]


def _source(lay: _Layers, key: tuple[str, ...]) -> str:
    """The layer a field's value comes from; a mapping's, the highest layer among its entries. A key no layer
    sets is the project's to set."""
    under = _under(lay.origins, key)
    if not under or not _get(lay.merged, key)[0]:
        return "project"
    return max(under, key=lambda origin: _RANK.get(origin, 1))


def _below_source(lay: _Layers, key: tuple[str, ...]) -> str:
    """The layer a pack line overrides: the highest among the layers below the pack that set the key (a mapping's,
    the highest among its entries). `engine` or `starter:<name>`."""
    return max(_under(lay.below_origins, key), key=lambda origin: _RANK.get(origin, 1), default="engine")


def _catalog(raw: dict, *, boards: bool = False) -> list[dict]:
    """The form's sections, each with its fields' definitions (no values yet). `boards` adds the Azure Boards section
    after "Issues"."""
    sections = []
    for title, note, rows in _SECTIONS:
        fields = [{"key": list(key), "label": label, **extra} for key, label, extra in rows]
        sections.append({"title": title, "note": note, "fields": fields})
        if boards and title == "Issues":
            title, note, rows = _BOARDS_SECTION
            sections.append({"title": title, "note": note,
                             "fields": [{"key": list(key), "label": label, **extra} for key, label, extra in rows]})
    for name, spec in (raw.get("agents") or {}).items():
        if not isinstance(spec, dict):
            continue
        fields = [
            {"key": ["agents", name, "enabled"], "label": "Enabled", "kind": "bool"},
            {"key": ["agents", name, "models"], "label": "Model by role", "kind": "map", "value_kind": "text"},
            {"key": ["agents", name, "max_turns"], "label": "Max turns", "kind": "int", "min": 1},
            {"key": ["agents", name, "read_only_roles"], "label": "Read-only roles (no edits, no tests)", "kind": "list"},
            {"key": ["agents", name, "prices"], "label": "Prices (USD per 1M tokens)", "kind": "table",
             "columns": list(PRICE_KEYS), "value_kind": "number", "min": 0},
        ]
        if name == "claude":  # the cache and session keys are read by the claude agent alone
            fields += [
                {"key": ["agents", name, "cache_ttl"], "label": "Prompt-cache lifetime", "kind": "enum",
                 "options": list(CACHE_TTLS)},
                {"key": ["agents", name, "lean"], "label": "Lean sessions (no project MCP servers)", "kind": "bool"},
                {"key": ["agents", name, "user_settings"], "label": "Read my own settings and agents", "kind": "bool"},
                {"key": ["agents", name, "max_turns_by_role"], "label": "Max turns by role (0 = no cap)", "kind": "map",
                 "value_kind": "int", "min": 0},
                {"key": ["agents", name, "session_budget_usd"], "label": "Spend cap per session by role (USD, 0 = no cap)",
                 "kind": "map", "value_kind": "number", "min": 0},
                {"key": ["agents", name, "bash_output_chars"], "label": "Shell output cap (chars, 0 = the CLI's own)",
                 "kind": "int", "min": 0, "max": 1000000},
            ]
        sections.append({"title": f"Agent: {name}", "note": "Models by role, and the turn limit for the roles "
                         "the turn map by role does not name. Its command line is protected.", "fields": fields})
    phase_fields = []
    for name, phase in (raw.get("phases") or {}).items():
        if not isinstance(phase, dict):
            continue
        phase_fields.append({"key": ["phases", name, "needs_approval"], "label": f"{name}: a human approves",
                             "kind": "bool", "row": name, "column": "A human approves"})
        phase_fields.append({"key": ["phases", name, "resolve"], "label": f"{name}: resolver first", "kind": "bool",
                             "row": name, "column": "Resolver first"})
        model = phase.get("model")
        if isinstance(model, dict):
            phase_fields.append({"key": ["phases", name, "model"], "label": f"{name}: model by role", "kind": "map",
                                 "value_kind": "text", "row": name, "column": "Model (by role)"})
        else:
            phase_fields.append({"key": ["phases", name, "model"], "label": f"{name}: model", "kind": "text",
                                 "optional": True, "row": name, "column": "Model (by role)"})
    if phase_fields:
        sections.append({"title": "Phases", "note": "A phase's steps are the workflow: change them in the file.",
                         "layout": "table", "fields": phase_fields})
    return sections


def _options(field_def: dict, raw: dict) -> list[str] | None:
    options = field_def.get("options")
    if options == "@agents":
        return [str(k) for k in (raw.get("agents") or {})]
    if options == "@lanes":
        return [str(k) for k in (raw.get("lanes") or [])]
    return options


_INHERITED_ENTRY = "An entry from a lower layer can't be removed here: write `<name>: null` for it in the YAML tab."


def form_fields(path: Path, *, boards: bool = False) -> dict:
    """What the Settings page shows: the file's text and hash, the form (each field with its effective value, the
    layer it comes from, whether the file states it, and the line comment on it in any layer's file), and the
    protected settings with the layer each comes from when that is not the pack. `boards` (`boards_section_on` of the
    loaded config) adds the Azure Boards section."""
    text, digest = read(path)
    lay = _layers(path, text)
    index = _field_index(lay, boards=boards)
    sections = []
    for section in _catalog(lay.merged, boards=boards):
        fields = []
        for fdef in section["fields"]:
            key = tuple(fdef["key"])
            parent_ok, _ = _get(lay.merged, key[:-1])
            if not parent_ok:
                continue
            _, value = _get(lay.merged, key)
            item = {**index[key], "value": value, "present": _get(lay.project, key)[0], "source": _source(lay, key),
                    "help": lay.comments.get(key, "")}
            below_has, below_value = _get(lay.below, key)
            if item["present"] and below_has:  # the pack's line overrides a lower layer: say what it overrides
                item["inherited"], item["inherited_source"] = below_value, _below_source(lay, key)
            if "user" in _under(lay.origins, key):  # D14: the pack's own answer, for "over this pack's N"
                item["pack_value"] = _get(lay.without_user, key)[1] if lay.without_user is not None else None
            if item["kind"] in ("map", "table") and any(_RANK.get(o, 1) < _RANK["project"] for o in _under(lay.origins, key)):
                item["help"] = f"{item['help'].rstrip('.')}. {_INHERITED_ENTRY}" if item["help"] else _INHERITED_ENTRY
            if not item.get("readonly") and _is_reference(key, value):
                item["readonly"] = "a reference to another key; change it in the YAML tab"
            item["target"] = "project"
            fields.append(item)
        if fields:
            sections.append({**section, "fields": fields})
    sections, groups = _arrange(sections, _GROUPS)
    sources = {dotted: _source(lay, tuple(dotted.split("."))) for dotted in _PROTECTED_KEYS}
    return {"path": str(path), "sha256": digest, "text": text, "groups": groups, "sections": sections,
            "protected": list(PROTECTED),
            "protected_sources": {dotted: src for dotted, src in sources.items() if src != "project"}}


def _field_index(lay: _Layers, *, boards: bool = False) -> dict[tuple[str, ...], dict]:
    """Every field the form may hold, with its options and, for a value the user's own file sets (or a mapping
    with an entry from it), why it is read-only: the page never writes a personal value into the pack."""
    index = {}
    for section in _catalog(lay.merged, boards=boards):
        for fdef in section["fields"]:
            fdef = {**fdef}
            options = _options(fdef, lay.merged)
            if options is not None:
                fdef["options"] = options
            key = tuple(fdef["key"])
            if "user" in _under(lay.origins, key):
                fdef["readonly"] = f"set in your user config ({lay.user_path}), which overrides the pack"
                if key in USER_FIELD_KEYS:
                    fdef["hint"] = "change it under Your settings"
            index[key] = fdef
    return index


def _number_ok(value: Any, fdef: dict, whole: bool) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if whole and not isinstance(value, int):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    low, high = fdef.get("min"), fdef.get("max")
    if low is not None and (value <= low if fdef.get("exclusive_min") else value < low):
        return False
    return high is None or value <= high


def _check_value(fdef: dict, value: Any) -> str | None:
    """Why `value` does not fit the field, or None."""
    kind = fdef["kind"]
    label = fdef["label"]
    if value is None and fdef.get("optional"):
        return None
    if kind == "bool":
        return None if isinstance(value, bool) else f"{label} must be true or false"
    if kind in ("int", "number"):
        if _number_ok(value, fdef, kind == "int"):
            return None
        bounds = [f">{'' if fdef.get('exclusive_min') else '='} {fdef['min']}"] if "min" in fdef else []
        bounds += [f"<= {fdef['max']}"] if "max" in fdef else []
        what = "a whole number" if kind == "int" else "a number"
        return f"{label} must be {what}" + (f" ({', '.join(bounds)})" if bounds else "")
    if kind in ("text", "enum"):
        empty_ok = kind == "text" and fdef.get("allow_empty") and value == ""
        if not isinstance(value, str) or not (value.strip() or empty_ok) or "\n" in value or len(value) > 500:
            return f"{label} must be one line of text"
        if kind == "enum" and value not in fdef["options"]:
            return f"{label} must be one of {', '.join(fdef['options'])}"
        return None
    if kind == "list":
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() and "\n" not in v for v in value):
            return f"{label} must be a list of one-line texts"
        if fdef.get("options") and any(v not in fdef["options"] for v in value):
            return f"{label} may only hold {', '.join(fdef['options'])}"
        return None
    if kind == "records":
        if not isinstance(value, list) or len(value) > fdef.get("max", 32):
            return f"{label} must be a list of at most {fdef.get('max', 32)} entries"
        if not all(isinstance(v, dict) and set(v) <= set(fdef["fields"]) for v in value):
            return f"{label} must hold mappings with only {', '.join(fdef['fields'])} keys"
        return None
    if kind == "map":
        if not isinstance(value, dict) or not all(isinstance(k, str) and k.strip() and "\n" not in k for k in value):
            return f"{label} must map names to values"
        inner = {"kind": fdef.get("value_kind", "text"), "label": f"each value of {label}", "min": fdef.get("min")}
        if inner["min"] is None:
            inner.pop("min")
        if "options" in fdef:
            inner["options"] = fdef["options"]
        for v in value.values():
            problem = _check_value(inner, v)
            if problem:
                return problem
        return None
    if kind == "table":
        if not isinstance(value, dict) or not all(isinstance(k, str) and k.strip() and "\n" not in k for k in value):
            return f"{label} must map names to rows"
        columns = fdef["columns"]
        for name, row in value.items():
            if not isinstance(row, dict) or set(row) != set(columns):
                return f"{label}: {name} must hold exactly {', '.join(columns)}"
            for column in columns:
                cell = {"kind": fdef["value_kind"], "label": f"{label}: {name} {column}", "min": fdef["min"]}
                problem = _check_value(cell, row[column])
                if problem:
                    return problem
        return None
    return f"{label} cannot be changed here"


# --------------------------------------------------------------------------- proposals


def propose(path: Path, base_sha256: str, *, changes: list | None = None, text: str | None = None,
            repo: Path | None = None, boards: bool = False) -> Proposal:
    """The text a save would write and what `validate` says about it; raises `Conflict`, `Refused`, `EditError`.
    `boards` is the form's flag (`form_fields`): the Azure Boards keys are form fields only when it is true."""
    current, digest = read(path)
    if base_sha256 != digest:
        raise Conflict("config.yaml changed since the page loaded it; reload the Settings page and redo the change")
    if (changes is None) == (text is None):
        raise EditError("send either changes (from the form) or text (from the YAML tab)")
    if text is not None:
        if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_TEXT:
            raise EditError(f"text must be at most {MAX_TEXT} bytes")
        new_text = text.replace("\r\n", "\n")
    else:
        new_text = _apply_form(current, changes, path, boards=boards)
    issues = _check(path, new_text, repo or path.parent)
    diff = "".join(difflib.unified_diff(current.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                        "config.yaml", "config.yaml (new)"))
    return Proposal(digest, new_text, diff, issues)


def save(path: Path, proposal: Proposal) -> str:
    """Write a checked proposal; the new SHA-256. Raises `Conflict` if the file changed meanwhile."""
    if proposal.errors:
        raise EditError("the change does not validate: " + "; ".join(f"{i.path}: {i.message}" for i in proposal.errors))
    path = Path(path)
    with _LOCK:
        _, digest = read(path)
        if digest != proposal.base_sha256:
            raise Conflict("config.yaml changed since the page loaded it; reload the Settings page and redo the change")
        mode = path.stat().st_mode & 0o777
        fd, temp = tempfile.mkstemp(prefix=".config-", suffix=".yaml.tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(proposal.text)
            os.chmod(temp, mode)
            os.replace(temp, path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
    return sha256(proposal.text)


def _check(path: Path, new_text: str, repo: Path) -> list[Issue]:
    """Load and validate `new_text` beside `path` (so `prompts/` resolves), and hold the protected settings.

    The protected settings are compared after `@` resolution, once per way both the file on disk and the new text
    load: without the user's own file, and with it. Each pair sees the same engine defaults and the same user file
    on both sides, so a change that only a reference reaches still shows. A user file that does not load against
    the file on disk (it names another repository's agent) leaves the user-less pair, and a pack on disk that loads
    only with the user file leaves the other: then the new pack's protected values must also be the same with and
    without the user file, and they are held as written too. A new text that loads only with the user file is an error: it would
    break for a teammate and for CI. When no pair loads (the file on disk loads neither way, or only the way the
    new text does not), the protected settings are held as written: a broken file can be repaired here, but not
    by changing a protected setting."""
    try:  # refused before any load or comparison: each one copies every alias out
        parsed = layers.parse_config(new_text)
    except layers.ConfigRefused as refused:
        return [Issue("error", "", f"config.yaml {refused}")]
    except yaml.YAMLError as exc:
        return [Issue("error", "", f"not valid YAML: {exc}")]
    if not isinstance(parsed, dict):
        return [Issue("error", "", "the file must hold a mapping at the top level")]
    fd, temp = tempfile.mkstemp(prefix=".config-check-", suffix=".yaml", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(new_text)
        try:
            new_cfg = load_config(Path(temp))  # validated as a run would load it: with the user's own file
        except ConfigError as exc:
            _hold_unloadable(path, parsed)  # a pack format or engine change does not load: it is still refused
            return [Issue("error", exc.path, exc.message)]
        needs_user: ConfigError | None = None
        try:
            new_alone: dict | None = load_config(Path(temp), user=False).raw
        except ConfigError as exc:
            needs_user, new_alone = exc, None
        from agentflow.guards import settings_coverage

        issues = validate(new_cfg, repo) + settings_coverage(new_cfg, repo)
    finally:
        Path(temp).unlink(missing_ok=True)
    old_alone, old_user = _raw_or_none(path, user=False), _raw_or_none(path, user=True)
    pairs = [(old, new) for old, new in ((old_alone, new_alone), (old_user, new_cfg.raw))
             if old is not None and new is not None]
    changed = [key for old, new in pairs for key in _protected_changes(old, new)]
    if not pairs:  # the file on disk loads neither way, or only the way the new text does not: hold it as written
        changed += _written_changes(path, parsed)
    if old_alone is None and old_user is not None and new_alone is not None:
        # The file on disk needs the user file, so only the pair with it was compared, and there a key the user
        # file overrides resolves to the user's value on both sides. The new pack must not make a protected value
        # depend on the personal file (`hitl.notify` is itself personal), and it is also held as written.
        changed += [key for key in _protected_changes(new_alone, new_cfg.raw) if key != "hitl.notify"]
        changed += _written_changes(path, parsed)
        if _get(new_alone, ("hitl", "notify")) != _get(parsed, ("hitl", "notify")):  # a reference could change it
            changed.append("hitl.notify")
    changed = list(dict.fromkeys(changed))
    if changed:
        raise Refused("these settings are protected and can only be changed in the file, in git: " + ", ".join(changed))
    if needs_user is not None:
        where = f" ({needs_user.path}: {needs_user.message})" if needs_user.path else f" ({needs_user.message})"
        return [Issue("error", needs_user.path, "the pack must load without your personal user file: it would break "
                      "for teammates and CI" + where), *issues]
    return issues


def _written_changes(path: Path, parsed: dict) -> list[str]:
    """The protected settings `parsed` changes compared with the file on disk, both as written (no layers, no
    `@` resolution)."""
    try:
        text = layers.read_config_text(path)
        old = layers.parse_config(text) if text is not None else None
    except (OSError, yaml.YAMLError, RecursionError, ValueError):  # unreadable, refused or not YAML: nothing to hold
        return []
    return _protected_changes(old if isinstance(old, dict) else {}, parsed)


def _raw_or_none(path: Path, *, user: bool) -> dict | None:
    try:
        return load_config(path, user=user).raw
    except ConfigError:
        return None


def _hold_unloadable(path: Path, parsed: dict) -> None:
    """Refuse a text that changes a protected setting even when it no longer loads, comparing it as written with
    the file as written (a loaded config's `@` references are resolved, the new text's are not). It holds whatever
    the file on disk loads: one that loads neither way can be repaired, but not by changing a protected setting."""
    changed = _written_changes(path, parsed)
    if changed:
        raise Refused("these settings are protected and can only be changed in the file, in git: " + ", ".join(changed))


def _protected_view(raw: dict) -> dict[str, Any]:
    view: dict[str, Any] = {}
    for dotted in _PROTECTED_KEYS:
        view[dotted] = _get(raw, tuple(dotted.split(".")))
    agents: dict = raw["agents"] if isinstance(raw.get("agents"), dict) else {}
    view["agents (names)"] = sorted(agents)
    for name, spec in agents.items():
        spec = spec if isinstance(spec, dict) else {"": spec}
        view[f"agents.{name}"] = {k: v for k, v in spec.items() if k not in AGENT_FREE_KEYS}
    phases: dict = raw["phases"] if isinstance(raw.get("phases"), dict) else {}
    view["phases (names and order)"] = list(phases)
    for name, phase in phases.items():
        phase = phase if isinstance(phase, dict) else {"": phase}
        view[f"phases.{name}"] = {k: v for k, v in phase.items() if k not in PHASE_FREE_KEYS}
    return view


def _protected_changes(old: dict, new: dict) -> list[str]:
    before, after = _protected_view(old), _protected_view(new)
    return [key for key in dict.fromkeys([*before, *after]) if before.get(key) != after.get(key)]


# --------------------------------------------------------------------------- form changes as text edits


def _changes_list(changes: Any) -> list:
    if not isinstance(changes, list) or not changes:
        raise EditError("changes must be a non-empty list")
    return changes


def _apply_form(text: str, changes: Any, path: Path, *, boards: bool = False) -> str:
    """`text` (the pack at `path`) with the form's `changes` written into it (`_apply_changes`)."""
    _changes_list(changes)
    lay = _layers(path, text)
    return _apply_changes(text, changes, lay, _field_index(lay, boards=boards))


def _apply_changes(text: str, changes: Any, lay: _Layers, index: dict[tuple[str, ...], dict]) -> str:
    """`text` (the file `lay.project` was parsed from) with the form's `changes` written into it. A key must be in
    `index` and its value must fit that field. A field is checked against the layered config, and only what the file
    itself must state is written: a mapping's entries that differ from the layers below it, or that the file already
    states. A `null` removes the pack's own line (and any parent it leaves empty), so the key falls back to the layers
    below; it is refused when the pack has no such line or nothing below sets the key. The new text must parse back
    to exactly the intended data."""
    _changes_list(changes)
    expected = copy.deepcopy(lay.project)
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"key", "value"}:
            raise EditError("each change is an object with exactly key and value")
        key = change["key"]
        if not isinstance(key, list) or not all(isinstance(k, str) for k in key) or tuple(key) not in index:
            raise Refused(f"{key!r} is not a setting this page can change; use the YAML tab")
        fdef = index[tuple(key)]
        if fdef.get("readonly"):
            raise Refused(f"{'.'.join(key)} cannot be changed here: {fdef['readonly']}")
        present, old_value = _get(lay.merged, tuple(key))  # an inherited reference is one too
        if present and _is_reference(tuple(key), old_value):
            raise Refused(f"{'.'.join(key)} is a reference to another key; change it in the YAML tab")
        if change["value"] is None and not fdef.get("optional"):  # a null removes the pack's own line
            _null_removal(lay, tuple(key))
            text = _prune_empty(_edit(text, tuple(key), _DELETE), tuple(key))
            _drop_emptied(expected, tuple(key))
            continue
        problem = _check_value(fdef, change["value"])
        if problem:
            raise EditError(problem)
        value = change["value"]
        if fdef["kind"] in ("map", "table") and value is not None:
            value = _own_entries(lay, tuple(key), value)
            if value is None:  # every entry is what the layers below already say: nothing to write
                continue
        if value is None:
            text = _edit(text, tuple(key), _DELETE)
            _drop(expected, tuple(key))
        else:
            text = _set_deep(text, tuple(key), value)
            _put(expected, tuple(key), value)
    if (yaml.safe_load(text) or {}) != expected:
        raise EditError("the change could not be made while keeping the file's layout; make it in the YAML tab")
    return text


def _null_removal(lay: _Layers, key: tuple[str, ...]) -> None:
    """Refuse a `null` that has no line to remove, or whose removal would leave no value: the pack's line goes back
    to what a layer below it says, so one of them must say something."""
    dotted = ".".join(key)
    if not _get(lay.project, key)[0]:
        raise EditError(f"{dotted} is not in the pack; there is no line to remove")
    if not _get(lay.below, key)[0]:
        raise EditError(f"nothing below the pack sets {dotted}; give it a value")


def _drop_emptied(data: dict, key: tuple[str, ...]) -> None:
    """Drop `key` from `data`, then each parent the drop left an empty mapping, deepest first (as `_prune_empty`)."""
    _drop(data, key)
    for depth in range(len(key) - 1, 0, -1):
        present, parent = _get(data, key[:depth])
        if not present or parent != {}:
            break
        _drop(data, key[:depth])


def _own_entries(lay: _Layers, key: tuple[str, ...], value: dict) -> dict | None:
    """The entries of a mapping the pack must state: those it states already, and those whose value differs from
    the merge of the layers below it. None when the pack states no such mapping and there is nothing to add."""
    _, below = _get(lay.below, key)
    below = below if isinstance(below, dict) else {}
    stated, mine = _get(lay.project, key)
    mine = mine if isinstance(mine, dict) else {}
    own = {name: entry for name, entry in value.items()
           if name in mine or name not in below or type(below[name]) is not type(entry) or below[name] != entry}
    # a `null` the pack states deletes an inherited entry, which the page therefore never shows: keep it deleted
    own |= {name: None for name, entry in mine.items() if entry is None and name not in value}
    return own if own or stated else None


def _put(data: dict, key: tuple[str, ...], value: Any) -> None:
    for part in key[:-1]:
        if data.get(part) is None:  # a missing parent, or a null one (`workspace:` with only comments under it)
            data[part] = {}
        data = data[part]
    data[key[-1]] = copy.deepcopy(value)


def _drop(data: dict, key: tuple[str, ...]) -> None:
    present, parent = _get(data, key[:-1])
    if present and isinstance(parent, dict):
        parent.pop(key[-1], None)


_DELETE = object()


def _set_deep(text: str, key: tuple[str, ...], value: Any) -> str:
    """Set `key` to `value`; a mapping value is set key by key, so the block's own layout stays."""
    present, old = _get(yaml.safe_load(text) or {}, key)
    if present and isinstance(old, dict) and isinstance(value, dict):
        for child in old:
            if child not in value:
                text = _edit(text, (*key, str(child)), _DELETE)
        for child, inner in value.items():
            if child in old and old[child] == inner:
                continue
            text = _set_deep(text, (*key, child), inner)
        return text
    if present and old == value and type(old) is type(value):
        return text
    return _edit(text, key, value)


def _render(value: Any) -> str:
    """`value` as YAML that is safe anywhere a flow-context value may stand (one line)."""
    out = yaml.safe_dump([value], default_flow_style=True, width=1 << 30, allow_unicode=True, sort_keys=False).strip()
    if not (out.startswith("[") and out.endswith("]")) or "\n" in out:
        raise EditError(f"cannot write {value!r} on one line")
    return out[1:-1].strip()


def _shared_nodes(root: Node) -> set[int]:
    """Ids of nodes reached more than once (an anchor with aliases), and of everything inside them."""
    counts: dict[int, int] = {}

    def count(node: Node) -> None:
        counts[id(node)] = counts.get(id(node), 0) + 1
        if counts[id(node)] == 1:
            for child in _children(node):
                count(child)

    count(root)
    return {id(inner) for node in _all_nodes(root) if counts[id(node)] > 1 for inner in _all_nodes(node)}


def _children(node: Node) -> list[Node]:
    if isinstance(node, MappingNode):
        return [n for pair in node.value for n in pair]
    if isinstance(node, SequenceNode):
        return list(node.value)
    return []


def _all_nodes(root: Node) -> list[Node]:
    out, stack, seen = [], [root], set()
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        out.append(node)
        stack.extend(_children(node))
    return out


def _entry(mapping: MappingNode, key: str) -> tuple[int, Node, Node] | None:
    for i, (k, v) in enumerate(mapping.value):
        if isinstance(k, ScalarNode) and k.tag != MERGE_TAG and k.value == key:
            return i, k, v
    return None


def _last_end(node: Node) -> int:
    """The text index just after the last character that belongs to `node`'s value."""
    if isinstance(node, (MappingNode, SequenceNode)) and not node.flow_style and node.value:
        last = node.value[-1]
        return _last_end(last[1] if isinstance(node, MappingNode) else last)
    return node.end_mark.index


def _line_start(text: str, index: int) -> int:
    return text.rfind("\n", 0, index) + 1


def _line_end(text: str, index: int) -> int:
    end = text.find("\n", index)
    return len(text) if end == -1 else end


def _edit(text: str, key: tuple[str, ...], value: Any) -> str:
    """One text edit: replace, add (with any missing parents) or delete (`_DELETE`) the value at `key`. A document
    with no node (empty, or comments only) takes the key on a new line at its end, and a parent whose value is null
    (a key with nothing, or only comments, under it) takes the rest of the key as a flow mapping."""
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    if root is None:
        if value is _DELETE:
            return text
        nested: Any = value
        for inner in reversed(key[1:]):
            nested = {inner: nested}
        lead = "" if not text or text.endswith("\n") else "\n"
        return f"{text}{lead}{_render(key[0])}: {_render(nested)}\n"
    if not isinstance(root, MappingNode):
        raise EditError("the file must hold a mapping at the top level")
    shared = _shared_nodes(root)
    node: MappingNode = root
    for depth, part in enumerate(key):
        if id(node) in shared:
            raise EditError(f"{'.'.join(key)} sits in an anchored block used elsewhere; change it in the YAML tab")
        found = _entry(node, part)
        last = depth == len(key) - 1
        if found is None:
            if value is _DELETE:
                return text
            rest = key[depth + 1:]
            nested = value
            for inner in reversed(rest):
                nested = {inner: nested}
            return _add(text, node, part, nested)
        index, knode, vnode = found
        if last:
            if id(vnode) in shared:
                raise EditError(f"{'.'.join(key)} is anchored and used elsewhere; change it in the YAML tab")
            if value is _DELETE:
                return _delete(text, node, index)
            return _replace(text, vnode, value, knode)
        if not isinstance(vnode, MappingNode):
            if value is _DELETE:
                return text
            if isinstance(vnode, ScalarNode) and vnode.tag == _NULL_TAG and id(vnode) not in shared:
                nested = value
                for inner in reversed(key[depth + 1:]):
                    nested = {inner: nested}
                return _replace(text, vnode, nested)
            raise EditError(f"{'.'.join(key[:depth + 1])} is not a mapping")
        node = vnode
    return text


def _replace(text: str, node: Node, value: Any, key: Node | None = None) -> str:
    start, end = node.start_mark.index, _last_end(node)
    if (key is not None and isinstance(node, (MappingNode, SequenceNode)) and not node.flow_style
            and node.start_mark.line > key.end_mark.line and node.start_mark.column <= key.start_mark.column):
        # A block value no deeper than its key (`roots:` then `- a` in the key's column, as PyYAML writes a list):
        # a one-line value can't stand where its first entry did, so it goes right after the key's colon, and the
        # comments between the two lines stay.
        colon = text.find(":", key.end_mark.index, start)
        if colon == -1:
            raise EditError("cannot find the colon after a key")
        return text[:colon + 1] + " " + _render(value) + text[colon + 1:_line_start(text, start) - 1] + text[end:]
    gap = " " if isinstance(node, ScalarNode) and start == end else ""  # an implicit null, right after its colon
    return text[:start] + gap + _render(value) + text[end:]


def _add(text: str, mapping: MappingNode, key: str, value: Any) -> str:
    entry = f"{_render(key)}: {_render(value)}"
    if mapping.flow_style:
        close = mapping.end_mark.index - 1
        if text[close] != "}":
            raise EditError("cannot find the end of a flow mapping")
        if mapping.value:
            at = _last_end(mapping.value[-1][1])
            return text[:at] + ", " + entry + text[at:]
        return text[:close] + entry + text[close:]
    if not mapping.value:
        raise EditError("cannot add to an empty block")
    column = mapping.value[0][0].start_mark.column
    at = _line_end(text, _last_end(mapping.value[-1][1]))
    return text[:at] + "\n" + " " * column + entry + text[at:]


def _delete(text: str, mapping: MappingNode, index: int) -> str:
    knode, vnode = mapping.value[index]
    if mapping.flow_style:
        if index + 1 < len(mapping.value):
            return text[:knode.start_mark.index] + text[mapping.value[index + 1][0].start_mark.index:]
        if index > 0:
            return text[:_last_end(mapping.value[index - 1][1])] + text[_last_end(vnode):]
        return text[:knode.start_mark.index] + text[_last_end(vnode):]
    if len(mapping.value) == 1:
        return text[:knode.start_mark.index] + "{}" + text[_last_end(vnode):]
    start = _line_start(text, knode.start_mark.index)
    if text[start:knode.start_mark.index].strip():
        raise EditError("cannot remove a key that shares its line with another")
    end = _line_end(text, _last_end(vnode))
    return text[:start] + text[min(end + 1, len(text)):]


def _comments(text: str) -> dict[tuple[str, ...], str]:
    """The comment at the end of each key's line (`key: value   # this`), by key path."""
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError:
        return {}
    out: dict[tuple[str, ...], str] = {}

    def walk(node: Node, path: tuple[str, ...]) -> None:
        if not isinstance(node, MappingNode):
            return
        for k, v in node.value:
            if not isinstance(k, ScalarNode) or k.tag == MERGE_TAG:
                continue
            here = (*path, k.value)
            line_end = _line_end(text, k.end_mark.index)
            after = v.end_mark.index if v.start_mark.line == k.start_mark.line and v.end_mark.line == k.start_mark.line \
                else k.end_mark.index
            tail = text[min(after, line_end):line_end]
            hash_at = tail.find("#")
            if hash_at != -1 and (hash_at == 0 or tail[hash_at - 1] in " \t"):
                out[here] = tail[hash_at + 1:].strip()
            walk(v, here)

    walk(root, ())
    return out


# --------------------------------------------------------------------------- the user file: Your settings

_LINES = {"kind": "list", "lines": True}  # one entry per line on the page
_MODELS = {"kind": "map", "value_kind": "text"}
# (title, note, rows). A row with no label and no extra takes both from the pack form's `_SECTIONS`, so a key the
# pack form already has is defined once. These rows are the allow-list (`USER_FIELD_KEYS`): nothing else is written.
_USER_SECTIONS: list[tuple[str, str, list[tuple[tuple[str, ...], str | None, dict | None]]]] = [
    ("Workspace", "The folders whose repositories the dashboard lists; a change takes effect at once.", [
        (("workspace", "roots"), "Folders that hold repositories (absolute or ~/ paths)", _LINES),
        (("workspace", "repos"), "Single repositories (absolute or ~/ paths)", _LINES),
        (("workspace", "exclude"), "Leave out (a path, or a bare folder name)", _LINES),
        (("workspace", "depth"),
         f"Folder levels searched below each root for repositories (empty = {layers.DEFAULT_WORKSPACE_DEPTH})",
         {"kind": "int", "min": 1, "max": layers.MAX_WORKSPACE_DEPTH}),
        (("workspace", "default"),
         "Repository the dashboard opens on (its path; empty = the one you start it in)", {"kind": "text"}),
    ]),
    ("Across repositories", "Machine-wide, read by each run when it needs them; no restart.", [
        (("workspace", "max_active_runs"),
         "Most runs working at once on this machine: agent sessions and gates (empty = no cap)",
         {"kind": "int", "min": 1, "max": layers.MAX_ACTIVE_RUNS}),
        (("workspace", "digest"),
         "One notification line over every repository (replaces each repository's digest)", {"kind": "bool"}),
        (("workspace", "graph"),
         "Index and link every repository of the workspace, with or without an agentflow pack", {"kind": "bool"}),
        (("workspace", "graph_refresh"), "Keep the indexes current",
         {"kind": "enum", "options": list(layers.REFRESH_VALUES)}),
    ]),
    ("Dashboard", "The page reads these at once; a new port needs a dashboard restart.", [
        (("dashboard", "port"), None, None),
        (("dashboard", "board_refresh_s"), None, None),
        (("dashboard", "done_shown"), None, None),
    ]),
    ("Budgets", "Your own budgets, over every repository's; they are set when a run starts.", [
        (("defaults", "run_budget_usd"), None, None),
        (("defaults", "run_budget_hard_usd"), None, None),
        (("defaults", "task_budget_usd"), None, None),
    ]),
    ("Usage window", "When runs stop starting new work because the plan's usage window is nearly spent; the soft mark "
                     "is your headroom.", [
        (("usage", "governor"), None, None),
        (("usage", "five_hour_soft"), None, None),
        (("usage", "five_hour_hard"), None, None),
        (("usage", "seven_day_soft"), None, None),
        (("usage", "finish_first"), None, None),
    ]),
    ("Reminders", "When a run that waits on you reminds you again.", [
        (("hitl", "remind_after_h"), None, None),
    ]),
    ("Models", "Your model for each role, by agent; a role you leave out keeps the pack's or the engine's.", [
        (("agents", "claude", "models"), "claude: model by role", _MODELS),
        (("agents", "codex", "models"), "codex: model by role", _MODELS),
    ]),
    ("Integrations", "Which hosts this machine uses; a change takes effect at the next command, with no restart.", [
        (("github", "enabled"), "GitHub", {"kind": "bool"}),
        (("azure_devops", "enabled"), "Azure DevOps", {"kind": "bool"}),
        (("azure_devops", "connections"), "Azure DevOps connections",
         {"kind": "records", "fields": ["url", "token", "git_auth"], "max": integrations.MAX_CONNECTIONS}),
        (("github_enterprise", "enabled"), "GitHub Enterprise", {"kind": "bool"}),
        (("github_enterprise", "connections"), "GitHub Enterprise connections",
         {"kind": "records", "fields": ["hostname", "organization", "token", "git_auth"],
          "max": integrations.MAX_CONNECTIONS}),
    ]),
]
USER_FIELD_KEYS: tuple[tuple[str, ...], ...] = tuple(key for _, _, rows in _USER_SECTIONS for key, _, _ in rows)
_PACK_FIELDS = {key: (label, extra) for _, _, rows in _SECTIONS for key, label, extra in rows}
_USER_CONFLICT = "your user config changed since the page loaded it; reload the Settings page and redo the change"


def _user_catalog() -> list[dict]:
    """Your settings' sections, each with its fields' definitions (no values yet)."""
    sections = []
    for title, note, rows in _USER_SECTIONS:
        fields = []
        for key, label, extra in rows:
            if label is None or extra is None:
                label, extra = _PACK_FIELDS[key]
            fields.append({"key": list(key), "label": label, **extra, "optional": True, "target": "user"})
        sections.append({"title": title, "note": note, "fields": fields})
    return sections


def _user_path(path: Path | None) -> Path:
    if path is not None:
        return Path(path)
    try:
        return layers.user_config_path()
    except RuntimeError as exc:  # no home directory to hold the file
        raise EditError("there is no home directory to hold your user config") from exc


def read_user(path: Path) -> tuple[str, str, bool]:
    """`(text, sha256, exists)` of the user file; a missing one is `("", sha256(""), False)`. It is opened without
    following a symlink, and a symlink (at the file or its `agentflow` folder), a hardlink, anything that is not a
    regular file, a file over `MAX_TEXT` bytes or text that is not UTF-8 is an `EditError`: the page never reads
    through, or writes, any of them."""
    path = Path(path)
    fix = "the dashboard edits only a regular file in a real folder; fix it by hand"
    if path.parent.is_symlink():
        raise EditError(f"{path.parent} is a symlink; {fix}")
    try:
        fd = platform_compat.open_nofollow(path, os.O_RDONLY, nonblock=True)
    except FileNotFoundError:
        return "", sha256(""), False
    except OSError as exc:
        if exc.errno == errno.ELOOP or path.is_symlink():
            raise EditError(f"{path} is a symlink; {fix}") from exc
        raise EditError(f"cannot read {path}: {exc.strerror or exc}") from exc
    try:  # checked on the raw descriptor: wrapping a folder's in a file object fails before any check
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise EditError(f"{path} is not a regular file; {fix}")
        if info.st_nlink > 1:
            raise EditError(f"{path} has another name (a hardlink); {fix}")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(MAX_TEXT + 1)
    if len(data) > MAX_TEXT:
        raise EditError(f"{path} is larger than {MAX_TEXT} bytes; fix it by hand")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EditError(f"{path} is not UTF-8 text; fix it by hand") from exc
    return text, sha256(text), True


def user_sha256(path: Path | None = None) -> str:
    """The user file's current SHA-256 (of `""` when it does not exist); `EditError` as `read_user` raises it."""
    return read_user(_user_path(path))[1]


def _parse_user(text: str, path: Path) -> dict:
    """The user file's text as a mapping (an empty file is `{}`); `EditError` when it is not one."""
    try:
        parsed = layers.parse_config(text)
    except layers.ConfigRefused as refused:
        raise EditError(f"{path} {refused}; fix it by hand") from refused
    except yaml.YAMLError as exc:
        raise EditError(f"{path} is not valid YAML; fix it by hand: {exc}") from exc
    except RecursionError as exc:
        raise EditError(f"{path} is nested too deeply to read; fix it by hand") from exc
    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise EditError(f"{path} must hold a mapping at the top level; fix it by hand")
    return parsed


def _user_layers(path: Path, text: str, data: dict) -> tuple[_Layers, str | None]:
    """The user file over the engine defaults (no pack, and no `check_user`, so a file that does not load still
    shows its values): `project` is the file, `below` the engine. A file `merge` refuses shows the engine's values,
    and the second item says why."""
    stack = layers.base_layers(None)
    below, below_origins = layers.merge(stack)
    comments: dict[tuple[str, ...], str] = {}
    for layer in stack:
        comments.update(_comments(layer.path.read_text(encoding="utf-8")))
    comments.update(_comments(text))
    problem = None
    try:
        merged, origins = layers.merge([*stack, layers.Layer("user", data, path)])
    except layers.LayerError as exc:
        merged, origins, problem = below, below_origins, f"{path}: {exc}"
    return _Layers(data, merged, origins, below, path, comments), problem


def user_form_fields(path: Path | None = None) -> dict:
    """What Your settings shows: the user file's path, hash and whether it exists, and the allow-listed fields with
    their effective values (the engine defaults under the file). Never raises for a bad file: a file the page can't
    edit (a symlink, a hardlink, not YAML ...) is `editable` False with `error` saying why and every field read only;
    a mapping that does not load is editable, with the load error, so it can be fixed here."""
    where: Path | None = None
    text, digest, exists, editable, error = "", sha256(""), False, True, None
    data: dict = {}
    try:
        where = _user_path(path)
        text, digest, exists = read_user(where)
        data = _parse_user(text, where)
    except EditError as exc:
        editable, error, data = False, str(exc), {}
        exists = exists or (where is not None and os.path.lexists(where))
    if editable and where is not None:
        try:
            layers.load_user_settings(where)
        except layers.LayerError as exc:
            error = str(exc)
    lay, problem = _user_layers(where or Path("config.yaml"), text if editable else "", data)
    error = error or problem
    sections = []
    for section in _user_catalog():
        fields = []
        for fdef in section["fields"]:
            key = tuple(fdef["key"])
            present = _get(data, key)[0]
            item = {**fdef, "value": _get(lay.merged, key)[1], "present": present,
                    "source": "user" if present else "engine", "help": lay.comments.get(key, "")}
            if not editable:
                item["readonly"] = error
            fields.append(item)
        sections.append({**section, "fields": fields})
    sections, groups = _arrange(sections, _USER_GROUPS)
    return {"path": str(where) if where is not None else "", "sha256": digest, "exists": exists,
            "editable": editable, "error": error, "groups": groups, "sections": sections}


def _is_folder(entry: str) -> bool:
    """One `stat`: `entry` (`~` expanded) is a folder that exists. Nothing in it is listed or read."""
    try:
        return Path(entry).expanduser().is_dir()
    except (OSError, RuntimeError):
        return False


def _prune_empty(text: str, key: tuple[str, ...]) -> str:
    """`text` with each parent of `key` that a removal left an empty mapping removed too, deepest first: a user file
    may hold personal settings and nothing else, so `agents: {claude: {}}` would not load."""
    for depth in range(len(key) - 1, 0, -1):
        present, parent = _get(yaml.safe_load(text) or {}, key[:depth])
        if not present or parent != {}:
            break
        text = _edit(text, key[:depth], _DELETE)
    return text


def _without_user_fields(data: dict, extra: Sequence[tuple[str, ...]] = ()) -> dict:
    """`data` with every allow-listed leaf (and each `extra` key) taken out, and each parent on the way that is left
    empty or null."""
    out = copy.deepcopy(data)
    for key in (*USER_FIELD_KEYS, *extra):
        _drop(out, key)
        for depth in range(len(key) - 1, 0, -1):
            present, parent = _get(out, key[:depth])
            if not present or not (parent is None or parent == {}):
                break
            _drop(out, key[:depth])
    return out


UserPacks = Sequence[tuple[str, Path] | tuple[str, Path, Path]]


def propose_user(base_sha256: str, changes: list, packs: UserPacks = (), path: Path | None = None) -> Proposal:
    """The user-file text a save would write, with what stops it; raises `Conflict`, `Refused`, `EditError`.

    `packs` is `(repository name, pack config path, checkout)` per live repository; without the checkout it is the
    folder that holds the pack's `.agentflow/`. In order: the base must be the file's
    current hash; every change key must be in `USER_FIELD_KEYS` (else `Refused`, whatever the value); each value
    must fit its field, a `workspace.*` list must have the shape `layers.workspace_settings` takes, and a
    `workspace.roots` entry the file does not list yet must be a folder that exists; the edit must leave the rest of
    the file as it was (else `Refused`). Then the candidate must load as the user file, and with each pack that
    loads with the file on disk, and there `validate` must find no error at a key that had none with the file on disk
    (as a run's reload and `agentflow validate` would see it); an issue names that repository, and the real file,
    never the temporary one."""
    return _propose_user(base_sha256, changes, packs, path, {})


def _propose_user(base_sha256: str, changes: list, packs: UserPacks, path: Path | None,
                  extra: dict[tuple[str, ...], dict]) -> Proposal:
    """`propose_user`, with `extra` (key -> field definition) allowed besides the Your settings fields: the keys only
    a command writes (`append_calls`), never the page."""
    path = _user_path(path)
    current, digest, _ = read_user(path)
    if base_sha256 != digest:
        raise Conflict(_USER_CONFLICT)
    _changes_list(changes)
    allowed = set(USER_FIELD_KEYS) | set(extra)
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"key", "value"}:
            raise EditError("each change is an object with exactly key and value")
        key = change["key"]
        if not isinstance(key, list) or not all(isinstance(k, str) for k in key) or tuple(key) not in allowed:
            raise Refused(f"{key!r} is not a personal setting this page can change; edit your user config by hand")
    data = _parse_user(current, path)
    lay, _ = _user_layers(path, current, data)
    index = {tuple(f["key"]): f for section in _user_catalog() for f in section["fields"]} | extra
    _, listed = _get(data, ("workspace", "roots"))
    listed = listed if isinstance(listed, list) else []
    for change in changes:
        key, value = tuple(change["key"]), change["value"]
        _refuse_pat(".".join(key), value)
        problem = _check_value(index[key], value)
        if problem:
            raise (Refused if index[key]["kind"] == "records" else EditError)(problem)
        if key == _CONNECTIONS_KEY and value is not None:
            _refuse_bad_connections(value)
        if key == _GHE_CONNECTIONS_KEY and value is not None:
            _refuse_bad_ghe_connections(value)
        if key[0] != "workspace":
            continue
        try:
            layers.workspace_settings({key[1]: value})
        except layers.LayerError as exc:
            raise EditError(str(exc)) from exc
        if key[1] == "roots":
            for entry in value or ():
                if entry not in listed and not _is_folder(entry):
                    raise EditError(f"workspace.roots: {entry!r} is not a folder")
    new_text = _apply_changes(current, changes, lay, index)
    for change in changes:
        if change["value"] is None:
            new_text = _prune_empty(new_text, tuple(change["key"]))
    if len(new_text.encode("utf-8")) > MAX_TEXT:
        raise EditError(f"your user config would be larger than {MAX_TEXT} bytes")
    if _without_user_fields(data, tuple(extra)) != _without_user_fields(_parse_user(new_text, path), tuple(extra)):
        raise Refused("the change would touch more of your user config than its personal settings; edit it by hand")
    candidate = _parse_user(new_text, path)
    _refuse_pat("", candidate)
    if any(tuple(c["key"]) == _GHE_ENABLED_KEY and c["value"] is True for c in changes):
        _refuse_unless_ghe_may_turn_on(candidate)
    if any(tuple(c["key"]) in _SWITCH_KEYS for c in changes) and _both_off(path, new_text, candidate):
        raise Refused(integrations.BOTH_OFF)
    issues = _check_user_text(path, new_text, packs)
    diff = "".join(difflib.unified_diff(current.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                        "config.yaml", "config.yaml (new)"))
    return Proposal(digest, new_text, diff, issues, repos=_repo_changes(data, _parse_user(new_text, path), changes, issues))


_CONNECTIONS_KEY = ("azure_devops", "connections")
_GHE_CONNECTIONS_KEY = ("github_enterprise", "connections")
_GHE_ENABLED_KEY = ("github_enterprise", "enabled")
_SWITCH_KEYS = frozenset({("github", "enabled"), ("azure_devops", "enabled"), _GHE_ENABLED_KEY})
# C11: the page turns GitHub Enterprise on only when a connection the candidate file lists has a token stored or a
# passing test in the integrations log (the same rule that draws the switch).
_GHE_ON_REFUSAL = "Add a connection and pass Test connection first"


def _refuse_unless_ghe_may_turn_on(candidate: dict) -> None:
    from agentflow import ghe_status, integrations_view  # inside: config_edit's import graph gains nothing at load

    block = candidate.get("github_enterprise")
    connections = block.get("connections") if isinstance(block, dict) else None
    if not ghe_status.turn_on_allowed(connections, integrations_view.read_log()):
        raise Refused(_GHE_ON_REFUSAL)


def _refuse_pat(dotted: str, value: Any) -> None:
    """`Refused` when a string under `value` has a personal access token's shape: the user file never holds one. The
    message names the key and never the value."""
    found = integrations.pat_shaped({dotted: value} if dotted else value)
    if found:
        raise Refused(f"{found[0]} holds a value shaped like a personal access token; keep it in the keychain, a file "
                      "or an environment variable and name that source instead")


def _refuse_bad_connections(value: Any) -> None:
    """`Refused` with the first problem `integrations.parse_connections` finds in a connections list: its dotted path
    and the reason, never the value."""
    _, errors = integrations.parse_connections(value)
    if errors:
        where, message = errors[0]
        raise Refused(f"{where} {message}")


def _refuse_bad_ghe_connections(value: Any) -> None:
    """`_refuse_bad_connections` for `github_enterprise.connections`: the first problem
    `integrations.parse_ghe_connections` finds, its dotted path and the reason, never the value."""
    _, errors = integrations.parse_ghe_connections(value)
    if errors:
        where, message = errors[0]
        raise Refused(f"{where} {message}")


def _both_off(path: Path, new_text: str, candidate: dict) -> bool:
    """Does the candidate user file leave both hosts off? A file that does not merge is not judged here: the load
    check after it says why."""
    lay, problem = _user_layers(path, new_text, candidate)
    if problem:
        return False
    try:
        return integrations.Switches(*layers.switch_values(lay.merged)) == integrations.Switches(False, False)
    except layers.LayerError:
        return False


def _scanned(side: dict) -> set[str]:
    """The repositories (as `~/...` paths) the workspace block of one user-file side holds; none when it names no root
    and no repository, or does not load."""
    try:
        settings = layers.workspace_settings(side.get("workspace"))
    except layers.LayerError:
        return set()
    if not (settings.roots or settings.repos):
        return set()
    return {repo_set.home_path(r.path) for r in repo_set.resolve(settings).repos}


def _repo_changes(before: dict, after: dict, changes: list, issues: list[Issue]) -> tuple[list[str], list[str]]:
    """The repositories a user-file change adds to and drops from the workspace, both sorted, for the preview. Empty
    unless a change sets a key that decides which repositories the workspace holds (`layers.WORKSPACE_SCAN`) and the
    candidate has no error."""
    scan = any(isinstance(c, dict) and isinstance(c.get("key"), list) and len(c["key"]) == 2 and c["key"][0] == "workspace"
               and c["key"][1] in layers.WORKSPACE_SCAN for c in changes)
    if not scan or any(i.level == "error" for i in issues):
        return [], []
    old, new = _scanned(before), _scanned(after)
    return sorted(new - old), sorted(old - new)


def _check_user_text(path: Path, new_text: str, packs: UserPacks) -> list[Issue]:
    """Load `new_text` as the user file, from a temporary file beside it (or in a private temporary folder while the
    file's folder does not exist yet: a preview creates nothing)."""
    if path.parent.is_dir() and not path.parent.is_symlink():
        return _check_candidate(path, new_text, packs, path.parent)
    with tempfile.TemporaryDirectory(prefix="agentflow-user-check-") as scratch:
        return _check_candidate(path, new_text, packs, Path(scratch))


def _check_candidate(path: Path, new_text: str, packs: UserPacks, folder: Path) -> list[Issue]:
    fd, temp = tempfile.mkstemp(prefix=".config-check-", suffix=".yaml", dir=folder)
    names = sorted({temp, os.path.realpath(temp)}, key=len, reverse=True)

    def said(text: str) -> str:  # the real file's path wherever a message names the temporary one
        for name in names:
            text = text.replace(name, str(path))
        return text

    issues: list[Issue] = []
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(new_text)
        try:
            layers.load_user_settings(Path(temp))
        except layers.LayerError as exc:
            issues.append(Issue("error", said(exc.path), said(exc.message)))
        for entry in packs:
            name, pack_path = entry[0], Path(entry[1])
            repo = Path(entry[2]) if len(entry) > 2 else pack_path.parent.parent
            try:
                now = load_config(pack_path, user_file=path)
            except (ConfigError, OSError):  # already broken with the file on disk: it blocks nothing
                continue
            try:
                cfg = load_config(pack_path, user_file=Path(temp))
            except (ConfigError, OSError) as exc:
                where, message = (exc.path, exc.message) if isinstance(exc, ConfigError) else ("", str(exc))
                issues.append(Issue("error", said(where), f"{name}: {said(message)}"))
                continue
            issues += [Issue("error", said(i.path), f"{name}: {said(i.message)}")
                       for i in _new_validate_errors(now, cfg, repo, said)]
    finally:
        Path(temp).unlink(missing_ok=True)
    return issues


def _new_validate_errors(now: Config, cfg: Config, repo: Path, said: Callable[[str], str]) -> list[Issue]:
    """The errors `validate` finds in `cfg` (the pack with the candidate user file) at a key where it finds none in
    `now` (the pack with the file on disk). A key keeps its error when only the message's values move (a soft budget
    raised past a hard limit that was already below it), and a pack `validate` can't check today blocks nothing."""
    try:
        before = {said(i.path) or said(i.message) for i in validate(now, repo) if i.level == "error"}
    except Exception:  # validate itself fails on the pack as it is: like a pack that does not load, it blocks nothing
        return []
    try:
        after = [i for i in validate(cfg, repo) if i.level == "error"]
    except Exception as exc:  # it fails only with the candidate: that is new
        return [Issue("error", "", said(f"validate failed with your new settings: {exc}"))]
    return [i for i in after if (said(i.path) or said(i.message)) not in before]


def save_user(proposal: Proposal, path: Path | None = None) -> str:
    """Write a checked user-file proposal; the new SHA-256. Raises `Conflict` if the file changed meanwhile and
    `EditError` for a proposal with errors or a file (or folder) `read_user` refuses. A new file is `0o600`, in a
    folder `safeio.ensure_dir` makes (refusing a symlink); an existing one keeps its mode."""
    if proposal.errors:
        raise EditError("the change does not load: " + "; ".join(f"{i.path}: {i.message}" for i in proposal.errors))
    path = _user_path(path)
    with _LOCK:
        _, digest, exists = read_user(path)
        if digest != proposal.base_sha256:
            raise Conflict(_USER_CONFLICT)
        mode = stat.S_IMODE(os.lstat(path).st_mode) if exists else safeio.FILE_MODE
        try:
            folder = safeio.ensure_dir(path.parent)
        except OSError as exc:  # `SymlinkRefused` among them
            raise EditError(f"cannot write your user config in {path.parent}: {exc.strerror or exc}") from exc
        fd, temp = tempfile.mkstemp(prefix=".config-", suffix=".yaml.tmp", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(proposal.text)
            os.chmod(temp, mode)
            os.replace(temp, path)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
    return sha256(proposal.text)


_CALLS_KEY = ("workspace", "calls")
_CALLS_FIELD = {"key": list(_CALLS_KEY), "label": "workspace.calls", "kind": "list", "optional": True}


def append_calls(lines: Sequence[str], path: Path | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Append `<consumer> -> <provider>` lines to the user file's `workspace.calls`; `(added, already there)`, each in
    the order given. It is the one writer of that list outside a hand edit (the Settings page never writes it): the
    lines go through `propose_user` and `save_user`, so a comment is kept, no symlink is followed and a change made
    meanwhile is a `Conflict`. A line is checked as `layers.workspace_settings` checks it and counts as there when its
    normalised pair is; all or nothing: a bad line (named by its 1-based position, never its text) or a result past
    `layers.MAX_WORKSPACE_ENTRIES` is an `EditError` with nothing written. Inside a run (`AGENTFLOW_RUN` or
    `AGENTFLOW_GRAPH_SNAPSHOT` set) it is `Refused` first."""
    for name in ("AGENTFLOW_RUN", "AGENTFLOW_GRAPH_SNAPSHOT"):
        if name in os.environ:
            raise Refused(f"workspace.calls cannot be changed inside an agentflow run ({name} is set)")
    path = _user_path(path)
    text, digest, _ = read_user(path)
    data = _parse_user(text, path)
    _, existing = _get(data, _CALLS_KEY)
    kept = [entry for entry in existing if isinstance(entry, str)] if isinstance(existing, list) else []
    have: set[tuple[str, str]] = set()
    for entry in kept:
        try:
            have.update(layers._call_lines([entry]))
        except layers.LayerError:  # a hand-written entry that does not load: kept as it is, compared as nothing
            continue
    added: list[str] = []
    already: list[str] = []
    fresh: list[str] = []
    for position, line in enumerate(lines, 1):
        try:
            pair = layers._call_lines([line])[0]
        except layers.LayerError as exc:
            raise EditError(f"line {position}: every entry is `<consumer> -> <provider>`") from exc
        if pair in have:
            already.append(line)
            continue
        have.add(pair)
        added.append(line)
        fresh.append(f"{pair[0]} -> {pair[1]}")
    if added:
        merged = [*kept, *fresh]
        if len(merged) > layers.MAX_WORKSPACE_ENTRIES:
            raise EditError(f"workspace.calls would hold {len(merged)} entries; at most {layers.MAX_WORKSPACE_ENTRIES}")
        proposal = _propose_user(digest, [{"key": list(_CALLS_KEY), "value": merged}], (), path, {_CALLS_KEY: _CALLS_FIELD})
        save_user(proposal, path)
    return tuple(added), tuple(already)
