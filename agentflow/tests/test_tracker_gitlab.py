"""The placeholder tracker of a GitLab repository (issue-280, C5): it calls nothing, and a caller that would write skips
the call and records it once."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
from conftest import ROOT
from test_feature_lane import SMALL, begin_finish, gh_calls
from test_finding_issue_lane import MEDIUM, queue

from agentflow import config_trust, integrations_run, issue_status, pipeline, tracker, tracker_github
from agentflow.autonomy import finding_line
from agentflow.feature_lane import render_pr_body
from agentflow.integrations import (
    GITLAB_KINDS,
    GITLAB_NO_CONFIG,
    GITLAB_NO_FINDINGS,
    GITLAB_NO_ISSUES,
    Hosts,
    Switches,
)
from agentflow.pipeline import RunOptions, advance, start
from agentflow.state import Run
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab
from agentflow.tracker_gitlab import UnbuiltGitLabTracker

PAIR = Hosts("gitlab", "gitlab")
ON = Switches(True, True, True, True, True)
MR_URL = "https://gitlab.com/fabrikam/app/-/merge_requests/3"


@pytest.fixture
def served(monkeypatch):
    with FakeGitLab() as fake:
        for name, value in fake_gitlab.env(fake).items():
            monkeypatch.setenv(name, value)
        yield fake


def on_gitlab(monkeypatch, cfg):
    """Every run reads as one that began on gitlab.com; returns `cfg` for that pair."""
    monkeypatch.setattr(config_trust, "run_hosts", lambda run: PAIR)
    return dataclasses.replace(cfg, hosts=PAIR, switches=ON)


def issue_run(flow_repo, gh, monkeypatch, **params):
    """A run whose params name issue 42 and whose start wrote nothing on any issue; the gh log is emptied."""
    flow_repo.configure(SMALL)
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "mark", lambda cfg, run: None)
        run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo", "issue": "42", **params},
                    RunOptions(from_phase="ship"))
    gh.unlink(missing_ok=True)
    return run


def skipped(flow_repo, run) -> list[tuple[str, str]]:
    return [(e["tracker"], e["what"]) for e in flow_repo.events(run, "tracker_unsupported")]


def issue_events(run) -> list[str]:
    return [e["type"] for e in run.events.read() if e["type"].startswith("issue_")]


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_every_method(kind, tmp_path, gh, served):
    host = tracker.for_repo(tmp_path, SimpleNamespace(hosts=Hosts(kind, kind), switches=ON))
    assert type(host) is UnbuiltGitLabTracker and host.unbuilt is True
    assert (host.name, host.finding_format, host.ref_prefix) == (kind, "markdown", "#")
    for read in (host.issue, host.issue_state, host.issue_status_facts):
        with pytest.raises(tracker.HostError) as err:
            read(tmp_path, "1")
        assert str(err.value) == GITLAB_NO_ISSUES
    assert host.open_issues(tmp_path, None, 10) == ([], False)
    body = tmp_path / "body.md"
    assert host.add_label(tmp_path, "1", "x") is None
    assert host.remove_label(tmp_path, "1", "x") is None
    assert host.create_label(tmp_path, "x", "about x") is None
    assert host.comment(tmp_path, "1", body) is None
    assert host.link_pr(tmp_path, "1", MR_URL) == ""
    assert [host.closing_line("1", epic) for epic in (False, True)] == ["", ""]
    with pytest.raises(tracker.HostError) as err:
        host.file_finding(tmp_path, tracker.Filing("title", body, ()))
    assert str(err.value) == GITLAB_NO_FINDINGS
    assert served.requests == [] and gh_calls(gh) == []


NO_CLIENT = """
import json, sys
sys.path.insert(0, sys.argv[1])
from types import SimpleNamespace
from agentflow import integrations, tracker
cfg = SimpleNamespace(hosts=integrations.Hosts(sys.argv[2], sys.argv[2]),
                      switches=integrations.Switches(True, True, True, True, True))
host = tracker.for_repo(".", cfg)
host.add_label(".", "1", "x")
host.open_issues(".", None, 1)
names = ("gitlab_http", "gitlab_auth", "tracker_github", "forge_github")
print(json.dumps([host.name, [n for n in names if "agentflow." + n in sys.modules]]))
"""


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_no_client_and_no_gh(kind):
    done = subprocess.run([sys.executable, "-I", "-c", NO_CLIENT, str(ROOT), kind], cwd=ROOT, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == [kind, []]


def test_tracker_unbuilt_records_once(flow_repo, gh):
    run = begin_finish(flow_repo)
    host = UnbuiltGitLabTracker("gitlab")
    assert integrations_run.tracker_unbuilt(run, tracker_github.TRACKER, "add_label") is False
    assert skipped(flow_repo, run) == []
    assert integrations_run.tracker_unbuilt(run, host, "add_label") is True
    assert integrations_run.tracker_unbuilt(run, host, "comment") is True
    assert integrations_run.tracker_unbuilt(Run.load(flow_repo.root, run.id), host, "comment") is True
    assert skipped(flow_repo, run) == [("gitlab", "add_label")]


def test_issue_status_writes_nothing(flow_repo, gh, served, monkeypatch):
    run = issue_run(flow_repo, gh, monkeypatch)
    cfg = on_gitlab(monkeypatch, flow_repo.cfg)
    assert cfg.issues.in_progress_label and cfg.issues.comment  # there is something to write
    issue_status.mark(cfg, run)
    run.emit("pr_opened", url=MR_URL, key="ship/finish")
    issue_status.link(run, cfg)
    run.emit("run_cancelled", by="me")
    issue_status.release(run, cfg)
    assert skipped(flow_repo, run) == [("gitlab", "add_label")]
    assert issue_events(run) == []  # nothing claims a write
    assert gh_calls(gh) == [] and served.requests == []


@pytest.mark.parametrize("params, what", [({}, "link_pr"), ({"issue_epic": True}, "comment")])
def test_link_asks_before_it_writes(params, what, flow_repo, gh, served, monkeypatch):
    run = issue_run(flow_repo, gh, monkeypatch, **params)
    cfg = on_gitlab(monkeypatch, flow_repo.cfg)
    run.emit("pr_opened", url=MR_URL, key="ship/finish")
    issue_status.link(run, cfg)
    assert skipped(flow_repo, run) == [("gitlab", what)]
    assert issue_events(run) == [] and gh_calls(gh) == [] and served.requests == []


def test_release_asks_before_it_writes(flow_repo, gh, served, monkeypatch):
    run = issue_run(flow_repo, gh, monkeypatch)
    cfg = on_gitlab(monkeypatch, flow_repo.cfg)
    run.emit("issue_marked", issue="42", label="working", commented=False)
    run.emit("run_cancelled", by="me")
    issue_status.release(run, cfg)
    assert skipped(flow_repo, run) == [("gitlab", "remove_label")]
    assert issue_events(run) == ["issue_marked"] and gh_calls(gh) == [] and served.requests == []


def test_a_run_without_a_config_sends_nothing(flow_repo, gh, served, monkeypatch):
    run = issue_run(flow_repo, gh, monkeypatch)
    on_gitlab(monkeypatch, flow_repo.cfg)
    run.emit("issue_marked", issue="42", label="working", commented=False)
    run.emit("pr_opened", url=MR_URL, key="ship/finish")
    issue_status.link(run, None)
    run.emit("run_cancelled", by="me")
    issue_status.release(run, None)
    failed = [(e["action"], e["error"]) for e in flow_repo.events(run, "issue_status_failed")]
    assert failed == [("link", GITLAB_NO_CONFIG), ("release", GITLAB_NO_CONFIG)]
    assert issue_events(run) == ["issue_marked", "issue_status_failed", "issue_status_failed"]
    assert gh_calls(gh) == [] and served.requests == []


def test_labels_are_skipped_and_filing_stops(flow_repo, gh, monkeypatch):
    run = begin_finish(flow_repo)
    (queued,) = queue(run, MEDIUM)
    monkeypatch.setattr(tracker, "for_repo", lambda repo, cfg=None: UnbuiltGitLabTracker("gitlab"))
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert skipped(flow_repo, run) == [("gitlab", "create_label")]
    assert not flow_repo.events(run, "finding_label_failed")
    assert not [c for c in gh_calls(gh) if c[0] in ("label", "issue")]
    (failed,) = flow_repo.events(run, "finding_issue_failed")
    assert failed["error"] == GITLAB_NO_FINDINGS
    waiting = run.refresh()["waiting"]
    assert waiting["kind"] == "finding_untracked" and GITLAB_NO_FINDINGS in waiting["summary"]
    text = run.inbox_path(waiting["key"]).read_text(encoding="utf-8")
    assert finding_line(queued) in text and GITLAB_NO_FINDINGS in text


def test_no_cards_and_no_closing_line(flow_repo, gh, tmp_path, monkeypatch):
    assert UnbuiltGitLabTracker("gitlab").open_issues(tmp_path, "agentflow", 50) == ([], False)
    run = issue_run(flow_repo, gh, monkeypatch)
    assert "Closes #42" in render_pr_body(run, cfg=flow_repo.cfg)  # GitHub's body has the line
    cfg = on_gitlab(monkeypatch, flow_repo.cfg)
    assert "#42" not in render_pr_body(run, cfg=cfg)
