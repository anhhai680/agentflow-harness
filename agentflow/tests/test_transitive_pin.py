"""The pure rules of the transitive pin check (`agentflow.transitive_pin`) and the evidence that reads its events."""

from __future__ import annotations

import json

import pytest

from agentflow import conformance
from agentflow.config import Evidence
from agentflow.transitive_pin import (
    CANNOT_RUN,
    OK,
    OPTIONAL,
    REFUSED,
    REQUIRED,
    SHAPE,
    PinRule,
    check,
    last_passed,
    rule_for,
    workspace_owner,
)

FACTS = {"bump": "patch", "current_version": "4.17.20", "target_version": "4.17.21"}
FORK = '{"dependencies": {"parent-lib": "^1.0.0"}}'
RULE = PinRule("lodash", "4.17.21", "4.17.21", REQUIRED)
MODES = [REQUIRED, OPTIONAL, SHAPE]
FIELDS = ["resolutions", "overrides", "pnpm.overrides"]


def rule(**facts):
    return rule_for("npm", {**FACTS, **facts}, FORK, "lodash", ["4.17.21"])


def man(**fields):
    return json.dumps({"name": "app", **fields})


def pins(field: str, entries: dict) -> str:
    """A manifest holding `entries` in one of the three override fields."""
    return man(pnpm={"overrides": entries}) if field == "pnpm.overrides" else man(**{field: entries})


def rule_with(mode=REQUIRED, target="4.17.21", first_patched="4.17.21") -> PinRule:
    return PinRule("lodash", target, first_patched, mode)


# --------------------------------------------------------------------------- rule_for


@pytest.mark.parametrize("facts,mode", [
    ({}, "required"),
    ({"bump": "minor"}, "required"),                                      # the versions say patch
    ({"bump": "patch", "target_version": "4.18.0"}, "required"),          # D10
    ({"bump": "", "target_version": "4.18.0"}, "required"),
    ({"bump": "minor", "current_version": "unknown"}, "required"),
    ({"bump": "minor", "target_version": "4.18.0"}, "optional"),
    ({"bump": "major", "target_version": "5.0.0"}, "shape"),
    ({"bump": "patch", "target_version": "5.0.0"}, "shape"),
    ({"bump": "patch", "current_version": "0.0.3", "target_version": "0.0.4"}, "shape"),
    ({"bump": "", "current_version": "", "target_version": ""}, "shape"),  # assess: nothing usable is major
])
def test_the_mode(facts, mode):
    assert rule(**facts).mode == mode


def test_only_npm_has_a_rule():
    assert rule_for("pip", FACTS, FORK, "lodash", ["4.17.21"]) is None
    assert rule() == PinRule("lodash", "4.17.21", "4.17.21", REQUIRED)


@pytest.mark.parametrize("field", ["dependencies", "devDependencies", "optionalDependencies", "peerDependencies"])
def test_a_direct_package_has_no_rule(field):
    listed = json.dumps({field: {"lodash": "^4.0.0"}})
    assert rule_for("npm", FACTS, listed, "lodash", ["4.17.21"]) is None
    assert rule_for("npm", {**FACTS, "relationship": "transitive"}, listed, "lodash", ["4.17.21"]) is None
    assert rule_for("npm", {**FACTS, "relationship": "direct"}, FORK, "lodash", ["4.17.21"]) is not None


@pytest.mark.parametrize("text", [None, "[", '{"dependencies": ["lodash"]}'])
def test_an_unreadable_fork_manifest_lists_nothing(text):
    assert rule_for("npm", FACTS, text, "lodash", ["4.17.21"]) is not None


@pytest.mark.parametrize("raw,target", [
    (" `v4.17.21` ", "4.17.21"),
    ("4.17.21-rc.1+build.5", "4.17.21-rc.1+build.5"),
    ("latest", ""),
    ("^4.17.21", ""),
    ("4.17", ""),
    ("\u0664.\u0661\u0667.\u0662\u0661", ""),
    ("4.17." + "1" * 60, ""),  # 65 characters
])
def test_the_target_is_cleaned(raw, target):
    assert rule(target_version=raw).target == target


@pytest.mark.parametrize("target,patched,floor", [
    ("3.10.2", ["3.10.2", "4.17.21"], "3.10.2"),
    ("4.17.20", ["3.10.2", "4.17.21"], "4.17.21"),
    ("5.0.0", ["3.10.2", "4.17.21"], "3.10.2"),
    ("4.17.21", ["none", ""], ""),
    ("4.17.21", ["4.2.0", "4.17.21"], "4.17.21"),  # by number, not by text
])
def test_the_floor(target, patched, floor):
    assert rule_for("npm", {**FACTS, "target_version": target}, FORK, "lodash", patched).first_patched == floor


def test_a_consolidation_across_major_lines_requires_the_pin():
    """Issue 299: two locked major lines are forced onto the higher one, a major bump only its one pin can deliver."""
    facts = {"bump": "major", "method": "override", "current_version": "6.3.0", "target_version": "7.8.6",
             "locked_versions": "6.3.0, 7.5.1"}
    got = rule_for("npm", facts, FORK, "semver", ["6.3.1", "7.5.2"])
    assert check(got, man(), man()).status == REFUSED  # no pin leaves both vulnerable lines locked
    assert check(got, man(resolutions={"semver": "7.8.6"}), man()).status == OK


CONSOLIDATED = {"bump": "major", "method": "override", "current_version": "6.3.1, 7.8.5", "target_version": "7.8.6",
                "locked_versions": "6.3.1, 7.8.5"}


def consolidation(**facts):
    return rule_for("npm", {**CONSOLIDATED, **facts}, FORK, "semver", ["6.3.1", "7.5.2"])


@pytest.mark.parametrize("locked", ["6.3.1, 7.8.5", "7.8.5, 6.3.1"])
def test_a_consolidation_pin_passes_in_either_order(locked):
    got = consolidation(locked_versions=locked, current_version=locked)
    assert got.mode == REQUIRED
    assert check(got, man(resolutions={"semver": "7.8.6"}), man()).status == OK


@pytest.mark.parametrize("head", [
    man(),
    man(resolutions={"semver": "^7.8.6"}),
    man(resolutions={"semver": "7.5.1"}),
    man(resolutions={"semver@^6.0.0": "6.3.2", "semver@^7.0.0": "7.8.6"}),
    man(resolutions={"semver": "7.8.6", "lodash": "4.17.21"}),
])
def test_a_consolidation_with_a_wrong_pin_is_refused(head):
    assert check(consolidation(), head, man()).status == REFUSED


@pytest.mark.parametrize("facts,mode", [
    ({"method": "bump"}, "shape"),
    ({"locked_versions": "['6.3.1', '7.8.5']"}, "required"),  # a list in the result, as the run keeps it
    ({"locked_versions": ""}, "shape"),                      # the triage's claim: left out, nothing requires the pin
    ({"locked_versions": "7.5.1, 7.8.5"}, "shape"),
    ({"locked_versions": "none, 7.8.5"}, "shape"),
    ({"bump": "patch", "current_version": "7.8.5"}, "required"),     # a patch in one line keeps its pin
])
def test_the_mode_beside_a_consolidation(facts, mode):
    assert consolidation(**facts).mode == mode


# --------------------------------------------------------------------------- check


@pytest.mark.parametrize("key", ["lodash", "**/lodash"])
def test_a_pin_passes(key):
    got = check(RULE, man(resolutions={key: "4.17.21"}), man())
    assert (got.status, got.reason, got.fields, got.version) == (OK, "", (f'resolutions["{key}"]',), "4.17.21")


@pytest.mark.parametrize("value", ["^4.17.21", "latest", "git+https://x/y", "file:../x", "npm:other@1.0.0",
                                   "workspace:*", "4.17.21-rc.1", "4.17.20", "4.17.22", 4, None, {}, "$lodash"])
def test_a_wrong_value_is_refused(value):
    got = check(RULE, man(resolutions={"lodash": value}), man())
    assert got.status == REFUSED and 'resolutions["lodash"]' in got.reason and "\n" not in got.reason


@pytest.mark.parametrize("fields", [
    {"resolutions": {"parent>lodash": "^4.17.21"}}, {"resolutions": {"parent/lodash": "^4.17.21"}},
    {"resolutions": {"parent@1.0.0/lodash": "^4.17.21"}}, {"resolutions": {"lodash@^4": "^4.17.21"}},
    {"resolutions": {"lodash@>=4 <5": "^4.17.21"}}, {"resolutions": {"lodash@npm:@evil/x": "^4.17.21"}},
    {"pnpm": {"overrides": {"lodash": "^4.17.21"}}}, {"overrides": {"parent": {"lodash": "^4.17.21"}}},
    {"overrides": {"lodash": {".": "^4.17.21"}}}])
def test_keys_that_name_the_package(fields):
    fields = {**fields, "resolutions": {"**/lodash": "4.17.21", **fields.get("resolutions", {})}}
    got = check(RULE, man(**fields), man())
    assert got.status == REFUSED and "not an exact version" in got.reason


def test_a_scoped_package_is_read_with_its_scope():
    rule_ = PinRule("@babel/core", "7.0.1", "7.0.1", REQUIRED)
    assert check(rule_, man(resolutions={"**/@babel/core": "7.0.1"}), man()).status == OK
    got = check(rule_, man(resolutions={"@babel/core": "7.0.1", "parent/@babel/core@^7": "^7.0.1"}), man())
    assert got.status == REFUSED and "not an exact version" in got.reason


@pytest.mark.parametrize("fields", [
    {}, {"overrides": {"lodash": "4.17.21"}}, {"resolutions": {"parent/lodash": "4.17.21"}},
    {"resolutions": {"lodash@^4": "4.17.21"}}])
def test_a_required_pin_wants_a_resolutions_entry(fields):
    got = check(RULE, man(**fields), man())
    assert got.status == REFUSED and "resolutions has no entry for 'lodash'" in got.reason


def test_the_resolutions_entry_comes_first():
    head = man(overrides={"lodash": "4.17.21"}, pnpm={"overrides": {"lodash": "4.17.21"}},
               resolutions={"parent/lodash": "4.17.21", "lodash": "4.17.21"})
    got = check(RULE, head, man())
    assert got.status == OK and got.fields[0] == 'resolutions["lodash"]'
    assert set(got.fields) == {'resolutions["lodash"]', 'resolutions["parent/lodash"]', 'overrides["lodash"]',
                               'pnpm.overrides["lodash"]'}


@pytest.mark.parametrize("key", ["@types/lodash", "lodash>minimist"])
def test_another_package_is_not_taken_for_this_one(key):
    got = check(RULE, man(resolutions={"lodash": "4.17.21", key: "1.0.0"}), man())
    assert got.status == REFUSED and "another package" in got.reason


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("key", ["lodash@npm:4.17.20/minimist", "lodash@npm:4>minimist", "minimist@npm:@evil/lodash",
                                 "minimist@npm:x/lodash"])
@pytest.mark.parametrize("before", [None, "4.17.20"])
def test_a_key_that_may_name_another_package_may_not_change(field, key, before):
    pin = {"lodash": "4.17.21"}
    head = {"resolutions": pin, **json.loads(pins(field, {**pin, key: "4.17.21"}))}
    got = check(RULE, json.dumps(head), pins(field, {key: before} if before else {}))
    assert got.status == REFUSED and json.dumps(key) in got.reason and "another package" in got.reason


@pytest.mark.parametrize("key", ["lodash@npm:^4", "parent/lodash@npm:^4", "parent>lodash@npm:^4"])
def test_a_protocol_range_of_the_package_is_its_own_entry(key):
    assert check(RULE, man(resolutions={"lodash": "4.17.21", key: "4.17.21"}), man()).status == OK


@pytest.mark.parametrize("before", [{}, {".": "1.0.0"}])
def test_an_entry_that_names_no_package_may_not_change(before):
    got = check(RULE, man(resolutions={"lodash": "4.17.21"}, overrides={".": "4.17.21"}), man(overrides=before))
    assert got.status == REFUSED and 'overrides["."]' in got.reason


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("before,after", [
    ({}, {"minimist": "1.2.8"}), ({"minimist": "1.2.8"}, {"minimist": "0.0.1"}), ({"minimist": "1.2.8"}, {})])
def test_another_packages_entry_may_not_change(field, before, after):
    pin = man(resolutions={"lodash": "4.17.21"})
    head = {**json.loads(pin), **json.loads(pins(field, after))}
    if field == "resolutions":
        head["resolutions"] = {"lodash": "4.17.21", **after}
    got = check(RULE, json.dumps(head), pins(field, before))
    assert got.status == REFUSED and f'{field}["minimist"]' in got.reason


@pytest.mark.parametrize("value", ["^1.0.0", "file:../x", 3, ["a"], {}])
def test_an_unchanged_foreign_entry_is_left_alone(value):
    base = man(resolutions={"minimist": value})
    head = man(resolutions={"minimist": value, "lodash": "4.17.21"})
    assert check(RULE, head, base).status == OK


def test_an_unchanged_entry_above_the_target_passes_and_may_not_be_lowered():
    higher = man(resolutions={"lodash": "4.17.22"})
    assert check(RULE, higher, higher).status == OK
    got = check(RULE, man(resolutions={"lodash": "4.17.21"}), higher)
    assert got.status == REFUSED and "lowered" in got.reason


def test_an_unchanged_entry_below_the_target_is_refused():
    old = man(resolutions={"lodash": "4.17.20"})
    got = check(RULE, old, old)
    assert got.status == REFUSED and "below the target" in got.reason


def test_an_old_entry_raised_to_the_target_passes():
    assert check(RULE, man(resolutions={"lodash": "4.17.21"}), man(resolutions={"lodash": "4.17.20"})).status == OK


@pytest.mark.parametrize("mode", [REQUIRED, OPTIONAL])
def test_a_removed_entry_is_refused(mode):
    base = man(overrides={"lodash": "4.17.21"})
    got = check(rule_with(mode), man(resolutions={"lodash": "4.17.21"}), base)
    assert got.status == REFUSED and "removed" in got.reason and 'overrides["lodash"]' in got.reason


def test_a_new_entry_is_held_to_the_floor():
    head = man(resolutions={"lodash": "3.10.2"})
    assert check(rule_with(target="3.10.2", first_patched="3.10.2"), head, man()).status == OK
    got = check(rule_with(target="4.17.20"), man(resolutions={"lodash": "4.17.20"}), man())
    assert got.status == REFUSED and "below the patched version" in got.reason


def test_two_pre_releases_are_not_ordered():
    pre = rule_with(target="4.17.21-rc.2", first_patched="4.17.21-rc.1")
    got = check(pre, man(resolutions={"lodash": "4.17.21-rc.2"}), man())
    assert got.status == REFUSED and "not ordered" in got.reason


def test_a_pre_release_is_below_its_release():
    got = check(rule_with(target="4.17.21-rc.1"), man(resolutions={"lodash": "4.17.21-rc.1"}), man())
    assert got.status == REFUSED and "below the patched version" in got.reason
    above = man(resolutions={"lodash": "4.17.21"})
    assert check(rule_with(target="4.17.21-rc.1", first_patched="4.17.20"), above, above).status == OK


def test_the_optional_mode_checks_only_the_entries_there_are():
    optional = rule_with(OPTIONAL)
    none = check(optional, man(), man())
    assert (none.status, none.fields) == (OK, ())
    assert check(optional, man(resolutions={"lodash": "https://x/y.tgz"}), man()).status == REFUSED
    assert check(optional, man(resolutions={"lodash": "4.17.22"}), man()).status == REFUSED


@pytest.mark.parametrize("fields,status", [
    ({}, OK),
    ({"resolutions": {"lodash": "^4.17.0"}}, REFUSED),
    ({"resolutions": {"lodash": "4.17.0"}}, OK),
    ({"resolutions": {"minimist": "1.2.8"}}, OK),
])
def test_the_shape_mode_checks_only_that_entries_are_exact(fields, status):
    assert check(rule_with(SHAPE), man(**fields), man()).status == status


UNUSABLE = {
    "missing": None,
    "cut off": "[",
    "a list": "[]",
    "a duplicate key": '{"resolutions": {"lodash": "4.17.21", "lodash": "1.0.0"}}',
    "resolutions list": '{"resolutions": []}',
    "overrides list": '{"overrides": []}',
    "pnpm list": '{"pnpm": []}',
    "pnpm.overrides list": '{"pnpm": {"overrides": []}}',
    "deep": '{"a":' * 100_000,
    "deep value": '{"resolutions": {"x": ' + "[" * 100_000 + "]" * 100_000 + "}}",
    "huge number": '{"a": ' + "1" * 10_000 + "}",
    "a label too long": json.dumps({"overrides": {"p" * 2000: {"x": "1.0.0"}}}),
}


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("text", UNUSABLE.values(), ids=UNUSABLE.keys())
def test_an_unusable_head_is_refused(text, mode):
    assert check(rule_with(mode), text, man()).status == REFUSED


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("text", UNUSABLE.values(), ids=UNUSABLE.keys())
def test_an_unusable_base_cannot_run(text, mode):
    assert check(rule_with(mode), man(), text).status == CANNOT_RUN
    assert check(rule_with(mode), text, text).status == CANNOT_RUN


def test_a_required_rule_without_a_target_cannot_run():
    assert check(rule_with(target=""), None, man()).status == CANNOT_RUN
    assert check(rule_with(target=""), man(resolutions={"lodash": "4.17.21"}), man()).status == CANNOT_RUN


def test_an_optional_rule_without_a_target():
    optional = rule_with(OPTIONAL, target="")
    pin = man(resolutions={"lodash": "4.17.21"})
    assert check(optional, pin, man()).status == REFUSED
    assert check(optional, pin, pin).status == CANNOT_RUN


def test_no_floor_cannot_judge_a_new_entry():
    no_floor = rule_with(first_patched="")
    assert check(no_floor, man(resolutions={"lodash": "4.17.21"}), man()).status == CANNOT_RUN
    got = check(no_floor, man(), man())
    assert got.status == REFUSED and "has no entry" in got.reason


def test_a_bom_and_crlf_are_read():
    head = "\ufeff" + json.dumps({"resolutions": {"lodash": "4.17.21"}}, indent=2).replace("\n", "\r\n")
    base = "\ufeff{\r\n}\r\n"
    assert check(RULE, head, base).status == OK


def test_a_reason_is_short_and_one_line():
    got = check(RULE, man(resolutions={"lodash": "x\n" * 5000}), man())
    assert got.status == REFUSED and "\n" not in got.reason
    assert got.reason.count("x") <= 33 and len(got.reason) < 200  # `x\\n` is three characters of the 64


def test_the_fields_of_a_verdict_are_bounded():
    entries = {f"p{n}/" + "q" * 300 + "/lodash": "4.17.21" for n in range(30)}
    got = check(RULE, man(resolutions={"lodash": "4.17.21", **entries}), man())
    assert got.status == OK and len(got.fields) == 20 and max(len(f) for f in got.fields) == 256
    assert got.fields[0] == 'resolutions["lodash"]'


# --------------------------------------------------------------------------- workspace_owner


@pytest.mark.parametrize("folder,manifests,pnpm,owner", [
    ("", {}, [""], ""),                                                     # only folders strictly above count
    ("web", {}, ["web"], ""),
    ("apps/web", {}, [""], "pnpm-workspace.yaml"),
    ("apps/web", {"package.json": '{"workspaces": ["apps/*"]}'}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": {"packages": ["./apps/**/"]}}'}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": ["packages/*"]}'}, [], ""),
    ("apps/web", {"package.json": '{"workspaces": ["apps/*", "!apps/web"]}'}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": {"nohoist": []}}'}, [], ""),
    ("apps/web", {"package.json": None}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": 3}'}, [], "package.json"),
    ("a/b/c", {"package.json": '{"workspaces": ["a/b/c"]}', "a/package.json": '{"workspaces": ["b/*"]}'}, [],
     "a/package.json"),
    ("apps/web", {"package.json": '{"workspaces": ["/apps/*"]}'}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": ["apps/web/**"]}'}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": ["libs/../apps/*"]}'}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": [3]}'}, [], "package.json"),
])
def test_workspace_owner(folder, manifests, pnpm, owner):
    assert workspace_owner(folder, manifests, pnpm) == owner


@pytest.mark.parametrize("pattern", ["packages/{web,api}", "[ab]*", "+(a|b)", "x" * 257, "*a" * 40 + "b",
                                     "***x", "*" * 250 + "x"])  # one long run is as slow to match as many runs
def test_workspace_owner_fails_closed_on_a_pattern_it_cannot_judge(pattern):
    assert workspace_owner("packages/web", {"package.json": json.dumps({"workspaces": [pattern]})}, []) == "package.json"


# --------------------------------------------------------------------------- the events


def pinned(seq: int, ok: bool = True, tree: str = "t", mode: str = REQUIRED) -> dict:
    return {"seq": seq, "type": "pin_checked", "ok": ok, "tree": tree, "mode": mode}


def test_last_passed():
    assert last_passed([pinned(1), pinned(2, ok=False)], "t") is None  # D20
    assert last_passed([pinned(1, ok=False), pinned(2)], "t") == pinned(2)
    assert last_passed([pinned(1, tree="")], "") is None
    assert last_passed([pinned(1), pinned(2, ok=False, tree="u")], "t") == pinned(1)
    assert last_passed([pinned(1, tree="u")], "t") is None


def test_the_evidence_wants_a_required_pass():
    def item(events):
        return conformance._item(None, events, Evidence("expect", "transitive_pinned"), "t", [])

    met = item([pinned(7)])
    assert (met.ok, met.evidence, met.phase) == (True, [7], None)
    for events in ([pinned(7, mode=OPTIONAL)], [pinned(7, tree="u")], [pinned(7), pinned(8, ok=False)], []):
        got = item(events)
        assert (got.ok, got.note, got.phase) == (False, "no passing transitive_pinned check on the final tree", None)
