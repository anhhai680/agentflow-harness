"""What the late review's flow tests share: the step entries, the reviewer's acts and `begin` with the entries."""

from __future__ import annotations

from collections.abc import Callable

from agentflow import late_review_lane
from agentflow.pipeline import RunOptions, start
from test_sync import BASE

ROUND_LIMIT = late_review_lane.round_limit
LATE ="ship/finish/late_review-1"
CI_LATE = "ship/ci/ci_late_review-1"
REVIEW_SKILL = "requesting-code-review"  # the fixture pack's review skill
ENTRIES = {"finish": "late_review", "ci": "ci_late_review"}


def late_entries(data: dict) -> None:
    """Both `review:` entries of C1 on the `ship` steps; a config with no `ci` step gets the `finish` one alone."""
    for step in data["phases"]["ship"]["steps"]:
        if step.get("type") in ENTRIES:
            step["review"] = {"id": ENTRIES[step["type"]], "skill": REVIEW_SKILL, "role": "review",
                              "prompt": "late_review.md"}


def spent_rounds(monkeypatch) -> None:
    """Let a test config's `finding_rounds: 0` stand for fix rounds already used up, so its pass goes straight to the
    leftovers with no fix session to script. The engine floors the value to 1; every other value keeps that rule."""
    monkeypatch.setattr(late_review_lane, "round_limit",
                        lambda cfg: 0 if cfg.autonomy.get("finding_rounds") == 0 else ROUND_LIMIT(cfg))


def finding(severity: str, text: str = "one side's change was lost") -> dict:
    return {"severity": severity, "file": "README.md", "line": 1, "text": text}


def verdict(*findings: dict) -> dict:
    """A reviewer's act: the result with `findings`."""
    return {"result": {"status": "done", "summary": "reviewed", "findings": list(findings)}}


def begin_late(flow_repo, patch: dict | None = None, edit: Callable[[dict], None] | None = None,
               autopilot: bool = False):
    """`test_sync.begin` with the late review's entries, then `edit`."""

    def build(data: dict) -> None:
        late_entries(data)
        if edit is not None:
            edit(data)

    flow_repo.configure({**BASE, **(patch or {})}, autopilot=autopilot, edit=build)
    return start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="ship"))
