"""The Backlog with `vuln.batch`: every open Dependabot alert is one card, `alert:all`, and Start runs
`--all-alerts`."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import test_backlog
import test_dashboard
from agentflow import alert_cards, backlog, backlog_cards, vuln, vuln_batch, vuln_holds
from agentflow.backlog_cards import Refused
from agentflow.dashboard import refresh_once
from conftest import add_vuln_lane, js
from test_backlog import _gh_calls
from test_dashboard import payload, settle
from test_vuln import SIBLING, _alert
from test_vuln_batch_start import _finish, batch_run

SYNC = {"vuln": {"sync": True}}
FLASK = {"dependency.package.name": "flask", "dependency.manifest_path": "web/requirements.txt"}
LODASH = {"dependency.package.ecosystem": "npm", "dependency.package.name": "lodash",
          "dependency.manifest_path": "web/package.json"}
NO_PATCH = {"security_vulnerability.first_patched_version": None}
bk, abk, bdash = test_backlog.bk, test_backlog.abk, test_dashboard.bdash  # fixtures of those files


@pytest.fixture
def abk_batch(bk, gh_alerts):
    """`bk` with the vuln lane, `vuln.sync: true`, `vuln.batch` at its default and the fake `gh` serving
    `abk_batch.alerts`."""
    bk.fr.configure(patch={"vuln": {"probe": "ok", "sync": True}}, edit=add_vuln_lane)
    bk.alerts = gh_alerts
    return bk


@pytest.fixture
def adash_batch(bdash, gh_alerts):
    bdash.flow.configure(patch={"vuln": {"probe": "ok", "sync": True}}, edit=add_vuln_lane)
    bdash.server.cfg = bdash.flow.cfg
    bdash.alerts = gh_alerts
    return bdash


def _card(board) -> dict:
    return board.cards()["alert:all"]


def _pr_views(board) -> int:
    return sum(c[:2] == ["pr", "view"] for c in _gh_calls(board))


# --------------------------------------------------------------------------- the card


def test_three_packages_make_one_card(abk_batch, monkeypatch):
    monkeypatch.setenv("FAKE_GH_PR_LIST", json.dumps([{"number": 7, "title": "Bump requests from 2.31.0 to 2.32.0"}]))
    critical = {**FLASK, "security_advisory.severity": "critical"}
    abk_batch.alerts.write([_alert(42), SIBLING, _alert(44, **critical), _alert(45, **LODASH)])
    abk_batch.refresh()
    cards = [c for c in abk_batch.cards().values() if c["kind"] == "alert"]
    [card] = cards
    assert (card["key"], card["id"], card["label"], card["lane"]) == ("alert:all", "all", "Security alerts", "vuln")
    assert card["severity"] == "critical" and card["alerts"] == [42, 43, 44, 45] and card["packages"] == 3
    assert card["manifests"] == ["requirements.txt", "web/requirements.txt", "web/package.json"]
    assert card["dependabot_prs"] == [7] and card["removable"] is False
    assert (card["status"], card["note"]) == ("ready", "")


def test_no_open_alert_makes_no_card(abk_batch):
    abk_batch.alerts.write([])
    abk_batch.refresh()
    assert not [k for k in abk_batch.cards() if k.startswith("alert:")]
    with pytest.raises(Refused, match="no open alert"):
        backlog.begin_start(abk_batch.cfg, abk_batch.root, "alert:all")


def _groups(*, patched: bool = True) -> list[dict]:
    """`requests` (42), `flask` (50) and `lodash` (61, 62)."""
    extra = {} if patched else NO_PATCH
    listing = [_alert(42, **extra), _alert(50, **FLASK, **extra), _alert(61, **LODASH, **extra),
               _alert(62, **LODASH, **extra)]
    groups, _ = vuln.group_alerts(listing, "low")
    return [{**g, "dependabot_prs": []} for g in groups]


KEYS = {"requests": ("pip", "requests", "requirements.txt"), "flask": ("pip", "flask", "web/requirements.txt"),
        "lodash": ("npm", "lodash", "web/package.json")}


def _target(package: str, *alerts: int) -> vuln_batch.Target:
    return vuln_batch.Target(*KEYS[package], "high", (), alerts, (), ())


def _left(*alerts: int) -> vuln_batch.LeftOut:
    return vuln_batch.LeftOut(*KEYS["flask"], alerts, (), (), "skipped")


def _hold(run_id: str, *targets, left=(), live=False, batch=False, number=7, state="OPEN",
          started=None) -> vuln_holds.Hold:
    pr = None if live else vuln_holds.Pr(state, number)
    return vuln_holds.Hold(run_id, live, batch, pr, tuple(targets), tuple(left), started)


def _batch(*targets, **keys) -> vuln_holds.Hold:
    return _hold("r1", *targets, batch=True, **keys)


EVERY = (_target("requests", 42), _target("flask", 50), _target("lodash", 61, 62))


@pytest.mark.parametrize("hold,status,note", [
    pytest.param([_batch(*EVERY, live=True)], "in_progress", "run r1 holds it", id="live-batch"),
    pytest.param([_batch(_target("requests", 42), left=[_left(50)])], "in_progress",
                 "2 new alerts waiting on PR #7 · 1 left open by run r1", id="new-and-left"),
    pytest.param([_batch(_target("requests", 42), _target("lodash", 61))], "in_progress",
                 "2 new alerts waiting on PR #7", id="two-new"),
    pytest.param([_batch(_target("requests", 42), _target("lodash", 61, 62))], "in_progress",
                 "1 new alert waiting on PR #7", id="one-new"),
    pytest.param([_batch(_target("requests", 42), _target("lodash", 61, 62), left=[_left(50, 99)])], "in_progress",
                 "1 left open by run r1", id="one-left-and-a-closed-one"),
    pytest.param([_batch(_target("requests", 42), left=[_left(50, 61, 62)])], "in_progress",
                 "3 left open by run r1", id="three-left"),
    pytest.param([_batch(*EVERY)], "in_progress", "PR #7 is open", id="nothing-new"),
    pytest.param([_batch(*EVERY, state="", number=None)], "in_progress", "its PR is open", id="unread"),
    pytest.param([_batch(*EVERY[:2], number=None)], "in_progress", "2 new alerts waiting on its PR",
                 id="no-number"),
    pytest.param([_batch()], "in_progress", "PR #7 is open", id="unreadable-facts"),
    pytest.param([_hold("r1", *EVERY[:2], live=True), _hold("r2", EVERY[2])], "in_progress", "held by run r2",
                 id="all-held"),
    pytest.param([_hold("r1", EVERY[0])], "ready", "1 package held by run r1", id="one-held"),
    pytest.param([_hold("r1", EVERY[0]), _hold("r2", EVERY[2], live=True)], "ready", "2 packages held by run r2",
                 id="two-held"),
    pytest.param([_hold("r1", live=True, started=62)], "ready", "1 package held by run r1", id="no-facts-yet"),
    pytest.param([_hold("r1", left=[_left(50)])], "ready", "", id="a-single-run-s-left-open-is-free"),
    pytest.param([], "ready", "", id="free"),
])
def test_batch_card_status(hold, status, note):
    card = alert_cards.batch_card(_groups(), hold)
    assert (card["status"], card["note"]) == (status, note)


def test_batch_card_without_a_patched_version():
    card = alert_cards.batch_card(_groups(patched=False), [])
    assert (card["status"], card["note"]) == ("no_fix", "no patched version yet")
    assert alert_cards.batch_card([], []) is None


# --------------------------------------------------------------------------- starting


def test_start_runs_all_alerts(abk_batch):
    abk_batch.alerts.write([_alert(42), _alert(44, **FLASK)])
    abk_batch.refresh()
    job = backlog.begin_start(abk_batch.cfg, abk_batch.root, "alert:all")
    assert (job.params, job.lane, job.label) == ({"all_alerts": True}, "vuln", "all open alerts")
    item = backlog_cards.Backlog.load(abk_batch.root).alert_overlay("all")
    assert (item.params, item.key, item.label) == ({"alert": "all"}, "alert:all", "all open alerts")
    assert _card(abk_batch)["status"] == "starting"
    with pytest.raises(Refused, match="alert:all is already starting"):
        backlog.begin_start(abk_batch.cfg, abk_batch.root, "alert:all")
    assert backlog.run_start(abk_batch.cfg, abk_batch.root, job, spawn=abk_batch.spawn)


@pytest.mark.parametrize("key", ["alert:ALL", "alert:all ", "alert:all;rm", "issue:all"])
def test_only_the_literal_all_is_a_new_key(key):
    with pytest.raises(backlog_cards.Invalid):
        backlog.parse_key(key)


def test_a_live_batch_run_holds_the_card(abk_batch):
    run = batch_run(abk_batch.fr, abk_batch.alerts, SYNC)
    abk_batch.refresh()
    assert (_card(abk_batch)["status"], _card(abk_batch)["note"]) == ("in_progress", f"run {run.id} holds it")
    with pytest.raises(Refused, match=run.id):
        backlog.begin_start(abk_batch.cfg, abk_batch.root, "alert:all")
    choices = backlog.snapshot(abk_batch.cfg, abk_batch.root)["after_choices"]
    assert {"key": f"run:{run.id}", "label": "all open alerts", "kind": "run"} in choices


def test_start_is_refused_while_the_pr_is_open(adash_batch, monkeypatch):
    run = batch_run(adash_batch.flow, adash_batch.alerts, SYNC)
    adash_batch.server.cfg = adash_batch.flow.cfg
    _finish(run)
    refresh_once(adash_batch.server)
    code, _, body = adash_batch.post("/api/backlog/start", {"item": "alert:all"})
    assert code == 409 and "PR #42" in payload(body)["error"]
    assert adash_batch.post("/api/backlog/start", {"item": "alert:42"})[0] == 409
    monkeypatch.setenv("FAKE_GH_STATE", "MERGED")
    adash_batch.alerts.write([_alert(42, **NO_PATCH)])
    refresh_once(adash_batch.server)
    code, _, body = adash_batch.post("/api/backlog/start", {"item": "alert:all"})
    assert code == 409 and "no patched version yet" in payload(body)["error"]
    settle(adash_batch)
    assert adash_batch.fake.calls == []


def test_the_batch_card_cannot_be_removed(adash_batch):
    code, _, body = adash_batch.post("/api/backlog/remove", {"item": "alert:all"})
    assert code == 409 and payload(body)["error"] == (
        "the alert card leaves Backlog when Dependabot closes the alerts, or when vuln.sync is turned off")


# --------------------------------------------------------------------------- the pull request's state


def test_a_merged_pr_frees_every_open_alert(abk_batch, monkeypatch):
    run = batch_run(abk_batch.fr, abk_batch.alerts, SYNC)
    _finish(run)
    abk_batch.refresh()
    assert (_card(abk_batch)["status"], _card(abk_batch)["note"]) == ("in_progress", "PR #42 is open")
    monkeypatch.setenv("FAKE_GH_STATE", "MERGED")
    abk_batch.refresh()
    assert (_card(abk_batch)["status"], _card(abk_batch)["note"]) == ("ready", "")
    assert backlog._load_state(abk_batch.root)["alert_prs"] == {run.id: {"state": "MERGED", "number": 42}}
    views = _pr_views(abk_batch)
    abk_batch.refresh()
    assert _pr_views(abk_batch) == views  # a merged pull request is not read again
    assert _card(abk_batch)["status"] == "ready"


def test_a_failed_pr_read_keeps_the_hold(abk_batch, monkeypatch):
    run = batch_run(abk_batch.fr, abk_batch.alerts, SYNC)
    _finish(run)
    abk_batch.refresh()
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "pr view")
    abk_batch.refresh()
    assert (_card(abk_batch)["status"], _card(abk_batch)["note"]) == ("in_progress", "PR #42 is open")
    assert backlog._load_state(abk_batch.root)["alert_prs"] == {run.id: {"state": "OPEN", "number": 42}}


def test_at_most_ten_pr_states_are_read_newest_first(tmp_path, monkeypatch):
    runs = [SimpleNamespace(id=f"r{n:02}", dir=tmp_path / "none",
                            state={"pipeline": "vuln", "status": "done", "pr_url": "https://x/pull/1"})
            for n in range(12)]
    read: list[str] = []

    def merged(cfg, run):
        read.append(run.id)
        return vuln_holds.Pr("MERGED", 3)

    monkeypatch.setattr(vuln_holds, "read_pr", merged)
    first = alert_cards.pr_states(None, runs, None)
    assert read == [f"r{n:02}" for n in range(11, 1, -1)]
    assert first["r00"] == first["r01"] == {"state": "", "number": None}
    read.clear()
    second = alert_cards.pr_states(None, runs, first)
    assert read == ["r01", "r00"]
    assert set(second) == {r.id for r in runs} and {e["state"] for e in second.values()} == {"MERGED"}


@pytest.mark.parametrize("end", ["failed", "cancelled", "archived"])
def test_a_failed_cancelled_or_archived_batch_holds_nothing(abk_batch, end):
    run = batch_run(abk_batch.fr, abk_batch.alerts, SYNC)
    if end == "failed":
        run.emit("run_failed", reason="x")
    elif end == "cancelled":
        run.emit("run_cancelled", by="t")
    else:
        _finish(run)
        run.emit("run_archived", by="t")
    abk_batch.refresh()
    assert (_card(abk_batch)["status"], _card(abk_batch)["note"]) == ("ready", "")


def test_a_tampered_pr_cache_is_ignored(abk_batch):
    run = batch_run(abk_batch.fr, abk_batch.alerts, SYNC)
    _finish(run)
    abk_batch.refresh()
    for tampered in ({run.id: {"state": "MERGED; rm", "number": "7"}}, {run.id: {"state": "MERGED", "number": "7"}},
                     {run.id: {"state": "MERGED", "number": True}}, {run.id: {"state": "MERGED", "number": -1}},
                     {run.id: {"state": ["MERGED"], "number": 7}}, {run.id: "MERGED"}, "MERGED", ["MERGED"]):
        backlog._save_state(abk_batch.root, alert_prs=tampered)
        assert (_card(abk_batch)["status"], _card(abk_batch)["note"]) == ("in_progress", "its PR is open"), tampered
    backlog._save_state(abk_batch.root, alert_prs={run.id: {"state": "MERGED", "number": 7}})
    assert _card(abk_batch)["status"] == "ready"  # a well-formed entry is what is read


def test_the_snapshot_runs_no_gh(abk_batch):
    run = batch_run(abk_batch.fr, abk_batch.alerts, SYNC)
    _finish(run)
    abk_batch.refresh()
    before = _gh_calls(abk_batch)
    assert _card(abk_batch)["status"] == "in_progress"
    with pytest.raises(Refused):
        backlog.begin_start(abk_batch.cfg, abk_batch.root, "alert:all")
    assert _gh_calls(abk_batch) == before


# --------------------------------------------------------------------------- vuln.batch off


def test_batch_off_still_honours_a_live_batch_run(abk):
    run = batch_run(abk.fr, abk.alerts, {"vuln": {"sync": True, "batch": False}})
    abk.refresh()
    cards = abk.cards()
    assert "alert:all" not in cards
    for key in ("alert:42", "alert:50"):
        assert cards[key]["status"] == "in_progress" and run.id in cards[key]["note"]
        with pytest.raises(Refused, match=run.id):
            backlog.begin_start(abk.cfg, abk.root, key)
    with pytest.raises(Refused, match="vuln.batch is off"):
        backlog.begin_start(abk.cfg, abk.root, "alert:all")
    _finish(run)  # done, its alerts still open: it holds each of its targets
    assert [abk.cards()[k]["status"] for k in ("alert:42", "alert:50")] == ["in_progress", "in_progress"]


def test_batch_off_reads_no_pr_state(abk):
    run = batch_run(abk.fr, abk.alerts, {"vuln": {"sync": True, "batch": False}})
    _finish(run)
    before = len(_gh_calls(abk))
    abk.refresh()
    assert [c[:2] for c in _gh_calls(abk)[before:]] == [
        ["api", "repos/{owner}/{repo}/dependabot/alerts?state=open&severity=low,medium,high,critical&per_page=100"],
        ["pr", "list"]]


# --------------------------------------------------------------------------- the board


def test_board_lines_of_the_batch_card():
    item = {"alerts": [1, 2, 3, 4, 5], "packages": 3, "manifests": ["requirements.txt", "web/package.json"],
            "dependabot_prs": [7]}
    assert js(["board.js"], "alertLines(args)", item) == [
        "5 alerts in 3 packages", "requirements.txt, web/package.json", "Dependabot PR #7 open"]
    one = {"alerts": [1], "packages": 1, "manifests": list("abcdefg"), "dependabot_prs": []}
    assert js(["board.js"], "alertLines(args)", one) == ["1 alert in 1 package", "a, b, c, d, e and 2 more"]
    assert js(["board.js"], "alertLines(args)", {**one, "manifests": list("abcde")})[1] == "a, b, c, d, e"
    group = {"alerts": [42, 43], "manifest": "requirements.txt", "dependabot_prs": [7]}
    assert js(["board.js"], "alertLines(args)", group) == ["2 alerts · requirements.txt", "Dependabot PR #7 open"]
