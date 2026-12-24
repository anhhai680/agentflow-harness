"""`agentflow run vuln --all-alerts`: one run for every open Dependabot alert, and the holds of the runs beside it."""
from __future__ import annotations

import copy
import json
import sys

import pytest

from agentflow import flow, intake, module_queue, pipeline, vuln, vuln_holds, vuln_start
from agentflow.state import Run, list_runs, runs_root
from conftest import VULN_ALERT, add_vuln_lane, deep_merge, run_git
from test_vuln_lane import AUDIT, VULN_PATCH

GHSA, GHSA_B = "GHSA-cfgh-2345-vwxj", "GHSA-mmpq-2345-vwxj"
PR_URL = "https://github.com/example/repo/pull/42"
CAPPED = "only the first 100 open alerts were read: run again after this pull request merges"
# AUDIT, plus `flask` below 3.0.0 in web/requirements.txt under its own id.
AUDIT2 = AUDIT.replace("    sys.exit(1)\n", "    bad = True\n").replace(
    "print('No known vulnerabilities found')\n",
    "other = open('web/requirements.txt', encoding='utf-8').read()\n"
    "found = re.search(r'flask==(\\d+)\\.(\\d+)\\.(\\d+)', other)\n"
    "if found and tuple(map(int, found.groups())) < (3, 0, 0):\n"
    f"    print('flask 2.0.0 {GHSA_B} Flask session leak')\n"
    "    bad = True\n"
    "if 'bad' in globals():\n"
    "    sys.exit(1)\n"
    "print('No known vulnerabilities found')\n")


def _alert(number: int = 42, *, package: str = "requests", manifest: str = "requirements.txt", ghsa: str = GHSA,
           patched: str | None = "2.32.0", description: str | None = None) -> dict:
    data = copy.deepcopy(VULN_ALERT)
    data["number"] = number
    data["html_url"] = f"https://github.com/acme/app/security/dependabot/{number}"
    data["dependency"] = {"package": {"ecosystem": "pip", "name": package}, "manifest_path": manifest}
    data["security_advisory"].update(ghsa_id=ghsa, cve_id=None, identifiers=[])
    if description is not None:
        data["security_advisory"]["description"] = description
    data["security_vulnerability"]["first_patched_version"] = None if patched is None else {"identifier": patched}
    return data


ALERT_A = _alert()
ALERT_B = _alert(50, package="flask", manifest="web/requirements.txt", ghsa=GHSA_B, patched="3.0.0")


def _commit_app(flow_repo, patch: dict | None = None) -> None:
    for name, text in (("audit.py", AUDIT2), ("requirements.txt", "requests==2.31.0\n"),
                       ("web/requirements.txt", "flask==2.0.0\n")):
        path = flow_repo.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
    run_git(flow_repo.root, "add", "audit.py", "requirements.txt", "web/requirements.txt")
    run_git(flow_repo.root, "commit", "-q", "-m", "two apps")
    flow_repo.configure(patch=deep_merge(VULN_PATCH, patch or {}), edit=add_vuln_lane)


def _start(flow_repo, params: dict | None = None, lane: str = "vuln") -> Run:
    return pipeline.start(flow_repo.cfg, flow_repo.root, lane, params or {"all_alerts": True}, pipeline.RunOptions())


def batch_run(flow_repo, gh_alerts, patch: dict | None = None) -> Run:
    """A run over alerts 42 (`requests`, requirements.txt) and 50 (`flask`, web/requirements.txt), with `AUDIT2`."""
    _commit_app(flow_repo, patch)
    gh_alerts.write([ALERT_A, ALERT_B])
    return _start(flow_repo)


def _finish(run: Run) -> None:
    run.emit("pr_opened", url=PR_URL, key="ship/finish")
    run.emit("run_finished")


def _run_names(flow_repo) -> list[str]:
    root = runs_root(flow_repo.root)
    return sorted(p.name for p in root.iterdir() if p.is_dir()) if root.exists() else []


def _facts(run: Run) -> dict:
    return json.loads((run.dir / vuln.ALERT_JSON).read_text(encoding="utf-8"))


def _warnings(flow_repo, run: Run) -> list[str]:
    return [e["text"] for e in flow_repo.events(run, "intake_warning")]


def _listings(gh_alerts) -> list[list[str]]:
    return [c for c in gh_alerts.calls() if c[:1] == ["api"]]


# --------------------------------------------------------------------------- intake


def test_two_packages_make_one_run(flow_repo, gh_alerts):
    run = batch_run(flow_repo, gh_alerts)
    params = run.state["params"]
    assert params["all_alerts"] is True and "alert" not in params
    assert params["advisory_ids"] == [GHSA, GHSA_B]
    assert run.state["branch"] == "flow/vuln/batch-ghsa-cfgh-2345-vwxj"
    facts = _facts(run)
    assert facts["alert"] is None and facts["source"] == "dependabot"
    assert [(t["package"], t["manifest"], t["alerts"]) for t in facts["targets"]] == [
        ("requests", "requirements.txt", [42]), ("flask", "web/requirements.txt", [50])]
    assert facts["alerts"] == [42, 50] and facts["ids"] == [GHSA, GHSA_B] and facts["severity"] == "high"
    assert facts["left_out"] == [] and facts["capped"] is False and facts["dependabot_prs"] == []
    assert len(_listings(gh_alerts)) == 1
    [event] = flow_repo.events(run, "vuln_alert_read")
    assert event["alerts"] == [42, 50] and event["targets"] == facts["targets"]


def test_dependabot_prs_are_named_per_target_from_one_call(flow_repo, gh_alerts, monkeypatch):
    monkeypatch.setenv("FAKE_GH_PR_LIST", json.dumps([{"number": 7, "title": "Bump flask to 3.0.0"}]))
    run = batch_run(flow_repo, gh_alerts)
    facts = _facts(run)
    assert [t["dependabot_prs"] for t in facts["targets"]] == [[], [7]] and facts["dependabot_prs"] == [7]
    assert _warnings(flow_repo, run) == ["Dependabot PR #7 is open for flask; this run's PR will supersede it"]
    assert len([c for c in gh_alerts.calls() if c[:2] == ["pr", "list"]]) == 1


def test_a_failed_pr_list_warns_and_does_not_refuse(flow_repo, gh_alerts, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "pr list")
    run = batch_run(flow_repo, gh_alerts)
    [warning] = _warnings(flow_repo, run)
    assert "Dependabot pull requests could not be read" in warning
    assert _facts(run)["dependabot_prs"] == []


def test_left_out_alerts_warn_and_do_not_refuse(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    gh_alerts.write([ALERT_A, _alert(43, package="urllib3", patched=None),
                     _alert(44, manifest="gone/requirements.txt"), _alert(45, package="x; rm -rf ~")])
    run = _start(flow_repo)
    left = _facts(run)["left_out"]
    assert [(o["alerts"], o["reason"]) for o in left] == [
        ([43], "no patched version yet"), ([44], "the manifest is not a file at project.fork_from"),
        ([45], "the alert could not be read")]
    warnings = _warnings(flow_repo, run)
    assert len(warnings) == 3
    for warning, number, entry in zip(warnings, (43, 44, 45), left):
        assert f"#{number}" in warning and entry["reason"] in warning
    assert [t["alerts"] for t in _facts(run)["targets"]] == [[42]]


def test_a_manifest_is_read_at_the_fork_commit_and_only_once(flow_repo, gh_alerts, monkeypatch):
    from agentflow import gitops

    _commit_app(flow_repo)
    (flow_repo.root / "uncommitted.txt").write_text("requests==2.31.0\n", encoding="utf-8")
    gh_alerts.write([ALERT_A, _alert(43, package="urllib3"), _alert(44, manifest="uncommitted.txt")])
    read, real = [], gitops.read_blob

    def spy(repo, sha, path, limit):
        read.append(path)
        return real(repo, sha, path, limit)

    monkeypatch.setattr(gitops, "read_blob", spy)
    files = vuln_start.gather_all(flow_repo.cfg, flow_repo.root, flow_repo.cfg.project.fork_from)[1]
    assert [o["alerts"] for o in json.loads(files[vuln.ALERT_JSON])["left_out"]] == [[44]]
    assert read.count("requirements.txt") == 1


def test_an_empty_batch_refuses_and_leaves_no_run(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    gh_alerts.write([_alert(43, patched=None), _alert(44, manifest="gone/requirements.txt")])
    with pytest.raises(ValueError) as refused:
        _start(flow_repo)
    text = str(refused.value)
    assert "#43" in text and "no patched version yet" in text
    assert "#44" in text and "not a file at project.fork_from" in text
    assert _run_names(flow_repo) == []


def test_no_open_alert_refuses(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    gh_alerts.write([])
    with pytest.raises(ValueError, match="no open Dependabot alert"):
        _start(flow_repo)
    assert _run_names(flow_repo) == []


def test_the_cap_is_said(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    gh_alerts.write([_alert(n) for n in range(1, 101)])
    run = _start(flow_repo)
    assert CAPPED in _warnings(flow_repo, run)
    assert _facts(run)["capped"] is True


def test_alert_md_is_data_and_cut(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    gh_alerts.write([_alert(description="d" * 5000), ALERT_B])
    run = _start(flow_repo)
    text = (run.dir / vuln.ALERT_FILE).read_text(encoding="utf-8")
    assert text.startswith(intake.DATA_NOTE)
    assert "d" * 2000 + " […]" in text and "d" * 2001 not in text
    assert "## requests (pip) in requirements.txt" in text and "## flask (pip) in web/requirements.txt" in text
    assert "- Patched in: 3.0.0" in text
    events = json.dumps(run.events.read())
    assert "ddddd" not in events and "ddddd" not in (run.dir / vuln.ALERT_JSON).read_text(encoding="utf-8")


def test_a_refused_listing_keeps_the_permission_hint(flow_repo, gh_alerts, monkeypatch):
    _commit_app(flow_repo)
    monkeypatch.setenv("FAKE_GH_ALERTS_STATUS", "403")
    with pytest.raises(Exception, match="The alert must exist"):
        _start(flow_repo)
    assert _run_names(flow_repo) == []


def test_source_off_refuses_before_any_call(flow_repo, gh_alerts):
    _commit_app(flow_repo, {"vuln": {"source": ""}})
    with pytest.raises(ValueError, match="vuln.source is off"):
        _start(flow_repo)
    assert gh_alerts.calls() == [] and _run_names(flow_repo) == []


# --------------------------------------------------------------------------- the start checks


@pytest.mark.parametrize("params", [{"alert": "42"}, {"advisory": GHSA}, {"package": "x"}])
def test_all_alerts_stands_alone(flow_repo, gh_alerts, params):
    _commit_app(flow_repo)
    with pytest.raises(ValueError, match="--all-alerts"):
        _start(flow_repo, {"all_alerts": True, **params})
    assert gh_alerts.calls() == [] and _run_names(flow_repo) == []


def test_all_alerts_is_for_the_vuln_lane(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    with pytest.raises(ValueError, match="--all-alerts"):
        _start(flow_repo, lane="bug")
    assert gh_alerts.calls() == [] and _run_names(flow_repo) == []


def test_the_vuln_lane_names_all_alerts_among_its_starts(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    with pytest.raises(ValueError, match="run vuln --all-alerts"):
        _start(flow_repo, {"task": "x"})


# --------------------------------------------------------------------------- holds


def test_a_live_batch_refuses_a_second(flow_repo, gh_alerts):
    first = batch_run(flow_repo, gh_alerts)
    with pytest.raises(ValueError, match=first.id):
        _start(flow_repo)
    assert _run_names(flow_repo) == [first.id]


@pytest.mark.parametrize("state,refused", [("OPEN", True), ("MERGED", False), ("CLOSED", False)])
def test_a_start_reads_the_pr_state_fresh(flow_repo, gh_alerts, monkeypatch, state, refused):
    first = batch_run(flow_repo, gh_alerts)
    _finish(first)
    monkeypatch.setenv("FAKE_GH_STATE", state)
    if refused:
        with pytest.raises(ValueError, match=first.id):
            _start(flow_repo)
        assert _run_names(flow_repo) == [first.id]
    else:
        assert _start(flow_repo).id != first.id


def test_a_pr_that_cannot_be_read_keeps_the_hold(flow_repo, gh_alerts, monkeypatch):
    first = batch_run(flow_repo, gh_alerts)
    _finish(first)
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "pr view")
    with pytest.raises(ValueError) as refused:
        _start(flow_repo)
    text = str(refused.value)
    assert "merge or close" in text and f"agentflow archive {first.id}" in text


def test_a_single_run_holds_its_target_only(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    gh_alerts.write([ALERT_A, ALERT_B])
    single = _start(flow_repo, {"alert": "42"})
    run = _start(flow_repo)
    facts = _facts(run)
    assert [t["package"] for t in facts["targets"]] == ["flask"]
    assert [(o["alerts"], o["reason"]) for o in facts["left_out"]] == [([42], f"held by run {single.id}")]


def test_a_live_run_with_no_facts_holds_the_alert_it_started_with(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    gh_alerts.write([ALERT_A, ALERT_B])
    single = _start(flow_repo, {"alert": "42"})
    (single.dir / vuln.ALERT_JSON).write_text("{", encoding="utf-8")
    facts = _facts(_start(flow_repo))
    assert [(o["alerts"], o["reason"]) for o in facts["left_out"]] == [([42], f"held by run {single.id}")]


def test_holds_lists_each_holding_run_oldest_first(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    gh_alerts.write([ALERT_A, ALERT_B])
    done = _start(flow_repo, {"alert": "42"})
    _finish(done)
    live = _start(flow_repo, {"alert": "50"})
    read: list[str] = []

    def reader(run):
        read.append(run.id)
        return vuln_holds.Pr("OPEN", 42)

    runs = list_runs(flow_repo.root)
    found = vuln_holds.holds(runs, reader)
    assert [h.run_id for h in found] == [r.id for r in runs]
    by_id = {h.run_id: (h.live, h.batch, h.pr, h.started_alert, [t.package for t in h.targets]) for h in found}
    assert by_id == {done.id: (False, False, vuln_holds.Pr("OPEN", 42), 42, ["requests"]),
                     live.id: (True, False, None, 50, ["flask"])}
    assert read == [done.id]  # only a done run's pull request is read


@pytest.mark.parametrize("end", ["merged", "closed", "no_pr", "failed", "cancelled", "archived"])
def test_a_finished_or_abandoned_run_holds_nothing(flow_repo, gh_alerts, end):
    _commit_app(flow_repo)
    gh_alerts.write([ALERT_A])
    run = _start(flow_repo, {"alert": "42"})
    if end in ("merged", "closed"):
        _finish(run)
    elif end == "no_pr":
        run.emit("run_finished")
    elif end == "failed":
        run.emit("run_failed", reason="x")
    elif end == "cancelled":
        run.emit("run_cancelled", by="t")
    else:
        _finish(run)
        run.emit("run_archived", by="t")
    state = "CLOSED" if end == "closed" else "MERGED" if end == "merged" else "OPEN"
    assert vuln_holds.holds(list_runs(flow_repo.root), lambda r: vuln_holds.Pr(state, 42)) == []


def test_read_pr_never_raises(flow_repo, gh_alerts, monkeypatch):
    run = batch_run(flow_repo, gh_alerts)
    assert vuln_holds.read_pr(flow_repo.cfg, run) == vuln_holds.Pr("", None)  # no pull request
    _finish(run)
    assert vuln_holds.read_pr(flow_repo.cfg, run) == vuln_holds.Pr("OPEN", 42)
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    assert vuln_holds.read_pr(flow_repo.cfg, run) == vuln_holds.Pr("", None)


@pytest.mark.parametrize("batch", [True, False])
def test_alert_n_still_starts_beside_a_batch_setting(flow_repo, gh_alerts, batch):
    first = batch_run(flow_repo, gh_alerts, {"vuln": {"batch": batch}})
    assert flow_repo.cfg.vuln.batch is batch
    single = _start(flow_repo, {"alert": "42"})
    assert single.id != first.id and single.state["params"]["alert"] == "42"


def test_the_later_of_two_racing_batches_stops(flow_repo, gh_alerts):
    _commit_app(flow_repo)
    params = {"all_alerts": True, "slug": "batch-x"}
    first = Run.create(flow_repo.cfg, flow_repo.root, "vuln", dict(params))
    second = Run.create(flow_repo.cfg, flow_repo.root, "vuln", dict(params))
    vuln_start.refuse_second_batch(first)
    with pytest.raises(ValueError, match=first.id):
        intake.save(second, {"x.md": b"x"})
    assert not (second.dir / "x.md").exists()


def test_a_single_alert_run_is_never_refused_as_a_second_batch(flow_repo, gh_alerts):
    batch_run(flow_repo, gh_alerts)
    single = Run.create(flow_repo.cfg, flow_repo.root, "vuln", {"alert": "42", "slug": "s"})
    vuln_start.refuse_second_batch(single)


# --------------------------------------------------------------------------- the CLI and the spawn


def test_cli_flag_explain_and_spawn(flow_repo, gh_alerts, capsys, tmp_path):
    _commit_app(flow_repo)
    config = str(flow_repo.cfg.path)
    assert flow.main(["run", "vuln", "--all-alerts", "--dry-run", "--config", config]) == 0
    assert _run_names(flow_repo) == []
    assert "dry run: vuln {'all_alerts': True}" in capsys.readouterr().out
    assert flow.main(["explain", "vuln", "--all-alerts", "--config", config]) == 0
    out = capsys.readouterr().out
    assert out.startswith('explain vuln {"all_alerts": true}') and "advisory_red" in out
    assert gh_alerts.calls() == []

    seen = tmp_path / "argv.json"
    child = f"import json,sys; open({str(seen)!r}, 'w').write(json.dumps(sys.argv[1:])); print('Started r1 in x on y.')"
    assert module_queue.spawn_run(flow_repo.root, "vuln", {"all_alerts": True},
                                  command=[sys.executable, "-c", child]) == "r1"
    assert json.loads(seen.read_text(encoding="utf-8")) == ["run", "vuln", "--all-alerts", "--detach"]
