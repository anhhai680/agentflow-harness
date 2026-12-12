"""The feature map reader: parse docs/feature-map.md into features, find those a change touches, render the block."""
from __future__ import annotations

from pathlib import Path

import pytest

from agentflow import feature_map, verification
from agentflow.feature_map import FEATURES_MAX, Feature

ROOT = Path(__file__).resolve().parents[2]


def _entry(fid: str, see: str = "run it", code: str = "[a.py](../a.py)", title: str = "A title") -> str:
    return f"### `{fid}`: {title}\nSummary.\n- **See it work:** {see}\n- **Code:** {code}\n\n"


def test_parses_the_real_map():
    found = feature_map.parse((ROOT / "docs/feature-map.md").read_text(encoding="utf-8"), "docs/feature-map.md")
    by_id = {f.id: f for f in found}
    assert len(found) >= 40
    ship = by_id["ship-pr"]
    assert ship.code == ("agentflow/feature_lane.py", "agentflow/verification.py")
    assert ship.see


def test_multiline_bullets():
    text = (
        "### `run-start`: Start a run\n"
        "Summary.\n"
        "- **Commands:** `agentflow run`\n"
        "- **See it work:** `bin/agentflow run feature --dry-run` prints the steps;\n"
        "  `bin/agentflow next` prints the lane.\n"
        "- **Code:** [pipeline.py](../agentflow/pipeline.py),\n"
        "  [flow_control.py](../agentflow/flow_control.py),\n"
        "  [conditions.py](../agentflow/conditions.py)\n"
    )
    (feature,) = feature_map.parse(text, "docs/feature-map.md")
    assert feature.id == "run-start"
    assert feature.title == "Start a run"
    assert feature.see == "`bin/agentflow run feature --dry-run` prints the steps; `bin/agentflow next` prints the lane."
    assert feature.code == ("agentflow/pipeline.py", "agentflow/flow_control.py", "agentflow/conditions.py")


@pytest.mark.parametrize("bad", [
    "### `Bad`: x\n- **See it work:** run it\n- **Code:** [a.py](../a.py)\n\n",
    "### `first`: second\n- **See it work:** run it\n- **Code:** [b.py](../b.py)\n\n",
    "### `nosee`: x\n- **Code:** [a.py](../a.py)\n\n",
    "### `nocode`: x\n- **See it work:** run it\n- **Code:** no link here\n\n",
])
def test_malformed_entries_skipped(bad):
    text = _entry("first", code="[a.py](../a.py)") + bad + _entry("last", code="[z.py](../z.py)")
    found = feature_map.parse(text, "docs/feature-map.md")
    assert [f.id for f in found] == ["first", "last"]
    assert found[0].code == ("a.py",)  # a duplicate id keeps the first entry


def test_links_resolved_against_the_map_folder():
    nested = _entry("one", code="[a](../agentflow/a.py)")
    assert feature_map.parse(nested, "docs/feature-map.md")[0].code == ("agentflow/a.py",)
    code = "[up](../x.py), [abs](/etc/x), [web](https://example.com/y.py), [frag](a.py#L3)"
    (root,) = feature_map.parse(_entry("two", code=code), "feature-map.md")
    assert root.code == ("a.py",)


def test_a_link_that_leaves_the_repository_is_not_a_code_path():
    text = _entry("up", code="[a](../../x.py), [b](..), [c](../..),[d](a/../../../y.py)")
    assert feature_map.parse(text, "docs/feature-map.md") == ()


def test_touched():
    found = (
        Feature("aa", "A", "see a", ("x.py", "y.py")),
        Feature("bb", "B", "see b", ("z.py",)),
        Feature("cc", "C", "see c", ("y.py",)),
    )
    assert [f.id for f in feature_map.touched(found, {"y.py", "other.py"})] == ["aa", "cc"]
    assert feature_map.touched(found, set()) == ()


def test_block_caps_and_cleans():
    many = tuple(Feature(f"feat-{n:02d}", f"Title {n}", f"see {n}", ("a.py",)) for n in range(25))
    lines = feature_map.block(many).split("\n")
    assert lines[0].startswith("This branch changes code of these features of the feature map.")
    assert lines[1] == "- `feat-00`: Title 0. See it work: see 0"
    assert len(lines) == 1 + FEATURES_MAX + 1
    assert lines[-1] == "- also touched: `feat-20`, `feat-21`, `feat-22`, `feat-23`, `feat-24`"

    messy = Feature("messy", "two\nlines", "x" * 400, ("a.py",))
    out = feature_map.block((messy,)).split("\n")
    assert len(out) == 2
    assert out[1].startswith("- `messy`: two lines. See it work: ")
    see = out[1].split("See it work: ", 1)[1]
    assert len(see) == verification.MAX_TEXT
    assert see.endswith("…")
    assert feature_map.block(()) == ""
