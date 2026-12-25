"""The pure rules of a GitLab merge (issue-282, C4): whether a project's and a merge request's settings fit
`ci.merge_method`, and what the merge call sends. No file, clock or request is read here, and no rule raises. The
runner and `doctor` share `settings_misfit`, so the two can't disagree. A detail shows only settings and values from
GitLab's documented lists, never other text of a reply."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import NamedTuple

from agentflow import gitlab_text
from agentflow.auto_merge import MERGE_METHODS


class Misfit(NamedTuple):
    reason: str  # "project_settings", "merge_train" or "unknown"
    detail: str


_FITS = {  # ci.merge_method: (the project's merge methods it can use, the squash option that rules it out)
    "merge": (("merge", "rebase_merge"), "always"),
    "squash": (("merge", "rebase_merge", "ff"), "never"),
    "rebase": (("ff",), "always"),
}
_KNOWN = {  # the project's settings that are read, each with the values GitLab documents
    "merge_method": ("merge", "rebase_merge", "ff"),
    "squash_option": ("never", "always", "default_on", "default_off"),
}
_TRAINS = "merge_trains_enabled"
_NO_PROJECT = Misfit("unknown", "GitLab's reply holds no project settings")
_NO_METHOD = Misfit("unknown", "`ci.merge_method` is not a method agentflow knows")
_NO_CHOICE = Misfit("unknown", "GitLab doesn't say whether it would squash this merge request")
_TRAIN = Misfit("merge_train", f"the project uses merge trains (`{_TRAINS}: true`)")
# the rule of `forge_azure._BRANCH`, which can't be imported on GitLab
_BRANCH = re.compile(
    r"(?!.*\.\.)(?!.*//)(?!.*/\.)(?!.*\.lock(?:/|\Z))(?![-/.])(?!.*[/.]\Z)[A-Za-z0-9._/-]{1,250}"
)


def _unreadable(field: str) -> Misfit:
    return Misfit("unknown", f"the project's `{field}` is missing or has a value agentflow doesn't know")


def settings_misfit(project: object, method: str) -> Misfit | None:
    """What keeps a project's settings from `method`, or None when they fit. The first that holds decides."""
    if not isinstance(project, Mapping):
        return _NO_PROJECT
    if method not in MERGE_METHODS:
        return _NO_METHOD
    if project.get(_TRAINS) is True:
        return _TRAIN
    for field, known in _KNOWN.items():
        if project.get(field) not in known:  # a tuple compares, so an unhashable value doesn't raise
            return _unreadable(field)
    if _TRAINS in project and not isinstance(project[_TRAINS], bool):
        return _unreadable(_TRAINS)
    methods, ruled_out = _FITS[method]
    for field, holds in (("merge_method", project["merge_method"] in methods),
                         ("squash_option", project["squash_option"] != ruled_out)):
        if not holds:
            return Misfit("project_settings", f"the project's `{field}` is `{project[field]}`, which "
                                              f"`ci.merge_method: {method}` can't use")
    return None


def squash_misfit(mr: object, method: str) -> Misfit | None:
    """For `merge` and `rebase`, what the merge request's own squash choice rules out (D32). `squash` isn't asked:
    the `squash` the merge call sends is obeyed."""
    if method not in MERGE_METHODS:
        return _NO_METHOD
    if method == "squash":
        return None
    if not isinstance(mr, Mapping):
        return _NO_CHOICE
    choice = mr["squash_on_merge"] if "squash_on_merge" in mr else mr.get("squash")
    if not isinstance(choice, bool):
        return _NO_CHOICE
    if choice:
        return Misfit("project_settings", "GitLab would squash this merge request, which "
                                          f"`ci.merge_method: {method}` doesn't ask for")
    return None


def merge_message(title: str, number: int, trailer: str) -> str:
    """`<title on one line> (!N)`, then a blank line and the trailer when there is one."""
    subject = f"{' '.join(title.split())} (!{number})"
    return f"{subject}\n\n{trailer}" if trailer else subject


def merge_body(project: Mapping[str, object], method: str, sha: str,
               message: str) -> dict[str, gitlab_text.Safe | bool]:
    """The merge call's whole body (Design §3), for a project and a method that fit."""
    body: dict[str, gitlab_text.Safe | bool] = {
        "sha": gitlab_text.safe(sha.lower()), "should_remove_source_branch": False, "squash": method == "squash"}
    # with `ff` GitLab makes no merge commit, so a squash has only its own message
    if method == "merge" or (method == "squash" and project["merge_method"] != "ff"):
        body["merge_commit_message"] = gitlab_text.safe(message)
    if method == "squash":
        body["squash_commit_message"] = gitlab_text.safe(message)
    return body


def plain_branch(name: object) -> bool:
    """True for 1 to 250 of `A-Za-z0-9._/-` within git's ref rules, with no leading `-`."""
    return isinstance(name, str) and _BRANCH.fullmatch(name) is not None
