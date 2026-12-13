"""Load and validate `config.yaml`: typed dataclasses, `@a.b.c` references, clear errors.

`load_config` fails fast with a `ConfigError` (carrying the dotted YAML path) for anything
that cannot be turned into the dataclasses. `validate` then reports every semantic problem
it can find as a list of `Issue`s, so one run shows them all.
"""

from __future__ import annotations

import copy
import math
import posixpath
import re
import shlex
import string
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal

import yaml

from agentflow import boards_sync, layers, pack
from agentflow.ci_evidence import CI_PATHS_FLOOR
from agentflow.integrations import DEFAULT_SWITCHES, GITHUB_ONLY, Hosts, Switches

KNOWN_EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
SIZER_STEP_ID = re.compile(r"size(?:-\d+)?")  # the last part of a sizer's key (`sizing.is_sizer_key`): no step's id
ROUTE_STEP_ID = "route"  # the run triage's owner is `<first phase>/route` (`route_lane.py`): no step's id
RETRO_PIPELINE = "retro"  # the retro run's pipeline name: its runs never count as evidence for or against a lesson
ASK_PIPELINE = "ask"  # the ask record's pipeline name: a record nothing lists, counts or resumes
PR_SYNC_PIPELINE = "pr_sync"  # the record of one sync of a finished run's PR: approved and retried like a run, never advanced
BUILTIN_CHECKS = (
    "file_exists",
    "grep",
    "section_items",
    "status_line",
    "changed_paths",
    "plan_tasks",
    "plan_unchecked",
    "modules_done",
    "gate_passed",
    "branch_merged",
    "result_signal",
    "command",
    "lane",
    "refine_round",
    "vuln_major_bump",
    "security_path_resolved",
)
BASELINES = ("red", "green")  # what a gate's `baseline` may say about it on the base branch when the pack was set up
ON_UNKNOWN_VALUES = ("ask_human", "agent", True, False)
BACKLOG_KEYS = ("sync_base", "module_lane", "new_task", "module_row", "lane_labels")
BACKLOG_FIELDS = ("issue", "task", "topic", "new_module", "after")  # the form fields agentflow knows
STEP_TYPES = ("agent", "gate", "group", "checkpoint", "finish", "commit", "ci")
EXPLICIT_STEP_TYPES = ("checkpoint", "finish", "commit", "ci")
PHASE_KEYS = ("agent", "model", "skip_if", "steps", "needs_approval", "resolve", "approval_note")
APPROVAL_PHASE_KEYS = ("approval", "auto_approve")
PHASE_APPROVAL_KEYS = ("refine_prompt", "show")
REMOVED_DEFAULTS = {  # keys that were read but never acted on: a value here would look like it does something
    "commit": "a step's own `commit:` decides when the runner commits",
    "push": "`finish` always pushes the run's own branch",
    "pr": "`finish` always opens a draft pull request, and the `ci` step marks it ready",
}
AUTONOMY_KEYS = ("non_blocking_severities", "finding_rounds", "resolve_kinds", "answer_recommended", "revert_forbidden",
                 "human_question_kinds", "speculate", "approvals", "ramp_samples", "residual_findings", "precedent")
PRECEDENT_MODES = ("off", "observe", "auto")  # `autonomy.precedent`: `off` looks for nothing; `observe` cites earlier
# human decisions; `auto` answers a question set from accepted precedents
RESIDUAL_MODES = ("human", "carry", "issue")  # `autonomy.residual_findings`: who takes the findings the refine rounds left open
# `autonomy.approvals`: how far the runner goes with a phase's approval. `observe` only records what it would have done.
APPROVAL_MODES = ("off", "observe", "auto")
NEVER_AUTO = ("goal",)  # phases whose approval is always a person's
RAMP_SAMPLES_MIN, RAMP_SAMPLES_MAX = 3, 50
# The `kind` of a `needs_human` question. `boundary`: the repository's docs reserve the decision for a human.
QUESTION_KINDS = ("spec_gap", "ambiguity", "conflict", "review_dispute", "boundary", "other")
CI_KEYS = ("poll_s", "appear_min", "timeout_min", "fix_rounds", "rerun_rounds", "sync_rounds", "watch_max_h",
           "early_pr_after", "auto_merge", "merge_method", "keep_mergeable", "max_revert_rate", "auto_merge_exclude")
# missing from a pack that writes its own `ci` block: off
CI_OPTIONAL = ("watch_max_h", "early_pr_after", "auto_merge", "merge_method", "keep_mergeable", "max_revert_rate",
               "auto_merge_exclude")
CI_TEXT = ("early_pr_after", "merge_method")  # the `ci` keys that are not numbers
CI_LISTS = ("auto_merge", "keep_mergeable", "auto_merge_exclude")  # ...and the ones that are lists
CI_WATCH_MAX_H = 720  # `ci.watch_max_h` above this (30 days) is a typo, not a plan
FLOOR_BLOCKING = ("critical", "high", "medium")  # severities that always block, whatever `non_blocking_severities` lists
STEP_KEYS = (
    "id",
    "type",
    "skill",
    "role",
    "prompt",
    "output",
    "when",
    "unless",
    "repeat",
    "next",
    "gates",
    "fix_loop",
    "gates_first",
    "review",
    "commit",
    "message",
    "foreach",
    "expect",
    "model",
    "wait_for",
    "checks",
    "on_fail",
    "steps",
    "lanes",
    "tdd",
    "small_plan",
    "batch",
    "carry",
    "brief",
    "task_briefs",
    "name",
    "blocks_on_findings",
    "reconciles",
    "forbid",
    "fix",
    "sync",
    "human_paths",
    "gate_tier",
    "max_turns",
)


# The design lane's built-in doc checks a step may name in `checks:` (`gates.run_doc_checks`).
DOC_CHECK_NAMES = ("decisions_log_row", "open_question_removed", "adr_index_updated")


# Placeholders a prompt template may use, as `{name}`. The first group is Task 5's `make_ctx`
# keys; the second is the per-step extras the runner adds. Later tasks extend this set when
# they add a placeholder, so a typo in a template fails `validate` instead of reaching an agent.
PROMPT_PLACEHOLDERS = frozenset(
    {
        # make_ctx
        "module",
        "module_pkg",
        "lane",
        "spec",
        "plan",
        "plan_target",
        "idea",
        "capability_map",
        "topic",
        "issue",
        "run",
        "date",
        "slug",
        # per-step extras
        "task_n",
        "task_title",
        "task_text",
        "refine_note",
        "refine_round",
        "previous_summary",
        "refine_artifacts",
        "question",
        "answer",
        "evidence",
        "step_id",
        "progress",
        "handoff",
        "questions",
        "run_dir",
        "result_file",
        "effort_reason",
        "diff_range",
        "task_start_sha",
        "earlier_findings",
        "gate_evidence",
        "features",  # the touched features of `verify.feature_map` (`proof_lane.set_features`); "" when it is off
        "read_only_note",  # a read-only session's note and gate table (`lanes.READ_ONLY_NOTE`); "" for any other
        "verification",
        "brief",
        "phase",
        "stop_kind",
        "stop_key",
        "stop_summary",
        "stop_report",
        "run_facts",
        "lessons",
        "context",  # the context pack (`memory.context_max_tokens`): the files a step is likely to touch, from the graph
        "graph_cmd",  # the command a step runs to ask the graph, or "" when the graph is off
        "code_map",
        "ci_report",
        "sync_report",
        "skill",
        "base_ref",
        "self_checks",
        "reconcile_output",
        "in_brief",  # reserved: always "" (`lanes.build_prompt`), so a pack template may name it today
        # sizer prompts (`sizing_lane.py`)
        "task_card",
        "task_cards",
        # the triage prompt (`route_lane.py`)
        "route_card",
        # a wave of plan tasks built by one session (`parallel`); the build prompts and the plan sizer fill them
        "wave_title",
        "wave_cards",
        "allowed_files",
        "parallel_candidates",
    }
)
# What a run's brief can fill in `_preamble.md` and `_result.md`: values that hold for a whole run. A pack copy of
# either file with another placeholder (`{step_id}`, `{result_file}`) leaves its sessions with no brief.
BRIEF_PLACEHOLDERS = frozenset({"run", "run_dir", "progress", "handoff", "questions", "module", "module_pkg", "lane",
                                "slug"})
BRIEF_FILES = ("_preamble.md", "_result.md")
# A slot line in the preamble: only a pack's old copy of `_preamble.md` still has them (they moved to the step head),
# so they are dropped whole, CRLF and end of file included, and the facts never show twice.
PREAMBLE_SLOT = re.compile(r"^\{(run_facts|code_map|lessons|context)\}[ \t]*(?:\r?\n|\Z)", re.MULTILINE)
CONTEXT_SLOT = re.compile(r"^\{context\}[ \t]*$", re.MULTILINE)
EFFORT_BLOCK = re.compile(r"<!-- effort-check -->\n(.*?)<!-- /effort-check -->\n?", re.DOTALL)
PERMISSION_FLAGS = ("--allowedTools", "--allowed-tools", "--disallowedTools", "--disallowed-tools",
                    "--dangerously-skip-permissions", "--permission-mode")
# The flags the runner sets itself, each with the key it sets it from; a copy in `command`, `base_args` or `effort_arg`
# would clash with the runner's (`--max-turns` and `--max-budget-usd` are now set on every Claude call).
RUNNER_FLAGS = {
    "--setting-sources": "agents.claude.user_settings",
    "--max-turns": "agents.claude.max_turns_by_role",
    "--max-budget-usd": "agents.claude.session_budget_usd",
}
# The runner sets these for a read-only call (`read_only_roles`), and `--agent` only for the overlay's review step. A copy in
# `command` or `base_args` would reach every read-only call, and an agent profile's own permission mode, tools or hooks
# could widen it.
READ_ONLY_FLAGS = ("--tools", "--settings", "--agents", "--agent", "--plugin-dir")
PERMISSION_MODES = ("default", "acceptEdits", "plan", "dontAsk", "auto", "bypassPermissions")
ADVISORY_PRESENT = "advisory_present"  # a vuln step's expectation: the probe's output still names the alert's advisory
ADVISORY_CLEARED = "advisory_cleared"  # ...and no longer does
EXPECT_VALUES = ("red", "green", ADVISORY_PRESENT, ADVISORY_CLEARED)
ON_FAIL_VALUES = ("block",)
CONFORMANCE_FAILED = "conformance_failed"  # the audit at `finish` found an obligation with no evidence (`block` mode)
RECONCILE_CHANGED = "reconcile_changed_conditions"  # a reconcile edit changed which steps of its phase run
NEVER_RESOLVED = ("budget_exceeded", "phase_approval", "checkpoint", "condition", "max_rounds", "agent_unavailable",
                  CONFORMANCE_FAILED, RECONCILE_CHANGED, "preflight_failed", "environment",
                  "new_advisory", "dependency_review_failed",  # a person accepts a head the dependency review stopped
                  "claim_lost",  # a person decides whose claim the backlog item is
                  "merge_failed",  # a person decides what to do with a PR the auto-merge could not merge
                  "finding_untracked")  # a person decides what to do with a finding no issue could be filed for
PREFLIGHT_KEYS = ("enabled",)
WATCHDOG_KEYS = ("no_progress_min", "read_only_idle_min")
PARALLEL_KEYS = ("max_subagents", "serial_paths")
PARALLEL_MAX = 6  # `parallel.max_subagents` above this is a typo, not a plan: a wave's members are one session's sub-agents
SLOTS_KEYS = ("count",)
SLOTS_MAX = 16  # `slots.count` above this is a typo, not a plan: each slot is a whole stack of ports and databases
QUEUE_KEYS = ("human_slot",)
# `{slot}` in a `defaults.env` value, a gate's `run` or its `affected.run`; a shell `${slot}` and a doubled `{{slot}}` are not it
SLOT_TOKEN = re.compile(r"(?<![{$])\{slot\}(?!\})")
CONSTRAINT_KEYS = ("trailer", "gates")  # `guardrails.constraint_override`
TRAILER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,63}")  # a git trailer's token: no space, no colon, one line
WATCHDOG_MAX_MIN = 1440  # `watchdog.no_progress_min` above a day is a typo, not a plan
USAGE_KEYS = ("governor", "five_hour_soft", "five_hour_hard", "seven_day_soft", "finish_first")
USAGE_GOVERNORS = ("on", "observe", "off")
GOVERNOR_STEP_ID = "governor"  # the usage governor's owner is `<phase>/governor`: no step's id
CLAIM_STEP_ID = "claim"  # a lost backlog claim's stop is `<phase>/claim` (`claim_sync`): no step's id
GATE_LABEL = re.compile(r"[A-Za-z0-9_.-]{1,40}")  # a gate's `group` or `resource`
_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ConfigError(Exception):
    """A config problem too big to continue; `path` is the dotted YAML path (`steps[2]`)."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}" if path else message)
        self.path = path
        self.message = message


@dataclass
class Issue:
    level: Literal["error", "warning", "note"]  # a note is shown by `validate` and never counted as a warning
    path: str
    message: str
    fixable: bool = False  # `agentflow validate --fix` repairs it


DEFAULT_SKILLS_DIR = ".claude/skills"
DEFAULT_AGENT_RULES = ("CLAUDE.md",)  # `project.agent_rules`: what the run brief carries as the repository's rules
AGENT_RULE_MAX_BYTES = 200_000  # a rules file larger than this is not carried (the brief's per-file cap)
DEFAULT_SPEC_FILE = "{module}.md"  # a module's spec is `<docs.specs>/<spec_file>`
# A spec header line that says the module is finished, matched per line with `re.IGNORECASE`: `Status: done`,
# `**Status:** done`, `**Status: shipped** 2026-01-02`, `- **Status:** done`, `> Status: done`; never `done-ish`
DEFAULT_DONE_STATUS = r"^[-*>\s]*Status[\s:*]+(done|shipped|implemented)(?![\w-])"
REQUIRED_DOCS = ("specs", "plans")  # `project.docs` keys every pack sets; `idea`, `decisions`, `glossary` are optional
# `capability_map`: a Markdown table with `Module id` and `Depends on` columns (`sources.capability_map`);
# `specs`: one module per spec file in `project.docs.specs`, its dependencies from the header (`sources.spec_deps`);
# `backlog`: one item per entry of the YAML backlog file at `path` (default `backlog.yml`, `backlog_file.py`)
WORK_SOURCE_KINDS = ("capability_map", "specs", "backlog")
DEFAULT_BACKLOG_FILE = "backlog.yml"
BACKLOG_POLICY_KEYS = ("ignore_specs", "claims", "claim_ref", "claim_stale_h")
CLAIM_REFS = ("refs", "branch")
CLAIM_STALE_H_MAX = 720


def _is_int(value: object) -> bool:
    """A whole number, which is never a bool (`true` is an `int` in Python)."""
    return isinstance(value, int) and not isinstance(value, bool)


SKILLS_MAP_KEYS = ("decide", "define", "design_doc", "plan", "build", "build_small", "build_wave", "verify", "ship",
                   "review", "debug", "review_feedback", "doubt", "patch")  # review_feedback: the skill sent with blocking findings


@dataclass
class Project:
    base_branch: str
    fork_from: str
    branch: str
    worktrees_dir: str | None  # None: the state dir's `worktrees/` (`worktrees_root`)
    docs: dict[str, str]
    commit_trailer: str
    skills_dir: str = DEFAULT_SKILLS_DIR
    spec_file: str = DEFAULT_SPEC_FILE
    done_status: str = DEFAULT_DONE_STATUS
    agent_rules: tuple[str, ...] = DEFAULT_AGENT_RULES  # files, relative to the repository root, the run brief carries as the agent's rules
    cleanup_worktree_on_merge: bool = True  # remove a done run's worktree once its PR merged, if clean and pushed


@dataclass
class WorkSource:
    """Where the modules `agentflow queue`, the Backlog and `modules_done` walk come from (`work_source:`)."""

    kind: Literal["capability_map", "specs", "backlog"]
    path: str  # relative to the repository root; `""` for `specs`, which always reads `project.docs.specs`


@dataclass
class BacklogPolicy:
    """`backlog:`: how the backlog file's work source lists the spec files no item names, and how its items are claimed."""

    ignore_specs: tuple[str, ...] = ()  # globs, relative to `project.docs.specs`, of spec files that are not backlog items
    claims: bool = True  # starting an item claims it on `origin`
    claim_ref: Literal["refs", "branch"] = "refs"  # a claim is `refs/agentflow/claims/<id>` or `refs/heads/agentflow/claims/<id>`
    claim_stale_h: int = 24  # hours without a change after which other Boards show a claim as stale


@dataclass
class AgentSpec:
    name: str
    enabled: bool
    command: list[str]
    base_args: list[str]
    permission_mode: str | None
    models: dict[str, str]
    effort_arg: list[str]
    max_turns: int | None
    profile: str | None
    skill_loading: str
    prices: dict[str, dict[str, float]] = field(default_factory=dict)  # USD per 1M tokens, by model id
    cache_ttl: str = "5m"  # the claude agent's prompt-cache lifetime: `5m`, `1h`, or `cli` (the CLI's own choice)
    lean: bool = True  # the claude agent's run sessions skip the project's MCP servers and user-level state
    user_settings: bool = False  # the claude agent's run sessions also read the user's own settings and agents
    read_only_roles: tuple[str, ...] = ()  # the claude agent's calls for these roles may read but not edit (`agents.claude.read_only_roles`)
    max_turns_by_role: dict[str, int] = field(default_factory=dict)  # `--max-turns` of a call by role; 0 = no cap
    session_budget_usd: dict[str, float] = field(default_factory=dict)  # `--max-budget-usd` of a call by role; 0 = no cap
    bash_output_chars: int = 0  # `BASH_MAX_OUTPUT_LENGTH` of a call; 0 leaves it to the environment


CACHE_TTLS = ("5m", "1h", "cli")
PRICE_KEYS = ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h")


@dataclass
class EnvInherit:
    """`defaults.env_inherit`: what a run's agents and gates do not inherit from the process that started it."""

    drop: list[str] = field(default_factory=list)  # names or fnmatch globs
    drop_dotenv: list[str] = field(default_factory=lambda: [".env"])  # repo-relative files: a same-valued variable is dropped


@dataclass
class Defaults:
    agent: str
    step_timeout_min: int
    fix_attempts: int
    run_budget_usd: float  # the soft limit: crossing it notifies once, and the run goes on
    gate_timeout_min: float = 30
    env: dict[str, str] = field(default_factory=dict)  # for every agent session and gate of a run
    task_budget_usd: float = 2  # a feature run's soft budget grows to fit its plan (`feature_lane._scale_budget`); 0 = off
    env_inherit: EnvInherit = field(default_factory=EnvInherit)  # the inherited variables a run does not pass on
    run_budget_hard_usd: float = 65  # the hard limit: the run stops for a human's approval when it crosses it


@dataclass
class Recovery:
    give_up_h: float = 24
    failed_attempts: int = 3


@dataclass
class Preflight:
    enabled: bool = False  # check the machine once before a run's first phase (`preflight.run_preflight`)


@dataclass
class Watchdog:
    no_progress_min: float = 0  # end a session whose stream is quiet this long (`agents.idle_limit`); 0 = off
    read_only_idle_min: float = 5  # a read-only session with no tool call open ends after this long quiet; 0 = no shorter limit


@dataclass
class Parallel:
    max_subagents: int = 1  # plan tasks one build session may build at once as sub-agents (a wave); 1 = off
    serial_paths: list[str] = field(default_factory=list)  # globs of paths a task of a wave may never touch


@dataclass
class Slots:
    count: int = 1  # live runs that each get their own `{slot}` (0 ... count-1); 1 = off


@dataclass
class Queue:
    human_slot: int = 1  # with slots on, `agentflow queue` leaves this many slots free for a run started by hand


@dataclass
class Usage:
    governor: str = "on"  # `on` holds new work above the marks, `observe` only records, `off` is silent
    five_hour_soft: float = 0.75  # of the 5-hour window: above it no new run or phase starts
    five_hour_hard: float = 0.92  # of the 5-hour window: above it no new session starts
    seven_day_soft: float = 0.85  # of the 7-day window: above it no new run or phase starts
    finish_first: bool = True  # held runs go again closest to `finish` first


@dataclass
class EffortPolicy:
    default: str
    allowed: list[str]
    sizing: bool = True


@dataclass
class ContextPolicy:
    autocompact_pct: int
    autocompact_env: str
    rollover_pct: int
    max_rollovers: int
    max_compactions: int
    context_window_tokens: int | str
    default_window_tokens: int
    progress_file: str
    gate_output_lines: int
    run_brief: bool = True  # the stable text of a step in a cached system prompt (Claude only)
    resume_gate_lines: int = 80  # gate lines a fix prompt of a resumed session carries, in total


@dataclass
class MemoryPolicy:
    lessons_max_tokens: int  # the most tokens of lessons a prompt carries; 0 turns lessons off
    digest_tokens: int  # the size a retro's digest of recent runs is cut to
    retro_every_days: int  # days between retros the runner proposes; 0 means manual only
    context_max_tokens: int = 800  # the most tokens of context pack a prompt carries; 0 turns the pack off


GRAPH_EXCLUDE_MAX = 64  # `graph.exclude` entries
GRAPH_PATTERN_MAX = 200  # characters in one `graph.exclude` pattern
GRAPH_FILE_KB = (1, 4096)  # the range of `graph.max_file_kb`
GRAPH_TIMEOUT_S = (1, 600)  # the range of `graph.build_timeout_s`
PRECEDENT_AGE_DAYS = (1, 3650)  # the range of `graph.precedent_max_age_days`
GRAPH_SHARES = ("none", "interface")  # what `graph.share` tells the other repositories of a workspace
CONTEXT_TOKENS = (0, 4000)  # the range of `memory.context_max_tokens`


@dataclass
class GraphPolicy:
    enabled: bool = False  # index this repository's code and docs for `agentflow graph`
    exclude: tuple[str, ...] = ()  # `.gitignore`-style patterns left out, on top of `.gitignore` and the fixed list
    max_file_kb: int = 512  # a larger file gets a file node and is not parsed
    build_timeout_s: int = 30  # the longest a run's start waits for the graph to build; a slower build is left behind
    share: str = "interface"  # what the workspace's other repositories are told: `none`, or `interface`
    precedent_max_age_days: int = 180  # a run answer older than this is never cited as a precedent


VERIFY_EVIDENCE = ("local", "ci")  # what `verify.evidence` may be


@dataclass(frozen=True)
class VerifyConfig:
    evidence: str = "local"  # `local`: the verify step runs the full suite; `ci`: the pull request's CI stands in for it
    ci_checks: tuple[str, ...] = ()  # the CI check names that must pass for `evidence: ci`
    ci_paths: tuple[str, ...] = CI_PATHS_FLOOR  # a change to one of these runs the full local suite, whatever `evidence` says
    feature_map: str = ""  # a repository-relative feature map (`docs/feature-map.md`); "" is off


@dataclass
class IssuePolicy:
    in_progress_label: str = "agentflow:in-progress"  # "" turns off the label and the start comment, never the PR link
    comment: bool = True  # also post one comment when a run starts from an issue
    epic_labels: tuple[str, ...] = ("epic",)  # an issue with one of these gets `Refs #N`, never `Closes #N`
    sync_label: str = ""  # open issues with this label become Backlog cards; "*" syncs every open issue, "" is off
    sync_lane: str = "feature"  # the lane of a synced issue that no `lane_labels` entry matches
    lane_labels: dict[str, str] = field(default_factory=lambda: {"bug": "bug"})  # issue label: lane, first match wins


@dataclass(frozen=True)
class AzureBoardsPolicy:
    """What a run started from an Azure Boards work item does there (issue-160). A wrong-typed value loads as its
    default, so a pack that never uses Boards cannot fail to load; `validate` names the wrong value."""
    in_progress_tag: str = "agentflow:in-progress"  # the tag a run puts on its work item; it is the claim on Boards
    epic_types: tuple[str, ...] = ("Epic", "Feature")  # a work item of one of these types gets a mention, never a close
    state_on_start: str = ""  # "" leaves the work item's state alone when a run starts
    complete_on_merge: bool = True  # a merged PR also completes the work item (Azure Repos completion)
    # issue-161 (A7): which work items the Backlog shows, and the lane each one starts in
    area_path: str = ""  # "" is every area of the project; a path matches the area and everything under it
    team: str = ""  # "" is no team filter; a team name filters by the team's backlog level and area paths
    iteration: str = boards_sync.CURRENT_ITERATION  # the team's current sprint; "" is every iteration
    types: tuple[str, ...] = ("User Story", "Product Backlog Item", "Requirement", "Issue", "Bug")  # work item types shown
    sync_tag: str = boards_sync.ALL_ITEMS  # "*" (default) syncs every matching item; a tag syncs the items with it; "" is off
    type_lanes: dict[str, str] = field(default_factory=lambda: {"Bug": "bug"}, hash=False)  # type name: lane
    tag_lanes: dict[str, str] = field(default_factory=lambda: {"agentflow:review-finding": "bug"}, hash=False)  # tag: lane, which beats the type's
    # issue-162 (A8): the work item type a residual review finding is filed as
    finding_type: str = "Task"


VULN_SOURCES = ("dependabot", "")
SHELL_FAILURE_EXITS = (126, 127)  # the shell's "found but cannot run" and "not found": never a scanner's own answer
DEPENDENCY_FILES = (
    "**/pyproject.toml", "**/uv.lock", "**/requirements*.txt", "**/package.json", "**/pnpm-lock.yaml",
    "**/package-lock.json", "**/yarn.lock", "**/go.mod", "**/go.sum", "**/Cargo.toml", "**/Cargo.lock", "**/Gemfile",
    "**/Gemfile.lock")


@dataclass
class VulnPolicy:
    source: str = "dependabot"  # `dependabot`, or "" (no alert intake: the lane refuses `--alert`)
    min_severity: str = "low"  # alerts below it are refused at intake and not synced
    probe: str = ""  # the gate whose output must name the advisory before the patch and not after; "" refuses the lane
    sync: bool = False  # true: open alerts become Backlog cards
    dependency_files: tuple[str, ...] = DEPENDENCY_FILES  # globs counted as dependency files; the PR names changes outside them
    forbid: tuple[str, ...] = ()  # added to `vuln.ENGINE_FORBID`, never in place of it
    dependency_review: bool = False  # true: GitHub's dependency review of the pushed head must pass before CI marks the PR ready


FLOOR_ID = "engine_floor"  # the obligation code adds after the layers merge: no layer can remove or replace it
ADVISORY_FLOOR_ID = "advisory_cleared"  # the vuln lane's floor, added the same way, just before FLOOR_ID
FLOOR_IDS = (ADVISORY_FLOOR_ID, FLOOR_ID)
EVIDENCE_KINDS = ("gates", "step", "approval", "expect", "proof")
ENFORCE_MODES = ("report", "block")
EXPECT_EVIDENCE = ("red_then_green", ADVISORY_CLEARED)
PROOF_EVIDENCE = ("verify",)


@dataclass(frozen=True)
class Evidence:
    kind: str  # one of EVIDENCE_KINDS
    arg: str  # a gate set, a step id, a phase name, an `EXPECT_EVIDENCE` value or a `PROOF_EVIDENCE` value

    def __str__(self) -> str:
        return f"{self.kind}:{self.arg}"


def parse_evidence(text: str) -> Evidence | None:
    """`kind:arg` as an `Evidence`; None for an unknown kind, an empty arg, an `expect:` that is not in
    `EXPECT_EVIDENCE` or a `proof:` that is not in `PROOF_EVIDENCE`."""
    kind, sep, arg = text.partition(":")
    if not sep or kind not in EVIDENCE_KINDS or not arg.strip() or arg != arg.strip():
        return None
    if kind == "expect" and arg not in EXPECT_EVIDENCE:
        return None
    if kind == "proof" and arg not in PROOF_EVIDENCE:
        return None
    return Evidence(kind, arg)


UNRECOGNISED = Evidence("unrecognised", "")  # stands in for an item that does not parse: never satisfied


@dataclass(frozen=True)
class Obligation:
    id: str
    require: tuple[Evidence, ...]
    when: str | None = None  # a condition name; absent: the obligation always applies
    lanes: tuple[str, ...] = ()  # absent: every lane


@dataclass
class Policy:
    enforce: str = "report"  # report | block
    obligations: dict[str, Obligation] = field(default_factory=dict)  # the floor is always last
    disabled: tuple[str, ...] = ()  # engine default ids a layer switched off (and the floor, if nulled), for `validate`


ROUTE_PROFILES = ("XS", "S", "M", "L")  # smallest first
ROUTE_MODES = ("off", "observe", "on")
ROUTE_PROFILE_KEYS = ("skip", "doubt_rounds", "per_task_review", "wave_review")


@dataclass(frozen=True)
class RouteProfile:
    """What one size of change drops from its route: steps (`<phase>/<id>`), doubt rounds above a cap, per-task review."""
    skip: tuple[str, ...] = ()
    doubt_rounds: Mapping[str, int] = field(default_factory=dict)  # a phase: the most doubt rounds it gets
    per_task_review: bool = True
    wave_review: bool = True  # one fresh review of a whole wave; false: each member keeps its own review session


@dataclass
class Route:
    mode: str = "off"  # off | observe (decide and record a profile, run the full route) | on (apply it)
    lanes: list[str] = field(default_factory=lambda: ["feature"])  # the lanes whose runs are sized
    profiles: dict[str, RouteProfile] = field(default_factory=dict)


GATE_TIERS = ("full", "affected")  # a step's `gate_tier`: the gates' whole commands, or their `affected` ones
AFFECTED_KEYS = ("run", "paths")


_WORD_END = frozenset(" \t\n;&|")  # what may follow `{paths}`: the end of a shell word
_WORD_CHARS = frozenset(string.ascii_letters + string.digits + "_-./=:+,@%")  # a `#` after one never starts a comment


def unquoted_paths_word(run: str) -> bool:
    """True when every `{paths}` in the `affected.run` template `run` is its own unquoted shell word, so each
    shell-quoted file name stays one inert argument: never inside `'...'`, `"..."`, `$(...)` or `${...}`, never after
    an unquoted here-document `<<`, and with only the start, whitespace before it and the end, whitespace, `;`, `&`
    or `|` after it. `{{` and `}}` are literal braces.

    A small, conservative scan of POSIX shell quoting: a template it cannot read as safe is refused. It fails
    closed on everything it cannot track rather than mimic the shell's grammar: an escaped `{` (the renderer still
    replaces `{paths}` after a backslash), a line continuation anywhere but after a blank (the shell deletes it before
    it reads tokens), a lone `${` (the renderer leaves it as it is), any backtick (the
    shell ignores quotes when it looks for the closing one), `$'...'`, `$[` and `((` (arithmetic reads its words as
    if double-quoted), `$(` or `${` opened inside `"..."`, an unquoted `#` anywhere but right after a word character
    (a comment, after a blank, an operator or a line continuation, hides quotes from the scan), a `#` or an unquoted
    `(` inside `$(...)` or `${...}` (a comment, a subshell or a case pattern would desync the quote state), and a
    scan that ends inside a quote or a substitution."""
    single = double = heredoc = False
    depth = 0  # open `$(` and `${`
    prev = ""  # the last character read outside a quote, "" at the start
    i, n = 0, len(run)
    while i < n:
        if single:
            if run[i] == "'":
                single = False
            elif run.startswith("{paths}", i):
                return False
            i += 1
            continue
        if run.startswith("{{", i):
            if prev == "$":
                if double:
                    return False
                depth += 1  # `${{` renders `${`
            prev, i = "{", i + 2
            continue
        if run.startswith("}}", i):
            if depth:
                depth -= 1
            prev, i = "}", i + 2
            continue
        if run.startswith("{paths}", i):
            after = run[i + 7:i + 8]
            if (double or depth or heredoc or prev not in ("", " ", "\t", "\n")
                    or (after and after not in _WORD_END)):
                return False
            prev, i = "}", i + 7
            continue
        c = run[i]
        if c == "`" or (c == "{" and prev == "$"):
            return False  # a backtick ends whatever quotes say; the renderer leaves a lone `${`, which is not tracked
        if c == "\\":
            if run.startswith("\n", i + 1):
                if prev not in ("", " ", "\t", "\n"):
                    return False  # the shell deletes a line continuation, so it could glue `$(`, `$'`, `${` or `<<`
                i += 2  # removed text: what follows starts a word, as after the blank before it
                continue
            if run.startswith("{", i + 1):
                return False  # the renderer still replaces a `{paths}` after a backslash: never read as escaped
            prev, i = "\\", i + 2  # the escaped character is literal
            continue
        if c == "'" and not double:
            single = True
        elif c == '"':
            double = not double
        elif c == "$" and run.startswith(("$'", "$["), i):
            return False  # ANSI-C quoting escapes `'` differently; `$[` arithmetic reads `'` as a literal
        elif c == "$" and run.startswith("$(", i):
            if double:
                return False
            depth, i, prev = depth + 1, i + 2, "("
            continue
        elif c == "(" and not double and (depth or run.startswith("((", i)):
            return False  # a subshell or a case pattern closes `$(` early; `((` is arithmetic in bash
        elif c == "#" and not double and (depth or prev not in _WORD_CHARS):
            return False  # a comment (after a blank, an operator or a line continuation) hides quotes from this scan
        elif c == ")" and depth:
            depth -= 1
        elif c == "<" and not double and run.startswith("<<", i) and not run.startswith("<<<", i):
            heredoc = True
        elif c == "<" and run.startswith("<<<", i):
            prev, i = "<", i + 3
            continue
        prev = c
        i += 1
    return not (single or double or depth)


@dataclass(frozen=True)
class Affected:
    """A gate's `affected` command: `run` takes the changed files its `paths` globs match, as `{paths}`."""

    run: str
    paths: list[str]


@dataclass
class Gate:
    name: str
    run: str
    cwd: str | None = None
    when_exists: str | None = None
    baseline: str | None = None  # `red`: it failed on the base branch when the pack was set up (a human fixes or deletes it)
    agent_check: bool = False  # the build prompt lists it as a check the implementer runs itself (`{self_checks}`)
    group: str | None = None  # gates of different groups run at the same time; one group runs in order (`gates.run_gates`)
    resource: str | None = None  # gates that share a resource never run at the same time, in a run or across runs
    inputs: list[str] = field(default_factory=list)  # globs of the files the gate reads: its pass holds while none of them changes
    affected: Affected | None = None  # the command a `gate_tier: affected` step runs instead, on the files it changed
    ok_exit: tuple[int, ...] = (0,)  # a probe gate: the exit codes of a clean scan that found nothing
    found_exit: tuple[int, ...] = (1,)  # a probe gate: the exit codes of a clean scan that found something
    timeout_min: float | None = None  # this gate's timeout in minutes; None = `defaults.gate_timeout_min`
    report: str | None = None  # a JUnit XML file the gate writes (relative to its cwd): fix rounds start from its failed tests


@dataclass
class Guardrails:
    forbidden_paths: list[str]
    reject_trailers: list[str]
    user_only_skills: list[str]
    # `constraint_override`: the human-only trailer the runner writes for a person's `approve --constraint`, and the
    # gates (the pack's constraint gates) such an approval may lift. Both empty when the pack sets none.
    constraint_trailer: str = ""
    constraint_gates: list[str] = field(default_factory=list)


@dataclass
class Step:
    id: str
    type: str
    skill: str | None = None
    role: str | None = None
    prompt: str | None = None
    output: str | None = None
    when: Any = None
    unless: Any = None
    repeat: dict | None = None
    next: list[dict] | None = None
    gates: str | list[str] | None = None
    fix_loop: bool = False
    gates_first: bool = False  # run `gates` before the session and hand it their output (`{gate_evidence}`)
    review: Step | None = None
    commit: bool | str = False
    message: str | None = None
    foreach: str | None = None
    expect: str | None = None
    model: str | None = None
    wait_for: str | None = None
    checks: list[str] = field(default_factory=list)
    on_fail: str | None = None
    steps: list[Step] = field(default_factory=list)
    lanes: list[str] = field(default_factory=list)
    tdd: bool = True
    small_plan: dict | None = None
    batch: dict | None = None  # a `foreach: plan_task` step: neighbouring small tasks share a session and a review
    carry: dict | None = None  # a `foreach: plan_task` step: the next task may resume the previous one's session
    brief: list[str] = field(default_factory=list)
    task_briefs: dict[str, str] = field(default_factory=dict)
    task_brief: list[str] = field(default_factory=list)  # run time only, never configured: the `task_briefs` a plan task matched
    continuation: bool = False  # run time only: a later batch member or shared small_plan task; its session has the skill
    wave_size: int = 0  # run time only, never configured: the member count of a wave step (0: not a wave step)
    name: str | None = None
    blocks_on_findings: bool = False  # its `findings` hold the phase back (`autonomy.phase_findings`)
    reconciles: bool = False  # in a `needs_approval: true` phase: the step that revises the artifact after a review's findings
    forbid: list[str] = field(default_factory=list)  # guardrails.forbidden_paths for this step only
    fix: Step | None = None  # a `ci` step: the session that fixes a failed check
    sync: Step | None = None  # a `finish` step: the session that resolves the target branch's conflicts
    human_paths: list[str] = field(default_factory=list)  # a `sync` step: conflicts in these paths are a human's
    gate_tier: str = "full"  # `affected`: its gates run their `affected` command on the files the step changed
    max_turns: int | None = None  # this step's own turn cap, over its role's (`validate` checks it as written)
    path: str = ""


@dataclass
class Phase:
    name: str
    agent: str | None
    model: str | dict[str, str] | None
    skip_if: Any
    steps: list[Step]
    needs_approval: bool = True  # a phase that does not say keeps its human
    resolve: bool = False  # stops in this phase go to the resolver first (`autonomy.Resolver`)
    approval_note: dict | None = None  # a line on this phase's approval page, when its condition holds


@dataclass
class Config:
    version: int
    project: Project
    agents: dict[str, AgentSpec]
    defaults: Defaults
    effort: EffortPolicy
    context: ContextPolicy
    memory: MemoryPolicy
    gates: dict[str, Gate]
    gate_sets: dict[str, list[str]]
    guardrails: Guardrails
    overlays: dict[str, dict]
    conditions: dict[str, dict]
    lanes: list[str]
    phases: dict[str, Phase]
    record_step: Step | None
    phase_approval: dict
    checkpoints: dict[str, str]
    hitl: dict
    dashboard: dict
    raw: dict
    path: Path
    recovery: Recovery = field(default_factory=Recovery)
    preflight: Preflight = field(default_factory=Preflight)
    watchdog: Watchdog = field(default_factory=Watchdog)
    parallel: Parallel = field(default_factory=Parallel)
    slots: Slots = field(default_factory=Slots)
    queue: Queue = field(default_factory=Queue)
    usage: Usage = field(default_factory=Usage)
    autonomy: dict = field(default_factory=dict)
    resolve_step: Step | None = None
    retro_step: Step | None = None  # the one session of a retro run (`retro.run_retro`); not part of any lane
    ci: dict = field(default_factory=dict)
    work_source: WorkSource | None = None  # None: no modules to queue; `next` and the Backlog go on without them
    skills_map: dict[str, str] = field(default_factory=dict)  # the skill `next` names per kind of step (`skills.map`)
    merged: dict = field(default_factory=dict)  # the layers merged, before `@` resolution (`raw` is after it)
    layer_origins: dict[tuple[str, ...], str] = field(default_factory=dict)  # each leaf of `merged`: its layer's name
    issues: IssuePolicy = field(default_factory=IssuePolicy)  # what a run started from an issue does on GitHub
    azure_boards: AzureBoardsPolicy = field(default_factory=AzureBoardsPolicy)  # what a run from a work item does on Azure Boards
    vuln: VulnPolicy = field(default_factory=VulnPolicy)  # the vuln lane: where its alerts come from and what it may touch
    policy: Policy = field(default_factory=Policy)  # the obligations a finished run must show evidence for
    route: Route = field(default_factory=Route)  # how much ceremony a run's route gets (`route.py` reads it)
    backlog: BacklogPolicy = field(default_factory=BacklogPolicy)  # the backlog file's work source (`work_source: {kind: backlog}`)
    graph: GraphPolicy = field(default_factory=GraphPolicy)  # the knowledge graph of the repository's code and docs
    verify: VerifyConfig = field(default_factory=VerifyConfig)  # whether CI stands in for the verify step's full suite
    switches: Switches = DEFAULT_SWITCHES  # the host switches as loaded (user and engine layers only; a pack's are ignored)
    hosts: Hosts = GITHUB_ONLY  # the forge and tracker this repository uses (`load_config` fills it from `origin`)


def _holds_step(steps: list[Step], kind: str) -> bool:
    """Whether a step of `kind` is among `steps` or inside one of their groups."""
    return any(step.type == kind or _holds_step(step.steps, kind) for step in steps)


def has_ci_step(config: Config, lane: str) -> bool:
    """Whether a run of `lane` walks a `type: ci` step. Static: a step's `when:` and a phase's `skip_if` are not
    evaluated, so it says only that the pack gives the lane a place where CI is waited for."""
    return any(_holds_step(for_lane(phase.steps, lane), "ci") for phase in config.phases.values())


def _holds_finish(steps: list[Step]) -> bool:
    """Whether a `type: finish` step is among `steps` or inside one of their groups."""
    return any(step.type == "finish" or _holds_finish(step.steps) for step in steps)


def early_pr_written(config: Config) -> bool:
    """Whether a layer above the engine's defaults wrote `ci.early_pr_after`, an empty value included."""
    if "early_pr_after" not in config.ci:
        return False
    return config.layer_origins.get(("ci", "early_pr_after"), "project") != "engine"


def early_pr_phase(config: Config) -> str:
    """The phase whose approval opens the early draft pull request: `ci.early_pr_after` when a layer above the engine
    wrote it (`""` keeps the pull request for `finish`), else `verify` when a phase of that name comes before the
    phase holding `finish`, else `""`."""
    if early_pr_written(config):
        after = config.ci.get("early_pr_after")
        return after if isinstance(after, str) else ""
    names = list(config.phases)
    if "verify" not in names:
        return ""
    holding = [index for index, phase in enumerate(config.phases.values()) if _holds_finish(phase.steps)]
    return "verify" if holding and names.index("verify") < holding[0] else ""


def speculation_shape(phase: Phase) -> str | None:
    """Why `phase` can't run while the approval before it waits, or None. A speculated phase holds only artifact steps:
    top-level agent steps that write an `output`, or `role: review` steps that don't commit. Every lane's steps count."""
    for step in phase.steps:
        artifact = (step.type == "agent" and not step.steps and not step.foreach
                    and (step.output or step.role == "review") and not (step.role == "review" and step.commit))
        if not artifact:
            return f"step {step.id} is not an artifact step"
    return None


def speculation_writes(cfg: Config, phase: Phase) -> str | None:
    """Why a `role: review` step of `phase` could write while the approval before it waits, or None. The fence holds
    only a step with an `output`; a review step has none, so it must run read-only: its role is in its agent's
    `read_only_roles`, and the agent has a read-only mode (`agents.ADAPTERS`, as the runner reads it)."""
    from agentflow.agents import ADAPTERS  # it imports this module

    name = phase.agent or cfg.defaults.agent
    agent = cfg.agents.get(name)
    for step in phase.steps:
        if step.role != "review":
            continue
        if not getattr(ADAPTERS.get(name), "takes_read_only_role", False):
            return f"step {step.id} is a `role: review` step agent {name} does not run read-only: {name} has no read-only mode"
        if agent is None or step.role not in agent.read_only_roles:
            return (f"step {step.id} is a `role: review` step agent {name} does not run read-only: add `review` to "
                    f"`agents.{name}.read_only_roles`")
    return None


def for_lane(steps: list[Step], lane: str) -> list[Step]:
    """The steps a run of `lane` walks: those with no `lanes:` tag, and those tagged with `lane`."""
    return [step for step in steps if not step.lanes or lane in step.lanes]


def check_lane(cfg: Config, lane: str) -> None:
    """Raise `ValueError` for a lane the workflow does not know."""
    if lane == "spec":
        raise ValueError("there is no spec lane: use `agentflow run feature --module <module> --to define`")
    if lane not in cfg.lanes:
        raise ValueError(f"unknown lane {lane!r}; known: {', '.join(cfg.lanes)}")


def worktrees_root(cfg: Config, repo: Path) -> Path:
    """The directory a run's worktree is made in: `project.worktrees_dir` under the repository when set, else the
    state dir's `worktrees/` (outside the repository, so nothing needs a `.gitignore` line)."""
    if cfg.project.worktrees_dir:
        return repo / cfg.project.worktrees_dir
    return pack.state_dir(repo) / "worktrees"


def layer_files(cfg: Config) -> list[Path]:
    """The files `cfg` was built from, bottom-up: the engine defaults, the pack's starter when it names one, the
    pack and the user's file when it exists. A pure function of `cfg` and the disk; `OSError` from looking for the
    user file is the caller's to catch."""
    files = [layers.ENGINE_DEFAULTS, Path(cfg.path).resolve()]
    try:
        starter = layers.starter_file(cfg.merged.get("starter"))
    except layers.LayerError:  # a pack loaded on its own (`layered=False`) never used the starter it names
        starter = None
    if starter is not None:
        files.insert(1, starter)
    try:
        user = layers.user_config_path()
    except RuntimeError:  # no home directory to look in: there is no user file
        return files
    if user.exists():
        files.append(user)
    return files


# --------------------------------------------------------------------------- references


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _lookup(root: dict, dotted: str, at: str) -> Any:
    node: Any = root
    for segment in dotted.split("."):
        if isinstance(node, dict) and segment in node:
            node = node[segment]
        elif isinstance(node, list) and segment.isdigit() and int(segment) < len(node):
            node = node[int(segment)]
        else:
            raise ConfigError(at, f"unresolved reference @{dotted}")
    return node


# Exact values that are data at one path, never a reference (the Boards macro for the team's current iteration).
_LITERAL_AT: dict[str, frozenset[str]] = {"azure_boards.iteration": frozenset({boards_sync.CURRENT_ITERATION})}


def _resolve(node: Any, path: str, root: dict, stack: tuple[str, ...], origins: dict[str, str],
             budget: list[int] | None = None, depth: int = 0) -> Any:
    """Return `node` with every `"@a.b.c"` string replaced by a copy of what it names.

    The one exception is a value in `_LITERAL_AT` at its own path, which stays as written.

    `origins` maps the path of each reference to the path it finally points at, so steps
    pulled in through a reference keep the YAML path of where they are defined. Each reference is a fresh copy, so
    `budget` (one count shared by the whole pass) refuses a result past `layers.MAX_EXPANDED_NODES` values, and one
    nested past `layers.MAX_DEPTH` is refused too: references that name references cost that much to copy out.
    """
    if budget is None:
        budget = [layers.MAX_EXPANDED_NODES]
    budget[0] -= 1
    if budget[0] < 0:
        raise ConfigError("", f"the config expands to more than {layers.MAX_EXPANDED_NODES} values through @ references")
    if depth > layers.MAX_DEPTH:
        raise ConfigError(path, f"is nested more than {layers.MAX_DEPTH} levels deep through @ references")
    if isinstance(node, str) and node.startswith("@") and node not in _LITERAL_AT.get(path, ()):
        target = node[1:]
        if target in stack:
            chain = " -> ".join((*stack, target))
            raise ConfigError(path, f"reference cycle: {chain}")
        value = _lookup(root, target, path)
        resolved = _resolve(value, target, root, (*stack, target), origins, budget, depth)
        origins[path] = origins.get(target, target)
        return resolved
    if isinstance(node, dict):
        return {k: _resolve(v, _join(path, str(k)), root, stack, origins, budget, depth + 1) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve(v, f"{path}[{i}]", root, stack, origins, budget, depth + 1) for i, v in enumerate(node)]
    return node


# --------------------------------------------------------------------------- builders


def _require(data: dict, key: str, path: str, kind: type | tuple[type, ...]) -> Any:
    here = _join(path, key)
    if key not in data:
        raise ConfigError(here, "missing")
    value = data[key]
    if not isinstance(value, kind):
        raise ConfigError(here, f"expected {_kind_name(kind)}, got {type(value).__name__}")
    return value


def _optional(data: dict, key: str, path: str, kind: type | tuple[type, ...], default: Any) -> Any:
    if key not in data or data[key] is None:
        return default
    return _require(data, key, path, kind)


def _number(data: dict, key: str, path: str, default: float) -> float:
    """An optional int or float; a bool, which YAML reads from `true`, is not a number here."""
    value = _optional(data, key, path, (int, float), default)
    if isinstance(value, bool):
        raise ConfigError(_join(path, key), "expected int or float, got bool")
    return value


def _float(data: dict, key: str, path: str, default: float) -> float:
    """`_number` as a float: an integer too large for one is `inf`, which `validate` refuses, so no oversized int
    reaches arithmetic that would raise `OverflowError` (the watchdog thread divides the limit)."""
    value = _number(data, key, path, default)
    try:
        return float(value)
    except OverflowError:
        return math.inf


def _governor(value: Any) -> str:
    """`usage.governor`: a bare YAML `off` or `on` (a bool) is the word; anything else loads as given and `validate`
    refuses what is not a mode (the governor then runs as `on`)."""
    if value is None:
        return "on"
    if isinstance(value, bool):
        return "on" if value else "off"
    return value if isinstance(value, str) else str(value)


def _finite(value: object) -> bool:
    """A number that is neither infinite nor NaN; an integer too large for a float is not finite either."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _kind_name(kind: type | tuple[type, ...]) -> str:
    kinds = kind if isinstance(kind, tuple) else (kind,)
    return " or ".join(k.__name__ for k in kinds)


def _string_map(value: Any, path: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
        raise ConfigError(path, "must map names to strings (quote numbers)")
    return dict(value)


def _env_inherit(value: Any) -> EnvInherit:
    path = "defaults.env_inherit"
    if value is None:
        return EnvInherit()
    if not isinstance(value, dict):
        raise ConfigError(path, "expected a mapping with `drop` and `drop_dotenv`")
    unknown = sorted(str(k) for k in value if k not in ("drop", "drop_dotenv"))
    if unknown:
        raise ConfigError(path, f"unknown key {unknown[0]!r}; expected `drop` and `drop_dotenv`")
    default = EnvInherit()
    return EnvInherit(
        drop=_string_list(value["drop"], f"{path}.drop") if value.get("drop") is not None else default.drop,
        drop_dotenv=(_string_list(value["drop_dotenv"], f"{path}.drop_dotenv")
                     if value.get("drop_dotenv") is not None else default.drop_dotenv),
    )


_ENV_PATTERN = re.compile(r"[A-Za-z0-9_*?\[\]!-]{1,128}")


def _string_list(value: Any, path: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(path, "expected a list of strings")
    return list(value)


def brief_files(value: Any, path: str) -> list[str]:
    """`brief:` is one repo path or a list of them."""
    if value is None:
        return []
    return [value] if isinstance(value, str) else _string_list(value, path)


def _build_agent(name: str, data: Any, path: str) -> AgentSpec:
    if not isinstance(data, dict):
        raise ConfigError(path, "expected a mapping")
    command = data.get("command")
    if isinstance(command, str):
        command = shlex.split(command)
    if not command:
        raise ConfigError(_join(path, "command"), "missing")
    return AgentSpec(
        name=name,
        enabled=bool(_optional(data, "enabled", path, bool, True)),
        command=_string_list(command, _join(path, "command")),
        base_args=_string_list(data.get("base_args", []), _join(path, "base_args")),
        permission_mode=_optional(data, "permission_mode", path, str, None),
        models=dict(_optional(data, "models", path, dict, {})),
        effort_arg=_string_list(data.get("effort_arg", []), _join(path, "effort_arg")),
        max_turns=_optional(data, "max_turns", path, int, None),
        profile=_optional(data, "profile", path, str, None),
        skill_loading=_optional(data, "skill_loading", path, str, "native"),
        prices=_build_prices(data.get("prices"), _join(path, "prices")),
        cache_ttl=str(_optional(data, "cache_ttl", path, str, "5m")),
        lean=bool(_optional(data, "lean", path, bool, True)),
        user_settings=bool(_optional(data, "user_settings", path, bool, False)),
        read_only_roles=tuple(_string_list(_optional(data, "read_only_roles", path, list, []), _join(path, "read_only_roles"))),
        max_turns_by_role=_role_numbers(data, "max_turns_by_role", path, False),
        session_budget_usd=_role_numbers(data, "session_budget_usd", path, True),
        bash_output_chars=_whole(data, "bash_output_chars", path, 0),
    )


def _role_numbers(data: dict, key: str, path: str, as_float: bool) -> dict:
    """A role -> number map (`max_turns_by_role`, `session_budget_usd`). A `null` entry is dropped. A value that is
    not a number is a load error; one that is a number but out of range (negative, `inf`, a bool) is `validate`'s."""
    raw = _optional(data, key, path, dict, {})
    out: dict = {}
    for role, value in raw.items():
        if value is None:
            continue
        here = _join(_join(path, key), str(role))
        if isinstance(value, bool) or not isinstance(value, (int, float)):  # YAML's `true` is no number either
            raise ConfigError(here, f"expected a number, got {type(value).__name__}")
        if as_float:
            try:
                value = float(value)
            except OverflowError:
                raise ConfigError(here, "the number is too large") from None
        out[str(role)] = value
    return out


def _engine_cap_roles(agent_name: str, key: str) -> frozenset[str]:
    """The roles the engine's own defaults name in `agents.<agent_name>.<key>`: a pack that drops one of those roles
    from `models` must null its cap too, while any other role missing from `models` is a misspelt name."""
    try:
        data = yaml.safe_load(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return frozenset()
    agent = ((data or {}).get("agents") or {}).get(agent_name) if isinstance(data, dict) else None
    roles = agent.get(key) if isinstance(agent, dict) else None
    return frozenset(str(role) for role in roles) if isinstance(roles, dict) else frozenset()


def _step_turns(value: Any, path: str) -> int | None:
    """A step's `max_turns`, checked when the config loads (a run start never calls `validate`, and `0` there would
    silently mean no cap): unset, or a whole number of turns, 1 or more."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(path, "max_turns must be a whole number of turns, 1 or more")
    return value


CARRY_KEYS = ("max_tasks", "max_context_pct")
CARRY_DEFAULTS = (1, 40)  # off: one task per session, as before `carry`; and the context a carry must stay below
CARRY_CONTEXT_RANGE = (10, 70)


def _step_carry(value: Any, path: str, foreach: Any) -> dict | None:
    """A plan-task step's `carry`, checked when the config loads (a run start never calls `validate`): unset, or a
    mapping of `max_tasks` (a whole number, 1 or more) and `max_context_pct` (a number from 10 to 70)."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ConfigError(path, "carry must be a mapping")
    if foreach != "plan_task":
        raise ConfigError(path, "only a `foreach: plan_task` step has `carry`")
    unknown = [str(key) for key in value if key not in CARRY_KEYS]
    if unknown:
        raise ConfigError(_join(path, unknown[0]), "carry takes only max_tasks and max_context_pct")
    tasks = value.get("max_tasks")
    if tasks is not None and (isinstance(tasks, bool) or not isinstance(tasks, int) or tasks < 1):
        raise ConfigError(_join(path, "max_tasks"), "max_tasks must be a whole number of at least 1")
    pct = value.get("max_context_pct")
    low, high = CARRY_CONTEXT_RANGE
    if pct is not None and (isinstance(pct, bool) or not isinstance(pct, (int, float)) or not low <= pct <= high):
        raise ConfigError(_join(path, "max_context_pct"), f"max_context_pct must be a number from {low} to {high}")
    return dict(value)


def carry_limits(step: Step) -> tuple[int, int | float]:
    """`(max_tasks, max_context_pct)` of a plan-task step's `carry`, with the defaults for what it leaves out."""
    carry = step.carry or {}
    tasks, pct = (carry.get(key) for key in CARRY_KEYS)
    return (CARRY_DEFAULTS[0] if tasks is None else tasks, CARRY_DEFAULTS[1] if pct is None else pct)


def _whole(data: dict, key: str, path: str, default: int) -> int:
    """An optional whole number; a bool, which YAML reads from `true`, is not one here."""
    value = _optional(data, key, path, int, default)
    if isinstance(value, bool):
        raise ConfigError(_join(path, key), "expected int, got bool")
    return value


def resolve_turn_cap(cfg: Config, agent_name: str, step: Step, role: str) -> int | None:
    """The `--max-turns` of a call: the step's own `max_turns`, else the agent's cap for `role`, else its `max_turns`.
    0 is "no cap" and never falls back to the next; None means no cap is configured at all."""
    if step.max_turns is not None:
        return step.max_turns
    spec = cfg.agents[agent_name]
    if role in spec.max_turns_by_role:
        return spec.max_turns_by_role[role]
    return spec.max_turns


def session_budget(cfg: Config, agent_name: str, role: str) -> float | None:
    """The `--max-budget-usd` of a call for `role`, or None for no cap (no entry, or 0)."""
    value = cfg.agents[agent_name].session_budget_usd.get(role)
    return float(value) if value else None


def _build_prices(raw: Any, path: str) -> dict[str, dict[str, float]]:
    """`{model id: {input, output, cache_read, cache_write_5m, cache_write_1h}}` in USD per 1M tokens."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(path, "expected a mapping of model id to prices")
    out: dict[str, dict[str, float]] = {}
    for model, row in raw.items():
        here = _join(path, str(model))
        if not isinstance(row, dict):
            raise ConfigError(here, "expected a mapping of price names to numbers")
        for key, value in row.items():
            if key not in PRICE_KEYS:
                raise ConfigError(_join(here, str(key)), f"unknown price; known: {', '.join(PRICE_KEYS)}")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise ConfigError(_join(here, str(key)), "expected a number of USD per 1M tokens, 0 or more")
        out[str(model)] = {str(k): float(v) for k, v in row.items()}
    return out


def _step_type(raw: dict, path: str) -> str:
    """D4: explicit `type`, else `steps` -> group, else skill/prompt/role -> agent, else gates."""
    explicit = raw.get("type")
    if explicit is not None:
        return str(explicit)
    if "steps" in raw:
        return "group"
    if any(raw.get(k) for k in ("skill", "prompt", "role")):
        return "agent"
    if "gates" in raw:
        return "gate"
    raise ConfigError(path, "cannot tell the step type: give it `type`, `steps`, `skill`/`prompt`/`role`, or `gates`")


class _Builder:
    def __init__(self, origins: dict[str, str]) -> None:
        self.origins = origins

    def steps(self, value: Any, path: str) -> list[Step]:
        """Build a step list found at `path`; steps pulled in by reference keep their source path."""
        if not isinstance(value, list):
            raise ConfigError(path, "expected a list of steps")
        base = self.origins.get(path, path)
        return [self.step(raw, f"{base}[{i}]") for i, raw in enumerate(value)]

    def step(self, raw: Any, path: str, default_id: str | None = None) -> Step:
        if not isinstance(raw, dict):
            raise ConfigError(path, "a step must be a mapping")
        for key in raw:
            if key not in STEP_KEYS:
                raise ConfigError(_join(path, str(key)), "unknown step key")
        step_type = _step_type(raw, path)
        review = None
        if raw.get("review") not in (None, False):
            review = self.step(raw["review"], _join(path, "review"), default_id="review")
        nested = self.steps(raw["steps"], _join(path, "steps")) if "steps" in raw else []
        fix = self.step(raw["fix"], _join(path, "fix"), default_id="fix") if raw.get("fix") else None
        sync = self.step(raw["sync"], _join(path, "sync"), default_id="sync") if raw.get("sync") else None
        step_id = raw.get("id") or raw.get("skill") or default_id or step_type
        if not isinstance(raw.get("reconciles", False), bool):
            raise ConfigError(_join(path, "reconciles"), "reconciles must be true or false")
        return Step(
            id=str(step_id),
            type=step_type,
            skill=raw.get("skill"),
            role=raw.get("role"),
            prompt=raw.get("prompt"),
            output=raw.get("output"),
            when=raw.get("when"),
            unless=raw.get("unless"),
            repeat=raw.get("repeat"),
            next=raw.get("next"),
            gates=raw.get("gates"),
            fix_loop=bool(raw.get("fix_loop", False)),
            gates_first=bool(raw.get("gates_first", False)),
            review=review,
            commit=raw.get("commit", False),
            message=raw.get("message"),
            foreach=raw.get("foreach"),
            expect=raw.get("expect"),
            model=raw.get("model"),
            wait_for=raw.get("wait_for"),
            checks=list(raw.get("checks") or []),
            on_fail=raw.get("on_fail"),
            steps=nested,
            lanes=_string_list(raw.get("lanes", []), _join(path, "lanes")),
            tdd=bool(raw.get("tdd", True)),
            small_plan=raw.get("small_plan"),
            batch=raw.get("batch"),
            carry=_step_carry(raw.get("carry"), _join(path, "carry"), raw.get("foreach")),
            brief=brief_files(raw.get("brief"), _join(path, "brief")),
            task_briefs=dict(raw.get("task_briefs") or {}),
            name=raw.get("name"),
            blocks_on_findings=bool(raw.get("blocks_on_findings", False)),
            reconciles=raw.get("reconciles", False),
            forbid=_string_list(raw.get("forbid", []), _join(path, "forbid")),
            fix=fix,
            sync=sync,
            human_paths=_string_list(raw.get("human_paths", []), _join(path, "human_paths")),
            gate_tier=raw.get("gate_tier", "full"),  # kept as written: `validate` refuses anything but full or affected
            max_turns=_step_turns(raw.get("max_turns"), _join(path, "max_turns")),
            path=path,
        )

    def phases(self, data: dict) -> dict[str, Phase]:
        out: dict[str, Phase] = {}
        for name, raw in data.items():
            path = f"phases.{name}"
            if not isinstance(raw, dict):
                raise ConfigError(path, "expected a mapping")
            model = raw.get("model")
            if model is not None and not isinstance(model, (str, dict)):
                raise ConfigError(_join(path, "model"), "expected a model name or a role map")
            out[name] = Phase(
                name=name,
                agent=raw.get("agent"),
                model=model,
                skip_if=raw.get("skip_if"),
                steps=self.steps(raw.get("steps", []), _join(path, "steps")),
                needs_approval=raw.get("needs_approval", True) is not False,  # anything but an explicit false keeps the human
                resolve=raw.get("resolve") is True,
                approval_note=raw.get("approval_note"),
            )
        return out


def _gate_inputs(value: Any, path: str) -> list[str]:
    """A gate's `inputs` as written (`validate` says what is wrong with it); absent or null is none."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ConfigError(_join(path, "inputs"), "expected a list of globs")
    return list(value)


def _gate_affected(value: Any, path: str, inputs: list[str]) -> Affected | None:
    """A gate's `affected: {run, paths}`; `paths` defaults to the gate's `inputs`, else `["**"]` (`validate` checks
    the template and the globs)."""
    if value is None:
        return None
    here = _join(path, "affected")
    if not isinstance(value, dict):
        raise ConfigError(here, "expected a mapping with `run` and `paths`")
    for key in value:
        if key not in AFFECTED_KEYS:
            raise ConfigError(_join(here, str(key)), "unknown key: affected has `run` and `paths`")
    paths = value.get("paths")
    if paths is not None and not isinstance(paths, list):
        raise ConfigError(_join(here, "paths"), "expected a list of globs")
    return Affected(run=_require(value, "run", here, str), paths=list(paths) if paths is not None else list(inputs or ["**"]))


def _exit_codes(raw: dict, key: str, path: str, default: tuple[int, ...]) -> tuple[int, ...]:
    """A probe gate's `ok_exit` or `found_exit`: a list of ints. Which ints are allowed is for `validate` to say."""
    value = raw.get(key)
    if value is None:
        return default
    if not isinstance(value, list) or not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        raise ConfigError(_join(path, key), "expected a list of whole numbers")
    return tuple(value)


def _build_gates(data: dict) -> dict[str, Gate]:
    out: dict[str, Gate] = {}
    for name, raw in data.items():
        path = f"gates.{name}"
        if not isinstance(raw, dict):
            raise ConfigError(path, "expected a mapping")
        inputs = _gate_inputs(raw.get("inputs"), path)
        out[name] = Gate(
            name=name,
            run=_require(raw, "run", path, str),
            cwd=_optional(raw, "cwd", path, str, None),
            when_exists=_optional(raw, "when_exists", path, str, None),
            baseline=raw.get("baseline"),  # kept as written: `validate` refuses anything but red or green
            agent_check=_optional(raw, "agent_check", path, bool, False),
            group=_optional(raw, "group", path, str, None),
            resource=_optional(raw, "resource", path, str, None),
            inputs=inputs,
            affected=_gate_affected(raw.get("affected"), path, inputs),
            ok_exit=_exit_codes(raw, "ok_exit", path, (0,)),
            found_exit=_exit_codes(raw, "found_exit", path, (1,)),
            timeout_min=_optional(raw, "timeout_min", path, (int, float), None),  # `validate` refuses a bool or <= 0
            report=_optional(raw, "report", path, str, None),
        )
    return out


def gate_timeout_s(cfg: Config, gate: Gate) -> float:
    """The seconds a gate may run: its own `timeout_min`, else `defaults.gate_timeout_min`."""
    return (gate.timeout_min or cfg.defaults.gate_timeout_min) * 60


def _check_format(raw: dict) -> None:
    """A pack says which format it is written in (`version`) and which engines may run it (`engine`)."""
    version = _require(raw, "version", "", int)
    if isinstance(version, bool) or version != pack.PACK_VERSION:
        raise ConfigError("version", f"pack format {version}; this engine reads format {pack.PACK_VERSION}")
    spec = _require(raw, "engine", "", str)
    try:
        ok = pack.engine_satisfies(spec)
    except pack.PackError as exc:
        raise ConfigError("engine", str(exc)) from exc
    if not ok:
        raise ConfigError("engine",
                          f"engine: '{spec}' does not include this engine; this engine is {pack.ENGINE_VERSION}")


def _skills_dir(value: str) -> str:
    """`project.skills_dir` in one spelling (`./skills/` is `skills`), so the user-only-skill guard matches every
    read of it; empty stays empty for the validator to refuse."""
    value = value.strip()
    return posixpath.normpath(value) if value else ""


def _agent_rules(value: Any) -> tuple[str, ...]:
    """`project.agent_rules` as strings. A value that is not a list of them reads as the default here, and
    `validate` reports it from the raw config, so nothing that is not a path reaches a reader."""
    if not isinstance(value, list):
        return DEFAULT_AGENT_RULES
    return tuple(entry for entry in value if isinstance(entry, str))


def rules_path_problem(entry: object) -> str | None:
    """Why `entry` is no `project.agent_rules` path, or None: a non-empty relative path inside the repository, with
    no `..`, no leading `-`, and not under `.agentflow` or `.git` (compared case-folded)."""
    if not isinstance(entry, str) or not entry.strip():
        return "must be a non-empty path"
    if entry.startswith("-"):
        return "must not start with '-'"
    path = PurePosixPath(entry)
    if path.is_absolute():
        return "must be relative to the repository root"
    if ".." in path.parts:
        return "must not contain '..'"
    if path.parts and path.parts[0].casefold() in (".agentflow", ".git"):
        return f"must not be under {path.parts[0].casefold()}"
    return None


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_BACKTICKS = re.compile(r"`+")
_IMPORT = re.compile(r"(?<![\w`])@[^\s`]+")


def _outside_code_spans(line: str) -> str:
    """`line` without its inline code spans: a run of backticks opens a span that the next run of the same length
    closes, and an unmatched run is plain text. One pass over the runs, so the work is linear in the line."""
    runs = [(m.start(), m.end()) for m in _BACKTICKS.finditer(line)]
    if not runs:
        return line
    following = [-1] * len(runs)  # the next run of the same length, if any
    last: dict[int, int] = {}
    for k in range(len(runs) - 1, -1, -1):
        length = runs[k][1] - runs[k][0]
        following[k] = last.get(length, -1)
        last[length] = k
    kept: list[str] = []
    at = 0
    k = 0
    while k < len(runs):
        close = following[k]
        if close < 0:
            k += 1
            continue
        kept.append(line[at:runs[k][0]])
        at = runs[close][1]
        k = close + 1
    kept.append(line[at:])
    return " ".join(kept)


def _has_import(text: str) -> bool:
    """True when `text` has an `@path` token outside fenced code blocks and inline code spans. A decorator in prose
    counts too: that fails toward today's behaviour (Claude loads its own memory files)."""
    fence = ""
    for line in text.splitlines():
        marker = _FENCE.match(line)
        if fence:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence):
                fence = ""
            continue
        if marker:
            fence = marker.group(1)
            continue
        if _IMPORT.search(_outside_code_spans(line)):
            return True
    return False


def memory_blockers(paths: list[str], read: Callable[[str], str | None], rules: Sequence[str]) -> list[str]:
    """Why a run brief can't carry the repository's rules, given a tree's file list and a reader for a listed rules
    file (None when it can't be read): Claude's own memory files the brief would not replace. Names are matched with
    their case folded, since on a case-insensitive disk Claude opens `claude.md` as `CLAUDE.md`; a `CLAUDE.local.md`
    anywhere is one too (Claude loads it beside `CLAUDE.md`)."""
    listed = sorted(set(paths))
    folded = {path: path.casefold() for path in listed}
    out: list[str] = [path for path in listed if folded[path] == ".claude/claude.md"]
    if any(name.startswith(".claude/rules/") for name in folded.values()):
        out.append(".claude/rules/")
    for path in listed:
        name = folded[path]
        if (name.endswith("/claude.md") and name != ".claude/claude.md") or name.rsplit("/", 1)[-1] == "claude.local.md":
            out.append(path)
    for rule in rules:
        text = read(rule)
        if text is not None and _has_import(text):
            out.append(f"{rule}: @ import")
    named = {PurePosixPath(rule).as_posix() for rule in rules}
    out.extend(f"{path} is not in agent_rules" for path in listed if folded[path] == "claude.md" and path not in named)
    return out


def brief_partial(name: str, text: str) -> tuple[str, list[str]]:
    """`_preamble.md` or `_result.md` (`name`) as a run's brief holds it, and the placeholders in it that the brief
    can't fill (outside `BRIEF_PLACEHOLDERS`, in order): CRLF made LF, and in the preamble the effort-check block and an
    old copy's slot lines dropped. The runner (`lanes.build_brief`) and `validate` both read it here."""
    text = text.replace("\r\n", "\n")
    if name == "_preamble.md":
        text = PREAMBLE_SLOT.sub("", EFFORT_BLOCK.sub("", text))
    return text, list(dict.fromkeys(found for found in _PLACEHOLDER.findall(text) if found not in BRIEF_PLACEHOLDERS))


def _work_source(raw: dict) -> WorkSource | None:
    block = _optional(raw, "work_source", "", dict, None)
    if block is None:
        return None
    kind = _require(block, "kind", "work_source", str)
    if kind == "capability_map":
        return WorkSource(kind=kind, path=_require(block, "path", "work_source", str))
    if kind == "backlog":  # `path: None` (a deep-merge delete) leaves it unset
        return WorkSource(kind=kind, path=_optional(block, "path", "work_source", str, None) or DEFAULT_BACKLOG_FILE)
    return WorkSource(kind=kind, path=_optional(block, "path", "work_source", str, ""))


def backlog_path(work_source: WorkSource | None) -> str | None:
    """The backlog file's path, normalised (`./backlog.yml` becomes `backlog.yml`), or None unless the work source is
    `backlog`."""
    if work_source is None or work_source.kind != "backlog":
        return None
    return PurePosixPath(work_source.path).as_posix()


def _backlog_forbidden(work_source: WorkSource | None) -> list[str]:
    """The backlog file's path as a forbidden path, for a `backlog` work source."""
    path = backlog_path(work_source)
    return [path] if path else []


def _backlog_policy(raw: dict) -> BacklogPolicy:
    block = _optional(raw, "backlog", "", dict, {})
    ignore = block.get("ignore_specs")
    globs = tuple(g for g in ignore if isinstance(g, str)) if isinstance(ignore, list) else ()
    defaults = BacklogPolicy()
    claims = block.get("claims")
    ref = block.get("claim_ref")
    stale = block.get("claim_stale_h")
    return BacklogPolicy(
        ignore_specs=globs,
        claims=claims if isinstance(claims, bool) else defaults.claims,
        claim_ref=ref if ref in CLAIM_REFS else defaults.claim_ref,
        claim_stale_h=stale if _is_int(stale) and 1 <= stale <= CLAIM_STALE_H_MAX else defaults.claim_stale_h)


def _skills_map(raw: dict) -> dict[str, str]:
    block = _optional(raw, "skills", "", dict, {})
    return {str(k): str(v) for k, v in _optional(block, "map", "skills", dict, {}).items()}


def _read_yaml(path: Path) -> Any:
    """`path` parsed. A file that can't be read, is longer than `layers.MAX_CONFIG_BYTES`, isn't UTF-8 or YAML or is
    refused by `layers.parse_config` is a `ConfigError` naming it, never a traceback."""
    try:
        text = layers.read_config_text(path)
        if text is None:
            raise ConfigError("", f"{path} is larger than {layers.MAX_CONFIG_BYTES} bytes")
        loaded = layers.parse_config(text)
    except layers.ConfigRefused as refused:
        raise ConfigError("", f"{path} {refused}") from refused
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError("", f"cannot read {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ConfigError("", f"{path} is not valid UTF-8 text") from exc
    except RecursionError as exc:
        raise ConfigError("", f"{path} is nested too deeply to read") from exc
    return loaded


def _read_mapping(path: Path) -> dict:
    loaded = _read_yaml(path)
    if not isinstance(loaded, dict):
        raise ConfigError("", f"{path} must hold a mapping at the top level")
    return loaded


def _merge_layers(project: dict, path: Path, user: bool,
                  user_file: Path | None = None) -> tuple[dict, dict, Path | None]:
    """`(merged, origins, user file or None)` for the stack engine defaults -> the starter the pack names (if any)
    -> the pack -> the user's own file (`user_file` when given, else `layers.user_config_path()`).

    The user file is read only when `user` is true and it exists, and it is checked (`layers.check_user`) against
    the merged layers below it before it is merged: it never reaches `merge` unchecked."""
    try:
        stack = [*layers.base_layers(project.get("starter")), layers.Layer("project", project, path)]
        merged, origins = layers.merge(stack)
        if not user:
            return merged, origins, None
        try:
            user_path = Path(user_file) if user_file is not None else layers.user_config_path()
        except RuntimeError:  # no home directory to look in: there is no user file
            return merged, origins, None
        try:
            present = user_path.exists()
        except OSError as exc:  # an unreadable parent directory: say which file, not a traceback
            raise ConfigError("", f"cannot read {user_path}: {exc}") from exc
        if not present:
            return merged, origins, None
        data = _read_yaml(user_path)
        data = {} if data is None else data  # an empty file sets nothing
        layers.check_user(data, merged, user_path)
        merged, origins = layers.merge([*stack, layers.Layer("user", data, user_path)])
    except layers.LayerError as exc:
        raise ConfigError(exc.path, exc.message) from exc
    return merged, origins, user_path


def load_config(path: Path, *, layered: bool = True, user: bool = True, user_file: Path | None = None) -> Config:
    """Merge the layers, resolve `@` references and build the dataclasses.

    The layers are the engine defaults (`agentflow/defaults/config.yaml`), the starter the pack names with `starter:`
    (`agentflow/starters/<name>/config.yaml`), the pack at `path` and the user's own file
    (`layers.user_config_path`), bottom-up. `version` and `engine` are checked on the pack file alone.
    `layered=False` loads the pack file alone, as before the layers; `user=False` leaves the user file unread.
    `user_file` reads that file as the user file instead (the Settings page checks a candidate text this way); it
    is ignored when `user` is false. An error at a key the user file set names that file."""
    path = Path(path)
    project = _read_mapping(path)
    _check_format(project)
    user_path: Path | None = None
    if layered:
        merged, origins, user_path = _merge_layers(project, path, user, user_file)
    else:
        merged, origins = copy.deepcopy(project), {key: "project" for key in layers.leaf_keys(project)}
    try:
        config = _build(merged, origins, path, _switched_off(project, merged) if layered else ())
    except ConfigError as exc:
        if user_path is not None and exc.path and layers.origin_of(origins, exc.path) == "user":
            raise ConfigError(f"{user_path}: {exc.path}", exc.message) from exc
        raise
    config.switches = _loaded_switches(merged, origins)
    config.hosts = _loaded_hosts(path, merged)
    return config


def _loaded_switches(merged: dict, origins: dict) -> Switches:
    """The host switches a config load sees: a value counts only when the user file or the engine defaults set it,
    so a pack (or a starter) can never turn a host on or off. A value `switch_values` refuses is the default here
    (`validate` reports it; the live `integrations_run.switches()` refuses the user file)."""
    trusted: dict = {}
    for name in ("github", "azure_devops", "github_enterprise"):
        block = merged.get(name)
        if isinstance(block, dict) and origins.get((name, "enabled")) in ("user", "engine"):
            trusted[name] = {"enabled": block.get("enabled")}
    try:
        values = layers.switch_values(trusted)
    except layers.LayerError:
        return DEFAULT_SWITCHES
    return Switches(*values)


def _loaded_hosts(path: Path, merged: dict) -> Hosts:
    """The forge and tracker of the repository the pack at `path` belongs to (`integrations_run.resolve`); a
    `forge.host` or `tracker.kind` it refuses, or a user file `validate` rejects (its connections name the GitHub
    Enterprise hosts), is A1's GitHub-only pair (`validate` reports the value)."""
    from agentflow import integrations_run

    def key(block: str, name: str) -> str:
        found = merged.get(block)
        value = found.get(name, "auto") if isinstance(found, dict) else "auto"
        return value if isinstance(value, str) else ""  # "" is no valid key: resolve refuses it

    repo = path.parent.parent if path.parent.name == ".agentflow" else path.parent
    try:
        return integrations_run.resolve(repo, key("forge", "host"), key("tracker", "kind"))
    except (ValueError, layers.LayerError):
        return GITHUB_ONLY


def _switched_off(project: dict, merged: dict) -> tuple[str, ...]:
    """The obligation ids a layer switched off, for `validate` to report (the merge drops a `null`, and a `null`
    `policy` or `obligations` drops them all): each engine default missing from the merged obligations, then the
    floor when the pack file sets it to `null`."""
    def entries(data: Any) -> dict:
        policy = data.get("policy") if isinstance(data, dict) else None
        found = policy.get("obligations") if isinstance(policy, dict) else None
        return found if isinstance(found, dict) else {}

    engine, kept = entries(layers.base_layers(project.get("starter"))[0].data), entries(merged)
    ids = [key for key in engine if key not in FLOOR_IDS and key not in kept]
    ids.extend(floor for floor in FLOOR_IDS if floor in entries(project) and entries(project)[floor] is None)
    return tuple(ids)


def _build_route(raw: Any) -> Route:
    """The `route` block as data. A wrong shape is an error here; a wrong value inside a profile (an unknown key, a
    skip entry that names no step, a round count below 1) is left for `validate` to name, so it reads the text."""
    if raw is None:
        return Route()
    if not isinstance(raw, dict):
        raise ConfigError("route", "expected a mapping with `mode`, `lanes` and `profiles`")
    profiles_raw = _optional(raw, "profiles", "route", dict, {})
    profiles: dict[str, RouteProfile] = {}
    for name, entry in profiles_raw.items():
        path = f"route.profiles.{name}"
        if entry is None:
            entry = {}
        if not isinstance(entry, dict):
            raise ConfigError(path, "expected a mapping with `skip`, `doubt_rounds` and `per_task_review`")
        skip = entry.get("skip")
        rounds = entry.get("doubt_rounds")
        review = entry.get("per_task_review", True)
        wave_review = entry.get("wave_review", True)
        profiles[str(name)] = RouteProfile(
            skip=tuple(item for item in skip if isinstance(item, str)) if isinstance(skip, list) else (),
            doubt_rounds={str(k): v for k, v in rounds.items() if isinstance(v, int) and not isinstance(v, bool)}
            if isinstance(rounds, dict) else {},
            per_task_review=review if isinstance(review, bool) else True,
            wave_review=wave_review if isinstance(wave_review, bool) else True,
        )
    # a mode outside the list runs as `off`, today's route: YAML reads a bare `off` as false, and `validate` names it
    mode = raw.get("mode", "off")
    return Route(mode=mode if mode in ("observe", "on") else "off",
                 lanes=_string_list(raw.get("lanes", ["feature"]), "route.lanes"),
                 profiles=profiles)


def _build_parallel(raw: dict) -> Parallel:
    """The `parallel` block as data. A value of the wrong type loads as today's (off, no paths) and `validate` names
    it from the text, so a typo never turns waves on."""
    block = _optional(raw, "parallel", "", dict, {})
    subagents = block.get("max_subagents", 1)
    paths = block.get("serial_paths", [])
    return Parallel(
        max_subagents=subagents if isinstance(subagents, int) and not isinstance(subagents, bool) else 1,
        serial_paths=[item for item in paths if isinstance(item, str) and item] if isinstance(paths, list) else [],
    )


def _build_slots(raw: dict) -> Slots:
    """The `slots` block as data. A value of the wrong type loads as today's (off), and `validate` names it from the
    text, so a typo never turns slots on."""
    count = _optional(raw, "slots", "", dict, {}).get("count", 1)
    return Slots(count=count if isinstance(count, int) and not isinstance(count, bool) else 1)


def _build_queue(raw: dict) -> Queue:
    """The `queue` block as data; a value of the wrong type loads as the default and `validate` names it."""
    human = _optional(raw, "queue", "", dict, {}).get("human_slot", 1)
    return Queue(human_slot=human if isinstance(human, int) and not isinstance(human, bool) and human >= 0 else 1)


def _build_policy(policy: dict, disabled: tuple[str, ...]) -> Policy:
    """The obligations, in layer order, then the engine floor, whatever the layers say. An evidence item that does
    not parse becomes `UNRECOGNISED`, which `conformance.evaluate` never counts as met, so a typo fails closed;
    `validate` reports it from the text."""
    entries = _optional(policy, "obligations", "policy", dict, {})
    out: dict[str, Obligation] = {}
    for key, entry in entries.items():
        path = f"policy.obligations.{key}"
        if not isinstance(key, str):
            raise ConfigError("policy.obligations", f"an obligation id is text, got {key!r}")
        if key in FLOOR_IDS:
            continue
        if not isinstance(entry, dict):
            raise ConfigError(path, "expected a mapping with `require` (and optionally `when` and `lanes`)")
        parsed = (parse_evidence(item) for item in _string_list(entry.get("require", []), f"{path}.require"))
        out[key] = Obligation(
            id=key,
            require=tuple(UNRECOGNISED if item is None else item for item in parsed),
            when=_optional(entry, "when", path, str, None),
            lanes=tuple(_string_list(entry.get("lanes", []), f"{path}.lanes")),
        )
    out[ADVISORY_FLOOR_ID] = Obligation(ADVISORY_FLOOR_ID, (Evidence("expect", ADVISORY_CLEARED),),
                                        lanes=("vuln",))
    out[FLOOR_ID] = Obligation(FLOOR_ID, (Evidence("gates", "verify"),))
    return Policy(enforce=_optional(policy, "enforce", "policy", str, "report"), obligations=out, disabled=disabled)


BOARDS_NAME_MAX = 128
BOARDS_EPIC_TYPES_MAX = 20


def _has_control(text: str) -> bool:
    return any(unicodedata.category(char) == "Cc" for char in text)


def boards_tag_ok(value: object) -> bool:
    """`azure_boards.in_progress_tag` apart from the claims rule: text of at most 100 characters with no ';' (Azure's
    tag separator), no control character and no leading or trailing space. "" passes here."""
    return boards_sync.tag_problem(value) is None


def boards_epic_types_ok(value: object) -> bool:
    """`azure_boards.epic_types`: at most 20 names, each 1 to 128 characters with no control character, distinct once
    normalised (NFC) and case-folded."""
    if not isinstance(value, list) or len(value) > BOARDS_EPIC_TYPES_MAX:
        return False
    if not all(isinstance(name, str) and 1 <= len(name) <= BOARDS_NAME_MAX and not _has_control(name) for name in value):
        return False
    return len({unicodedata.normalize("NFC", name).casefold() for name in value}) == len(value)


def boards_types_ok(value: object) -> bool:
    """`azure_boards.types`: 1 to 20 work item type names, each 1 to 128 characters with no control character,
    distinct once normalised (NFC) and case-folded."""
    if not isinstance(value, list) or not 1 <= len(value) <= boards_sync.TYPES_MAX:
        return False
    if any(boards_sync.type_problem(name) for name in value):
        return False
    return len({unicodedata.normalize("NFC", name).casefold() for name in value}) == len(value)


def boards_state_ok(value: object) -> bool:
    """`azure_boards.state_on_start`: "" or 1 to 128 characters with no control character."""
    return isinstance(value, str) and len(value) <= BOARDS_NAME_MAX and not _has_control(value)


def _boards_policy(block: object) -> AzureBoardsPolicy:
    """The `azure_boards` block, leniently: a value of the wrong type or shape keeps its default (`validate` names it)."""
    default = AzureBoardsPolicy()
    if not isinstance(block, dict):
        return default
    tag, types = block.get("in_progress_tag"), block.get("epic_types")
    state, complete = block.get("state_on_start"), block.get("complete_on_merge")
    kinds, tags = block.get("type_lanes"), block.get("tag_lanes")
    sync_types, finding_type = block.get("types"), block.get("finding_type")

    def text(key: str) -> str:
        found = block.get(key)
        return found if isinstance(found, str) else getattr(default, key)

    return AzureBoardsPolicy(
        in_progress_tag=tag if boards_tag_ok(tag) else default.in_progress_tag,
        epic_types=tuple(types) if boards_epic_types_ok(types) else default.epic_types,
        state_on_start=state if boards_state_ok(state) else default.state_on_start,
        complete_on_merge=complete if isinstance(complete, bool) else default.complete_on_merge,
        area_path=text("area_path"),
        team=text("team"),
        iteration=text("iteration"),
        types=(tuple(sync_types) if isinstance(sync_types, list) and all(isinstance(n, str) for n in sync_types)
               else default.types),
        sync_tag=text("sync_tag"),
        type_lanes=dict(kinds) if _all_text(kinds) else dict(default.type_lanes),
        tag_lanes=dict(tags) if _all_text(tags) else dict(default.tag_lanes),
        finding_type=finding_type if isinstance(finding_type, str) and finding_type else default.finding_type,
    )


def _all_text(value: object) -> bool:
    """A mapping whose keys and values are all text."""
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())


def _build(merged: dict, layer_origins: dict, path: Path, disabled: tuple[str, ...] = ()) -> Config:
    origins: dict[str, str] = {}
    raw = _resolve(merged, "", merged, (), origins)

    project = _require(raw, "project", "", dict)
    defaults = _require(raw, "defaults", "", dict)
    effort = _require(raw, "effort", "", dict)
    context = _require(raw, "context", "", dict)
    memory = _optional(raw, "memory", "", dict, {})
    graph = _optional(raw, "graph", "", dict, {})
    verify = _optional(raw, "verify", "", dict, {})
    issues =_optional(raw, "issues", "", dict, {})
    vuln = _optional(raw, "vuln", "", dict, {})
    policy = _optional(raw, "policy", "", dict, {})
    guardrails = _require(raw, "guardrails", "", dict)
    override = _optional(guardrails, "constraint_override", "guardrails", dict, {})
    recovery = _optional(raw, "recovery", "", dict, {})
    preflight = _optional(raw, "preflight", "", dict, {})
    watchdog = _optional(raw, "watchdog", "", dict, {})
    usage = _optional(raw, "usage", "", dict, {})
    agents = _require(raw, "agents", "", dict)
    gate_sets = _require(raw, "gate_sets", "", dict)
    docs = dict(_optional(project, "docs", "project", dict, {}))
    builder = _Builder(origins)

    work_source = _work_source(raw)
    return Config(
        version=_require(raw, "version", "", int),
        project=Project(
            base_branch=_require(project, "base_branch", "project", str),
            fork_from=_require(project, "fork_from", "project", str),
            branch=_require(project, "branch", "project", str),
            worktrees_dir=_optional(project, "worktrees_dir", "project", str, None),
            docs=docs,
            commit_trailer=_require(project, "commit_trailer", "project", str),
            skills_dir=_skills_dir(_optional(project, "skills_dir", "project", str, DEFAULT_SKILLS_DIR)),
            spec_file=_optional(docs, "spec_file", "project.docs", str, DEFAULT_SPEC_FILE),
            done_status=_optional(docs, "done_status", "project.docs", str, DEFAULT_DONE_STATUS),
            agent_rules=_agent_rules(project.get("agent_rules")),
            cleanup_worktree_on_merge=_optional(project, "cleanup_worktree_on_merge", "project", bool, True),
        ),
        agents={name: _build_agent(name, spec, f"agents.{name}") for name, spec in agents.items()},
        defaults=Defaults(
            agent=_require(defaults, "agent", "defaults", str),
            step_timeout_min=_optional(defaults, "step_timeout_min", "defaults", int, 45),
            fix_attempts=_optional(defaults, "fix_attempts", "defaults", int, 3),
            run_budget_usd=_optional(defaults, "run_budget_usd", "defaults", (int, float), 25),
            gate_timeout_min=_optional(defaults, "gate_timeout_min", "defaults", (int, float), 30),
            env=_string_map(defaults.get("env"), "defaults.env"),
            task_budget_usd=_optional(defaults, "task_budget_usd", "defaults", (int, float), 2),
            env_inherit=_env_inherit(defaults.get("env_inherit")),
            run_budget_hard_usd=_optional(defaults, "run_budget_hard_usd", "defaults", (int, float), 65),
        ),
        effort=EffortPolicy(
            default=_require(effort, "default", "effort", str),
            allowed=_string_list(effort.get("allowed"), "effort.allowed"),
            sizing=_optional(effort, "sizing", "effort", bool, True),
        ),
        context=ContextPolicy(
            autocompact_pct=_require(context, "autocompact_pct", "context", int),
            autocompact_env=_optional(context, "autocompact_env", "context", str, "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"),
            rollover_pct=_require(context, "rollover_pct", "context", int),
            max_rollovers=_require(context, "max_rollovers", "context", int),
            max_compactions=_optional(context, "max_compactions", "context", int, 3),
            context_window_tokens=_optional(context, "context_window_tokens", "context", (int, str), 200000),
            default_window_tokens=_optional(context, "default_window_tokens", "context", int, 200000),
            progress_file=_require(context, "progress_file", "context", str),
            gate_output_lines=_require(context, "gate_output_lines", "context", int),
            run_brief=_optional(context, "run_brief", "context", bool, True),
            resume_gate_lines=_optional(context, "resume_gate_lines", "context", int, 80),
        ),
        memory=MemoryPolicy(
            lessons_max_tokens=_optional(memory, "lessons_max_tokens", "memory", int, 1500),
            digest_tokens=_optional(memory, "digest_tokens", "memory", int, 15000),
            retro_every_days=_optional(memory, "retro_every_days", "memory", int, 7),
            context_max_tokens=_optional(memory, "context_max_tokens", "memory", int, 800),
        ),
        graph=GraphPolicy(
            enabled=_optional(graph, "enabled", "graph", bool, False),
            exclude=tuple(_string_list(graph.get("exclude") or [], "graph.exclude")),
            max_file_kb=_optional(graph, "max_file_kb", "graph", int, 512),
            build_timeout_s=_optional(graph, "build_timeout_s", "graph", int, 30),
            share=_optional(graph, "share", "graph", str, "interface"),
            precedent_max_age_days=_optional(graph, "precedent_max_age_days", "graph", int, 180),
        ),
        verify=VerifyConfig(
            evidence="local" if verify.get("evidence") is None else verify["evidence"],  # a bad value is `validate`'s to name
            ci_checks=tuple(_string_list(verify.get("ci_checks") or [], "verify.ci_checks")),
            ci_paths=(tuple(_string_list(verify["ci_paths"] or [], "verify.ci_paths"))
                      if "ci_paths" in verify else CI_PATHS_FLOOR),
            feature_map=_optional(verify, "feature_map", "verify", str, ""),
        ),
        issues=IssuePolicy(
            in_progress_label=_optional(issues, "in_progress_label", "issues", str, "agentflow:in-progress"),
            comment=_optional(issues, "comment", "issues", bool, True),
            epic_labels=tuple(_string_list(issues.get("epic_labels", ["epic"]), "issues.epic_labels")),
            sync_label=_optional(issues, "sync_label", "issues", str, ""),
            sync_lane=_optional(issues, "sync_lane", "issues", str, "feature"),
            lane_labels=_string_map(issues.get("lane_labels", {"bug": "bug"}), "issues.lane_labels"),
        ),
        azure_boards=_boards_policy(raw.get("azure_boards")),
        vuln=VulnPolicy(
            source=_optional(vuln, "source", "vuln", str, "dependabot"),
            min_severity=_optional(vuln, "min_severity", "vuln", str, "low"),
            probe=_optional(vuln, "probe", "vuln", str, ""),
            sync=_optional(vuln, "sync", "vuln", bool, False),
            dependency_files=tuple(_string_list(vuln.get("dependency_files", list(DEPENDENCY_FILES)), "vuln.dependency_files")),
            forbid=tuple(_string_list(vuln.get("forbid", []), "vuln.forbid")),
            dependency_review=_optional(vuln, "dependency_review", "vuln", bool, False),
        ),
        gates=_build_gates(_require(raw, "gates", "", dict)),
        gate_sets={name: _string_list(members, f"gate_sets.{name}") for name, members in gate_sets.items()},
        guardrails=Guardrails(
            forbidden_paths=list(dict.fromkeys([  # the pack's own first; the engine's floor always holds
                *_string_list(guardrails.get("forbidden_paths", []), "guardrails.forbidden_paths"),
                *pack.ENGINE_FORBIDDEN,
                *_backlog_forbidden(work_source),  # only the runner edits the backlog file, never an agent
            ])),
            reject_trailers=_string_list(guardrails.get("reject_trailers", []), "guardrails.reject_trailers"),
            user_only_skills=_string_list(guardrails.get("user_only_skills", []), "guardrails.user_only_skills"),
            constraint_trailer=_optional(override, "trailer", "guardrails.constraint_override", str, ""),
            constraint_gates=_string_list(override.get("gates") or [], "guardrails.constraint_override.gates"),
        ),
        overlays=_optional(raw, "overlays", "", dict, {}),
        conditions=_optional(raw, "conditions", "", dict, {}),
        lanes=_string_list(_require(raw, "lanes", "", list), "lanes"),
        phases=builder.phases(_require(raw, "phases", "", dict)),
        record_step=builder.step(raw["record_step"], "record_step") if raw.get("record_step") else None,
        phase_approval=_optional(raw, "phase_approval", "", dict, {}),
        checkpoints=_optional(raw, "checkpoints", "", dict, {}),
        hitl=_optional(raw, "hitl", "", dict, {}),
        dashboard=_optional(raw, "dashboard", "", dict, {}),
        raw=raw,
        path=path,
        recovery=Recovery(
            give_up_h=_optional(recovery, "give_up_h", "recovery", (int, float), 24),
            failed_attempts=_optional(recovery, "failed_attempts", "recovery", int, 3),
        ),
        preflight=Preflight(enabled=_optional(preflight, "enabled", "preflight", bool, False)),
        watchdog=Watchdog(no_progress_min=_float(watchdog, "no_progress_min", "watchdog", 0),
                          read_only_idle_min=_float(watchdog, "read_only_idle_min", "watchdog", 5)),
        parallel=_build_parallel(raw),
        slots=_build_slots(raw),
        queue=_build_queue(raw),
        usage=Usage(governor=_governor(usage.get("governor")),
                    five_hour_soft=_float(usage, "five_hour_soft", "usage", 0.75),
                    five_hour_hard=_float(usage, "five_hour_hard", "usage", 0.92),
                    seven_day_soft=_float(usage, "seven_day_soft", "usage", 0.85),
                    finish_first=_optional(usage, "finish_first", "usage", bool, True)),
        autonomy=_optional(raw, "autonomy", "", dict, {}),
        resolve_step=builder.step(raw["resolve_step"], "resolve_step") if raw.get("resolve_step") else None,
        retro_step=builder.step(raw["retro_step"], "retro_step") if raw.get("retro_step") else None,
        ci=_optional(raw, "ci", "", dict, {}),
        work_source=work_source,
        skills_map=_skills_map(raw),
        merged=merged,
        layer_origins=layer_origins,
        policy=_build_policy(policy, disabled),
        route=_build_route(raw.get("route")),
        backlog=_backlog_policy(raw),
    )


# --------------------------------------------------------------------------- models


def resolve_model(cfg: Config, phase: Phase, step: Step, role: str, overrides: dict[str, str]) -> tuple[str, str]:
    """`(model, source)` for one agent call, first hit wins.

    `cli` (`--model <phase>=<model>`), `step` (`model:` on the step), `phase` (a string) or
    `phase_role` (the role's entry in a map, else its `default`), then `agent_role`
    (`agents.<agent>.models[<role>]`, the phase's agent or `defaults.agent`).
    """
    if phase.name in overrides:
        return overrides[phase.name], "cli"
    if step.model:
        return step.model, "step"
    if isinstance(phase.model, str):
        return phase.model, "phase"
    if isinstance(phase.model, dict):
        if role in phase.model:
            return phase.model[role], "phase_role"
        if "default" in phase.model:
            return phase.model["default"], "phase_role"
    agent_name = phase.agent or cfg.defaults.agent
    agent = cfg.agents.get(agent_name)
    if agent is not None and role in agent.models:
        return agent.models[role], "agent_role"
    raise ValueError(f"no model for role {role!r}: phase '{phase.name}' sets none and agent '{agent_name}' has no entry")
