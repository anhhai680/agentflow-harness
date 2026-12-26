"""The tracker of a GitLab repository (issue-283, C1): each request, what it hands back, and the marking and release
of a run's issue (C5)."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl

import gitlab_fixture
import pytest
from conftest import ROOT, user_config_file
from test_feature_lane import SMALL, begin_finish, gh_calls

from agentflow import (
    config_trust,
    gitlab_auth,
    gitlab_http,
    gitlab_repo,
    integrations,
    integrations_run,
    issue_status,
    pipeline,
    tracker,
    tracker_gitlab,
)
from agentflow.forge import HostError
from agentflow.gitlab_http import GitLabError
from agentflow.integrations import GITLAB_KINDS, GITLAB_NO_CONFIG, Hosts, Switches
from agentflow.pipeline import RunOptions, start
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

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


def issue_events(run) -> list[str]:
    return [e["type"] for e in run.events.read() if e["type"].startswith("issue_")]


SWITCHED_OFF = """
import json, sys
sys.path.insert(0, sys.argv[1])
from types import SimpleNamespace
from agentflow import integrations, tracker
cfg = SimpleNamespace(hosts=integrations.Hosts(sys.argv[2], sys.argv[2]),
                      switches=integrations.Switches(True, True, True, False, False))
try:
    tracker.for_repo(".", cfg)
except integrations.HostOff as exc:
    print(json.dumps([exc.host, "agentflow.tracker_gitlab" in sys.modules]))
"""


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_for_repo_returns_the_tracker(kind, tmp_path):
    host = tracker.for_repo(tmp_path, SimpleNamespace(hosts=Hosts(kind, kind), switches=ON))
    assert type(host) is tracker_gitlab.GitLabTracker and host.name == kind
    done = subprocess.run([sys.executable, "-I", "-c", SWITCHED_OFF, str(ROOT), kind], cwd=ROOT, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == [kind, False]


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_mark_and_release(kind, flow_repo, served, monkeypatch):
    gitlab_fixture.setup(flow_repo, monkeypatch, served, kind=kind)
    issue = served.add_issue(7, title="Fix it", description="Do x")
    label = flow_repo.cfg.issues.in_progress_label
    marked: list[list[str]] = []
    run, status = gitlab_fixture.issue_to_ship(flow_repo, on_start=lambda run: marked.append(list(issue["labels"])))
    assert status == "done", run.refresh()["waiting"]
    assert run.state["params"]["issue"] == "7" and marked == [[label]]
    assert issue["notes"] == [  # the comment `issue_status.mark` writes on every host
        f"agentflow run `{run.id}` (feature) is working on this issue, on branch `{run.state['branch']}`.\n\n"
        f"The `{label}` label comes off when the run ends.\n"]
    assert issue["labels"] == []
    assert issue_events(run) == ["issue_marked", "issue_linked", "issue_released"]
    [linked] = flow_repo.events(run, "issue_linked")
    assert linked["how"] == "keyword" and "Closes #7" in served.mrs[0]["description"]


def ended_run(flow_repo, label: str = "working"):
    """A run on the GitLab pair that marked issue 7 with `label` and has since ended."""
    run = begin_finish(flow_repo)
    run.emit("issue_marked", issue="7", label=label, commented=False)
    run.emit("run_cancelled", by="me")
    return run


def owed(flow_repo, run) -> list[tuple[str, str, str, str]]:
    return [(e["host"], e["what"], e["target"], e["label"]) for e in flow_repo.events(run, "host_write_pending")]


@pytest.mark.parametrize("off", ["switch", "connection", "no_config"])
def test_a_release_with_gitlab_off_is_owed(off, flow_repo, gh, world):
    issue = world.fake.add_issue(7, labels=["working"])
    run = ended_run(flow_repo)
    cfg, origin = flow_repo.cfg, world.origin
    if off == "switch":
        cfg = dataclasses.replace(cfg, switches=dataclasses.replace(cfg.switches, **{world.kind: False}))
    elif off == "connection":
        world.origin = f"https://{world.host}/elsewhere/api.git"
    else:
        cfg = None
    for _ in range(2):
        issue_status.release(run, cfg)
        assert owed(flow_repo, run) == [(world.kind, "issue_label_remove", "7", "working")]
    assert world.fake.requests == [] and issue_events(run) == ["issue_marked"]

    world.origin = origin  # GitLab is on again: the sweep sends what is owed
    assert integrations_run.settle_pending(flow_repo.cfg, flow_repo.root) == 1
    assert integrations_run.settle_pending(flow_repo.cfg, flow_repo.root) == 0
    assert world.calls() == [("PUT", f"{ISSUES}/7", {}, {"remove_labels": "working"})] and issue["labels"] == []
    [released] = flow_repo.events(run, "issue_released")
    assert (released["issue"], released["label"]) == ("7", "working")
    assert gh_calls(gh) == []


def test_a_refused_removal_is_a_failure(flow_repo, gh, world):
    world.fake.add_issue(7, labels=["working"])
    run = ended_run(flow_repo)
    world.fake.reply("PUT", f"{ISSUES}/7", 403)
    issue_status.release(run, flow_repo.cfg)
    [failed] = flow_repo.events(run, "issue_status_failed")
    assert (failed["action"], failed["error"]) == ("release", gitlab_http.MESSAGES["forbidden"])
    assert owed(flow_repo, run) == [] and issue_events(run) == ["issue_marked", "issue_status_failed"]
    assert gh_calls(gh) == []


def test_a_link_without_a_config_sends_nothing(flow_repo, gh, served, monkeypatch):
    run = issue_run(flow_repo, gh, monkeypatch)
    on_gitlab(monkeypatch, flow_repo.cfg)
    run.emit("pr_opened", url=MR_URL, key="ship/finish")
    issue_status.link(run, None)
    [failed] = flow_repo.events(run, "issue_status_failed")
    assert (failed["action"], failed["error"]) == ("link", GITLAB_NO_CONFIG)
    assert gh_calls(gh) == [] and served.requests == []


# -- the tracker (issue-283, C1, C4, C8 and C9) -----------------------------------------------------------------------

SENTINEL = "glpat-SENTINELsentinel01234"
TOKEN_ENV = "MY_GL"
HOSTNAMES = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
PROJECT = "fabrikam/platform/api"
ROOT_PATH = "/api/v4/projects/fabrikam%2Fplatform%2Fapi"
ISSUES = f"{ROOT_PATH}/issues"
LABELS = f"{ROOT_PATH}/labels"
MRS = f"{ROOT_PATH}/merge_requests"
UNKNOWN = {"blockedBy": None, "blocking": None}
NONE = {"nodes": [], "totalCount": 0}
ONE_PAGE = {"per_page": "100", "page": "1"}


class World:
    """One repository on one kind of GitLab: the fake server, the `origin` the engine reads and a tracker."""

    def __init__(self, fake: FakeGitLab, kind: str, root: Path) -> None:
        self.fake = fake
        self.kind = kind
        self.host = HOSTNAMES[kind]
        self.root = root
        self.origin: str | None = f"https://{self.host}/{PROJECT}.git"
        self.tracker = tracker_gitlab.tracker_for(root, SimpleNamespace(hosts=Hosts(kind, kind)))
        self.token_calls = 0

    def url(self, number: int, project: str = PROJECT) -> str:
        return f"https://{self.host}/{project}/-/issues/{number}"

    def mr_url(self, project: str = PROJECT) -> str:
        return f"https://{self.host}/{project}/-/merge_requests/1"

    def body(self, text: str = "Found it\n") -> Path:
        path = self.root / "body.md"
        path.write_text(text, encoding="utf-8")
        return path

    def calls(self) -> list[tuple[str, str, dict, object]]:
        return [(one["method"], one["path"], dict(parse_qsl(one["query"])), one["body"]) for one in self.fake.requests]

    def link(self, number: int, kind: str, *, project: str = "fabrikam/other", state: str = "opened") -> dict:
        return {"iid": number, "state": state, "link_type": kind, "web_url": self.url(number, project)}


@pytest.fixture(params=list(HOSTNAMES))
def world(request, tmp_path, monkeypatch):
    kind = request.param
    hostname = f"      hostname: {HOSTNAMES[kind]}\n" if kind == "gitlab_enterprise" else ""
    user_config_file().write_text(
        f"{kind}:\n  enabled: true\n  connections:\n    - path: fabrikam\n      token: env:{TOKEN_ENV}\n{hostname}",
        encoding="utf-8",
    )
    monkeypatch.setenv(TOKEN_ENV, SENTINEL)
    monkeypatch.setattr(gitlab_auth, "_CACHE", {})
    with FakeGitLab() as fake:
        for name, value in fake_gitlab.env(fake).items():
            monkeypatch.setenv(name, value)
        fake.serve(PROJECT)
        found = World(fake, kind, tmp_path)
        monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: found.origin)
        real = gitlab_auth.token

        def spy(conn):
            found.token_calls += 1
            return real(conn)

        monkeypatch.setattr(gitlab_auth, "token", spy)
        yield found


def every_call(world) -> dict:
    """Each method that sends a request, as one call of it."""
    host, root = world.tracker, world.root
    return {
        "issue": lambda: host.issue(root, "7"),
        "issue_state": lambda: host.issue_state(root, "7"),
        "issue_status_facts": lambda: host.issue_status_facts(root, "7"),
        "open_issues": lambda: host.open_issues(root, "agentflow", 50),
        "add_label": lambda: host.add_label(root, "7", "working"),
        "remove_label": lambda: host.remove_label(root, "7", "working"),
        "create_label": lambda: host.create_label(root, "working"),
        "comment": lambda: host.comment(root, "7", world.body()),
        "link_pr": lambda: host.link_pr(root, "7", world.mr_url()),
        "file_finding": lambda: host.file_finding(root, tracker.Filing("title", world.body(), ())),
    }


REQUESTS = {
    "issue": ("GET", f"{ISSUES}/7"),
    "issue_state": ("GET", f"{ISSUES}/7"),
    "issue_status_facts": ("GET", f"{ISSUES}/7"),
    "open_issues": ("GET", ISSUES),
    "add_label": ("PUT", f"{ISSUES}/7"),
    "remove_label": ("PUT", f"{ISSUES}/7"),
    "create_label": ("POST", LABELS),
    "comment": ("POST", f"{ISSUES}/7/notes"),
    "link_pr": ("GET", f"{MRS}/1"),
    "file_finding": ("POST", ISSUES),
}


def test_it_reads_nothing_at_construction(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("construction read something")

    monkeypatch.setattr(integrations_run, "_origin_url", fail)
    monkeypatch.setattr(integrations_run, "gitlab_connection_for", fail)
    monkeypatch.setattr(gitlab_auth, "token", fail)
    monkeypatch.setattr(gitlab_http, "_answer", fail)
    for kind in GITLAB_KINDS:
        host = tracker_gitlab.tracker_for(tmp_path, SimpleNamespace(hosts=Hosts(kind, kind)))
        assert type(host) is tracker_gitlab.GitLabTracker
        assert (host.name, host.finding_format, host.ref_prefix) == (kind, "markdown", "#")


def test_issue(world):
    world.fake.add_issue(7, title="Fix it", description="Do x", labels=["a", "b"])
    assert world.tracker.issue(world.root, "007") == {
        "title": "Fix it", "body": "Do x", "url": world.url(7), "labels": [{"name": "a"}, {"name": "b"}]}
    assert world.calls() == [("GET", f"{ISSUES}/7", {}, None)]
    world.fake.add_issue(8, description=None)
    found = world.tracker.issue(world.root, "8")
    assert (found["body"], found["labels"]) == ("", [])


@pytest.mark.parametrize("reply", [
    [], {"iid": 8, "confidential": False, "title": "t", "description": "", "state": "opened", "labels": []},
    {"iid": 7, "confidential": False, "title": None, "description": "", "state": "opened", "labels": []},
])
def test_an_odd_issue_reply_is_refused(world, reply):
    world.fake.reply("GET", f"{ISSUES}/7", 200, reply)
    for read in (world.tracker.issue, world.tracker.issue_status_facts):
        with pytest.raises(GitLabError) as err:
            read(world.root, "7")
        assert err.value.kind == "refused"


def test_issue_state(world):
    world.fake.add_issue(7)
    world.fake.add_issue(8, state="closed", confidential=True)
    assert world.tracker.issue_state(world.root, "7") == {"state": "OPEN"}
    assert world.tracker.issue_state(world.root, "08") == {"state": "CLOSED"}
    assert world.calls() == [("GET", f"{ISSUES}/7", {}, None), ("GET", f"{ISSUES}/8", {}, None)]
    world.fake.reply("GET", f"{ISSUES}/9", 200, {"iid": 9, "state": "locked"})
    with pytest.raises(GitLabError) as err:
        world.tracker.issue_state(world.root, "9")
    assert err.value.kind == "refused"


def test_status_facts(world):
    world.fake.add_issue(7, labels=["a"])
    world.fake.links[7] = [world.link(3, "is_blocked_by"), world.link(4, "relates_to")]
    blocked = {"nodes": [{"number": 3, "url": world.url(3, "fabrikam/other"), "state": "OPEN"}], "totalCount": 1}
    assert world.tracker.issue_status_facts(world.root, "7") == (
        {"state": "OPEN", "labels": [{"name": "a"}], "blockedBy": blocked}, False)
    assert world.calls() == [("GET", f"{ISSUES}/7", {}, None), ("GET", f"{ISSUES}/7/links", ONE_PAGE, None)]


def test_status_facts_without_links(world):
    world.fake.add_issue(7)
    world.fake.reply("GET", f"{ISSUES}/7/links", 500)
    assert world.tracker.issue_status_facts(world.root, "7") == (
        {"state": "OPEN", "labels": [], "blockedBy": None}, False)


@pytest.mark.parametrize("confidential", [True, None])
def test_a_confidential_issue_is_refused(world, confidential):
    reply = {"iid": 7, "title": "SECRET-TITLE", "description": "SECRET-BODY", "state": "opened", "labels": []}
    if confidential is not None:
        reply["confidential"] = confidential
    world.fake.reply("GET", f"{ISSUES}/7", 200, reply)
    for read in (world.tracker.issue, world.tracker.issue_status_facts):
        with pytest.raises(HostError) as err:
            read(world.root, "007")
        assert str(err.value) == integrations.GITLAB_CONFIDENTIAL.format(number=7)
        assert "SECRET" not in f"{err.value!r}{err.value.__cause__!r}"
    assert [call[1] for call in world.calls()] == [f"{ISSUES}/7"] * 2  # no links are read


def test_a_404_says_not_found_here_only(world):
    for read in (world.tracker.issue, world.tracker.issue_status_facts):
        with pytest.raises(HostError) as err:
            read(world.root, "7")
        assert str(err.value) == integrations.GITLAB_ISSUE_NOT_FOUND.format(number=7)
    for name, call in every_call(world).items():
        if name in ("issue", "issue_status_facts"):
            continue
        world.fake.reply(*REQUESTS[name], 404)
        with pytest.raises(HostError) as err:
            call()
        assert "not found" not in str(err.value), name


def test_open_issues(world):
    fake = world.fake
    for number in (1, 2):
        fake.add_issue(number, labels=["agentflow"])
    fake.add_issue(3, labels=["agentflow"], issue_type="incident")
    fake.add_issue(4, labels=["agentflow"], state="closed")
    fake.add_issue(5, labels=["agentflow"], confidential=True)
    fake.add_issue(6)
    rows, old_host = world.tracker.open_issues(world.root, "agentflow", 50)
    assert old_host is False and [row["number"] for row in rows] == [2, 1]
    assert rows[0] == {"number": 2, "title": "Issue 2", "url": world.url(2), "labels": [{"name": "agentflow"}]}
    query = {"state": "opened", "issue_type": "issue", "confidential": "false", "order_by": "created_at",
             "sort": "desc", "per_page": "50"}
    assert world.calls() == [("GET", ISSUES, {**query, "labels": "agentflow"}, None)]
    rows, _ = world.tracker.open_issues(world.root, None, 500)
    assert [row["number"] for row in rows] == [6, 2, 1]
    assert world.calls()[1:] == [("GET", ISSUES, {**query, "per_page": "100"}, None)]


def test_open_issues_checks_each_row_again(world):
    row = {"iid": 1, "title": "t", "description": "", "state": "opened", "issue_type": "issue", "labels": []}
    world.fake.reply("GET", ISSUES, 200, [{**row, "confidential": True}, {**row, "iid": 2, "confidential": False}])
    rows, old_host = world.tracker.open_issues(world.root, None, 10)
    assert old_host is False and [one["number"] for one in rows] == [2]


def test_open_issues_refuses_a_reply_that_is_no_list(world):
    world.fake.reply("GET", ISSUES, 200, {"iid": 1})
    with pytest.raises(GitLabError) as err:
        world.tracker.open_issues(world.root, None, 10)
    assert err.value.kind == "refused"


def test_labels(world):
    issue = world.fake.add_issue(7)
    world.tracker.add_label(world.root, "007", "status::in progress")
    world.tracker.add_label(world.root, "7", "/close")
    assert issue["labels"] == ["status::in progress", "/close"]
    world.tracker.remove_label(world.root, "7", "status::in progress")
    world.tracker.remove_label(world.root, "7", "/close")
    assert issue["labels"] == []
    assert world.calls() == [
        ("PUT", f"{ISSUES}/7", {}, {"add_labels": "status::in progress"}),
        ("PUT", f"{ISSUES}/7", {}, {"add_labels": "/close"}),
        ("PUT", f"{ISSUES}/7", {}, {"remove_labels": "status::in progress"}),
        ("PUT", f"{ISSUES}/7", {}, {"remove_labels": "/close"}),
    ]


def test_create_label(world):
    world.tracker.create_label(world.root, "working", "about it")
    world.tracker.create_label(world.root, "working")  # the store answers 409: it is there, which is what was asked
    assert world.calls() == [
        ("POST", LABELS, {}, {"name": "working", "color": "#6699cc", "description": "about it"}),
        ("POST", LABELS, {}, {"name": "working", "color": "#6699cc"}),
    ]
    world.fake.reply("POST", LABELS, 412)
    with pytest.raises(GitLabError) as err:
        world.tracker.create_label(world.root, "other")
    assert err.value.status == 412


@pytest.mark.parametrize("label", ["a,b", "a\nb", ""])
def test_a_bad_label_is_refused_before_a_token(world, label):
    host, root = world.tracker, world.root
    filing = tracker.Filing("title", world.body(), ("fine", label))
    for call in (lambda: host.add_label(root, "7", label), lambda: host.remove_label(root, "7", label),
                 lambda: host.create_label(root, label), lambda: host.open_issues(root, label, 10),
                 lambda: host.file_finding(root, filing)):
        with pytest.raises(HostError) as err:  # not a `ValueError`, which `issue_status` would not catch
            call()
        assert str(err.value) == integrations.GITLAB_BAD_LABEL and not isinstance(err.value, ValueError)
    assert world.token_calls == 0 and world.fake.requests == []


def test_comment_is_escaped_and_sent_once(world):
    issue = world.fake.add_issue(7)
    world.tracker.comment(world.root, "007", world.body("Hi\n/close\n"))
    assert world.calls() == [("POST", f"{ISSUES}/7/notes", {}, {"body": "Hi\n\\/close\n"})]
    assert issue["notes"] == ["Hi\n\\/close\n"]
    world.fake.reply("POST", f"{ISSUES}/7/notes", 500)
    with pytest.raises(GitLabError) as err:
        world.tracker.comment(world.root, "7", world.body())
    assert err.value.kind == "server" and len(world.fake.requests) == 2


def test_a_comment_file_that_cannot_be_read(world):
    with pytest.raises(HostError) as err:
        world.tracker.comment(world.root, "7", world.root / "gone.md")
    assert str(err.value) == gitlab_repo.BODY_UNREADABLE
    assert world.token_calls == 0 and world.fake.requests == []


@pytest.fixture
def sleeps(monkeypatch):
    """The pauses the tracker asked for, none of them waited."""
    found: list[float] = []
    monkeypatch.setattr(tracker_gitlab, "time", SimpleNamespace(sleep=found.append, monotonic=lambda: 0.0))
    return found


def _mr(world) -> None:
    world.fake.add_issue(7)
    world.fake.add_merged("flow/x", description="Summary\n\nCloses #7\n")


@pytest.mark.parametrize("closes, wanted", [
    (None, "keyword"),  # the store reads the description
    ([{"iid": 7, "project_id": 11}], "keyword"),
    ([], "mention"),
    ([{"iid": 8, "project_id": 11}], "mention"),
    ([{"iid": 7, "project_id": 999}], "mention"),  # another project's issue of the same number
])
def test_link_pr(world, sleeps, closes, wanted):
    _mr(world)
    world.fake.closes = closes
    assert world.tracker.link_pr(world.root, "007", world.mr_url()) == wanted
    assert world.calls() == [("GET", f"{MRS}/1", {}, None), ("GET", f"{MRS}/1/closes_issues", ONE_PAGE, None)]
    assert sleeps == []


def test_link_pr_waits_for_gitlab_to_prepare(world, sleeps):
    _mr(world)
    world.fake.unprepared = 3
    assert world.tracker.link_pr(world.root, "7", world.mr_url()) == "keyword"
    assert sleeps == [1, 2, 4] and [call[1] for call in world.calls()] == [f"{MRS}/1"] * 4 + [f"{MRS}/1/closes_issues"]


def test_link_pr_gives_up_on_an_unprepared_mr(world, sleeps):
    _mr(world)
    world.fake.unprepared = 4
    with pytest.raises(HostError) as err:
        world.tracker.link_pr(world.root, "7", world.mr_url())
    assert str(err.value) == integrations.GITLAB_MR_PREPARING
    assert sleeps == [1, 2, 4] and [call[1] for call in world.calls()] == [f"{MRS}/1"] * 4


def test_link_pr_refuses_another_projects_url(world):
    with pytest.raises(HostError) as err:
        world.tracker.link_pr(world.root, "7", world.mr_url("fabrikam/platform/web"))
    assert str(err.value) == gitlab_repo.OTHER_PROJECT_URL
    assert world.token_calls == 0 and world.fake.requests == []


def test_file_finding(world):
    world.fake.add_issue(7)
    filing = tracker.Filing("Bad\nthing", world.body("Found it\n/close\n"), ("a", "b"), parent="007")
    filed = world.tracker.file_finding(world.root, filing)
    assert filed == tracker.Filed(8, world.url(8), "related", "")  # built: the reply's `web_url` names another host
    assert world.calls() == [
        ("POST", ISSUES, {}, {"title": "Bad thing", "description": "Found it\n\\/close\n", "labels": "a,b"}),
        ("POST", f"{ISSUES}/8/links", {},
         {"target_project_id": PROJECT, "target_issue_iid": 7, "link_type": "relates_to"}),
    ]
    assert type(world.fake.requests[1]["body"]["target_issue_iid"]) is int


def test_file_finding_with_no_labels_and_no_issue(world):
    filed = world.tracker.file_finding(world.root, tracker.Filing("title", world.body(), ()))
    assert (filed.number, filed.link) == (1, "none")
    assert world.calls() == [("POST", ISSUES, {}, {"title": "title", "description": "Found it\n"})]


def test_a_refused_link_keeps_the_finding(world):
    world.fake.add_issue(7)
    world.fake.reply("POST", f"{ISSUES}/8/links", 403, {"message": "SECRET-REPLY"})
    filed = world.tracker.file_finding(world.root, tracker.Filing("title", world.body(), (), parent="7"))
    assert filed == tracker.Filed(8, world.url(8), "failed", gitlab_http.MESSAGES["forbidden"])
    assert [call[1] for call in world.calls()] == [ISSUES, f"{ISSUES}/8/links"]


@pytest.mark.parametrize("reply", [{"iid": True}, {"iid": 0}, {"iid": "8"}, {}, []])
def test_a_create_that_names_no_issue_is_not_sent_again(world, reply):
    world.fake.reply("POST", ISSUES, 201, reply)
    with pytest.raises(GitLabError) as err:
        world.tracker.file_finding(world.root, tracker.Filing("title", world.body(), (), parent="7"))
    assert err.value.kind == "refused" and [call[1] for call in world.calls()] == [ISSUES]


def test_closing_line(world):
    assert world.tracker.closing_line("7", False) == "Closes #7"
    assert world.tracker.closing_line("007", True) == "Related to #7"
    assert world.token_calls == 0 and world.fake.requests == []


def test_read_blockers(world):
    fake = world.fake
    for number in (1, 2):
        fake.add_issue(number)
    fake.links[1] = [world.link(5, "is_blocked_by"), world.link(6, "blocks", state="closed"),
                     world.link(7, "relates_to")]
    found = world.tracker.read_blockers(["2", "1"])
    assert list(found) == ["2", "1"]
    assert found["2"] == {"blockedBy": NONE, "blocking": NONE}
    assert found["1"] == {
        "blockedBy": {"nodes": [{"number": 5, "url": world.url(5, "fabrikam/other"), "state": "OPEN"}],
                      "totalCount": 1},
        "blocking": {"nodes": [{"number": 6, "url": world.url(6, "fabrikam/other"), "state": "CLOSED"}],
                     "totalCount": 1},
    }
    assert world.calls() == [("GET", f"{ISSUES}/2/links", ONE_PAGE, None),
                             ("GET", f"{ISSUES}/1/links", ONE_PAGE, None)]


def test_read_blockers_goes_on_after_one_cards_failure(world):
    for number in (1, 2, 3):
        world.fake.add_issue(number)
    world.fake.reply("GET", f"{ISSUES}/2/links", 200, {"odd": True})
    found = world.tracker.read_blockers(["1", "9", "2", "3"])  # 9 is a 404
    assert list(found) == ["1", "9", "2", "3"]
    assert found["9"] == UNKNOWN and found["2"] == UNKNOWN and found["3"] == {"blockedBy": NONE, "blocking": NONE}


@pytest.mark.parametrize("stop", [429, 401, 500, "network"])
def test_read_blockers_ends_the_round(world, monkeypatch, stop):
    for number in (1, 2, 3):
        world.fake.add_issue(number)
    if stop == "network":
        real = gitlab_http.pages

        def pages(conn, token, path, **more):
            if path[-2] == "2":
                raise GitLabError("network")
            return real(conn, token, path, **more)

        monkeypatch.setattr(gitlab_http, "pages", pages)
    else:
        world.fake.reply("GET", f"{ISSUES}/2/links", stop)
    assert list(world.tracker.read_blockers(["1", "2", "3"])) == ["1"]
    assert f"{ISSUES}/3/links" not in [call[1] for call in world.calls()]


def test_read_blockers_stops_after_its_time(world, monkeypatch):
    for number in (1, 2, 3):
        world.fake.add_issue(number)
    clock = iter([100.0, 100.0, 129.0, 131.0])  # the start, then one look before each card
    monkeypatch.setattr(tracker_gitlab, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    assert list(world.tracker.read_blockers(["1", "2", "3"])) == ["1", "2"]
    assert len(world.fake.requests) == 2


@pytest.mark.parametrize("broken", ["no origin", "another host", "no connection", "no token"])
def test_read_blockers_never_raises(world, monkeypatch, broken):
    if broken == "no token":
        monkeypatch.delenv(TOKEN_ENV)
    else:
        world.origin = {"no origin": None, "another host": "https://github.com/acme/app.git",
                        "no connection": f"https://{world.host}/elsewhere/api.git"}[broken]
    assert world.tracker.read_blockers(["1", "2"]) == {}
    assert world.fake.requests == []


@pytest.mark.parametrize("elsewhere", ["origin", "connection"])
def test_the_errors_before_a_token(world, monkeypatch, elsewhere):
    monkeypatch.setattr(gitlab_auth, "token", lambda conn: pytest.fail("a token was read"))
    if elsewhere == "origin":
        world.origin, line = "https://github.com/acme/app.git", gitlab_repo.NOT_GITLAB_ORIGIN
    else:
        world.origin = f"https://{world.host}/elsewhere/api.git"
        line = integrations.NO_GITLAB_CONNECTION_LINE[world.kind]
    host, root = world.tracker, world.root
    bad = {  # each also has a later thing wrong: these two come first
        "add_label": lambda: host.add_label(root, "7", "a,b"),
        "link_pr": lambda: host.link_pr(root, "7", world.mr_url("someone/else")),
    }
    for name, call in {**every_call(world), **bad}.items():
        with pytest.raises(HostError) as err:
            call()
        assert str(err.value) == line, name
    assert world.fake.requests == []


def test_no_reply_text_and_no_token_in_an_error(world):
    calls = every_call(world)
    for name, call in calls.items():
        world.fake.reply(*REQUESTS[name], 400, {"message": "SECRET-REPLY"})
        with pytest.raises(HostError) as err:
            call()
        shown = f"{err.value} {err.value!r} {err.value.__cause__!r}"
        assert "SECRET-REPLY" not in shown and SENTINEL not in shown, name
    assert set(calls) == set(REQUESTS) and len(world.fake.requests) == len(calls)
