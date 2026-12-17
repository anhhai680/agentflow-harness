"""Which agent judged the branch, shown where a human decides: the review phase's approval page and `explain`."""

from __future__ import annotations

import sys

from agentflow import flow
from agentflow.pipeline import RunOptions, advance, approval_text, start
from conftest import ENGINE

KEY = "review/branch_review"
LINE = "`review/branch_review`: codex (gpt-5-codex), cross-model"
DONE = {"status": "done", "summary": "reviewed", "findings": []}
BLOCKING = {"severity": "blocking", "file": "src/one.py", "line": 3, "text": "Thiếu kiểm tra quyền"}
PIPE = {"gate_sets": {"build": ["ok"], "verify": ["ok"]}}
CODEX = {"enabled": True, "command": [sys.executable, str(ENGINE / "tests" / "fake_codex.py")], "read_only_roles": ["review"]}


def configure(flow_repo, own_agent: bool = True):
    def edit(data: dict) -> None:
        for step in data["phases"]["review"]["steps"]:
            if step["id"] == "branch_review" and own_agent:
                step["agent"] = "codex"

    return flow_repo.configure({**PIPE, "agents": {"codex": CODEX}}, edit=edit)


def test_review_approval_page_shows_the_line_above_findings(flow_repo):
    cfg = configure(flow_repo)
    flow_repo.script({KEY: [{"result": {**DONE, "findings": [BLOCKING]}}]})
    run = start(cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="review", to_phase="review"))
    assert advance(run, cfg, RunOptions()) == "awaiting_approval"

    page = approval_text(cfg, run, "review")
    findings = page.split("## Review findings", 1)[1]
    body = [line for line in findings.splitlines() if line.strip()]
    assert body[0] == LINE  # the line leads the section, above the blocking-finding warning and the findings
    assert BLOCKING["text"] in findings and findings.index(LINE) < findings.index(BLOCKING["text"])
    assert "cross-model" not in approval_text(cfg, run, "build")  # the other phases' pages are unchanged


def test_review_approval_page_has_no_line_when_no_step_sets_an_agent(flow_repo):
    cfg = configure(flow_repo, own_agent=False)
    flow_repo.script({KEY: [{"result": DONE}]})
    run = start(cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="review", to_phase="review"))
    assert advance(run, cfg, RunOptions()) == "awaiting_approval"
    assert "-model" not in approval_text(cfg, run, "review").split("## Review findings", 1)[1]


def test_explain_names_the_agent_only_for_a_step_that_sets_it(flow_repo, capsys, monkeypatch):
    cfg = configure(flow_repo)
    flow_repo.install_pack()
    monkeypatch.chdir(flow_repo.root)
    assert flow.main(["explain", "feature", "--module", "crm", "--config", str(cfg.path)]) == 0
    rows = {line.split()[2]: line for line in capsys.readouterr().out.splitlines() if line.strip().startswith(("✓ run", "– skip", "? ask"))}
    assert "[codex: gpt-5-codex]" in rows["branch_review"]
    assert "[sonnet]" in rows["fix_findings"] and "codex" not in rows["fix_findings"]
    assert all("claude:" not in row and "sonnet:" not in row for row in rows.values())  # no other row names an agent
