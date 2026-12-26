"""The Settings page's menu: which group holds each section, and each section's id. Each code host has its own group
(spec settings-coverage §6, contract C4). Pure."""
from __future__ import annotations

import re
from collections.abc import Sequence

from agentflow.integrations import GITLAB_KINDS, Hosts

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
    ("host", "Code host and CI", ("Hosts", "CI")),
    ("github", "GitHub", ("Issues", "Vulnerabilities")),  # GitHub Enterprise too
    ("azure", "Azure DevOps", ("Azure Boards",)),
    ("gitlab", "GitLab", ()),  # `Issues` joins it on a GitLab tracker (`by_host`)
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
RESERVED_IDS = frozenset({"protected", "yaml"})  # the page's own tabs
_NOT_ID = re.compile(r"[^a-z0-9]+")

HOST_GROUPS = ("github", "azure", "gitlab")  # always in the menu; each says whether the repository uses it
_HOST_OF = {"github": "github", "github_enterprise": "github", "azure_repos": "azure", "azure_boards": "azure",
            **dict.fromkeys(GITLAB_KINDS, "gitlab")}
_BOARDS_READS = (["issues", "comment"], ["issues", "sync_lane"])  # read on Azure Boards too, so listed there on it
_GITLAB_ISSUES_NOTE = "What a run started from an issue does on GitLab."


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


def used(hosts: Hosts) -> frozenset[str]:
    """The host groups the repository's forge and tracker are on. The machine's switches don't count."""
    return frozenset({_HOST_OF[hosts.forge], _HOST_OF[hosts.tracker]})


def _issues_to_boards(sections: list[dict]) -> list[dict]:
    """The `_BOARDS_READS` fields as the last of the Azure Boards section, which is made when there is none."""
    moved = [field for section in sections for field in section["fields"] if field["key"] in _BOARDS_READS]
    if not moved:
        return sections
    out = [{**s, "fields": [f for f in s["fields"] if f["key"] not in _BOARDS_READS]} for s in sections]
    boards = next((s for s in out if s["title"] == "Azure Boards"), None)
    if boards is None:
        boards = {"title": "Azure Boards", "note": "", "fields": [], "rows": []}
        out.append(boards)
    boards["fields"] = [*boards["fields"], *moved]
    return [s for s in out if s["fields"] or s["rows"]]


def by_host(sections: list[dict], hosts: Hosts) -> list[dict]:
    """`sections`, each with its `rows`, as the repository's hosts place them, ready for `arrange`: `Issues` joins the
    GitLab group on a GitLab tracker, `issues.comment` and `issues.sync_lane` move to Azure Boards on that tracker,
    and a host group left with no section gets an empty one, so the page has somewhere to say why."""
    if hosts.tracker == "azure_boards":
        sections = _issues_to_boards(sections)
    if hosts.tracker in GITLAB_KINDS:
        sections = [{**s, "group": "gitlab", "note": _GITLAB_ISSUES_NOTE} if s["title"] == "Issues" else s
                    for s in sections]
    held = {s.get("group") or group_of(s["title"], GROUPS)[0] for s in sections}
    empty = [{"title": title, "note": "", "fields": [], "rows": [], "group": gid}
             for gid, title, _ in GROUPS if gid in HOST_GROUPS and gid not in held]
    return [*sections, *empty]


def arrange(sections: list[dict], groups: Sequence[tuple[str, str, tuple[str, ...]]]) -> tuple[list[dict], list[dict]]:
    """`sections` in display order (by group, then rank, then catalog order), each stamped with its `group` (the one
    it already names, as `by_host` sets it, else the one that lists its title) and a unique `id` (`section_id`, then `-2`, `-3` ... in display order when it is taken or reserved), and the groups
    that hold a section as `{"id", "title"}`. One call is one namespace."""
    order = {gid: i for i, (gid, _, _) in enumerate(groups)}
    placed = ((*((s["group"], 0) if "group" in s else group_of(s["title"], groups)), s) for s in sections)
    ranked = sorted(placed, key=lambda item: (order[item[0]], item[1]))
    taken = set(RESERVED_IDS)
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


def repo_menu(sections: list[dict], hosts: Hosts) -> tuple[list[dict], list[dict]]:
    """The repository page's sections and groups: `by_host`, then `arrange`; each host group says whether it is
    `used`."""
    arranged, groups = arrange(by_host(sections, hosts), GROUPS)
    in_use = used(hosts)
    return arranged, [{**g, "used": g["id"] in in_use} if g["id"] in HOST_GROUPS else g for g in groups]


def with_rows(sections: list[dict], rows: dict[str, list[dict]]) -> list[dict]:
    """`sections`, each with its `rows`, and a section without fields for a title that only has rows."""
    titles = [section["title"] for section in sections]
    added = [{"title": title, "note": NOTES.get(title, ""), "fields": []} for title in rows if title not in titles]
    return [{**section, "rows": rows.get(section["title"], [])} for section in [*sections, *added]]
