"""The Settings page's *Your settings* sections: the allow-list of keys written to the user file."""

from __future__ import annotations

import functools
import os
from collections.abc import Sequence

from agentflow import integrations, integrations_gitlab, layers
from agentflow.power_rules import FLOOR_MAX, FLOOR_MIN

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
    ("Power", "Read by every running run within a minute; no restart.", [
        (("power", "keep_awake_on_battery"), "Keep the machine awake on battery while a run works", {"kind": "bool"}),
        (("power", "battery_floor_pct"), "With keep-awake on battery: let go at or below this battery level (%)",
         {"kind": "int", "min": FLOOR_MIN, "max": FLOOR_MAX}),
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
        (("gitlab", "enabled"), "GitLab", {"kind": "bool"}),
        (("gitlab", "connections"), "GitLab connections",
         {"kind": "records", "fields": ["path", "token", "git_auth"], "max": integrations.MAX_CONNECTIONS}),
        (("gitlab_enterprise", "enabled"), "GitLab Enterprise", {"kind": "bool"}),
        (("gitlab_enterprise", "connections"), "GitLab Enterprise connections",
         {"kind": "records", "fields": ["hostname", "path", "token", "git_auth"],
          "max": integrations.MAX_CONNECTIONS}),
    ]),
]
USER_FIELD_KEYS: tuple[tuple[str, ...], ...] = tuple(key for _, _, rows in _USER_SECTIONS for key, _, _ in rows)

_CONNECTION_PARSERS = {
    ("azure_devops", "connections"): integrations.parse_connections,
    ("github_enterprise", "connections"): integrations.parse_ghe_connections,
    ("gitlab", "connections"): functools.partial(integrations_gitlab.parse_connections, "gitlab"),
    ("gitlab_enterprise", "connections"): functools.partial(integrations_gitlab.parse_connections,
                                                            "gitlab_enterprise"),
}


def connection_problem(key: tuple[str, ...], value: object) -> str | None:
    """`"<path> <message>"` of the first problem in a connections list of Azure DevOps, GitHub Enterprise or GitLab (the
    dotted path and the reason, never the value), else None (also for any other key)."""
    parse = _CONNECTION_PARSERS.get(key)
    errors = parse(value)[1] if parse else []
    return f"{errors[0][0]} {errors[0][1]}" if errors else None


# The page turns one of these hosts on only when a connection the candidate file lists has a token stored or a passing
# check in the integrations log (C11; the rule that draws the switch).
_TURN_ON_HOSTS = ("github_enterprise", "gitlab", "gitlab_enterprise")
_TURN_ON_REFUSAL = "Connect a host first: press Connect in Your settings → Integrations"


def turn_on_problem(candidate: dict, changes: Sequence[dict]) -> str | None:
    """The refusal when `changes` turns one of `_TURN_ON_HOSTS` on and no connection `candidate` (the user file as it
    would be saved) lists is ready, else None."""
    for host in _TURN_ON_HOSTS:
        if not any(tuple(c["key"]) == (host, "enabled") and c["value"] is True for c in changes):
            continue
        from agentflow import ghe_status, gitlab_status, integrations_view  # inside: no new import at load

        block = candidate.get(host)
        connections = block.get("connections") if isinstance(block, dict) else None
        lines = integrations_view.read_log()
        if host == "github_enterprise":
            allowed = ghe_status.turn_on_allowed(connections, lines, os.environ)
        else:
            allowed = gitlab_status.turn_on_allowed(host, connections, lines)
        if not allowed:
            return _TURN_ON_REFUSAL
    return None
