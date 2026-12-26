"""The pure rules of a GitLab merge (issue-282, C4): do the settings fit `ci.merge_method`, and what is sent."""

from __future__ import annotations

import pytest

from agentflow import auto_merge, gitlab_text
from agentflow.forge import HostError, MergeSkipped
from agentflow.gitlab_merge import Misfit, merge_body, merge_message, plain_branch, settings_misfit, squash_misfit

FITS = {"merge_method": "merge", "squash_option": "default_off", "merge_trains_enabled": False}
TRAIN = Misfit("merge_train", "the project uses merge trains (`merge_trains_enabled: true`)")
NO_PROJECT = Misfit("unknown", "GitLab's reply holds no project settings")
NO_METHOD = Misfit("unknown", "`ci.merge_method` is not a method agentflow knows")
NO_CHOICE = Misfit("unknown", "GitLab doesn't say whether it would squash this merge request")


def unreadable(field: str) -> Misfit:
    return Misfit("unknown", f"the project's `{field}` is missing or has a value agentflow doesn't know")


@pytest.mark.parametrize("method, theirs, squash, field", [
    ("merge", "merge", "never", None), ("merge", "rebase_merge", "default_on", None),
    ("merge", "ff", "never", "merge_method"), ("merge", "merge", "always", "squash_option"),
    ("squash", "merge", "always", None), ("squash", "rebase_merge", "default_on", None),
    ("squash", "ff", "default_off", None), ("squash", "ff", "never", "squash_option"),
    ("rebase", "ff", "never", None), ("rebase", "merge", "never", "merge_method"),
    ("rebase", "rebase_merge", "never", "merge_method"), ("rebase", "ff", "always", "squash_option"),
    ("merge", "ff", "always", "merge_method"),  # both don't hold: `merge_method` is named
])
def test_settings(method, theirs, squash, field):
    project = {**FITS, "merge_method": theirs, "squash_option": squash}
    found = settings_misfit(project, method)
    if field is None:
        assert found is None
    else:
        want = f"the project's `{field}` is `{project[field]}`, which `ci.merge_method: {method}` can't use"
        assert found == Misfit("project_settings", want)


def test_merge_trains():
    assert settings_misfit({**FITS, "merge_trains_enabled": True}, "squash") == TRAIN
    assert settings_misfit({"merge_trains_enabled": True}, "squash") == TRAIN
    without = {key: value for key, value in FITS.items() if key != "merge_trains_enabled"}
    assert settings_misfit(without, "merge") is None
    for value in (None, "true", 1, 0):
        found = settings_misfit({**FITS, "merge_trains_enabled": value}, "merge")
        assert found == unreadable("merge_trains_enabled"), value


@pytest.mark.parametrize("field", ["merge_method", "squash_option"])
def test_unreadable_settings(field):
    missing = {key: value for key, value in FITS.items() if key != field}
    assert settings_misfit(missing, "squash") == unreadable(field)
    for value in (None, 3, ["merge"], "evil\n/merge"):
        found = settings_misfit({**FITS, field: value}, "squash")
        assert found == unreadable(field), value
        assert "evil" not in found.detail


@pytest.mark.parametrize("reply", [None, [], "x"])
def test_no_project_reply(reply):
    assert settings_misfit(reply, "merge") == NO_PROJECT


def test_unknown_method():
    assert settings_misfit(FITS, "octopus") == NO_METHOD
    assert squash_misfit({"squash_on_merge": False}, "octopus") == NO_METHOD


@pytest.mark.parametrize("method", ["merge", "rebase"])
def test_squash_choice(method):
    would = Misfit("project_settings",
                   f"GitLab would squash this merge request, which `ci.merge_method: {method}` doesn't ask for")
    cases = [
        ({"squash_on_merge": False, "squash": True}, None),
        ({"squash_on_merge": True, "squash": False}, would),
        ({"squash": True}, would),
        ({"squash": False}, None),
        ({"squash_on_merge": "yes", "squash": False}, NO_CHOICE),
        ({}, NO_CHOICE),
        ([], NO_CHOICE),
    ]
    for mr, want in cases:
        assert squash_misfit(mr, method) == want, mr
        assert squash_misfit(mr, "squash") is None, mr


def test_message():
    trailer = "Co-Authored-By: A <a@example.com>"
    assert merge_message("Add it", 7, trailer) == "Add it (!7)\n\nCo-Authored-By: A <a@example.com>"
    assert merge_message("Add it", 7, "") == "Add it (!7)"
    assert merge_message("Add\n/merge\t it 🚀", 7, "") == "Add /merge it 🚀 (!7)"


@pytest.mark.parametrize("method, theirs, messages", [
    ("merge", "merge", ["merge_commit_message"]),
    ("merge", "rebase_merge", ["merge_commit_message"]),
    ("squash", "merge", ["merge_commit_message", "squash_commit_message"]),
    ("squash", "rebase_merge", ["merge_commit_message", "squash_commit_message"]),
    ("squash", "ff", ["squash_commit_message"]),
    ("rebase", "ff", []),
])
def test_body(method, theirs, messages):
    body = merge_body({**FITS, "merge_method": theirs}, method, "AB" * 20, "m")
    assert body == {"sha": "ab" * 20, "should_remove_source_branch": False, "squash": method == "squash",
                    **{name: "m" for name in messages}}
    assert all(type(value) is gitlab_text.Safe for value in body.values() if not isinstance(value, bool))


def test_body_escapes_a_quick_action():
    body = merge_body(FITS, "merge", "ab" * 20, "/merge now")
    assert body["merge_commit_message"] == "\\/merge now"


@pytest.mark.parametrize("name", ["flow/feature/x", "a", "a" * 250])
def test_plain_branch(name):
    assert plain_branch(name) is True


@pytest.mark.parametrize("name", [
    "", "a" * 251, "-x", "a..b", "a//b", "/a", "a/", "a.", "a/.b", "a.lock", "a.lock/b", "a b", "a\n", "é", None, 3,
])
def test_not_a_plain_branch(name):
    assert plain_branch(name) is False


def test_merge_skipped():
    skipped = MergeSkipped("closed", "MERGED")
    assert isinstance(skipped, HostError)
    assert (skipped.reason, str(skipped)) == ("closed", "MERGED")


def test_the_skip_reasons():
    at = auto_merge.SKIP_REASONS.index("head_moved")
    assert auto_merge.SKIP_REASONS[at + 1 : at + 3] == ("project_settings", "merge_train")
