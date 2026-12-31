"""The `{verification}` text of a review prompt, built by `build_prompt` from a run's real events."""

from __future__ import annotations

import json

import pytest

from agentflow import verification
from agentflow.conditions import make_ctx
from agentflow.config import Step
from agentflow.prompt_build import build_prompt
from conftest import ENGINE
from test_verification import GOOD

NOTE = "Note from the runner, not from verify: this account predates review fix "


def finish_verify(run, signals=GOOD):
    path = run.result_path(verification.VERIFY_KEY)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": "done", "summary": "ok", "signals": signals}), encoding="utf-8")
    run.emit("step_finished", key=verification.VERIFY_KEY, status="done", summary="ok")


def fix(run, sha):
    run.emit("step_committed", key=verification.REVIEW_FIX_KEY, sha=sha, summary="fix")


def prompt_of(flow_repo, run, text="VERIFIED:\n{verification}\nEND\n"):
    (flow_repo.cfg.path.parent / "prompts" / "under_test.md").write_text(text, encoding="utf-8")
    step = Step(id="branch_review", type="agent", skill=None, role="review", prompt="under_test.md", brief=[])
    ctx = make_ctx(flow_repo.cfg, flow_repo.root, "feature", {"module": "crm"}, run)
    return build_prompt(flow_repo.cfg, step, ctx, {}, {}, "first")


def slot(flow_repo, run):
    return prompt_of(flow_repo, run).split("VERIFIED:\n", 1)[1].split("\nEND", 1)[0]


def test_one_review_fix_marks_the_prompt(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    text = slot(flow_repo, run)
    assert verification.stale_sha(run.events.read()) == "a" * 12
    assert text.startswith(f"{NOTE}{'a' * 12}. ")
    assert text.count(f" (before review fix {'a' * 12})") == 2 and "a" * 13 not in text


def test_the_prompt_and_the_pr_show_the_same_mark(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    found, story = verification.read_story(run)
    pr = "\n".join(verification.render_pr(found, story, verification.stale_sha(run.events.read())))
    mark = f" (before review fix {'a' * 12})"
    assert slot(flow_repo, run).count(mark) == pr.count(mark) == 2


def test_two_review_fixes_name_the_last(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    fix(run, "b" * 40)
    text = slot(flow_repo, run)
    assert text.startswith(f"{NOTE}{'b' * 12}. ") and text.count(f"(before review fix {'b' * 12})") == 2
    assert "a" * 12 not in text


def test_verify_finished_again_clears_the_marks(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    assert NOTE in slot(flow_repo, run)
    finish_verify(run)
    assert slot(flow_repo, run) == verification.render_prompt(True, verification.parse(GOOD))


@pytest.mark.parametrize("fix_first", [False, True])
def test_no_later_fix_leaves_the_text_as_it_was(flow_repo, fix_first):
    run = flow_repo.new_run()
    if fix_first:
        fix(run, "a" * 40)
    finish_verify(run)
    assert slot(flow_repo, run) == verification.render_prompt(True, verification.parse(GOOD))


def test_a_fix_with_no_verify_result_is_empty(flow_repo):
    run = flow_repo.new_run()
    fix(run, "a" * 40)
    assert slot(flow_repo, run) == ""
    run.emit("step_finished", key=verification.VERIFY_KEY, status="done", summary="ok")  # finished, but left no file
    fix(run, "b" * 40)
    assert slot(flow_repo, run) == ""


@pytest.mark.parametrize("signals", [{}, {"verification": "x"}])
def test_a_fix_with_a_malformed_story_says_no_evidence(flow_repo, signals):
    run = flow_repo.new_run()
    finish_verify(run, signals)
    fix(run, "a" * 40)
    assert slot(flow_repo, run) == "verify reported no evidence"


def test_a_fix_event_without_a_sha_marks_nothing(flow_repo):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, None)
    assert slot(flow_repo, run) == verification.render_prompt(True, verification.parse(GOOD))


def test_a_template_without_the_slot_does_not_ask_for_the_sha(flow_repo, monkeypatch):
    def refuse(events):
        raise AssertionError("stale_sha was called")

    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    monkeypatch.setattr(verification, "stale_sha", refuse)
    assert "Goal: x." in prompt_of(flow_repo, run, "Goal: x.\n")


@pytest.mark.parametrize("name", ["branch_review.md", "vuln_review.md"])
def test_the_engine_review_prompts_show_the_line_and_the_marks(flow_repo, name):
    run = flow_repo.new_run()
    finish_verify(run)
    fix(run, "a" * 40)
    prompt = prompt_of(flow_repo, run, (ENGINE / "prompts" / name).read_text(encoding="utf-8"))
    assert prompt.count(f"{NOTE}{'a' * 12}. ") == 1
    assert prompt.count(f" (before review fix {'a' * 12})") == 2
