"""Conditions, `fmt`, model resolution and `explain`: the `python` pack's specs read-only, fixtures for the rest."""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml
from agentflow.conditions import CondResult, Ctx, evaluate, explain, fmt, make_ctx, plan_warnings
from agentflow.config import Parallel, WorkSource, resolve_model
from agentflow.forge_github import GhError, gh_json
from conftest import PYTHON_PACK, run_git

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PACK = PYTHON_PACK  # the toy repository: `greet` has an approved, API-reviewed spec with nothing open
# An approved spec with contracts but no review of its own: it only mentions greet's.
FAREWELL = """# Spec: `farewell`

**Status: approved** (2026-11-02)

Builds on greet, whose **Resolved (2026-11-01, API review)** settled the route; this spec has had no review of its own.

## Contracts this module provides

- `toy.farewell(name: str) -> str`, called by greet.

## Open Questions

None.
"""

T = {"check": "command", "run": "true"}
F = {"check": "command", "run": "false"}
U = {"check": "status_line", "file": "missing-status.md", "approved": "zzz", "pending": "yyy"}


@pytest.fixture
def unknown_repo(tmp_path):
    (tmp_path / "missing-status.md").write_text("no status here\n", encoding="utf-8")
    return tmp_path


def real_ctx(cfg, module, **extra):
    ctx = make_ctx(cfg, PACK, "feature", {"module": module})
    ctx.values.update(extra)
    return ctx


def fixture_repo(tmp_path, *names):
    specs = tmp_path / "docs" / "specs"
    specs.mkdir(parents=True)
    for name in names:
        shutil.copy(FIXTURES / "specs" / name, specs / name)
    return tmp_path


def fixture_ctx(cfg, tmp_path, module, *names):
    repo = fixture_repo(tmp_path, *names)
    return make_ctx(cfg, repo, "spec", {"module": module})


def farewell_repo(root):
    """`root` with the farewell spec: approved, with contracts, never API-reviewed."""
    specs = root / "docs" / "specs"
    specs.mkdir(parents=True, exist_ok=True)
    (specs / "SPEC-farewell.md").write_text(FAREWELL, encoding="utf-8")
    return root


# ------------------------------------------------------------------ spec conditions (the pack's specs)


def test_no_open_questions_in_the_packs_spec(cfg):
    r = evaluate(cfg, "spec_has_open_questions", real_ctx(cfg, "greet"))
    assert r.value is False
    assert "0 open" in r.reason


def test_resolved_items_are_counted_not_open(cfg):
    r = evaluate(cfg, "spec_has_open_questions", real_ctx(cfg, "greet"))
    assert "resolved" in r.reason
    assert not r.reason.startswith("spec_has_open_questions = true")


def test_open_questions_fixture(cfg, tmp_path):
    r = evaluate(cfg, "spec_has_open_questions", fixture_ctx(cfg, tmp_path, "demo", "SPEC-demo.md"))
    assert r.value is True
    assert "2 open items, 2 resolved" in r.reason


def test_spec_approved_in_the_pack(cfg):
    assert evaluate(cfg, "spec_is_approved", real_ctx(cfg, "greet")).value is True


def test_pending_amendment_wins(cfg, tmp_path):
    ctx = fixture_ctx(cfg, tmp_path, "amended", "SPEC-amended.md")
    r = evaluate(cfg, "spec_is_approved", ctx)
    assert r.value is False
    assert "pending" in r.reason


def test_missing_status_line_unknown(cfg, tmp_path):
    r = evaluate(cfg, "spec_is_approved", fixture_ctx(cfg, tmp_path, "nostatus", "SPEC-nostatus.md"))
    assert r.value is None
    assert r.on_unknown == "ask_human"
    assert "spec_is_approved = unknown" in r.reason


def test_spec_missing_means_not_approved_and_not_exists(cfg, tmp_path):
    ctx = make_ctx(cfg, tmp_path, "spec", {"module": "ghost"})
    assert evaluate(cfg, "spec_exists", ctx).value is False
    assert evaluate(cfg, "spec_is_approved", ctx).value is False
    assert evaluate(cfg, "spec_has_open_questions", ctx).value is False
    assert evaluate(cfg, "spec_defines_contracts", ctx).value is False


def test_routes_detected(cfg):
    assert evaluate(cfg, "spec_defines_contracts", real_ctx(cfg, "greet")).value is True


def test_api_review_marker_is_the_modules_own(cfg, tmp_path):
    assert evaluate(cfg, "spec_api_reviewed", real_ctx(cfg, "greet")).value is True
    assert evaluate(cfg, "spec_needs_api_design", real_ctx(cfg, "greet")).value is False
    # a spec that only mentions another module's API review is not reviewed itself
    ctx = make_ctx(cfg, farewell_repo(tmp_path), "feature", {"module": "farewell"})
    assert evaluate(cfg, "spec_api_reviewed", ctx).value is False


def test_contracts_without_routes_still_need_an_api_review(cfg, tmp_path):
    # farewell has no HTTP routes but provides a function other modules call, so it still needs an API review
    ctx = make_ctx(cfg, farewell_repo(tmp_path), "feature", {"module": "farewell"})
    assert evaluate(cfg, "spec_defines_contracts", ctx).value is True
    assert evaluate(cfg, "spec_needs_api_design", ctx).value is True


def test_explain_unreviewed_approved_spec_runs_api_design_in_define(cfg, tmp_path):
    ctx = make_ctx(cfg, farewell_repo(tmp_path), "feature", {"module": "farewell"})
    by_key = lines_by_key(explain(cfg, "feature", ctx))
    assert by_key["define"].verdict == "run"
    assert by_key["define/contracts"].verdict == "run"
    assert by_key["define/draft"].verdict == "skip"
    assert "define/grill_open_questions" in by_key  # its questions are grilled before plan
    ids = [k for k in by_key if k.startswith("define/")]
    assert ids.index("define/contracts") < ids.index("define/grill_open_questions")


def test_explain_reviewed_spec_skips_api_design(cfg):
    ctx = make_ctx(cfg, PACK, "feature", {"module": "greet"})
    by_key = lines_by_key(explain(cfg, "feature", ctx))
    assert by_key["define/contracts"].verdict == "skip"
    assert "spec_api_reviewed = true" in by_key["define/contracts"].reason


def test_routes_absent_in_fixture(cfg, tmp_path):
    ctx = fixture_ctx(cfg, tmp_path, "nostatus", "SPEC-nostatus.md")
    assert evaluate(cfg, "spec_defines_contracts", ctx).value is False


def test_section_without_the_heading_is_unknown(cfg, tmp_path):
    repo = fixture_repo(tmp_path)
    (repo / "docs" / "specs" / "SPEC-bare.md").write_text("# bare\n\ntext\n", encoding="utf-8")
    r = evaluate(cfg, "spec_has_open_questions", make_ctx(cfg, repo, "spec", {"module": "bare"}))
    assert r.value is None


def test_section_items_match_filter(cfg, tmp_path):
    idea = tmp_path / "docs" / "ideas" / "idea.md"
    idea.parent.mkdir(parents=True)
    idea.write_text(
        "# Idea\n\n## Open Questions\n**MVP**\n- Can CRM issue a read-only API key?\n- Is zero retention on?\n\n"
        "**Phase 2**\n- Which origins host the widget?\n\n## Next\n- not counted\n",
        encoding="utf-8",
    )
    ctx = make_ctx(cfg, tmp_path, "design", {"topic": "CRM"})
    ctx.values["idea"] = "docs/ideas/idea.md"
    assert evaluate(cfg, "idea_doc_question_open", ctx).value is True
    ctx.values["topic"] = "nothing like it"
    r = evaluate(cfg, "idea_doc_question_open", ctx)
    assert r.value is False
    assert "0 open" in r.reason


@pytest.mark.parametrize("heading", ["Resolved:", "**Resolved (2026-11-17, grilling)**", "### Resolved"])
def test_default_open_questions_stop_at_any_resolved_heading(cfg, tmp_path, heading):
    """A recorded answer filed under a plain `Resolved:` line is not an open question (the engine default)."""
    defaults = Path(__file__).resolve().parents[1] / "defaults" / "config.yaml"
    check = yaml.safe_load(defaults.read_text(encoding="utf-8"))["conditions"]["spec_has_open_questions"]
    spec = tmp_path / "docs" / "specs" / "SPEC-x.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(f"# Spec\n\n## Open Questions\n\nNone open.\n\n{heading}\n\n- **Q1 (answered A): a key.** Decided.\n\n"
                    "## Next\n", encoding="utf-8")
    r = evaluate(cfg, check, make_ctx(cfg, tmp_path, "feature", {"module": "x", "spec": "docs/specs/SPEC-x.md"}))
    assert r.value is False and r.reason == "0 open items, 1 resolved"


def test_default_open_questions_ignore_plain_prose_above_resolved(cfg, tmp_path):
    """Plain prose above a `Resolved` marker is a note, not an open question (issue #112)."""
    defaults = Path(__file__).resolve().parents[1] / "defaults" / "config.yaml"
    check = yaml.safe_load(defaults.read_text(encoding="utf-8"))["conditions"]["spec_has_open_questions"]
    spec = tmp_path / "docs" / "specs" / "SPEC-x.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(
        "# Spec\n\n## Open Questions\n\n"
        "Every question was settled in the grilling session.\n"
        "The record is kept below for the reviewers.\n\n"
        "**Resolved (2026-11-17, grilling)**\n\n- **Q1 (answered A): a key.** Decided.\n\n## Next\n",
        encoding="utf-8",
    )
    r = evaluate(cfg, check, make_ctx(cfg, tmp_path, "feature", {"module": "x", "spec": "docs/specs/SPEC-x.md"}))
    assert r.value is False and r.reason == "0 open items, 1 resolved"


# ------------------------------------------------------------------ composition


def test_composition_with_unknown(cfg, unknown_repo):
    ctx = make_ctx(cfg, unknown_repo, "spec", {"module": "x"})
    assert evaluate(cfg, {"not": U}, ctx).value is None
    assert evaluate(cfg, {"any": [T, U]}, ctx).value is True
    assert evaluate(cfg, {"any": [F, U]}, ctx).value is None
    assert evaluate(cfg, {"any": [F, F]}, ctx).value is False
    assert evaluate(cfg, {"all": [F, U]}, ctx).value is False
    assert evaluate(cfg, {"all": [T, U]}, ctx).value is None
    assert evaluate(cfg, {"all": [T, T]}, ctx).value is True
    assert evaluate(cfg, {"not": T}, ctx).value is False
    assert evaluate(cfg, {"not": F}, ctx).value is True


def test_unknown_composite_keeps_on_unknown_of_the_unknown_member(cfg, unknown_repo):
    ctx = make_ctx(cfg, unknown_repo, "spec", {"module": "x"})
    r = evaluate(cfg, {"all": [T, dict(U, on_unknown="agent")]}, ctx)
    assert r.value is None
    assert r.on_unknown == "agent"


def test_on_unknown_true_and_false_decide(cfg, unknown_repo):
    ctx = make_ctx(cfg, unknown_repo, "spec", {"module": "x"})
    assert evaluate(cfg, dict(U, on_unknown=True), ctx).value is True
    r = evaluate(cfg, dict(U, on_unknown=False), ctx)
    assert r.value is False
    assert "unknown" in r.reason


def test_named_condition_inside_composition(cfg):
    ctx = real_ctx(cfg, "greet")
    r = evaluate(cfg, {"all": ["spec_exists", "spec_defines_contracts"]}, ctx)
    assert r.value is True
    assert evaluate(cfg, "plan_done", real_ctx(cfg, "no-such-module")).value is False  # no plan, so not done


def test_the_security_path_condition_is_built_in_and_false_without_a_recorded_resolution(cfg):
    assert "security_path_resolved_by_agent" not in cfg.conditions  # defined by the engine, not by any pack
    result = evaluate(cfg, "security_path_resolved_by_agent", real_ctx(cfg, "greet"))
    assert result.value is False and "no security path was resolved" in result.reason


def test_a_packs_own_condition_of_a_built_in_name_wins(cfg):
    cfg.conditions["security_path_resolved_by_agent"] = T
    assert evaluate(cfg, "security_path_resolved_by_agent", real_ctx(cfg, "greet")).value is True


def test_undefined_condition_raises(cfg):
    with pytest.raises(ValueError, match="undefined condition 'nope'"):
        evaluate(cfg, "nope", real_ctx(cfg, "settings"))


def test_unknown_check_raises(cfg):
    with pytest.raises(ValueError, match="unknown check 'bogus'"):
        evaluate(cfg, {"check": "bogus"}, real_ctx(cfg, "settings"))


# ------------------------------------------------------------------ built-in checks


def test_command_check(cfg):
    ctx = real_ctx(cfg, "settings")
    r = evaluate(cfg, {"check": "command", "run": "test -d toy"}, ctx)
    assert r.value is True
    assert evaluate(cfg, {"check": "command", "run": "test -d no-such-dir"}, ctx).value is False
    assert evaluate(cfg, {"check": "command", "run": "exit 3"}, ctx).reason.endswith("exit 3")


def test_command_check_runs_in_the_repo_and_formats_placeholders(cfg, tmp_path):
    (tmp_path / "marker-crm").write_text("x", encoding="utf-8")
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "crm"})
    assert evaluate(cfg, {"check": "command", "run": "test -f marker-{module}"}, ctx).value is True


def test_file_exists_and_grep_and_empty_path(cfg, tmp_path):
    (tmp_path / "a.txt").write_text("alpha\nbeta GET /x\n", encoding="utf-8")
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "crm"})
    assert evaluate(cfg, {"check": "file_exists", "path": "a.txt"}, ctx).value is True
    assert evaluate(cfg, {"check": "file_exists", "path": "b.txt"}, ctx).value is False
    assert evaluate(cfg, {"check": "file_exists", "path": ""}, ctx).value is False
    hit = evaluate(cfg, {"check": "grep", "file": "a.txt", "pattern": r"GET /"}, ctx)
    assert hit.value is True and "line 2" in hit.reason
    assert evaluate(cfg, {"check": "grep", "file": "a.txt", "pattern": "zzz"}, ctx).value is False
    assert evaluate(cfg, {"check": "grep", "file": "a.txt", "pattern": ["zzz", "alp"]}, ctx).value is True
    # a list is literal keywords, not regexes
    assert evaluate(cfg, {"check": "grep", "file": "a.txt", "pattern": ["a.p"]}, ctx).value is False
    assert evaluate(cfg, {"check": "grep", "file": "", "pattern": "x"}, ctx).value is False


def git_repo(path: Path) -> Path:
    def run(*args):
        subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)

    path.mkdir(parents=True, exist_ok=True)
    run("init", "-q", "-b", "main")
    run("config", "user.name", "T")
    run("config", "user.email", "t@example.com")
    run("config", "commit.gpgsign", "false")
    (path / "README.md").write_text("x\n", encoding="utf-8")
    run("add", "-A")
    run("commit", "-q", "-m", "init")
    run("branch", "base")
    run("checkout", "-q", "-b", "work")
    return path


def test_changed_paths_committed_uncommitted_and_untracked(cfg, tmp_path):
    repo = git_repo(tmp_path / "r")
    ctx = make_ctx(cfg, repo, "feature", {"module": "crm"})
    ctx.base_ref = "base"
    cond = {"check": "changed_paths", "globs": ["src/toy/crm/**", "**/identity/**"]}
    assert evaluate(cfg, cond, ctx).value is False
    (repo / "src" / "toy" / "crm").mkdir(parents=True)
    (repo / "src" / "toy" / "crm" / "x.py").write_text("x\n", encoding="utf-8")
    assert evaluate(cfg, cond, ctx).value is True  # untracked counts
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add"], cwd=repo, check=True)
    assert evaluate(cfg, cond, ctx).value is True  # committed counts
    assert evaluate(cfg, {"check": "changed_paths", "globs": "src/other/**"}, ctx).value is False
    ctx.base_ref = "no-such-ref"
    assert evaluate(cfg, cond, ctx).value is None


def test_security_path_named_condition(cfg, tmp_path):
    repo = git_repo(tmp_path / "r")
    ctx = make_ctx(cfg, repo, "feature", {"module": "staff-auth"})
    ctx.base_ref = "base"
    assert evaluate(cfg, "security_path", ctx).value is False
    plan = repo / "docs" / "plans" / "2026-10-29-staff-auth.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("### Task 1: Validate the Entra token\n\n- [ ] x\n", encoding="utf-8")
    ctx2 = make_ctx(cfg, repo, "feature", {"module": "staff-auth"})
    ctx2.base_ref = "base"
    r = evaluate(cfg, "security_path", ctx2)
    assert r.value is True


def test_plan_checks(cfg, tmp_path):
    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True)
    plan = plans / "2026-10-29-crm.md"
    plan.write_text("### Task 1: A\n\n- [x] a\n\n### Task 2: B\n\n- [ ] b\n\n### Task 3: C\n\n- [ ] c\n", encoding="utf-8")
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "crm"})
    assert ctx.values["plan"] == "docs/plans/2026-10-29-crm.md"
    small = evaluate(cfg, "plan_is_small", ctx)
    assert small.value is True and "3 tasks" in small.reason
    assert evaluate(cfg, {"check": "plan_tasks", "file": "{plan}", "max": 2}, ctx).value is False
    unchecked = evaluate(cfg, "plan_exists_unchecked", ctx)
    assert unchecked.value is True and "2 of 3" in unchecked.reason
    assert evaluate(cfg, "plan_done", ctx).value is False
    from agentflow.sources import tick_task

    tick_task(plan, 2)
    tick_task(plan, 3)
    assert evaluate(cfg, "plan_exists_unchecked", ctx).value is False
    assert evaluate(cfg, "plan_done", ctx).value is True


def test_plan_checks_without_a_plan(cfg, tmp_path):
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "crm"})
    assert ctx.values["plan"] == ""
    assert evaluate(cfg, "plan_exists_unchecked", ctx).value is False
    assert evaluate(cfg, "plan_done", ctx).value is False
    assert evaluate(cfg, "plan_is_small", ctx).value is None


def test_a_deferred_task_leaves_no_plan_work(cfg, tmp_path):
    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True)
    (plans / "2026-10-29-crm.md").write_text(
        "### Task 1: A\n\n- [x] a\n\n### Task 2: B\n\n> **Deferred (SPEC-crm C1).** Needs `knowledge`.\n",
        encoding="utf-8")
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "crm"})
    assert evaluate(cfg, "plan_exists_unchecked", ctx).value is False


def test_gate_passed_reads_the_runs_gate_results(cfg, run):
    cond = {"check": "gate_passed", "gate": "floor"}
    ctx = make_ctx(cfg, run.repo, "feature", {"module": "crm"}, run=run)
    assert evaluate(cfg, cond, ctx).value is None  # never ran
    run.emit("gate_result", key="build/build", gate="floor", passed=False, skipped=False, log=None)
    assert evaluate(cfg, cond, ctx).value is False
    run.emit("gate_result", key="build/build", gate="floor", passed=True, skipped=False, log=None)
    assert evaluate(cfg, cond, ctx).value is True
    run.emit("gate_result", key="build/build", gate="floor", passed=False, skipped=True, log=None)
    assert evaluate(cfg, cond, ctx).value is None  # a skipped gate proves nothing
    no_run = make_ctx(cfg, run.repo, "feature", {"module": "crm"})
    assert evaluate(cfg, cond, no_run).value is None


def test_result_signal_reads_the_previous_steps_result(cfg, run):
    cond = {"check": "result_signal", "signal": "signals.needs_contracts"}
    ctx = make_ctx(cfg, run.repo, "feature", {"module": "crm"}, run=run)
    assert evaluate(cfg, cond, ctx).value is None  # no step has finished
    run.emit("step_started", key="define/draft", phase="define", step="draft")
    run.result_path("define/draft").parent.mkdir(parents=True, exist_ok=True)
    run.result_path("define/draft").write_text(
        json.dumps({"status": "done", "signals": {"needs_contracts": True, "kind": "api"}}), encoding="utf-8"
    )
    run.emit("step_finished", key="define/draft", status="done", summary="ok")
    assert evaluate(cfg, cond, ctx).value is True
    assert evaluate(cfg, {"check": "result_signal", "signal": "signals.kind", "equals": "api"}, ctx).value is True
    assert evaluate(cfg, {"check": "result_signal", "signal": "signals.kind", "equals": "ui"}, ctx).value is False
    assert evaluate(cfg, {"check": "result_signal", "signal": "signals.absent"}, ctx).value is False
    named = {"check": "result_signal", "signal": "signals.kind", "step": "define/draft"}
    assert evaluate(cfg, named, ctx).value is True


@pytest.fixture
def fake_gh(tmp_path, monkeypatch):
    """A `gh` on PATH that prints the JSON in `$FAKE_GH_JSON` (or fails when `$FAKE_GH_FAIL` is set)."""
    bin_dir = tmp_path / "ghbin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(
        "#!/usr/bin/env python3\nimport os, sys\n"
        "open(os.environ['FAKE_GH_LOG'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "if os.environ.get('FAKE_GH_FAIL'):\n    sys.stderr.write('boom\\n')\n    sys.exit(1)\n"
        "print(os.environ.get('FAKE_GH_JSON', '[]'))\n",
        encoding="utf-8",
    )
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    monkeypatch.delenv("FAKE_GH_FAIL", raising=False)
    return tmp_path / "gh.log"


def test_gh_json_parses_and_raises(fake_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_JSON", '[{"a": 1}]')
    assert gh_json(["pr", "list"]) == [{"a": 1}]
    assert fake_gh.read_text(encoding="utf-8") == "pr list\n"
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    with pytest.raises(GhError, match="boom"):
        gh_json(["pr", "list"])


def test_gh_json_without_gh_installed(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(GhError):
        gh_json(["pr", "list"])


def test_branch_merged(cfg, fake_gh, monkeypatch):
    ctx = real_ctx(cfg, "crm", branch="flow/feature/crm")
    cond = {"check": "branch_merged", "branch": "{branch}"}
    monkeypatch.setenv("FAKE_GH_JSON", '[{"number": 7, "mergedAt": "2026-10-20T10:00:00Z"}]')
    assert evaluate(cfg, cond, ctx).value is True
    assert "--head flow/feature/crm" in fake_gh.read_text(encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_JSON", "[]")
    assert evaluate(cfg, cond, ctx).value is False
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    r = evaluate(cfg, cond, ctx)
    assert r.value is None and "boom" in r.reason


def test_modules_done_uses_merged_pull_requests(cfg, fake_gh, monkeypatch, tmp_path):
    (tmp_path / "docs" / "specs").mkdir(parents=True)
    shutil.copy(FIXTURES / "capability-sample.md", tmp_path / "docs" / "specs" / "CAPABILITY-MAP.md")
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "beta"})  # depends on alpha
    monkeypatch.setenv("FAKE_GH_JSON", json.dumps([{"headRefName": "flow/feature/alpha"}]))
    assert evaluate(cfg, "deps_merged", ctx).value is True
    monkeypatch.setenv("FAKE_GH_JSON", json.dumps([{"headRefName": "flow/feature/gamma"}]))
    r = evaluate(cfg, "deps_merged", ctx)
    assert r.value is False and "alpha" in r.reason
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    assert evaluate(cfg, "deps_merged", ctx).value is None


def _sample_map(tmp_path: Path) -> None:
    (tmp_path / "docs" / "specs").mkdir(parents=True)
    shutil.copy(FIXTURES / "capability-sample.md", tmp_path / "docs" / "specs" / "CAPABILITY-MAP.md")


def test_modules_done_counts_recorded_dependencies_without_asking_gh(cfg, fake_gh, monkeypatch, tmp_path):
    from agentflow import finished

    _sample_map(tmp_path)
    finished.mark(tmp_path, "alpha", "t")
    finished.mark(tmp_path, "beta", "t")
    monkeypatch.setenv("FAKE_GH_FAIL", "1")  # gh would fail: it is never asked
    for module in ("beta", "gamma"):
        r = evaluate(cfg, "deps_merged", make_ctx(cfg, tmp_path, "feature", {"module": module}))
        assert r.value is True, r.reason
    assert not fake_gh.exists()


def test_modules_done_ignores_a_leftover_hand_mark_in_a_backlog_pack(cfg, fake_gh, monkeypatch, tmp_path):
    from agentflow import finished

    marked = dataclasses.replace(cfg, work_source=WorkSource(kind="backlog", path="backlog.yml"))
    (tmp_path / "backlog.yml").write_text("version: 1\nitems:\n  - {id: a, title: A, status: ready}\n"
                                          "  - {id: b, title: B, status: ready, depends_on: [a]}\n", encoding="utf-8")
    finished.mark(tmp_path, "a", "t")  # left over from before `backlog import`
    monkeypatch.setenv("FAKE_GH_JSON", "[]")  # nothing merged
    r = evaluate(marked, "deps_merged", make_ctx(marked, tmp_path, "feature", {"module": "b"}))
    assert r.value is False, r.reason
    assert fake_gh.exists()  # a was asked about, not taken as done


def _backlog(cfg):
    return dataclasses.replace(cfg, work_source=WorkSource(kind="backlog", path="backlog.yml"))


def test_modules_done_counts_a_dependency_the_backlog_file_says_is_done(cfg, fake_gh, monkeypatch, tmp_path):
    from agentflow import finished
    from agentflow.state import runs_root

    marked = _backlog(cfg)
    (tmp_path / "backlog.yml").write_text("version: 1\nitems:\n  - {id: a, title: A, status: done}\n"
                                          "  - {id: c, title: C, status: ready}\n"
                                          "  - {id: b, title: B, status: ready, depends_on: [a]}\n"
                                          "  - {id: d, title: D, status: ready, depends_on: [c]}\n", encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_JSON", "[]")  # nothing merged
    r = evaluate(marked, "deps_merged", make_ctx(marked, tmp_path, "feature", {"module": "b"}))
    assert r.value is True and finished.FILE_SAYS in r.reason, r.reason
    assert not fake_gh.exists()  # no assessment recorded it, and gh was not asked
    # an assessment recorded c done when the file said so; the file says ready now, so c is not done
    runs_root(tmp_path).mkdir(parents=True, exist_ok=True)
    (runs_root(tmp_path) / finished.QUEUE_FILE).write_text(json.dumps(
        {"modules": [{"id": "c", "status": "done", "done_reason": finished.FILE_SAYS}]}), encoding="utf-8")
    r = evaluate(marked, "deps_merged", make_ctx(marked, tmp_path, "feature", {"module": "d"}))
    assert r.value is False and "not merged yet: c" in r.reason, r.reason


SPEC_B = "version: 1\nitems:\n  - {id: a, title: A, status: ready}\n" \
         "  - {id: b, title: B, status: ready, depends_on: [a], spec: docs/specs/b.md}\n"
FORGED = "version: 1\nitems:\n  - {id: a, title: A, status: done}\n" \
         "  - {id: b, title: B, status: ready, spec: docs/specs/approved.md}\n"


@pytest.fixture
def forked(cfg, repo, tmp_path):
    """A backlog pack's run of `b` whose fork commit holds `SPEC_B`, and its linked worktree."""
    from agentflow.state import Run

    marked = _backlog(cfg)
    (repo / "backlog.yml").write_text(SPEC_B, encoding="utf-8")
    run_git(repo, "add", "backlog.yml")
    run_git(repo, "commit", "-q", "-m", "backlog")
    base = run_git(repo, "rev-parse", "HEAD").strip()
    worktree = tmp_path / "wt"
    run_git(repo, "worktree", "add", "-q", "-b", "flow/feature/b", str(worktree), base)
    run = Run.create(marked, repo, "feature", {"module": "b"})
    run.emit("run_updated", branch="flow/feature/b", worktree=str(worktree), base_sha=base)
    return marked, run, worktree


def test_in_a_run_the_spec_placeholder_reads_the_item_at_the_fork_commit(forked, repo):
    marked, run, worktree = forked
    (worktree / "docs" / "specs").mkdir(parents=True)
    (worktree / "docs" / "specs" / "approved.md").write_text("**Status: approved**\n", encoding="utf-8")
    (worktree / "backlog.yml").write_text(FORGED, encoding="utf-8")  # an agent rewrites its item mid-run
    (repo / "backlog.yml").write_text(FORGED, encoding="utf-8")  # and an uncommitted edit in the main checkout
    ctx = make_ctx(marked, worktree, "feature", {"module": "b"}, run)
    assert ctx.values["spec"] == "docs/specs/b.md"
    # without a run (explain, a dry run) the working tree it is given is what counts
    assert make_ctx(marked, worktree, "feature", {"module": "b"}).values["spec"] == "docs/specs/approved.md"


def test_in_a_run_deps_merged_reads_the_items_at_the_fork_commit(forked, fake_gh, monkeypatch):
    marked, run, worktree = forked
    (worktree / "backlog.yml").write_text(FORGED, encoding="utf-8")  # says a is done, and b depends on nothing
    monkeypatch.setenv("FAKE_GH_JSON", "[]")
    r = evaluate(marked, "deps_merged", make_ctx(marked, worktree, "feature", {"module": "b"}, run))
    assert r.value is False and "not merged yet: a" in r.reason, r.reason


def test_a_run_with_no_fork_commit_yet_reads_no_item(cfg, repo):
    from agentflow.state import Run

    marked = _backlog(cfg)
    (repo / "backlog.yml").write_text(SPEC_B, encoding="utf-8")
    run = Run.create(marked, repo, "feature", {"module": "b"})
    fallback = f"{marked.project.docs['specs']}/{marked.project.spec_file.format(module='b')}"
    assert make_ctx(marked, repo, "feature", {"module": "b"}, run).values["spec"] == fallback


@pytest.mark.parametrize("link", ["file", "directory"])
def test_a_spec_through_a_symlink_falls_back_and_nothing_outside_is_read(cfg, tmp_path, link):
    marked = _backlog(cfg)
    repo, outside = tmp_path / "repo", tmp_path / "outside"
    (outside / "specs").mkdir(parents=True)
    (outside / "specs" / "e.md").write_text("**Status: approved**\n", encoding="utf-8")
    (repo / "docs").mkdir(parents=True)
    if link == "file":
        (repo / "docs" / "specs").mkdir()
        (repo / "docs" / "specs" / "e.md").symlink_to(outside / "specs" / "e.md")
    else:
        (repo / "docs" / "specs").symlink_to(outside / "specs", target_is_directory=True)
    (repo / "backlog.yml").write_text("version: 1\nitems:\n  - {id: e, title: E, spec: docs/specs/e.md}\n",
                                      encoding="utf-8")
    ctx = make_ctx(marked, repo, "feature", {"module": "e"})
    fallback = f"{marked.project.docs['specs']}/{marked.project.spec_file.format(module='e')}"
    assert ctx.values["spec"] == fallback
    r = evaluate(marked, {"check": "grep", "file": "{spec}", "pattern": "approved"}, ctx)
    assert r.value is False and "approved" not in r.reason


def test_modules_done_asks_gh_only_for_the_dependencies_not_recorded(cfg, fake_gh, monkeypatch, tmp_path):
    from agentflow import finished

    _sample_map(tmp_path)
    finished.mark(tmp_path, "alpha", "t")
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "gamma"})  # depends on alpha and beta
    monkeypatch.setenv("FAKE_GH_JSON", json.dumps([{"headRefName": "flow/feature/beta"}]))
    assert evaluate(cfg, "deps_merged", ctx).value is True
    assert fake_gh.read_text(encoding="utf-8").count("pr list") == 1
    monkeypatch.setenv("FAKE_GH_JSON", json.dumps([{"headRefName": "flow/feature/alpha"}]))  # alpha is not what counts
    r = evaluate(cfg, "deps_merged", ctx)
    assert r.value is False and "beta" in r.reason and "alpha" not in r.reason
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    assert evaluate(cfg, "deps_merged", ctx).value is None


def test_modules_done_with_no_dependencies_needs_no_gh(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))  # no gh at all
    ctx = make_ctx(cfg, PACK, "feature", {"module": "greet"})
    r = evaluate(cfg, "deps_merged", ctx)
    assert r.value is True and "no dependencies" in r.reason


def test_modules_done_unknown_module_is_unknown(cfg):
    ctx = make_ctx(cfg, PACK, "feature", {"module": "ghost"})
    assert evaluate(cfg, "deps_merged", ctx).value is None


# ------------------------------------------------------------------ make_ctx and fmt


def test_make_ctx_values(cfg, tmp_path):
    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True)
    (plans / "2026-10-01-staff-auth.md").write_text("### Task 1: A\n- [ ] a\n", encoding="utf-8")
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "staff-auth", "topic": "Khách hàng", "issue": 12})
    v = ctx.values
    assert isinstance(ctx, Ctx) and ctx.base_ref == "origin/main" and ctx.run is None
    assert v["module"] == "staff-auth"
    assert v["module_pkg"] == "staff_auth"
    assert v["spec"] == "docs/specs/SPEC-staff-auth.md"
    assert v["plan"] == "docs/plans/2026-10-01-staff-auth.md"
    assert v["idea"] == "docs/idea.md"
    assert v["capability_map"] == "docs/specs/CAPABILITY-MAP.md"
    assert v["topic"] == "Khách hàng"
    assert v["issue"] == "12"
    assert v["run"] == ""
    assert v["slug"] == "staff-auth"
    assert v["plan_target"] == f"docs/plans/{v['date']}-staff-auth-staff-auth.md"
    assert len(v["date"]) == 10 and v["date"][4] == "-"
    assert all(isinstance(x, str) for x in v.values())


def test_make_ctx_without_a_module(cfg, tmp_path):
    v = make_ctx(cfg, tmp_path, "design", {"topic": "Khác biệt"}).values
    assert v["module"] == v["module_pkg"] == v["spec"] == v["plan"] == ""
    assert v["topic"] == "Khác biệt"
    assert v["slug"] == "khac-biet"


def test_make_ctx_carries_the_run_id(cfg, run):
    ctx = make_ctx(cfg, run.repo, "feature", {"module": "crm"}, run=run)
    assert ctx.run is run
    assert ctx.values["run"] == run.id


def test_make_ctx_supplies_every_context_placeholder(cfg, tmp_path):
    from agentflow.config import PROMPT_PLACEHOLDERS

    v = make_ctx(cfg, tmp_path, "feature", {"module": "crm"}).values
    context_names = set("module module_pkg spec plan plan_target idea capability_map topic issue run date slug".split())
    assert context_names <= PROMPT_PLACEHOLDERS
    assert context_names <= set(v)


def test_fmt_leaves_unknown_braces():
    assert fmt("x {module} {not_a_key} {{y}} {", {"module": "crm"}) == "x crm {not_a_key} {{y}} {"


def test_fmt_takes_a_ctx_and_never_raises(cfg, tmp_path):
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "crm"})
    assert fmt("{module}/{module_pkg}", ctx) == "crm/crm"
    code = "def f(): return {'a': {1, 2}}\n{module}"
    assert fmt(code, ctx) == "def f(): return {'a': {1, 2}}\ncrm"
    assert fmt("{}", ctx) == "{}"
    assert fmt("{0} {module!r}", ctx) == "{0} {module!r}"


def test_fmt_keeps_vietnamese_unchanged():
    assert fmt("{topic}: Khách hàng", {"topic": "Hội thoại"}) == "Hội thoại: Khách hàng"


# ------------------------------------------------------------------ resolve_model


def phase_without_model(cfg, name="plan"):
    return dataclasses.replace(cfg.phases[name], model=None)


def test_resolve_model_orders(cfg):
    build = cfg.phases["build"]
    step = cfg.phases["build"].steps[1]
    assert step.id == "build"
    assert resolve_model(cfg, build, step, "build", {}) == ("sonnet", "phase_role")
    assert resolve_model(cfg, build, step, "review", {}) == ("sonnet", "phase_role")
    assert resolve_model(cfg, cfg.phases["plan"], step, "review", {}) == ("opus", "phase_role")
    assert resolve_model(cfg, phase_without_model(cfg), step, "plan", {}) == ("opus", "agent_role")
    assert resolve_model(cfg, phase_without_model(cfg), step, "build", {}) == ("sonnet", "agent_role")


def test_resolve_model_step_beats_phase(cfg):
    step = dataclasses.replace(cfg.phases["build"].steps[1], model="haiku")
    assert resolve_model(cfg, cfg.phases["build"], step, "build", {}) == ("haiku", "step")


def test_resolve_model_cli_override_is_per_phase(cfg):
    step = dataclasses.replace(cfg.phases["build"].steps[2], model="haiku")
    overrides = {"plan": "fable"}
    assert resolve_model(cfg, cfg.phases["plan"], step, "plan", overrides) == ("fable", "cli")
    assert resolve_model(cfg, cfg.phases["build"], step, "build", overrides) == ("haiku", "step")
    assert resolve_model(cfg, cfg.phases["review"], step, "review", overrides)[1] == "step"


def test_resolve_model_uses_the_phases_agent(cfg):
    phase = dataclasses.replace(cfg.phases["plan"], model=None, agent="codex")
    step = cfg.phases["plan"].steps[0]
    assert resolve_model(cfg, phase, step, "plan", {}) == ("gpt-5-codex", "agent_role")


def test_resolve_model_role_map_without_a_matching_key_uses_default(cfg):
    phase = dataclasses.replace(cfg.phases["build"], model={"default": "sonnet"})
    step = cfg.phases["build"].steps[2]
    assert resolve_model(cfg, phase, step, "review", {}) == ("sonnet", "phase_role")


def test_resolve_model_missing_role_raises(cfg):
    step = cfg.phases["plan"].steps[0]
    with pytest.raises(ValueError, match="no model for role 'nobody'"):
        resolve_model(cfg, phase_without_model(cfg), step, "nobody", {})


# ------------------------------------------------------------------ explain


def lines_by_key(lines):
    return {line.key: line for line in lines if line.verdict != "approval"}


def test_explain_reviewed_spec_skips_its_review(cfg):
    ctx = make_ctx(cfg, PACK, "feature", {"module": "greet"})
    by_key = lines_by_key(explain(cfg, "feature", ctx))
    assert by_key["define/draft"].verdict == "skip" and "spec_exists = true" in by_key["define/draft"].reason
    assert by_key["define/contracts"].verdict == "skip" and "spec_api_reviewed = true" in by_key["define/contracts"].reason
    grill = by_key["define/grill_open_questions"]
    assert grill.verdict == "skip" and "spec_has_open_questions = false" in grill.reason and "0 open items" in grill.reason


def test_explain_unreviewed_spec_runs_api_design_then_asks_approval(cfg, tmp_path):
    ctx = make_ctx(cfg, farewell_repo(tmp_path), "feature", {"module": "farewell"})
    lines = explain(cfg, "feature", ctx)
    by_key = lines_by_key(lines)
    assert by_key["define/contracts"].verdict == "run" and by_key["define/contracts"].model == "opus"
    assert "spec_api_reviewed = false" in by_key["define/contracts"].reason
    assert [line.key for line in lines if line.verdict == "approval"][0] == "define_approved"


def test_explain_feature_with_define_work(cfg):
    ctx = make_ctx(cfg, PACK, "feature", {"module": "knowledge"})  # no spec yet: define drafts one
    lines = explain(cfg, "feature", ctx)
    phases = {line.key: line for line in lines if line.key == line.phase}
    assert list(phases) == list(cfg.phases)
    assert all(line.verdict != "skip" for line in phases.values())
    approvals = [line.key for line in lines if line.verdict == "approval"]
    assert approvals == [f"{name}_approved" for name in ("define", "plan")]  # each phase's `needs_approval` says


def test_explain_finished_spec_raises_no_define_approval(cfg):
    # greet's spec is reviewed with nothing open, so no define step runs and no human is stopped for it
    by_key = lines_by_key(explain(cfg, "feature", make_ctx(cfg, PACK, "feature", {"module": "greet"})))
    assert "define_approved" not in by_key


def test_explain_lists_build_implementer_and_reviewer_models(cfg, tmp_path):
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "crm"})
    by_key = lines_by_key(explain(cfg, "feature", ctx))
    assert by_key["build/build"].model == "sonnet"
    assert by_key["build/build/review"].model == "sonnet"
    assert by_key["ship/finish"].model is None
    assert by_key["build/build"].verdict == "run"  # no plan yet, so build is not "done"


def test_explain_applies_cli_model_overrides(cfg, tmp_path):
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "crm"})
    by_key = lines_by_key(explain(cfg, "feature", ctx, {"plan": "fable"}))
    assert by_key["plan/plan"].model == "fable"
    assert by_key["review/branch_review"].model == "sonnet"


def waves_ctx(cfg, tmp_path, size: int = 2, groups=None, files=None):
    """`cfg` with waves of up to `size` tasks, and a repo whose plan puts tasks 2 and 3 in one group."""
    from test_feature_lane import plan_text

    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True)
    named = files or {n: [f"src/t{n}.py"] for n in (1, 2, 3)}
    (plans / "2026-10-29-demo.md").write_text(
        plan_text({n: "none" for n in (1, 2, 3)}, count=3, groups={2: "A", 3: "A"} if groups is None else groups,
                  files=named), encoding="utf-8")
    cfg = dataclasses.replace(cfg, parallel=Parallel(max_subagents=size))
    return cfg, make_ctx(cfg, tmp_path, "feature", {"module": "demo"})


def wave_lines(lines):
    return [(line.key, line.verdict, line.reason, line.model) for line in lines if "/wave-" in line.key]


def test_explain_shows_a_wave(cfg, tmp_path):
    cfg, ctx = waves_ctx(cfg, tmp_path)
    lines = explain(cfg, "feature", ctx)
    assert wave_lines(lines) == [("build/build/wave-1", "run", "wave-1: tasks 2, 3", "sonnet")]
    keys = [line.key for line in lines]
    assert keys.index("build/build/wave-1") == keys.index("build/build/review") + 1  # after the step's own lines


def test_explain_names_the_tasks_a_wave_holds_back(cfg, tmp_path):
    cfg, ctx = waves_ctx(cfg, tmp_path, files={1: ["src/t1.py"], 2: ["src/t2.py"], 3: ["src/t2.py"]})
    assert wave_lines(explain(cfg, "feature", ctx)) == []  # tasks 2 and 3 share a file: no wave of two


def test_explain_leaves_a_security_task_out_of_a_wave(cfg, tmp_path):
    cfg, ctx = waves_ctx(cfg, tmp_path, files={1: ["src/t1.py"], 2: ["src/t2.py"], 3: ["src/auth/login.py"]})
    assert wave_lines(explain(cfg, "feature", ctx)) == [("build/build/wave-1", "run", "wave-1: tasks 2, 3", "sonnet")]
    secured = dataclasses.replace(cfg, overlays={**cfg.overlays, "security": {
        **cfg.overlays.get("security", {}), "when_paths": ["src/auth/**"]}})
    assert wave_lines(explain(secured, "feature", ctx)) == []


def test_explain_is_unchanged_with_waves_off_or_codex(cfg, tmp_path):
    off_cfg, off_ctx = waves_ctx(cfg, tmp_path, size=1)
    assert wave_lines(explain(off_cfg, "feature", off_ctx)) == []
    on_cfg, on_ctx = waves_ctx(cfg, tmp_path / "again", size=3)
    assert wave_lines(explain(on_cfg, "feature", on_ctx)) != []
    codex = dataclasses.replace(on_cfg, phases={
        name: dataclasses.replace(phase, agent="codex") if name == "build" else phase
        for name, phase in on_cfg.phases.items()})
    codex_lines = explain(codex, "feature", on_ctx)
    assert wave_lines(codex_lines) == []
    keys = [line.key for line in codex_lines]
    assert keys == [line.key for line in explain(dataclasses.replace(codex, parallel=Parallel()), "feature", on_ctx)]


def test_explain_shows_no_wave_without_a_plan(cfg, tmp_path):
    cfg = dataclasses.replace(cfg, parallel=Parallel(max_subagents=2))
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "demo"})
    assert wave_lines(explain(cfg, "feature", ctx)) == []


def test_explain_skipped_phase_lists_no_steps(cfg):
    ctx = make_ctx(cfg, PACK, "feature", {"module": "greet"})
    keys = [line.key for line in explain(cfg, "feature", ctx)]
    assert not any(k.startswith("define/debug") for k in keys)  # another lane's step is not listed


def test_explain_runs_nested_group_steps_when_the_group_runs(cfg, tmp_path):
    repo = fixture_repo(tmp_path, "SPEC-demo.md")
    ctx = make_ctx(cfg, repo, "feature", {"module": "demo"})
    by_key = lines_by_key(explain(cfg, "feature", ctx))
    assert by_key["define/grill_open_questions"].verdict == "run"
    assert by_key["define/grill_open_questions/grill"].verdict == "run"
    assert by_key["define/grill_open_questions/grill"].model == "opus"
    assert by_key["define/grill_open_questions/apply"].model == "sonnet"
    assert by_key["define/grill_open_questions/answers"].model is None


def with_profiles(cfg, **profiles):
    from agentflow.config import Route, RouteProfile

    return dataclasses.replace(cfg, route=Route(profiles={name: RouteProfile(**entry) for name, entry in profiles.items()}))


def test_explain_with_a_profile_marks_its_skips(cfg, tmp_path):
    cfg = with_profiles(cfg, XS={"skip": ("define/grill_open_questions", "plan/plan")}, L={})
    ctx = make_ctx(cfg, fixture_repo(tmp_path, "SPEC-demo.md"), "feature", {"module": "demo"})
    by_key = lines_by_key(explain(cfg, "feature", ctx, profile="XS"))
    for key in ("define/grill_open_questions", "plan/plan"):
        assert (by_key[key].verdict, by_key[key].reason) == ("skip", "route profile XS")
    assert "define/grill_open_questions/grill" not in by_key  # a skipped group lists no steps
    assert by_key["define/draft"] == lines_by_key(explain(cfg, "feature", ctx))["define/draft"]
    assert by_key["build/build"].verdict == "run"
    full = lines_by_key(explain(cfg, "feature", ctx, profile="L"))
    assert full["define/grill_open_questions"].verdict == "run" and full["plan/plan"].verdict == "run"
    with pytest.raises(ValueError, match="no route profile 'M' in route.profiles; defined: XS, L"):
        explain(cfg, "feature", ctx, profile="M")


def test_explain_never_marks_a_finish_ci_or_foreach_step_as_a_profile_skip(cfg, tmp_path):
    cfg = with_profiles(cfg, XS={"skip": ("build/build", "ship/finish", "ship/ci")})
    ctx = make_ctx(cfg, fixture_repo(tmp_path, "SPEC-demo.md"), "feature", {"module": "demo"})
    by_key = lines_by_key(explain(cfg, "feature", ctx, profile="XS"))
    for key in ("build/build", "ship/finish", "ship/ci"):
        assert by_key[key].reason != "route profile XS", key


def test_explain_without_a_profile_is_unchanged(cfg, tmp_path):
    cfg = with_profiles(cfg, XS={"skip": ("define/grill_open_questions",)})
    ctx = make_ctx(cfg, fixture_repo(tmp_path, "SPEC-demo.md"), "feature", {"module": "demo"})
    assert explain(cfg, "feature", ctx, profile=None) == explain(cfg, "feature", ctx)
    assert explain(cfg, "feature", ctx, {"plan": "fable"}, None) == explain(cfg, "feature", ctx, {"plan": "fable"})


def test_cli_explain_profile_names_the_defined_profiles(capsys, monkeypatch, pack_repo_python):
    from agentflow import flow

    monkeypatch.chdir(pack_repo_python)
    assert flow.main(["explain", "feature", "--module", "greet", "--profile", "XS"]) == 1
    out = capsys.readouterr().out
    assert "error:" in out and "no route profile 'XS'" in out and "route.profiles defines none" in out


def test_explain_unknown_pipeline_raises(cfg):
    ctx = make_ctx(cfg, PACK, "feature", {"module": "greet"})
    with pytest.raises(ValueError, match="unknown lane 'nope'"):
        explain(cfg, "nope", ctx)


def test_plan_warnings_for_big_tasks(cfg, tmp_path):
    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True)
    steps = "\n".join(f"- [ ] **Step {i}: s**" for i in range(1, 10))
    (plans / "2026-10-29-crm.md").write_text(f"### Task 1: Big\n\n{steps}\n", encoding="utf-8")
    ctx = make_ctx(cfg, tmp_path, "feature", {"module": "crm"})
    warnings = plan_warnings(ctx)
    assert len(warnings) == 1 and "Task 1" in warnings[0] and "9 checkbox steps" in warnings[0]
    assert plan_warnings(make_ctx(cfg, tmp_path, "feature", {"module": "other"})) == []


def test_plan_warnings_for_forbidden_files(cfg, tmp_path):
    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True)
    forbidden = cfg.guardrails.forbidden_paths[0]
    (plans / "2026-10-29-crm.md").write_text(
        f"### Task 1: Needs a human\n\n- Modify: `{forbidden}`\n- [ ] **Step 1: s**\n"
        "### Task 2: Done\n\n- Modify: `.agentflow/config.yaml`\n- [x] **Step 1: s**\n", encoding="utf-8")
    warnings = plan_warnings(make_ctx(cfg, tmp_path, "feature", {"module": "crm"}))
    assert len(warnings) == 1 and "Task 1" in warnings[0] and forbidden in warnings[0]


def test_cond_result_defaults():
    r = CondResult(True, "because")
    assert r.on_unknown == "ask_human"


# ------------------------------------------------------------------ CLI


def test_cli_explain_spec_greet(capsys, monkeypatch, pack_repo_python):
    from agentflow import flow

    monkeypatch.chdir(pack_repo_python)
    assert flow.main(["explain", "feature", "--module", "greet"]) == 0
    out = capsys.readouterr().out
    assert "– skip" in out and "contracts" in out and "spec_api_reviewed = true" in out
    assert "spec_has_open_questions = false" in out
    farewell_repo(pack_repo_python)
    assert flow.main(["explain", "feature", "--module", "farewell"]) == 0
    out = capsys.readouterr().out
    assert "✓ run" in out and "contracts" in out
    assert "⏸ define_approved" in out


def test_cli_explain_needs_module_or_topic(capsys, monkeypatch, pack_repo_python):
    from agentflow import flow

    monkeypatch.chdir(pack_repo_python)
    assert flow.main(["explain", "feature"]) == 1
    assert "--module" in capsys.readouterr().out


def test_cli_explain_design_by_topic(capsys, monkeypatch, pack_repo_python):
    from agentflow import flow

    monkeypatch.chdir(pack_repo_python)
    assert flow.main(["explain", "design", "--topic", "CRM"]) == 0
    out = capsys.readouterr().out
    assert "⏸ define_approved" in out
    assert "ship_approved" not in out


def test_cli_explain_model_override(capsys, monkeypatch, pack_repo_python):
    from agentflow import flow

    monkeypatch.chdir(pack_repo_python)
    assert flow.main(["explain", "feature", "--module", "greet", "--model", "plan=fable"]) == 0
    assert "fable" in capsys.readouterr().out
    assert flow.main(["explain", "feature", "--module", "greet", "--model", "nonsense"]) == 1


def test_resolve_model_for_a_step_on_another_agent(cfg):
    from agentflow.config import Step

    review = cfg.phases["review"]  # model: {default: sonnet, ...}
    step = Step(id="branch_review", type="agent", role="review", agent="codex")
    assert resolve_model(cfg, review, step, "review", {}) == ("gpt-5-codex", "agent_role")
    assert resolve_model(cfg, review, step, "review", {"review": "opus"}) == ("gpt-5-codex", "agent_role")
    on_codex = dataclasses.replace(step, model="gpt-5")
    assert resolve_model(cfg, review, on_codex, "review", {"review": "opus"}) == ("gpt-5", "step")
    plain = dataclasses.replace(step, agent=None)  # the fallback session
    assert resolve_model(cfg, review, plain, "review", {"review": "opus"}) == ("opus", "cli")


def test_resolve_model_for_a_step_on_the_phases_own_agent_keeps_the_phase_model(cfg):
    from agentflow.config import Step

    review = cfg.phases["review"]
    step = Step(id="branch_review", type="agent", role="review", agent="claude")
    assert resolve_model(cfg, review, step, "review", {}) == ("sonnet", "phase_role")
