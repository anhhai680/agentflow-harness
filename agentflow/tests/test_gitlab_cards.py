"""The Backlog's cards of a GitLab repository (issue-283, C6 and C8): the refresh, the blockers, the start and the
page, on both kinds of host."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote

import gitlab_fixture
import pytest
import test_dashboard
from conftest import run_git, user_config_file
from test_dashboard import payload, settle

from agentflow import backlog, backlog_cards, dashboard, integrations, module_queue, synced_issues, tracker
from agentflow.forge import HostError
from agentflow.integrations import GITLAB_CONFIDENTIAL, Hosts, Switches
from agentflow.issue_cards import UNKNOWN_BAD, UNKNOWN_CACHE, UNKNOWN_GITLAB, host_for
from agentflow.pipeline import RunOptions, start, start_refusal
from agentflow.state import list_runs
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

bdash = test_dashboard.bdash  # the Board's server over a capability map

PROJECT = "fabrikam/platform/api"
ISSUES = f"/api/v4/projects/{quote(PROJECT, safe='')}/issues"
LABEL = "agentflow"
PACK = {"issues": {"sync_label": LABEL}}


@pytest.fixture
def served(monkeypatch):
    with FakeGitLab() as fake:
        for name, value in fake_gitlab.env(fake).items():
            monkeypatch.setenv(name, value)
        yield fake


class Repo:
    """`flow` as a GitLab repository of one `kind`, served by `fake`."""

    def __init__(self, flow, fake: FakeGitLab, kind: str) -> None:
        self.flow, self.fake, self.kind = flow, fake, kind
        self.root = flow.root
        self.web = f"https://{gitlab_fixture.HOSTNAMES[kind]}/{PROJECT}"

    @property
    def cfg(self):
        return self.flow.cfg

    def add(self, iid: int, **change) -> dict:
        return self.fake.add_issue(iid, **{"labels": [LABEL], **change})

    def link(self, number: int, kind: str = "is_blocked_by", *, project: str = PROJECT, state: str = "opened") -> dict:
        web = self.web.replace(PROJECT, project)
        return {"iid": number, "state": state, "link_type": kind, "web_url": f"{web}/-/issues/{number}"}

    def refresh(self) -> str:
        return backlog.sync_issues(self.cfg, self.root)

    def cards(self) -> dict[str, dict]:
        """The cached cards by number, checked as every reader of the cache checks them."""
        host = host_for(self.cfg, self.root)
        found = synced_issues.synced(self.cfg, backlog._load_state(self.root), host)
        return {card["number"]: card for card in found}

    def links_read(self) -> list[str]:
        """The numbers whose links were asked for, in order."""
        return [r["path"].split("/")[-2] for r in self.fake.requests if r["path"].endswith("/links")]


def make(flow, fake, monkeypatch, kind: str, patch: dict | None = None) -> Repo:
    gitlab_fixture.setup(flow, monkeypatch, fake, kind=kind, patch={**PACK, **(patch or {})})
    return Repo(flow, fake, kind)


@pytest.fixture(params=list(gitlab_fixture.HOSTNAMES))
def repo(request, flow_repo, served, monkeypatch):
    return make(flow_repo, served, monkeypatch, request.param)


@pytest.fixture(params=list(gitlab_fixture.HOSTNAMES))
def board(request, bdash, served, monkeypatch):
    """A `Repo` with the Board's server, as `dash`."""
    found = make(bdash.flow, served, monkeypatch, request.param)
    bdash.server.cfg = found.cfg
    found.dash = bdash
    return found


def later(monkeypatch, seconds: int) -> None:
    """`synced_issues`' clock reads `seconds` from now."""
    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(seconds=seconds)

    monkeypatch.setattr(synced_issues, "datetime", Later)


# --------------------------------------------------------------------------- the switch


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("forge, switch", [
    ("github", "github"), ("azure_repos", "github"), ("github_enterprise", "github_enterprise"),
    ("gitlab", "gitlab"), ("gitlab_enterprise", "gitlab_enterprise"),
])
def test_issue_cards_on(forge, switch, on):
    hosts = Hosts(forge, "github" if forge == "azure_repos" else forge)
    others = dict.fromkeys(("github", "azure_devops", "github_enterprise", "gitlab", "gitlab_enterprise"), not on)
    switches = Switches(**{**others, switch: on})

    assert integrations.issue_cards_on(hosts, switches) is on
    if forge.startswith("gitlab"):
        assert integrations.hub_on(hosts, switches) is False  # still no `gh` call, so no Dependabot and no vuln lane
    else:
        assert integrations.hub_on(hosts, switches) is on


# --------------------------------------------------------------------------- the refresh


def test_a_refresh_reads_cards_and_blockers(repo):
    for iid in (1, 2, 3):
        repo.add(iid)
    repo.add(4, confidential=True)
    repo.add(5, issue_type="incident")
    repo.add(6, labels=[])
    repo.fake.links[2] = [repo.link(1), repo.link(9, project="other/deep/project")]

    assert repo.refresh() == ""

    cards = repo.cards()
    assert sorted(cards) == ["1", "2", "3"]
    assert cards["2"]["blocked_by"] == [{"number": "1", "state": "open", "repo": None},
                                        {"number": "9", "state": "open", "repo": "other/deep/project"}]
    assert cards["2"]["blocks"] == [] and cards["2"]["deps_complete"] is True and cards["2"]["deps_note"] == ""
    assert datetime.now(UTC) - datetime.fromisoformat(cards["2"]["deps_at"]) < timedelta(minutes=1)
    assert datetime.fromisoformat(cards["2"]["deps_at"]).microsecond == 0
    assert sorted(repo.links_read()) == ["1", "2", "3"]


def test_a_second_refresh_within_ten_minutes_reads_no_blockers(repo, monkeypatch):
    for iid in (1, 2, 3):
        repo.add(iid)
    repo.fake.links[2] = [repo.link(1)]
    repo.refresh()
    first = repo.cards()

    assert repo.refresh() == ""
    assert len(repo.links_read()) == 3 and repo.cards() == first

    later(monkeypatch, 601)
    repo.refresh()
    assert sorted(repo.links_read()[3:]) == ["1", "2", "3"]


def test_a_429_in_the_middle(repo):
    rows = [repo.add(iid) for iid in (1, 2, 3, 4)]
    repo.fake.reply("GET", ISSUES, 200, rows)  # the board's order is the list's: 1 first
    repo.fake.reply("GET", f"{ISSUES}/2/links", 429)  # no `Retry-After`: the client does not wait
    repo.fake.reply("GET", f"{ISSUES}/2/links", 200, [])

    note = repo.refresh()

    assert note == UNKNOWN_GITLAB
    assert backlog._load_state(repo.root)["issues_note"] == UNKNOWN_GITLAB
    cards = repo.cards()
    assert cards["1"]["deps_complete"] is True
    for number in ("2", "3", "4"):
        card = cards[number]
        assert (card["blocked_by"], card["blocks"], card["deps_complete"], card["deps_note"]) == (
            [], [], False, UNKNOWN_GITLAB)
        assert "deps_at" not in card
        with pytest.raises(backlog_cards.Refused, match=UNKNOWN_GITLAB):
            backlog.begin_start(repo.cfg, repo.root, f"issue:{number}")
    assert repo.links_read() == ["1", "2"]

    assert repo.refresh() == ""
    assert repo.links_read()[2:] == ["2", "3", "4"]
    assert all(card["deps_complete"] for card in repo.cards().values())


def test_a_card_that_failed_alone_is_unknown_bad(repo):
    for iid in (1, 2, 3):
        repo.add(iid)
    repo.fake.reply("GET", f"{ISSUES}/2/links", 404)

    assert repo.refresh() == ""

    cards = repo.cards()
    assert (cards["2"]["blocked_by"], cards["2"]["blocks"], cards["2"]["deps_complete"], cards["2"]["deps_note"]) == (
        [], [], False, UNKNOWN_BAD)
    assert cards["1"]["deps_complete"] is True and cards["3"]["deps_complete"] is True


def test_an_unread_card_keeps_its_old_time(repo, monkeypatch):
    for iid in (1, 2):
        repo.add(iid)
    repo.fake.links[2] = [repo.link(1)]
    repo.refresh()
    before = {number: card["deps_at"] for number, card in repo.cards().items()}
    later(monkeypatch, 601)
    for number in ("1", "2"):
        repo.fake.reply("GET", f"{ISSUES}/{number}/links", 429)

    assert repo.refresh() == UNKNOWN_GITLAB

    cards = repo.cards()
    assert {number: card["deps_at"] for number, card in cards.items()} == before
    assert cards["2"]["blocked_by"] == [] and cards["2"]["deps_complete"] is False


@pytest.mark.parametrize("status", [403, 404])
def test_a_project_whose_issues_cannot_be_read(repo, status):
    repo.add(1)
    repo.refresh()
    before = repo.cards()
    repo.fake.reply("GET", ISSUES, status)

    note = repo.refresh()

    assert note.startswith("GitLab issues not updated: ")
    assert backlog._load_state(repo.root)["issues_note"] == note
    assert repo.cards() == before and list(before) == ["1"]
    assert start_refusal(repo.cfg, repo.root, {"module": "demo"}) is None


def test_a_cache_from_another_host_or_edited_by_hand(repo):
    now = datetime.now(UTC).replace(microsecond=0)
    ahead = (now + timedelta(days=365)).isoformat()

    def row(number: str, **change) -> dict:
        return {"number": number, "title": "t", "lane": "feature", "in_progress": False,
                "url": f"{repo.web}/-/issues/{number}", "blocked_by": [], "blocks": [], "deps_complete": True,
                "deps_note": "", **change}

    titled = [{"number": "1", "state": "open", "repo": None, "title": "secret"}]
    backlog._save_state(repo.root, issues_label=LABEL, issues=[
        row("1", url="https://github.com/fabrikam/platform/api/issues/1"),
        row("2", url="javascript:alert(2)"),
        row("3", deps_at=ahead),
        row("4", deps_at={}),
        row("5", deps_at=now.isoformat(), blocked_by=titled),
    ])

    shown = {card["issue"]: card for card in backlog.snapshot(repo.cfg, repo.root)["cards"] if card["kind"] == "issue"}
    assert {number: card["url"] for number, card in shown.items()} == {
        "1": "", "2": "", "3": f"{repo.web}/-/issues/3", "4": f"{repo.web}/-/issues/4",
        "5": f"{repo.web}/-/issues/5"}
    assert repo.cards()["5"]["deps_complete"] is False and repo.cards()["5"]["deps_note"] == UNKNOWN_CACHE
    assert "secret" not in json.dumps(shown)

    for iid in range(1, 6):
        repo.add(iid)
    assert repo.refresh() == ""
    assert sorted(repo.links_read()) == ["1", "2", "3", "4", "5"]
    assert all(card["deps_complete"] and card["url"].startswith(repo.web) for card in repo.cards().values())


# --------------------------------------------------------------------------- the start


def test_a_start_asks_gitlab_now(repo):
    repo.add(11)
    issue = repo.add(12)
    repo.refresh()

    def asked() -> str | None:
        return synced_issues.taken_now(repo.cfg, repo.root, "12", backlog._load_state(repo.root))

    assert asked() is None
    issue["state"] = "closed"
    assert asked() == "issue #12 was closed on GitLab"
    issue["state"] = "opened"
    issue["labels"] = [LABEL, repo.cfg.issues.in_progress_label]
    assert asked() == f"issue #12 {synced_issues.TAKEN_GITLAB}"
    issue["labels"] = [LABEL]
    repo.fake.links[12] = [repo.link(11)]
    assert asked() == "issue #12 is blocked: runs after issue #11 (open)"
    assert repo.cards()["12"]["blocked_by"] == []  # the cached card is free
    repo.fake.reply("GET", f"{ISSUES}/12/links", 500)
    assert asked() == f"issue #12: its dependencies could not be read: {UNKNOWN_BAD}"


def test_the_words_say_gitlab(repo, monkeypatch):
    repo.add(7)
    repo.add(14, labels=[LABEL, repo.cfg.issues.in_progress_label])
    repo.refresh()

    assert synced_issues.leaves_text(repo.cfg, "7") == (
        "issue #7 leaves Backlog when it is closed or loses the 'agentflow' label on GitLab")
    assert synced_issues.TAKEN_GITLAB == ("carries the in-progress label, but no run on this machine is working on it: "
                                          "someone else may be. Remove the label on GitLab to free it")
    (taken,) = [c for c in backlog.snapshot(repo.cfg, repo.root)["cards"] if c["key"] == "issue:14"]
    assert taken["status"] == "taken" and taken["note"] == synced_issues.TAKEN_GITLAB
    with pytest.raises(backlog_cards.Refused) as refused:
        backlog.begin_start(repo.cfg, repo.root, "issue:14")
    assert str(refused.value) == f"issue #14 {synced_issues.TAKEN_GITLAB}"

    monkeypatch.setattr(module_queue, "module_lane", lambda cfg: "feature")
    job = backlog.begin_start(repo.cfg, repo.root, "issue:7")
    assert job.new_module == {"module": "issue-7", "responsibility": "GitLab issue #7", "deps": []}

    stateless = SimpleNamespace(issue_state=lambda repo, number: {})
    monkeypatch.setattr(tracker, "for_repo", lambda repo, cfg: stateless)
    assert module_queue.issue_is_closed(repo.cfg, repo.root, "7") == (None, "GitLab gave no state for issue #7")


def test_every_open_issue_leaves_when_closed_on_gitlab(flow_repo, served, monkeypatch):
    repo = make(flow_repo, served, monkeypatch, "gitlab", {"issues": {"sync_label": "*"}})

    assert synced_issues.leaves_text(repo.cfg, "7") == "issue #7 leaves Backlog when it is closed on GitLab"


# --------------------------------------------------------------------------- the page


def test_deps_at_never_reaches_the_page(board):
    board.add(1)
    board.fake.links[1] = [board.link(2)]
    dashboard.refresh_once(board.dash.server)
    assert board.cards()["1"]["deps_at"]

    for path in ("/api/board", "/api/board?lane=feature"):  # the Board's backlog cards; no GET /api/backlog exists
        status, _, body = board.dash.get(path)
        assert status == 200 and b'"issue:1"' in body and b"deps_at" not in body


def test_the_board_shows_gitlab_cards_and_no_alerts(board, monkeypatch):
    board.flow.configure({**PACK, "vuln": {"sync": True}, "lanes": ["feature", "bug", "eval", "design", "vuln"],
                          "backlog": {"claim_ref": "branch"}}, autopilot=True)
    board.dash.server.cfg = board.cfg
    assert board.cfg.vuln.sync and "vuln" in board.cfg.lanes
    synced: list[bool] = []
    real = backlog.sync_alerts
    monkeypatch.setattr(backlog, "sync_alerts", lambda cfg, repo: synced.append(cfg.vuln.sync) or real(cfg, repo))
    rows = [board.add(iid) for iid in (1, 2)]
    board.fake.reply("GET", ISSUES, 200, rows)
    board.fake.reply("GET", f"{ISSUES}/1/links", 429)
    add = {"op": "add_issue", "number": "1", "sha256": "0" * 64}
    ctx = SimpleNamespace(cfg=board.cfg, repo=board.root)

    def filtered() -> dict:
        return dashboard._board_hosts({"backlog": [{"kind": "alert"}, {"kind": "issue"}], "alerts_note": "a",
                                       "issues_note": "i"}, ctx)

    dashboard.refresh_once(board.dash.server)
    data = payload(board.dash.get("/api/board")[2])
    assert {"issue:1", "issue:2"} <= {card["key"] for card in data["backlog"]}
    assert data["issues_note"] == UNKNOWN_GITLAB
    assert True not in synced
    assert [card["kind"] for card in filtered()["backlog"]] == ["issue"]
    assert (filtered()["alerts_note"], filtered()["issues_note"]) == ("", "i")
    assert board.dash.post("/api/backlog/file", add)[0] == 409  # answered: this pack has no backlog file

    path = user_config_file()
    path.write_text(path.read_text(encoding="utf-8").replace("enabled: true", "enabled: false"), encoding="utf-8")
    data = payload(board.dash.get("/api/board")[2])
    assert not [card for card in data["backlog"] if card.get("kind") in ("issue", "alert")]
    assert data["issues_note"] == ""
    assert filtered()["backlog"] == [] and filtered()["issues_note"] == ""
    assert board.dash.post("/api/backlog/file", add)[0] == 404


def intake_spawn(flow):
    """`spawn_run` in this process: the run's own start, with its intake, as `flow.py run --detach` does it."""
    def spawn(repo, lane, params, *, to_phase=None, new_module=None, config=None) -> str:
        try:
            return start(flow.cfg, repo, lane, params, RunOptions(to_phase=to_phase, new_module=new_module)).id
        except (HostError, ValueError) as exc:
            raise module_queue.StartFailed(str(exc)) from None

    return spawn


@pytest.mark.parametrize("confidential", [False, True])
def test_a_card_starts_a_run(board, confidential):
    issue = board.add(7)
    dashboard.refresh_once(board.dash.server)
    issue["confidential"] = confidential  # after the refresh: the card is still on the board
    board.dash.server.spawn_run = intake_spawn(board.flow)

    status, _, body = board.dash.post("/api/backlog/start", {"item": "issue:7"})
    assert status == 202, body
    settle(board.dash)

    branches = run_git(board.root, "branch", "--format=%(refname:short)").split()
    if not confidential:
        (run,) = list_runs(board.root)
        assert run.state["params"]["issue"] == "7"
        return
    assert list_runs(board.root) == [] and sorted(branches) == ["main", "next"]
    assert run_git(board.flow.origin, "for-each-ref", "--format=%(refname)").split() == [
        "refs/heads/main", "refs/heads/next"]  # no claim either
    cards = {card["key"]: card for card in payload(board.dash.get("/api/board")[2])["backlog"]}
    assert cards["issue:7"]["failure"] == GITLAB_CONFIDENTIAL.format(number=7)


def test_the_page_escapes_an_issue_title(board):
    board.add(12, title="<img src=x onerror=alert(1)>")
    dashboard.refresh_once(board.dash.server)

    status, _, body = board.dash.get("/api/board")

    assert status == 200 and b"<img" not in body
    cards = {card["key"]: card for card in payload(body)["backlog"]}
    assert cards["issue:12"]["label"] == "#12 · <img src=x onerror=alert(1)>"
