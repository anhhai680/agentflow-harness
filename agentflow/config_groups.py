"""The Settings page's menu: which group holds each section, and each section's id. Pure."""
from __future__ import annotations

import re
from collections.abc import Sequence

Groups = tuple[tuple[str, str, tuple[str, ...]], ...]

# (group id, title, the section titles it holds, in display order). Every `Agent: <name>` section joins "agents" ahead of
# its listed ones and `Phases` joins "approvals" first (`group_of`), because neither title is fixed.
GROUPS: Groups = (
    ("runs", "Runs", ("Project", "Run defaults", "Recovery", "Environment")),
    ("gates", "Gates and guardrails", ("Gates and proof", "Guardrails and policy")),
    ("agents", "Agents and models", ("Effort", "Context")),
    ("approvals", "Approvals and autonomy", ("Autonomy",)),
    ("hitl", "Human in the loop", ("Human in the loop",)),
    ("throughput", "Throughput", ("Parallel build", "Several runs at once", "Usage window", "Route")),
    ("memory", "Memory and graph", ("Memory", "Knowledge graph")),
    ("host", "Code host and CI", ("Hosts",)),
    ("github", "GitHub", ("Issues", "Azure Boards", "CI", "Vulnerabilities")),
    ("dashboard", "Dashboard and backlog", ("Dashboard", "Backlog")),
    ("other", "Other", ("Other settings",)),
)
USER_GROUPS: Groups = (
    ("workspace", "Workspace", ("Workspace", "Across repositories")),
    ("runs", "Runs", ("Budgets", "Usage window", "Reminders", "Power")),
    ("models", "Models", ("Models",)),
    ("dashboard", "Dashboard", ("Dashboard",)),
    ("integrations", "Integrations", ("Integrations",)),
    ("other", "Other", ("Other settings",)),
)
# The notes of the sections that have rows and no field.
NOTES = {
    "Project": "The repository, its branches and folders.",
    "Gates and proof": "The commands that check a run's work.",
    "Guardrails and policy": "What a run may not do, and what a finished run must show.",
    "Hosts": "Where the code and the issues are.",
}
_RESERVED_IDS = frozenset({"protected", "yaml"})  # the page's own tabs
_NOT_ID = re.compile(r"[^a-z0-9]+")


def section_id(title: str) -> str:
    """A section's id: its title lowercased, each run of characters outside `[a-z0-9]` turned into `-`, the `-` at
    both ends stripped (`Agent: my_agent` -> `agent-my-agent`). Making ids unique is `arrange`'s job."""
    return _NOT_ID.sub("-", title.lower()).strip("-")


def group_of(title: str, groups: Sequence[tuple[str, str, tuple[str, ...]]]) -> tuple[str, int]:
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


def arrange(sections: list[dict], groups: Sequence[tuple[str, str, tuple[str, ...]]]) -> tuple[list[dict], list[dict]]:
    """`sections` in display order (by group, then rank, then catalog order), each stamped with its `group` and a
    unique `id` (`section_id`, then `-2`, `-3` ... in display order when it is taken or reserved), and the groups
    that hold a section as `{"id", "title"}`. One call is one namespace."""
    order = {gid: i for i, (gid, _, _) in enumerate(groups)}
    ranked = sorted(((*group_of(s["title"], groups), s) for s in sections), key=lambda item: (order[item[0]], item[1]))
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


def with_rows(sections: list[dict], rows: dict[str, list[dict]]) -> list[dict]:
    """`sections`, each with its `rows`, and a section without fields for a title that only has rows."""
    titles = [section["title"] for section in sections]
    added = [{"title": title, "note": NOTES.get(title, ""), "fields": []} for title in rows if title not in titles]
    return [{**section, "rows": rows.get(section["title"], [])} for section in [*sections, *added]]
