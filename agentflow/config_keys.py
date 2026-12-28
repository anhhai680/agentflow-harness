"""The Settings page's decisions for the config keys that are no form field (spec settings-coverage §1).

A key is decided when the form has a field for it, or when a `Locked` entry here matches it. `LOCKED` only
describes: `config_edit._PROTECTED_KEYS` still decides what a save refuses, and a test keeps the two in step.
Pure: no file, no clock."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Locked:
    key: str             # dotted; `*` matches exactly one segment
    section: str         # the section that shows it; `<name>` is what the first `*` matched
    label: str           # what a person reads; `<name>` as in `section`
    why: str             # one sentence: why the form can't change it
    change: str = "git"  # "git" | "yaml" (the YAML tab may change it) | "user" (the user file, by hand)
    user_section: str = ""  # the section on Your settings, when it isn't `section`


def _each(prefix: str, section: str, *rows: tuple[str, str, str]) -> tuple[Locked, ...]:
    """One `git` entry per (name below `prefix`, label, reason)."""
    return tuple(Locked(f"{prefix}.{name}", section, label, why) for name, label, why in rows)


_RUNS_A_COMMAND = "It decides what the runner runs on this machine."
_A_FENCE = "It is one of the fences around a run."
_THE_WORKFLOW = "It is part of the workflow, which the pack reviews as a whole."
_TRUSTED_PATH = "It is a path the runner reads or writes."

LOCKED: tuple[Locked, ...] = (
    *_each("project", "Project",
           ("base_branch", "Base branch", "It is a ref the runner reads."),
           ("fork_from", "Fork from", "It is the ref every run starts from, and whose rules a run follows."),
           ("branch", "Run branch name", "It names the refs the runner creates and pushes."),
           ("worktrees_dir", "Worktrees folder", _TRUSTED_PATH),
           ("skills_dir", "Skills folder", "It decides which instructions an agent loads."),
           ("agent_rules", "Agent rules files", "It decides which instructions an agent is given."),
           ("commit_trailer", "Commit trailer", "The runner writes it on every commit it makes."),
           ("cleanup_worktree_on_merge", "Remove a merged run's worktree", "It decides what the runner deletes."),
           ("docs.specs", "Specs folder", _TRUSTED_PATH),
           ("docs.plans", "Plans folder", _TRUSTED_PATH),
           ("docs.spec_file", "Spec file name", _TRUSTED_PATH),
           ("docs.done_status", "Done status pattern", "It decides which modules the runner counts as done."),
           ("docs.idea", "Idea document", _TRUSTED_PATH),
           ("docs.decisions", "Decision records", _TRUSTED_PATH),
           ("docs.glossary", "Glossary", _TRUSTED_PATH),
           ("docs.*", "Other documents", _TRUSTED_PATH)),
    Locked("version", "Project", "Pack format", "The engine refuses a pack in any other format."),
    Locked("engine", "Project", "Engine versions", "It decides which engine may run this pack."),
    Locked("starter", "Project", "Starter", "It brings in gates, which are commands."),
    Locked("work_source.kind", "Project", "Work source", "It decides where the runner takes its work from."),
    Locked("work_source.path", "Project", "Backlog file", _TRUSTED_PATH),
    Locked("paths.*", "Project", "State folder", "It is where the runner keeps every run."),
    Locked("defaults.env", "Run defaults", "Environment of agents and gates",
           "A variable can change what a command does."),
    *_each("defaults.env_inherit", "Run defaults",
           ("drop", "Variables kept from runs", "It keeps secrets out of agents and gates."),
           ("drop_dotenv", "Drop the .env file's variables", "It keeps secrets out of agents and gates.")),
    Locked("context.autocompact_env", "Context", "Compaction variable", "It names a variable set for every agent."),
    Locked("context.progress_file", "Context", "Progress file name", _TRUSTED_PATH),
    Locked("gates.*", "Gates and proof", "Gate", _RUNS_A_COMMAND),
    Locked("gate_sets.*", "Gates and proof", "Gate set", "It decides which checks a run must pass."),
    Locked("gates_confirmed", "Gates and proof", "Gates confirmed",
           "It records that a person checked the gate commands."),
    *_each("verify", "Gates and proof",
           ("evidence", "Where the full suite runs", _A_FENCE),
           ("ci_checks", "CI checks that count as proof", _A_FENCE),
           ("ci_paths", "Paths that keep the local suite", _A_FENCE),
           ("feature_map", "Feature map", _TRUSTED_PATH)),
    *_each("guardrails", "Guardrails and policy",
           ("forbidden_paths", "Paths a run may not change", _A_FENCE),
           ("reject_trailers", "Commit trailers refused", _A_FENCE),
           ("user_only_skills", "Skills only you may use", _A_FENCE),
           ("constraint_override.trailer", "Trailer that lifts a constraint", _A_FENCE),
           ("constraint_override.gates", "Gates you may lift", _A_FENCE)),
    Locked("policy.enforce", "Guardrails and policy", "What a missed obligation does", _A_FENCE),
    Locked("policy.obligations.*", "Guardrails and policy", "Obligation", _A_FENCE),
    Locked("overlays.*", "Guardrails and policy", "Overlay", "It adds reviews for the paths it names."),
    Locked("conditions.*", "Guardrails and policy", "Condition", "It decides which steps are skipped."),
    Locked("lanes", "Phases", "Lanes", _THE_WORKFLOW),
    Locked("record_step", "Phases", "Step that records decisions", _THE_WORKFLOW),
    Locked("resolve_step", "Phases", "Step that settles a stop", _THE_WORKFLOW),
    *_each("phase_approval", "Phases",
           ("refine_prompt", "Prompt of a refine round", "It decides which instructions an agent is given."),
           ("show", "What an approval page shows", "It decides what a person sees before approving.")),
    Locked("skills.map", "Phases", "Skill of each stage", "It decides which instructions an agent loads."),
    *_each("phases.*", "Phases",
           ("skip_if", "Phase skipped when", _THE_WORKFLOW),
           ("steps", "Phase steps", _THE_WORKFLOW),
           ("approval_note", "Approval note", _THE_WORKFLOW),
           ("approval", "Who approves the phase", _A_FENCE),
           ("auto_approve", "Phase approved without you when", _A_FENCE)),
    Locked("phases.*.agent", "Phases", "Agent of the phase", "The form has no control for this key.", change="yaml"),
    *_each("agents.*", "Agent: <name>",
           ("command", "Command", _RUNS_A_COMMAND),
           ("base_args", "Arguments of every call", _RUNS_A_COMMAND),
           ("effort_arg", "Effort argument", _RUNS_A_COMMAND),
           ("profile", "Profile", "It selects settings that can loosen the agent's sandbox."),
           ("skill_loading", "How skills reach the agent", "It decides which instructions an agent loads."),
           ("permission_mode", "Permission mode", "It decides what an agent may do without asking.")),
    Locked("agents.claude.user_settings", "Agent: claude", "Claude runs read your own settings",
           "Your settings can add permissions to a run.", change="user", user_section="Models"),
    Locked("forge.host", "Hosts", "Code host", "It decides where the runner pushes and which token it sends."),
    Locked("tracker.kind", "Hosts", "Issue tracker", "It decides which host the runner asks about work."),
    Locked("azure_boards.project", "Azure Boards", "Project", "It decides where the runner reads and writes."),
    Locked("azure_boards.in_progress_tag", "Azure Boards", "In-progress tag",
           "The tag is the claim that stops two runs taking one item."),
    *_each("route", "Route",
           ("lanes", "Lanes that are sized", "It decides which runs may get a shorter route."),
           ("profiles", "What each size skips", "It can drop steps from a run.")),
    *_each("autonomy", "Autonomy",
           ("approvals", "Phases the runner may approve", "It can replace your approval."),
           ("ramp_samples", "Agreements needed before it approves", "It can replace your approval."),
           ("precedent", "Answer from earlier decisions", "It can replace your answer.")),
    *_each("ci", "CI",
           ("auto_merge", "Lanes that merge by themselves", "It lets the runner merge without you."),
           ("keep_mergeable", "Lanes kept mergeable", "It lets the runner push to a finished pull request."),
           ("max_revert_rate", "Highest revert rate for auto-merge", "It loosens when the runner merges."),
           ("auto_merge_exclude", "Paths a person must merge", "It is one of the fences around a merge.")),
    *_each("vuln", "Vulnerabilities",
           ("source", "Where alerts come from", "It decides where the runner takes its work from."),
           ("probe", "Gate that proves the fix", _A_FENCE),
           ("forbid", "Paths a patch may not change", _A_FENCE),
           ("dependency_review", "Dependency review before ready", _A_FENCE),
           ("transitive_pin", "Pin a patched transitive package", _A_FENCE),
           ("major_path", "Path of a major bump", _A_FENCE)),
    Locked("graph.share", "Knowledge graph", "What other repositories are told",
           "It decides what leaves this repository."),
    Locked("hitl.notify", "Human in the loop", "Notification command", _RUNS_A_COMMAND, user_section="Reminders"),
    Locked("dashboard.host", "Dashboard", "Address the dashboard listens on", "It can open the page to the network."),
    Locked("dashboard.backlog.new_task", "Backlog", "New task form fields, by lane",
           "The form has no control for this shape.", change="yaml"),
    Locked("dashboard.backlog.module_row", "Backlog", "Module card rows",
           "The form has no control for this shape.", change="yaml"),
    Locked("retro_step", "Memory", "Step that writes a retro", _THE_WORKFLOW),
    Locked("github.token", "Integrations", "GitHub token", "A token is never sent to or from the page.",
           change="user"),
    Locked("workspace.calls", "Across repositories", "Calls between repositories",
           "The form has no control for this shape.", change="user"),
    *(entry for host, title in (("gitlab", "GitLab"), ("gitlab_enterprise", "GitLab self-managed")) for entry in (
        Locked(f"{host}.enabled", "Integrations", f"{title} switched on", "It decides whether a token is read.",
               change="user"),
        Locked(f"{host}.connections", "Integrations", f"{title} connections",
               "They decide where your token is sent.", change="user"))),
)


def matches(pattern: str, key: tuple[str, ...]) -> bool:
    """Whether `pattern` names `key` or a parent of it."""
    parts = pattern.split(".")
    return len(parts) <= len(key) and all(part in ("*", segment) for part, segment in zip(parts, key))


def decision(key: tuple[str, ...]) -> Locked | None:
    """The entry that matches `key` or a parent of it: the most segments win, then the fewest `*`."""
    found = [entry for entry in LOCKED if matches(entry.key, key)]
    return max(found, key=lambda e: (e.key.count("."), -e.key.count("*")), default=None)
