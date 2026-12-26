"""The keys `gates.<name>.needs` and `gate_sets.lockfiles`: how they load, order and validate."""
from __future__ import annotations

import pytest

from agentflow.config import ConfigError, Gate, load_config
from agentflow.config_validate import validate
from agentflow.gate_select import LOCKFILES, cycle, order


def made(**needs: tuple[str, ...]) -> dict[str, Gate]:
    return {name: Gate(name=name, run="true", needs=wanted) for name, wanted in needs.items()}


def found(tmp_cfg, patch: dict, path: str) -> list[tuple[str, str]]:
    """The (level, message) pairs at `path` that loading and validating the patched pack gives."""
    config = tmp_cfg(patch)
    try:
        issues = validate(load_config(config), config.parent.parent)
    except ConfigError as exc:
        return [("error", exc.message)] if exc.path == path else []
    return [(issue.level, issue.message) for issue in issues if issue.path == path]


def test_order():
    gates = made(build=(), types=("build",), e2e=("types",), lint=())
    assert order(["lint", "e2e", "types"], gates) == ["lint", "build", "types", "e2e"]
    assert order(["types", "build"], gates) == ["build", "types"]


def test_order_ends_on_a_cycle():
    assert order(["a", "b"], made(a=("b",), b=("a",))) == ["b", "a"]
    assert order(["a"], made(a=("a",))) == ["a"]


def test_order_leaves_out_a_need_that_is_no_gate():
    assert order(["a"], made(a=("nope",))) == ["a"]


def test_cycle():
    assert cycle(made(a=("b",), b=("a",))) == ["a", "b", "a"]
    assert cycle(made(x=("a",), a=("b",), b=("a",))) == ["a", "b", "a"]  # without the way into it
    assert cycle(made(a=("b", "c"), b=("c",), c=())) == []  # a gate needed twice is no cycle
    assert cycle(made(a=("nope",))) == []


def test_needs_loads(tmp_cfg):
    cfg = load_config(tmp_cfg({"gates": {"a": {"run": "true", "needs": ["b"]}, "b": {"run": "true"}}}))
    assert cfg.gates["a"].needs == ("b",) and cfg.gates["b"].needs == ()


def test_validate_accepts_a_need(tmp_cfg):
    gates = {"a": {"run": "true", "needs": ["b"], "group": "g"}, "b": {"run": "true", "group": "g"}}
    assert found(tmp_cfg, {"gates": gates}, "gates.a.needs") == []


@pytest.mark.parametrize(("needs", "other", "text"), [
    ("b", {}, "a list of gate names"),
    ([1], {}, "a list of gate names"),
    (["nope"], {}, "'nope' is not a defined gate"),
    (["a"], {}, "needs itself"),
    (["b"], {"needs": ["a"]}, "a -> b -> a"),
    (["b"], {"group": "slow"}, "another `group`"),
], ids=["a-string", "a-number", "unknown", "itself", "cycle", "another-group"])
def test_validate_refuses(tmp_cfg, needs, other, text):
    gates = {"a": {"run": "true", "needs": needs}, "b": {"run": "true", **other}}
    [(level, message)] = found(tmp_cfg, {"gates": gates}, "gates.a.needs")
    assert level == "error" and text in message


def test_validate_names_a_cycle_beside_a_gate_that_needs_itself(tmp_cfg):
    gates = {"a": {"run": "true", "needs": ["a"]}, "b": {"run": "true", "needs": ["c"]},
             "c": {"run": "true", "needs": ["b"]}}
    [(level, message)] = found(tmp_cfg, {"gates": gates}, "gates.b.needs")
    assert level == "error" and "b -> c -> b" in message


@pytest.mark.parametrize(("member", "lanes", "levels"), [
    ({"run": "true"}, ["feature", "vuln"], ["error"]),
    ({"run": "true", "inputs": ["web/**"]}, ["feature"], ["warning"]),
    ({"run": "true", "inputs": ["web/**"]}, ["feature", "vuln"], []),
], ids=["no-inputs", "no-vuln-lane", "right"])
def test_the_lockfiles_set(tmp_cfg, member, lanes, levels):
    patch = {"lanes": lanes, "gates": {"locked": member}, "gate_sets": {LOCKFILES: ["locked"]}}
    assert [level for level, _ in found(tmp_cfg, patch, "gate_sets.lockfiles")] == levels


def test_an_absent_lockfiles_set_gives_no_issue(tmp_cfg):
    assert found(tmp_cfg, {"lanes": ["feature"]}, "gate_sets.lockfiles") == []
