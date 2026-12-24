"""The `vuln` prompts and the patch skill tell a session what to do when a run has more than one target."""
from __future__ import annotations

import pytest

from agentflow import pack, pack_fix

WHEN = "When {run_dir}/alert.md lists more than one target"
PROMPTS = ["vuln_triage", "vuln_patch", "vuln_plan", "vuln_plan_review", "vuln_review"]


def _engine(name: str) -> str:
    return (pack.ENGINE_PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def _paragraph(name: str) -> str:
    """The one paragraph of a prompt that is about a run with several targets."""
    [found] = [line for line in _engine(name).splitlines() if line.startswith(WHEN)]
    return found


def _says(text: str, *words: str) -> None:
    for word in words:
        assert word in text, word


@pytest.mark.parametrize("name", PROMPTS)
def test_each_prompt_covers_more_than_one_target(name):
    assert "lists more than one target" in _paragraph(name)


def test_the_triage_prompt_asks_for_the_identity_and_the_skip():
    text = _paragraph("vuln_triage")
    _says(text, "for each target", "a list with one object per target", '"package"', '"manifest"',
          "copied exactly from the alert file", '"skip"', "instead of a `needs_human` stop", "only a person's approval",
          "Never skip to save work")
    lines = _engine("vuln_triage").splitlines()
    assert lines.index(text) > next(i for i, line in enumerate(lines) if "`signals.triage`" in line)


def test_the_later_prompts_read_targets_md():
    for name in ("vuln_patch", "vuln_plan", "vuln_plan_review", "vuln_review"):
        assert "{run_dir}/targets.md" in _paragraph(name), name
    _says(_paragraph("vuln_patch"), "every target under `## Patch`", "its own manifest", "its own package manager",
          "nothing under `## Left out`", "`signals.release_date`", "`<package> <date>` pairs separated by `, `")
    _says(_paragraph("vuln_plan"), "one upgrade task per target in place of Task 1", "`Skip:`",
          "under `## Left out`, change nothing and finish as done")
    _says(_paragraph("vuln_plan_review"), "a target with no upgrade task", "a skipped target that has one",
          "an upgrade task without")
    _says(_paragraph("vuln_review"), "every item", "each target under `## Patch`", "an upgrade no target needs",
          "a change for a target under `## Left out`", "is a finding")


def test_the_patch_skill_has_the_same_rules():
    skill = (pack.ENGINE_PROMPTS.parent / "skills" / "agentflow-patch" / "SKILL.md").read_text(encoding="utf-8")
    section = skill.split("\n## More than one target\n", 1)[1].split("\n## ", 1)[0]
    _says(section, "`package`", "`manifest`", "`skip`", "only a person's approval", "Never skip to save work",
          "`## Patch`", "`## Left out`", "its own package manager", "`<package> <date>`", "no target needs")


@pytest.mark.parametrize("entry_id, name, old, new", [
    ("vuln_patch-one-package-pin", "vuln_patch",
     "Add no entry for another package, and do not lower or remove one.",
     "Add no entry for a package that is not a target of this run, and do not lower or remove one."),
    ("vuln_review-one-package-pin", "vuln_review",
     "A pin in `resolutions` names the alert's package at the triage's target version.",
     "A pin in `resolutions` names a package the alert file lists, at its target version in the triage."),
])
def test_the_retired_sentences_are_repaired(pack_repo_python, entry_id, name, old, new):
    entry = next(e for e in pack_fix.RETIRED if e.id == entry_id)
    assert (entry.file, entry.retired_in, entry.old, entry.new) == (f"{name}.md", "3.109", old, new)
    assert all(old not in file.read_text(encoding="utf-8") for file in pack.ENGINE_PROMPTS.glob("*.md"))
    assert new in _engine(name)
    override = pack_repo_python / ".agentflow" / "prompts" / f"{name}.md"
    override.write_bytes((_engine(name).replace(new, old) + "\nPack rule.\n").encode("utf-8"))
    got = pack_fix.findings(pack.pack_config(pack_repo_python))
    assert [(i.path, i.fixable, entry_id in i.message) for i in got.issues] == [(f"prompts/{name}.md", True, True)]
    assert [f.after.decode("utf-8") for f in got.fixes] == [_engine(name) + "\nPack rule.\n"]
