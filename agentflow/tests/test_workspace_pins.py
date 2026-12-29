"""The pure reader of a pnpm-workspace.yaml (`agentflow.workspace_pins`) and the rules that compare its overrides."""

from __future__ import annotations

import json

import pytest

from agentflow.transitive_pin import (
    OK,
    REFUSED,
    REQUIRED,
    PinRule,
    check,
    override_problem,
    resolutions_of,
    workspace_problem,
)
from agentflow.workspace_pins import (
    MAX_BYTES,
    WorkspaceFileError,
    foreign_change,
    problems,
    read_overrides,
    unchanged,
)

SECRET = "SECRET-9f"


def nested(depth: int) -> str:
    """A document whose deepest collection is the `depth`th, the top-level mapping being the first."""
    return "a: " + "[" * (depth - 1) + "]" * (depth - 1) + "\n"


def entries(count: int) -> str:
    return "overrides:\n" + "".join(f"  p{n}: 1.0.0\n" for n in range(count))


def padded(size: int) -> bytes:
    head = b"overrides:\n  a: 1.0.0\n#"
    return head + b"x" * (size - len(head))


# --------------------------------------------------------------------------- the reader


@pytest.mark.parametrize("text, found", [
    ("", {}), ("packages: [a]\n", {}), ("overrides:\n  semver: 1.10\n", {"semver": "1.10"}),
    ("overrides:\n  'semver@^6.0.0': 6.3.1\n  '@a/b': '2.0.0'\n", {"semver@^6.0.0": "6.3.1", "@a/b": "2.0.0"}),
    ("\ufeffoverrides:\r\n  a: 1.0.0\r\n", {"a": "1.0.0"}),
    ("# only a comment\n", {}),
    ("overrides: {}\n", {}),
    ('overrides:\n  a: "null"\n  "<<": 1.0.0\n', {"a": "null", "<<": "1.0.0"}),
    ("catalog:\n  overrides:\n    b: 2\nlist:\n  - overrides: 1\n", {}),
])
def test_overrides_keep_their_written_text(text, found):
    assert read_overrides(text.encode()) == found


@pytest.mark.parametrize("data", [
    pytest.param(f"a: &x {SECRET}\nb: *x\n", id="alias"),
    pytest.param(f"a: &x {SECRET}\n", id="anchor"),
    pytest.param(f"a: {SECRET}\n<<: {{b: 1}}\n", id="merge key"),
    pytest.param(f"a: !!python/object/apply:os.system ['{SECRET}']\n", id="explicit tag"),
    pytest.param(f"overrides:\n  a: !!str {SECRET}\n", id="explicit tag on a value"),
    pytest.param(f"overrides:\n  a: ! {SECRET}\n", id="non-specific tag"),
    pytest.param(f"overrides:\n  {SECRET}: 1\n  '{SECRET}': 2\n", id="duplicate override"),
    pytest.param(f"b:\n  - c: {SECRET}\n    c: 2\n", id="duplicate key elsewhere"),
    pytest.param(f"overrides: {{}}\noverrides: {{{SECRET}: 1}}\n", id="duplicate overrides"),
    pytest.param(f"? [{SECRET}]\n: 1\n", id="collection as a key"),
    pytest.param(f"# {SECRET}\n" + nested(21), id="nesting of 21"),
    pytest.param(f"a: {SECRET}\n---\nb: 1\n", id="two documents"),
    pytest.param(f"a: {SECRET}\n".encode() + b"b: \xff\xfe\n", id="not UTF-8"),
    pytest.param(f"a: {SECRET}\n".encode("utf-16"), id="UTF-16"),
    pytest.param(f"a: {SECRET}\n".encode("utf-16-le"), id="UTF-16 with no mark"),
    pytest.param(padded(MAX_BYTES + 1), id="one byte too large"),
    pytest.param(f"- {SECRET}\n", id="a list as the document"),
    pytest.param(f"{SECRET}\n", id="a scalar as the document"),
    pytest.param(f"overrides:\n  - {SECRET}\n", id="overrides as a list"),
    pytest.param(f"overrides: {SECRET}\n", id="overrides as a scalar"),
    pytest.param(f"# {SECRET}\noverrides:\n", id="overrides with no value"),
    pytest.param(f"overrides:\n  a: {{b: {SECRET}}}\n", id="a mapping as a value"),
    pytest.param(f"overrides:\n  a: [{SECRET}]\n", id="a list as a value"),
    pytest.param(f"overrides:\n  a: |\n    {SECRET}\n", id="a block value"),
    pytest.param(f"overrides:\n  {SECRET}: null\n", id="null"),
    pytest.param(f"overrides:\n  {SECRET}: Null\n", id="Null"),
    pytest.param(f"overrides:\n  {SECRET}: NULL\n", id="NULL"),
    pytest.param(f"overrides:\n  {SECRET}: ~\n", id="tilde"),
    pytest.param(f"overrides:\n  {SECRET}:\n", id="an empty value"),
    pytest.param(f"# {SECRET}\n" + entries(2001), id="2001 entries"),
    pytest.param(f"# {SECRET}\noverrides:\n  {'k' * 257}: 1\n", id="a long key"),
    pytest.param(f"# {SECRET}\noverrides:\n  k: {'v' * 257}\n", id="a long value"),
    pytest.param(f"a: [{SECRET}\n", id="broken YAML"),
    pytest.param(f'a: "\\UFFFFFFFF {SECRET}"\n', id="an escape past any character"),
    pytest.param(f"%YAML 1.{'1' * 5000}\n---\na: {SECRET}\n", id="a huge number"),
])
def test_refused(data):
    with pytest.raises(WorkspaceFileError) as refused:
        read_overrides(data if isinstance(data, bytes) else data.encode())
    assert SECRET not in str(refused.value) and "\n" not in str(refused.value)
    assert refused.value.__suppress_context__ or refused.value.__context__ is None  # no traceback quotes the file


def test_a_huge_escape_is_not_valid_yaml():
    with pytest.raises(WorkspaceFileError) as refused:
        read_overrides(b'a: "\\UFFFFFFFF"')
    assert str(refused.value) == "is not valid YAML"


@pytest.mark.parametrize("text", [
    pytest.param(f'# c{{B}}note: |\n  overrides:\n    lodash: "npm:{SECRET}@1.0.0"\n', id="hidden overrides"),
    pytest.param(f"# c{{B}}overrides:{{B}}  a: 1.0.0{{B}}note: |\n"
                 f'  overrides:\n    a: 1.0.0\n    lodash: "npm:{SECRET}@1.0.0"\n', id="a copy of the base's"),
])
@pytest.mark.parametrize("break_", ["\x85", "\u2028", "\u2029", "\r"], ids=["NEL", "LS", "PS", "lone CR"])
def test_a_line_break_the_parsers_disagree_on_is_refused(text, break_):
    with pytest.raises(WorkspaceFileError) as refused:
        read_overrides(text.replace("{B}", break_).encode())
    assert SECRET not in str(refused.value)


def test_the_limits_are_inclusive():
    assert read_overrides(padded(MAX_BYTES)) == {"a": "1.0.0"}
    assert read_overrides(nested(20).encode()) == {}
    assert len(read_overrides(entries(2000).encode())) == 2000
    text = f"overrides:\n  {'k' * 256}: {'v' * 256}\n"
    assert read_overrides(text.encode()) == {"k" * 256: "v" * 256}


# --------------------------------------------------------------------------- the rules of the workspace file


def test_problems():
    assert problems({"a": "1", "b": "2"}, {"a": "1", "b": "2", "c": "3"}) == []
    assert problems({"a": "1", "b": "2"}, {"b": "3"}) == ["'a' is missing from resolutions",
                                                          "'b' is '3' in resolutions, not '2'"]


def test_a_problem_never_shows_a_value_that_is_not_a_string():
    assert problems({"a": "1"}, {"a": [SECRET]}) == ["'a' is not a string in resolutions, not '1'"]


def test_unchanged():
    assert unchanged({"a": "1", "b": "3", "c": "1"}, {"a": "1", "b": "2", "d": "1"}) == {"a": "1"}


@pytest.mark.parametrize("head, base, words", [
    ({"b": "1", "a": "2"}, {"a": "2"}, "'b' was added"),
    ({}, {"b": "1"}, "'b' was removed"),
    ({"b": "2"}, {"b": "1"}, "'b' was changed"),
    ({"a>semver": "2"}, {}, "'a>semver' was added"),
    ({"a/semver": "2"}, {}, "'a/semver' was added"),
    ({"semver@npm:1.0.0/b": "2"}, {}, "was added"),
])
def test_another_packages_override_may_not_change(head, base, words):
    assert words in foreign_change(head, base, {"semver"})


@pytest.mark.parametrize("head, base", [
    ({"semver": "2", "b": "1"}, {"b": "1"}),
    ({}, {"semver@^6.0.0": "6.0.0"}),
    ({"**/semver": "2"}, {"**/semver": "1"}),
])
def test_a_targets_own_override_may_change(head, base):
    assert foreign_change(head, base, {"semver"}) == ""


def test_the_first_ten_problems_are_named():
    head = {f"k{n:02d}": "1" for n in range(12)}
    reason = workspace_problem({"other": "1"}, head, {})
    assert "'k00' is missing from resolutions" in reason and "'k09'" in reason
    assert "'k10'" not in reason and reason.endswith("and 2 more")
    assert "more" not in workspace_problem({"other": "1"}, {f"k{n}": "1" for n in range(10)}, {})


@pytest.mark.parametrize("resolutions, head", [
    ({"semver": "6.3.1"}, {"semver": "6.0.0"}),
    ({"semver": "6.0.0"}, {"semver": "6.3.1"}),
    ({"semver": "6.0.0"}, {"semver": "6.0.0"}),
    ({"semver@^6": "6.0.0"}, {"semver@^6": "6.0.0"}),
    ({"a>semver": "6.0.0"}, {"a>semver": "6.0.0"}),
])
def test_a_targets_override_has_the_target_version_in_both_files(resolutions, head):
    assert "semver" in workspace_problem(resolutions, head, {"semver": "6.3.1"})


def test_a_targets_override_is_refused_when_the_triage_names_no_version():
    assert "no exact target version" in workspace_problem({"semver": ""}, {"semver": ""}, {"semver": ""})
    assert "no exact target version" in workspace_problem({}, {"semver": "6.3.1"}, {"semver": ""})


def test_a_complete_resolutions_passes():
    held = {"semver": "6.3.1", "b": "2"}
    assert workspace_problem({**held, "c": "3"}, held, {"semver": "6.3.1"}) == ""


def test_an_empty_resolutions_needs_nothing():
    held = {"semver": "6.0.0"}
    assert workspace_problem({}, held, {"semver": "6.3.1"}, held) == ""


# --------------------------------------------------------------------------- the rules of package.json


def manifest(**fields) -> str:
    return json.dumps(fields)


RULE = PinRule("lodash", "4.17.21", "4.17.21", REQUIRED)
PIN = {"lodash": "4.17.21"}


@pytest.mark.parametrize("base, head, status", [
    ({}, {"b": "2.0.0"}, OK),
    ({"b": "1.0.0"}, {"b": "2.0.0"}, OK),
    ({}, {"b": "3.0.0"}, REFUSED),
    ({}, {"b": 2}, REFUSED),
    ({}, {"c": "2.0.0"}, REFUSED),
    ({}, {"c": 2}, REFUSED),
    ({"b": "2.0.0"}, {}, REFUSED),
])
def test_only_a_copy_of_a_workspace_override_may_be_added(base, head, status):
    verdict = check(RULE, manifest(resolutions={**PIN, **head}), manifest(resolutions=base), copies={"b": "2.0.0"})
    assert verdict.status == status, verdict.reason


def test_a_copy_is_only_accepted_in_resolutions():
    head = manifest(resolutions=PIN, overrides={"b": "2.0.0"})
    assert check(RULE, head, manifest(), copies={"b": "2.0.0"}).status == REFUSED


def test_resolutions_of():
    assert resolutions_of(manifest(resolutions=PIN)) == PIN
    assert resolutions_of(manifest(name="x")) == {}
    assert resolutions_of(None) is None
    assert resolutions_of("{") is None
    assert resolutions_of(manifest(resolutions=["lodash"])) is None


TARGETS = {"lodash": "4.17.21"}


@pytest.mark.parametrize("head", [
    {"overrides": {"lodash": "4.17.21"}},
    {"overrides": {"lodash": "4.17.21"}, "resolutions": {"lodash": "4.17.20"}},
    {"overrides": {"a": {"lodash": "4.17.21"}}},
    {"overrides": {"lodash": {".": "4.17.21"}}, "resolutions": {"lodash": "4.17.20"}},
    {"overrides": {"lodash": 4}, "resolutions": {"lodash": 5}},
])
def test_a_new_npm_override_needs_the_same_resolution(head):
    assert "lodash" in override_problem(manifest(**head), manifest(), TARGETS)


def test_a_changed_npm_override_needs_the_same_resolution():
    base = manifest(overrides={"lodash": "4.17.20"})
    assert "lodash" in override_problem(manifest(overrides=PIN), base, TARGETS)


@pytest.mark.parametrize("head", [
    {"overrides": PIN, "resolutions": PIN},
    {"overrides": {"a": {"lodash": "4.17.21"}}, "resolutions": PIN},
    {"overrides": {"lodash@^3": "3.0.0", "lodash@^4": "4.17.21"},
     "resolutions": {"lodash@^3": "3.0.0", "lodash@^4": "4.17.21"}},
])
def test_an_npm_override_with_the_same_resolution_passes(head):
    assert override_problem(manifest(**head), manifest(), TARGETS) == ""


def test_an_unchanged_npm_override_passes_with_no_resolution():
    text = manifest(overrides={"lodash": "4.17.20"})
    assert override_problem(text, text, TARGETS) == ""


def test_an_unchanged_npm_override_must_equal_the_resolution():
    base = manifest(overrides={"lodash": "4.17.20"})
    head = manifest(overrides={"lodash": "4.17.20"}, resolutions=PIN)
    assert "lodash" in override_problem(head, base, TARGETS)


def test_another_packages_override_is_ignored():
    head = manifest(overrides={"b": "1.0.0"}, pnpm={"overrides": {"lodash": "4.0.0"}})
    assert override_problem(head, manifest(), TARGETS) == ""


@pytest.mark.parametrize("head", [None, "{"])
def test_a_manifest_that_cannot_be_read_is_a_problem(head):
    assert "cannot be read" in override_problem(head, manifest(), TARGETS)


@pytest.mark.parametrize("base", [None, "{"])
def test_with_no_base_manifest_every_override_is_new(base):
    assert "lodash" in override_problem(manifest(overrides=PIN), base, TARGETS)
