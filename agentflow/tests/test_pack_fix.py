"""`validate`'s drift check on pack prompts, and `validate --fix`: retired engine text and redundant overrides."""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import pytest

from agentflow import flow, pack, pack_fix
from agentflow.config import load_config
from agentflow.config_validate import validate


def engine(name: str) -> str:
    return (pack.ENGINE_PROMPTS / name).read_text(encoding="utf-8")


BLOCK = next(e for e in pack_fix.RETIRED if e.id == "effort-check-block")
STATUS = next(e for e in pack_fix.RETIRED if e.id == "effort-change-status")
OLD_PREAMBLE = engine("_preamble.md").replace("## Rules for this step", BLOCK.old + "## Rules for this step", 1)
OLD_RESULT = engine("_result.md").replace(STATUS.new, STATUS.old)
OLD_PREAMBLE_C2 = (Path(__file__).parent / "fixtures" / "old_prompts" / "_preamble_c2.md").read_text(encoding="utf-8")
OLD_RESULT_C2 = (Path(__file__).parent / "fixtures" / "old_prompts" / "_result_c2.md").read_text(encoding="utf-8")
# Preamble lines added after C2 that retire nothing, so a fixed override of the old text doesn't gain them.
ADDED_SINCE_C2 = ("- Change files with your file-editing tool", "- Run tests in the foreground")
PREAMBLE_WITHOUT_ADDITIONS = "".join(line for line in engine("_preamble.md").splitlines(True)
                                     if not line.startswith(ADDED_SINCE_C2))
EDITED_RESULT = engine("_result.md") + "\n- also `effort_change` when unsure\n"


@pytest.fixture(autouse=True)
def _outside_a_run(monkeypatch):
    """`validate --fix` refuses inside a run, and an agent session may run these tests; the refusal tests set it back."""
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)


def prompts(repo: Path) -> Path:
    return repo / ".agentflow" / "prompts"


def put(repo: Path, name: str, text: str | bytes) -> Path:
    path = prompts(repo) / name
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_bytes(text.encode("utf-8"))
    return path


def found(repo: Path) -> pack_fix.Findings:
    return pack_fix.findings(pack.pack_config(repo))


def drift_issues(repo: Path) -> list:
    """`validate`'s drift findings on the pack's prompts; the overrides these tests write are never committed, so the
    run-brief warning about that (`brief_overrides`) is not one of them."""
    return [i for i in validate(load_config(pack.pack_config(repo)), repo)
            if i.path.startswith("prompts/") and "until it is committed" not in i.message]


# ---- the register


def test_register_matches_the_engine_prompts():
    texts = {f.name: f.read_text(encoding="utf-8") for f in pack.ENGINE_PROMPTS.glob("*.md")}
    for entry in pack_fix.RETIRED:
        for name, text in texts.items():
            assert entry.old not in text, (entry.id, name)
            assert entry.detect not in text, (entry.id, name)
        if entry.new:
            assert entry.new in texts[entry.file], entry.id


# ---- findings


def test_old_result_line_is_fixable(pack_repo_python):
    put(pack_repo_python, "_result.md", OLD_RESULT + "\nPack wording.\n")
    got = found(pack_repo_python)
    assert len(got.issues) == 1
    issue = got.issues[0]
    assert (issue.level, issue.path, issue.fixable) == ("warning", "prompts/_result.md", True)
    assert "2.5" in issue.message
    assert len(got.fixes) == 1
    assert got.fixes[0].after.decode("utf-8") == engine("_result.md") + "\nPack wording.\n"
    assert drift_issues(pack_repo_python) == got.issues


def test_old_verify_failure_line_is_fixable(pack_repo_python):
    entry = next(e for e in pack_fix.RETIRED if e.id == "verify-fix-only-the-cause")
    assert (entry.file, entry.retired_in) == ("verify.md", "2.7")
    old = engine("verify.md").replace(entry.new, entry.old)
    assert "fix only the cause" in old
    put(pack_repo_python, "verify.md", old + "\nPack wording.\n")
    got = found(pack_repo_python)
    assert len(got.issues) == 1
    issue = got.issues[0]
    assert (issue.level, issue.path, issue.fixable) == ("warning", "prompts/verify.md", True)
    assert "2.7" in issue.message
    assert len(got.fixes) == 1
    assert got.fixes[0].after.decode("utf-8") == engine("verify.md") + "\nPack wording.\n"
    assert drift_issues(pack_repo_python) == got.issues


def test_old_verify_findings_line_is_fixable(pack_repo_python):
    entry = next(e for e in pack_fix.RETIRED if e.id == "verify-blocks-what-could-not-run")
    assert (entry.file, entry.retired_in) == ("verify.md", "2.7")
    old = engine("verify.md").replace(entry.new, entry.old)
    assert "or that you could not run" in old
    put(pack_repo_python, "verify.md", old + "\nPack wording.\n")
    got = found(pack_repo_python)
    assert len(got.issues) == 1
    issue = got.issues[0]
    assert (issue.level, issue.path, issue.fixable) == ("warning", "prompts/verify.md", True)
    assert "verify-blocks-what-could-not-run" in issue.message and "2.7" in issue.message
    assert len(got.fixes) == 1
    fixed = got.fixes[0].after.decode("utf-8")
    assert fixed == engine("verify.md") + "\nPack wording.\n"
    assert "not_verified` and add it to `findings` as `\"severity\": \"minor\"`" in fixed
    assert drift_issues(pack_repo_python) == got.issues


def test_verify_contract_retired(pack_repo_python):
    entry = next(e for e in pack_fix.RETIRED if e.id == "verify-contract-binding")
    assert (entry.file, entry.retired_in) == ("verify.md", "3.71")
    assert entry.old not in engine("verify.md") and entry.new in engine("verify.md")
    old = engine("verify.md").replace(entry.new, entry.old)
    assert entry.detect in old
    put(pack_repo_python, "verify.md", old + "\nPack wording.\n")
    got = found(pack_repo_python)
    assert len(got.issues) == 1
    issue = got.issues[0]
    assert (issue.level, issue.path, issue.fixable) == ("warning", "prompts/verify.md", True)
    assert "verify-contract-binding" in issue.message and "3.71" in issue.message
    assert len(got.fixes) == 1
    assert got.fixes[0].after.decode("utf-8") == engine("verify.md") + "\nPack wording.\n"


def test_spec_review_numbered_criteria_retired(pack_repo_python):
    entry = next(e for e in pack_fix.RETIRED if e.id == "spec_review-numbered-criteria")
    assert (entry.file, entry.retired_in) == ("spec_review.md", "3.71")
    assert "- success criteria that are missing or not a numbered list under `## Success criteria`\n" in engine("spec_review.md")
    assert entry.old not in engine("spec_review.md")
    old = engine("spec_review.md").replace(entry.new, entry.old)
    assert "- success criteria that are missing\n" in old
    put(pack_repo_python, "spec_review.md", old + "\nPack wording.\n")
    got = found(pack_repo_python)
    assert len(got.issues) == 1
    issue = got.issues[0]
    assert (issue.level, issue.path, issue.fixable) == ("warning", "prompts/spec_review.md", True)
    assert "spec_review-numbered-criteria" in issue.message and "3.71" in issue.message
    assert len(got.fixes) == 1
    assert got.fixes[0].after.decode("utf-8") == engine("spec_review.md") + "\nPack wording.\n"


def test_a_whole_old_verify_prompt_fixes_to_the_engines(pack_repo_python):
    old = engine("verify.md")
    for entry in pack_fix.RETIRED:
        if entry.file == "verify.md":
            old = old.replace(entry.new, entry.old)
    assert "fix only the cause" in old and "or that you could not run" in old and "signals.verification" not in old
    put(pack_repo_python, "verify.md", old + "\nPack wording.\n")
    got = found(pack_repo_python)
    assert [i.fixable for i in got.issues] == [True, True]
    assert got.fixes[0].after.decode("utf-8") == engine("verify.md") + "\nPack wording.\n"


def test_a_prompt_that_only_says_it_could_not_run_is_not_drift(pack_repo_python):
    put(pack_repo_python, "fix.md", "Put anything that still fails in the result's findings, and say what you could "
                                    "not run, or that you could not run it, in the result's summary.\n")
    assert found(pack_repo_python).issues == []
    assert drift_issues(pack_repo_python) == []


def test_a_prompt_that_only_says_fix_only_the_cause_is_not_drift(pack_repo_python):
    put(pack_repo_python, "fix.md", "Read the failure. Then fix only the cause.\n")
    assert found(pack_repo_python).issues == []
    assert drift_issues(pack_repo_python) == []


def test_old_branch_review_checklist_is_fixable(pack_repo_python):
    entry = next(e for e in pack_fix.RETIRED if e.id == "branch-review-checklist")
    assert (entry.file, entry.retired_in) == ("branch_review.md", "2.7")
    old = engine("branch_review.md").replace(entry.new, entry.old)
    assert "every task landed" in old and "{verification}" not in old and "consistent.\nDo not edit code." in old
    put(pack_repo_python, "branch_review.md", old + "\nPack wording.\n")
    got = found(pack_repo_python)
    assert len(got.issues) == 1
    issue = got.issues[0]
    assert (issue.level, issue.path, issue.fixable) == ("warning", "prompts/branch_review.md", True)
    assert "2.7" in issue.message
    assert len(got.fixes) == 1
    fixed = got.fixes[0].after.decode("utf-8")
    assert fixed == engine("branch_review.md") + "\nPack wording.\n"
    assert "## What verify proved\n\n{verification}\n\n" in fixed and "judge the tests yourself.\n\nDo not edit" in fixed
    assert drift_issues(pack_repo_python) == got.issues


def test_a_prompt_that_only_says_every_task_landed_is_not_drift(pack_repo_python):
    put(pack_repo_python, "task_review.md", "Check that every task landed.\n")
    assert found(pack_repo_python).issues == []
    assert drift_issues(pack_repo_python) == []


def test_old_preamble_block_is_one_fixable_issue(pack_repo_python):
    put(pack_repo_python, "_preamble.md", OLD_PREAMBLE + "\nPack rule.\n")
    got = found(pack_repo_python)
    assert [i.fixable for i in got.issues] == [True]
    assert b"effort" not in got.fixes[0].after
    assert got.fixes[0].after.decode("utf-8") == engine("_preamble.md") + "\nPack rule.\n"


def test_preamble_and_result_c2_rewords_are_fixable(pack_repo_python):
    put(pack_repo_python, "_preamble.md", OLD_PREAMBLE_C2)
    got = found(pack_repo_python)
    assert [(i.level, i.path, i.fixable) for i in got.issues] == [("warning", "prompts/_preamble.md", True)] * 3
    assert all("2.10" in i.message for i in got.issues)
    assert [f.after for f in got.fixes] == [PREAMBLE_WITHOUT_ADDITIONS.encode("utf-8")]
    put(pack_repo_python, "_result.md", OLD_RESULT_C2)
    got = found(pack_repo_python)
    assert [i.path for i in got.issues].count("prompts/_result.md") == 1
    assert [f.after for f in got.fixes if f.path.name == "_result.md"] == [None]
    put(pack_repo_python, "_preamble.md", OLD_PREAMBLE_C2 + "\nPack rule.\n")
    put(pack_repo_python, "_result.md", OLD_RESULT_C2 + "\nPack line.\n")
    got = {f.path.name: f.after.decode("utf-8") for f in found(pack_repo_python).fixes}
    assert got == {"_preamble.md": PREAMBLE_WITHOUT_ADDITIONS + "\nPack rule.\n",
                   "_result.md": engine("_result.md") + "\nPack line.\n"}


def test_the_c2_register_entries_are_exact_copies_of_the_old_prompts():
    for entry_id, old_text in (("preamble-names-the-step", OLD_PREAMBLE_C2), ("preamble-step-slots", OLD_PREAMBLE_C2),
                               ("result-names-the-file", OLD_RESULT_C2)):
        entry = next(e for e in pack_fix.RETIRED if e.id == entry_id)
        assert entry.retired_in == "2.10" and entry.old in old_text and entry.detect in old_text, entry_id
        assert entry.new == "" or entry.new in engine(entry.file), entry_id


# the C4 rewords: each engine prompt's old sentence and the sentence that replaced it
C4_REWORDS = (
    ("preamble-quiet-search-read-once", "_preamble.md",
     "the runner's gates run it.\n- A denied command stays denied",
     "the runner's gates run it.\n"
     "- Use quiet flags for the tests you run (such as `-q`, no coverage report), and show only the failures.\n"
     "- Find files with Glob and search with Grep, with a result limit, not `grep -r`, `find` or `ls -R` through "
     "Bash.\n"
     "- Read a file once, and read it again only after it changed.\n"
     "- A denied command stays denied"),
    ("task_inline-runner-runs-gates", "task_inline.md", "Run the build gates before you finish.",
     "Run only the tests you wrote or changed: the runner runs the build gates after you."),
    ("fix-runner-runs-gates", "fix.md", "Run the test and see it go from red to green, then run the build gates.",
     "Run the test and see it go from red to green: the runner runs the gates after you."),
    ("ci_fix-runner-runs-gates", "ci_fix.md",
     "Run the verify gates before you finish. Do not commit: the runner commits and pushes.",
     "Run only the tests that cover your fix: the runner runs the verify gates after you. Do not commit: the "
     "runner commits and pushes."),
    ("fix_findings-runner-runs-gates", "fix_findings.md",
     "so do not review your own work. Run the verify gates before you finish.",
     "so do not review your own work. Run only the tests that cover your fixes: the runner runs the verify gates "
     "after you."),
    ("sync_conflicts-runner-runs-gates", "sync_conflicts.md",
     "\nRun the verify gates before you finish.\n",
     "\nRun only the tests that cover the files you merged: the runner runs the verify gates after you.\n"),
)


def old_c4(name: str) -> str:
    """The engine's file as it was before C4: the new sentence put back as the old one."""
    _, _, old, new = next(r for r in C4_REWORDS if r[1] == name)
    assert new in engine(name), name
    return engine(name).replace(new, old)


def test_c4_retired_entries_fix_old_overrides(pack_repo_python):
    for entry_id, name, old, new in C4_REWORDS:
        entry = next(e for e in pack_fix.RETIRED if e.id == entry_id)
        assert (entry.file, entry.retired_in, entry.old, entry.new) == (name, "2.10", old, new), entry_id
        put(pack_repo_python, name, old_c4(name))
        got = found(pack_repo_python)
        assert [(i.path, i.fixable, entry_id in i.message) for i in got.issues] == \
            [(f"prompts/{name}", True, True)], entry_id
        assert [f.after for f in got.fixes] == [None], entry_id  # fixed, it equals the engine's file: the override goes
        put(pack_repo_python, name, old_c4(name) + "\nPack rule.\n")
        assert [f.after.decode("utf-8") for f in found(pack_repo_python).fixes] == [engine(name) + "\nPack rule.\n"]
        (prompts(pack_repo_python) / name).unlink()


def test_the_retro_example_entry_is_retired():
    entry = next(e for e in pack_fix.RETIRED if e.id == "retro-example-enforcement")
    assert (entry.file, entry.retired_in) == ("retro.md", "3.69")
    assert entry.old not in engine("retro.md")
    assert entry.new in engine("retro.md")


def test_the_vuln_triage_entries_are_retired(pack_repo_python):
    for entry_id in ("vuln_triage-override-reach", "vuln_triage-parent-facts"):
        entry = next(e for e in pack_fix.RETIRED if e.id == entry_id)
        assert (entry.file, entry.retired_in) == ("vuln_triage.md", "3.99"), entry_id
        assert entry.new in engine("vuln_triage.md"), entry_id
        old = engine("vuln_triage.md").replace(entry.new, entry.old)
        put(pack_repo_python, "vuln_triage.md", old)
        got = found(pack_repo_python)
        assert [(i.path, i.fixable, entry_id in i.message) for i in got.issues] == \
            [("prompts/vuln_triage.md", True, True)], entry_id
        assert [f.after for f in got.fixes] == [None], entry_id  # fixed, it equals the engine's file: the override goes
        put(pack_repo_python, "vuln_triage.md", old + "\nPack rule.\n")
        fixed = [f.after.decode("utf-8") for f in found(pack_repo_python).fixes]
        assert fixed == [engine("vuln_triage.md") + "\nPack rule.\n"], entry_id


def test_the_vuln_triage_consolidation_entry_is_retired(pack_repo_python):
    entry = next(e for e in pack_fix.RETIRED if e.id == "vuln_triage-consolidate-majors")
    assert (entry.file, entry.retired_in) == ("vuln_triage.md", "3.117")
    assert entry.new in engine("vuln_triage.md")
    old = engine("vuln_triage.md").replace(entry.new, entry.old)
    put(pack_repo_python, "vuln_triage.md", old)
    got = found(pack_repo_python)
    assert [(i.path, i.fixable, entry.id in i.message) for i in got.issues] == [("prompts/vuln_triage.md", True, True)]
    assert [f.after for f in got.fixes] == [None]  # fixed, it equals the engine's file: the override goes


OLD_VULN_SENTENCES = [  # (entry id, engine prompt, the sentence it shipped before)
    ("vuln_plan-grouped-tasks", "vuln_plan.md",
     "write one upgrade task per target in place of Task 1, leaving out the ones `triage.md` marks `Skip:`."),
    ("vuln_plan-left-out", "vuln_plan.md",
     "Each task's text says: if `{run_dir}/targets.md` lists this target under `## Left out`, change nothing and "
     "finish as done."),
    ("vuln_plan-workspace-copy", "vuln_plan.md", "adds or changes no entry for a package that is not a target."),
    ("vuln_plan-pnpm-pin", "vuln_plan.md",
     "npm and pnpm 11 only record `resolutions`, so there the task also adds the manager's own override at the same "
     "version (`overrides` for npm, `pnpm-workspace.yaml` for pnpm 11; pnpm 9–10 may mirror it there too)."),
    ("vuln_plan_review-grouped-tasks", "vuln_plan_review.md",
     "look also for a target with no upgrade task, a skipped target that has one, and an upgrade task without this "
     "sentence: if `{run_dir}/targets.md` lists this target under `## Left out`, change nothing and finish as done."),
    ("vuln_patch-workspace-copy", "vuln_patch.md",
     "Add no entry for a package that is not a target of this run, and do not lower or remove one."),
    ("vuln_patch-pnpm-pin", "vuln_patch.md",
     "Yarn and pnpm 9–10 apply it. npm and pnpm 11 only record it, so there the parent upgrade, the lockfile refresh "
     "or the manager's own override at the same version clears the audit."),
    ("vuln_review-major-without-change", "vuln_review.md", "A major bump with no code or test change is a finding."),
    ("vuln_review-workspace-copy", "vuln_review.md",
     "The only other manifest changes beside it are a parent upgrade the triage named and an override of the same "
     "package at the same version, in `overrides` or `pnpm.overrides` of `package.json` (npm does not read "
     "`resolutions`) or in `pnpm-workspace.yaml`."),
    ("vuln_review-reads-workspace-file", "vuln_review.md",
     "The runner does not read `pnpm-workspace.yaml`, so check the version there yourself."),
]


@pytest.mark.parametrize("entry_id, name, old", OLD_VULN_SENTENCES, ids=[s[0] for s in OLD_VULN_SENTENCES])
def test_the_vuln_batch_sentences_are_retired(pack_repo_python, entry_id, name, old):
    entry = next(e for e in pack_fix.RETIRED if e.id == entry_id)
    assert (entry.file, entry.retired_in, entry.old) == (name, "3.121", old)
    assert entry.new and entry.new in engine(name)
    put(pack_repo_python, name, engine(name).replace(entry.new, old) + "\nPack rule.\n")
    got = found(pack_repo_python)
    assert [(i.path, i.fixable, entry_id in i.message) for i in got.issues] == [(f"prompts/{name}", True, True)]
    assert [f.after.decode("utf-8") for f in got.fixes] == [engine(name) + "\nPack rule.\n"]


def test_the_vuln_prompts_ask_for_the_pin():
    triage, patch, review = (engine(f"vuln_{name}.md") for name in ("triage", "patch", "review"))
    skill = (pack.ENGINE_PROMPTS.parent / "skills" / "agentflow-patch" / "SKILL.md").read_text(encoding="utf-8")
    for words in ('"parent":', '"locked_versions":', "more than one major"):
        assert words in triage
    assert "{pin_mode}" in triage and "{pin_mode}" in patch
    [major] = [line for line in triage.splitlines() if "more than one major" in line]
    assert "vuln.transitive_pin" in major
    assert "`vuln.transitive_pin` is `off`" in skill
    for text in (patch, skill):
        assert "resolutions" in text and "exact target version" in text
    for words in (".npmrc", ".yarnrc.yml", "resolutions"):
        assert words in review
    # the patch session may add the manager's own override beside the pin: the review must not call that a finding
    assert "an override of the same package at the same version, in `overrides` or `pnpm.overrides`" in review
    for text in (triage, patch, review, skill):
        assert "no parent upgrade can reach" not in text


def test_shared_sentence_gets_each_files_own_fix(pack_repo_python):
    names = ("ci_fix.md", "fix_findings.md", "sync_conflicts.md")
    for name in names:
        put(pack_repo_python, name, old_c4(name))
    got = found(pack_repo_python)
    by_file = {Path(i.path).name: i for i in got.issues}
    assert sorted(by_file) == sorted(names) and len(got.issues) == 3
    for entry_id, name, _, _ in C4_REWORDS:
        if name in names:
            assert entry_id in by_file[name].message, name
    for name in names:
        put(pack_repo_python, name, old_c4(name) + "\nPack rule.\n")
    fixed = {f.path.name: f.after.decode("utf-8") for f in found(pack_repo_python).fixes}
    assert fixed == {name: engine(name) + "\nPack rule.\n" for name in names}


def test_no_engine_prompt_tells_a_session_to_run_its_gates():
    pattern = re.compile(r"Run the (build|verify) gates before you finish|then run the build gates")
    for file in pack.ENGINE_PROMPTS.glob("*.md"):
        if file.name != "gate_fix.md":
            assert not pattern.search(file.read_text(encoding="utf-8")), file.name


def test_fix_that_lands_on_the_engine_text_deletes(pack_repo_python):
    put(pack_repo_python, "_result.md", OLD_RESULT)
    got = found(pack_repo_python)
    assert [i.fixable for i in got.issues] == [True]
    assert got.fixes[0].after is None


def test_edited_retired_text_is_not_fixable(pack_repo_python):
    put(pack_repo_python, "_result.md", EDITED_RESULT)
    got = found(pack_repo_python)
    assert [i.fixable for i in got.issues] == [False]
    assert "effort_change" in got.issues[0].message
    assert got.fixes == []


def test_identical_override_is_fixable(pack_repo_python):
    put(pack_repo_python, "task.md", engine("task.md"))
    got = found(pack_repo_python)
    assert [(i.path, i.fixable) for i in got.issues] == [("prompts/task.md", True)]
    assert "identical" in got.issues[0].message
    assert got.fixes[0].after is None


def test_crlf_and_repeated_text(pack_repo_python):
    put(pack_repo_python, "_result.md", (OLD_RESULT + "\n" + STATUS.old + "\n").replace("\n", "\r\n"))
    after = found(pack_repo_python).fixes[0].after
    assert b"effort_change" not in after
    assert b"\r\n" in after
    assert b"\n" not in after.replace(b"\r\n", b"")


def test_a_fifo_prompt_is_skipped_without_hanging(pack_repo_python):
    fifo = prompts(pack_repo_python) / "pipe.md"
    os.mkfifo(fifo)
    out: list[pack_fix.Findings] = []
    worker = threading.Thread(target=lambda: out.append(found(pack_repo_python)), daemon=True)
    worker.start()
    worker.join(5)
    if worker.is_alive():  # free the stuck open so the thread ends
        fd = os.open(fifo, os.O_RDWR)
        worker.join(5)
        os.close(fd)
    assert not worker.is_alive(), "reading a FIFO prompt hung"
    assert [(s.path.name, s.reason) for s in out[0].skipped] == [("pipe.md", "not a regular file")]


def test_unreadable_prompts_are_skipped(pack_repo_python):
    os.symlink(pack.ENGINE_PROMPTS / "task.md", prompts(pack_repo_python) / "x.md")
    put(pack_repo_python, "big.md", b"a" * 2_000_000)
    put(pack_repo_python, "bad.md", b"\xff\xfe")
    got = found(pack_repo_python)
    assert sorted(s.path.name for s in got.skipped) == ["bad.md", "big.md", "x.md"]
    assert got.fixes == []
    assert [(i.path, i.fixable) for i in got.issues] == [("prompts/big.md", False)]
    assert "larger than 1 MB" in got.issues[0].message
    issues = validate(load_config(pack.pack_config(pack_repo_python)), pack_repo_python)
    assert ("error", "prompts/bad.md", "is not UTF-8 text") in [(i.level, i.path, i.message) for i in issues]


def test_symlinked_prompt_with_retired_text_warns(pack_repo_python, tmp_path):
    shared = tmp_path / "shared_result.md"
    shared.write_text(OLD_RESULT, encoding="utf-8")
    os.symlink(shared, prompts(pack_repo_python) / "_result.md")
    got = found(pack_repo_python)
    assert [(i.path, i.fixable) for i in got.issues] == [("prompts/_result.md", False)]
    assert "a symlink" in got.issues[0].message and "2.5" in got.issues[0].message
    assert got.fixes == []


def test_symlinked_prompts_folder_with_retired_text_warns(pack_repo_python, tmp_path):
    shared = tmp_path / "shared-prompts"
    shared.mkdir()
    (shared / "_result.md").write_text(OLD_RESULT, encoding="utf-8")
    folder = prompts(pack_repo_python)
    for file in folder.iterdir():
        file.unlink()
    folder.rmdir()
    os.symlink(shared, folder)
    got = found(pack_repo_python)
    assert [(i.path, i.fixable) for i in got.issues] == [("prompts/_result.md", False)]
    assert "symlinked folder" in got.issues[0].message
    assert got.fixes == []


def test_unusual_name_is_not_marked_fixable(pack_repo_python):
    put(pack_repo_python, "my prompt.md", OLD_RESULT)
    got = found(pack_repo_python)
    assert [(i.path, i.fixable) for i in got.issues] == [("prompts/my prompt.md", False)]
    assert "unusual file name" in got.issues[0].message
    assert got.fixes == []


def test_python_pack_has_no_drift(pack_repo_python):
    got = found(pack_repo_python)
    assert (got.issues, got.fixes, got.skipped) == ([], [], [])


def test_cli_marks_fixable_and_hints(pack_repo_python, monkeypatch, capsys):
    put(pack_repo_python, "_result.md", OLD_RESULT + "\nPack wording.\n")
    monkeypatch.chdir(pack_repo_python)
    assert flow.main(["validate"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith("warning prompts/_result.md: ") and line.endswith(" (fixable)") for line in lines)
    assert lines[-1] == "1 fixable: run agentflow validate --fix"


# ---- validate --fix


def cli(repo: Path, monkeypatch, capsys, *args: str) -> tuple[int, str]:
    monkeypatch.chdir(repo)
    code = flow.main(["validate", *args])
    return code, capsys.readouterr().out


def test_dry_run_prints_the_diff_and_writes_nothing(pack_repo_python, monkeypatch, capsys):
    path = put(pack_repo_python, "_result.md", OLD_RESULT + "\nPack wording.\n")
    before = path.read_bytes()
    code, out = cli(pack_repo_python, monkeypatch, capsys, "--fix", "--dry-run")
    assert code == 0
    assert "--- a/.agentflow/prompts/_result.md" in out
    assert any(line.startswith("-") and "effort_change" in line for line in out.splitlines())
    assert "nothing written" in out
    assert path.read_bytes() == before


def test_fix_rewrites_then_validates_clean(pack_repo_python, monkeypatch, capsys, git):
    path = put(pack_repo_python, "_result.md", OLD_RESULT + "\nPack wording.\n")
    git(pack_repo_python, "add", "-A")
    git(pack_repo_python, "commit", "-q", "-m", "old override")
    code, out = cli(pack_repo_python, monkeypatch, capsys, "--fix")
    assert code == 0, out
    assert path.read_text(encoding="utf-8") == engine("_result.md") + "\nPack wording.\n"
    assert out.splitlines()[-1] == "ok: config.yaml is valid (0 warnings)"
    assert git(pack_repo_python, "status", "--porcelain").splitlines() == [" M .agentflow/prompts/_result.md"]


def test_fix_deletes_identical_and_landed_overrides(pack_repo_python, monkeypatch, capsys):
    task = put(pack_repo_python, "task.md", engine("task.md"))
    result = put(pack_repo_python, "_result.md", OLD_RESULT)
    code, out = cli(pack_repo_python, monkeypatch, capsys, "--fix")
    assert code == 0, out
    assert not task.exists() and not result.exists()
    assert "delete .agentflow/prompts/task.md" in out


def test_fix_leaves_edited_text(pack_repo_python, monkeypatch, capsys):
    path = put(pack_repo_python, "_result.md", EDITED_RESULT)
    code, out = cli(pack_repo_python, monkeypatch, capsys, "--fix")
    assert code == 0, out
    assert path.read_text(encoding="utf-8") == EDITED_RESULT
    assert "which the engine retired" in out


def test_changed_since_read_is_skipped(pack_repo_python):
    path = put(pack_repo_python, "_result.md", OLD_RESULT + "\nPack wording.\n")
    fixes = found(pack_repo_python).fixes
    path.write_text("edited meanwhile\n", encoding="utf-8")
    applied, skipped = pack_fix.apply(fixes)
    assert applied == []
    assert [(s.path, s.reason) for s in skipped] == [(path, "changed since it was read")]
    assert path.read_text(encoding="utf-8") == "edited meanwhile\n"


def test_apply_refuses_a_path_outside_the_prompts(pack_repo_python, tmp_path):
    outside = tmp_path / "elsewhere.md"
    outside.write_text("x", encoding="utf-8")
    applied, skipped = pack_fix.apply([pack_fix.Fix(outside, b"x", None)])
    assert applied == [] and [s.reason for s in skipped] == ["outside .agentflow/prompts"]
    assert outside.exists()


def test_symlinked_prompts_dir_is_refused(pack_repo_python, monkeypatch, capsys, tmp_path):
    target = tmp_path / "shared-prompts"
    target.mkdir()
    (target / "_result.md").write_text(OLD_RESULT, encoding="utf-8")
    folder = prompts(pack_repo_python)
    for file in folder.iterdir():
        file.unlink()
    folder.rmdir()
    os.symlink(target, folder)
    code, out = cli(pack_repo_python, monkeypatch, capsys, "--fix")
    assert code == 1
    assert "is a symlink" in out
    assert (target / "_result.md").read_text(encoding="utf-8") == OLD_RESULT


def test_refused_inside_a_run(pack_repo_python, monkeypatch, capsys):
    path = put(pack_repo_python, "_result.md", OLD_RESULT)
    monkeypatch.setenv("AGENTFLOW_RUN", "r1")
    code, out = cli(pack_repo_python, monkeypatch, capsys, "--fix")
    assert code == 1
    assert "never runs inside an agentflow run" in out
    assert path.read_text(encoding="utf-8") == OLD_RESULT


def test_fix_with_config_is_refused(pack_repo_python, monkeypatch, capsys):
    code, out = cli(pack_repo_python, monkeypatch, capsys, "--fix", "--config", str(pack.pack_config(pack_repo_python)))
    assert code == 1
    assert "works only on the repository's own pack" in out


def test_dry_run_without_fix_is_a_usage_error(pack_repo_python, monkeypatch, capsys):
    with pytest.raises(SystemExit) as exc:
        cli(pack_repo_python, monkeypatch, capsys, "--dry-run")
    assert exc.value.code == 2


def test_fix_names_skipped_files(pack_repo_python, monkeypatch, capsys):
    os.symlink(pack.ENGINE_PROMPTS / "task.md", prompts(pack_repo_python) / "x.md")
    code, out = cli(pack_repo_python, monkeypatch, capsys, "--fix")
    assert "skipped .agentflow/prompts/x.md: a symlink" in out



def test_refused_inside_a_run_even_when_the_variable_is_empty(pack_repo_python, monkeypatch, capsys):
    path = put(pack_repo_python, "_result.md", OLD_RESULT)
    monkeypatch.setenv("AGENTFLOW_RUN", "")
    code, out = cli(pack_repo_python, monkeypatch, capsys, "--fix")
    assert code == 1 and "never runs inside an agentflow run" in out
    assert path.read_text(encoding="utf-8") == OLD_RESULT


def test_apply_never_writes_through_a_hard_link(pack_repo_python, tmp_path):
    path = put(pack_repo_python, "_result.md", OLD_RESULT + "\nPack wording.\n")
    fixes = found(pack_repo_python).fixes
    outside = tmp_path / "victim.md"
    outside.write_bytes(path.read_bytes())
    path.unlink()
    os.link(outside, path)
    applied, skipped = pack_fix.apply(fixes)
    assert applied == [] and [s.path for s in skipped] == [path]
    assert outside.read_bytes() == (OLD_RESULT + "\nPack wording.\n").encode("utf-8")


def test_apply_never_deletes_a_folder_swapped_in(pack_repo_python):
    path = put(pack_repo_python, "task.md", engine("task.md"))
    fixes = found(pack_repo_python).fixes
    path.unlink()
    path.mkdir()
    (path / "keep.txt").write_text("keep", encoding="utf-8")
    applied, skipped = pack_fix.apply(fixes)
    assert applied == [] and [s.path for s in skipped] == [path]
    assert (path / "keep.txt").exists()


def test_rewrite_keeps_the_file_mode(pack_repo_python):
    path = put(pack_repo_python, "_result.md", OLD_RESULT + "\nPack wording.\n")
    path.chmod(0o640)
    applied, _ = pack_fix.apply(found(pack_repo_python).fixes)
    assert len(applied) == 1
    assert path.stat().st_mode & 0o777 == 0o640
    assert [p.name for p in prompts(pack_repo_python).iterdir() if p.name.startswith(".")] == []


def test_rewrite_completes_without_os_fchmod(pack_repo_python, monkeypatch):
    # Windows before Python 3.13 has no os.fchmod; the mode was already given to create_new_in.
    monkeypatch.delattr(os, "fchmod")
    path = put(pack_repo_python, "_result.md", OLD_RESULT + "\nPack wording.\n")
    applied, skipped = pack_fix.apply(found(pack_repo_python).fixes)
    assert len(applied) == 1 and skipped == []
    assert STATUS.old not in path.read_text()


def test_a_write_error_is_skipped_not_raised(pack_repo_python):
    put(pack_repo_python, "task.md", engine("task.md"))
    fixes = found(pack_repo_python).fixes
    folder = prompts(pack_repo_python)
    folder.chmod(0o555)
    try:
        applied, skipped = pack_fix.apply(fixes)
    finally:
        folder.chmod(0o755)
    assert applied == []
    assert skipped[0].reason.startswith("could not write")


def test_output_escapes_control_characters(pack_repo_python, monkeypatch, capsys):
    put(pack_repo_python, "x\x1b[2K.md", OLD_RESULT)
    put(pack_repo_python, "_result.md", OLD_RESULT.replace(STATUS.old, STATUS.old + "\n\x1b[31mRED"))
    for args in ((), ("--fix", "--dry-run")):
        code, out = cli(pack_repo_python, monkeypatch, capsys, *args)
        assert "\x1b" not in out, args
        assert "\\x1b" in out, args
