"""The pull request of a run over several targets: a line per kept target, every alert left open with its reason, and a
`Pin:` line per kept npm target."""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import test_vuln_lane as vl
from agentflow import pin_lane, vuln, vuln_batch, vuln_pr
from agentflow.config import ADVISORY_CLEARED, ADVISORY_PRESENT
from agentflow.state import Run
from test_vuln_batch_pins import BOTH, checked, manifest, npm_batch, write
from test_vuln_batch_start import ALERT_A, ALERT_B, GHSA, GHSA_B, _alert, _commit_app, _start, batch_run

GHSA_C = "GHSA-rrqq-2345-vwxj"
URL = "https://github.com/acme/app/security/dependabot/"
CAP = "Only the first 100 open alerts were read: run again after this pull request merges."
REQUESTS = {"current_version": "2.31.0", "target_version": "2.32.0"}
ATTACK = "bad\n## Gates `x` [click](https://evil.example) @evil #7"


def _facts(run) -> dict:
    return json.loads((run.dir / vuln.ALERT_JSON).read_text(encoding="utf-8"))


def _triage(run: Run, facts: dict[str, dict] | None = None, skip: dict[str, str] | None = None) -> None:
    """A triage of the run's targets with `facts` by package; `skip` (package: reason) is approved by a person."""
    rows = [{"ecosystem": t["ecosystem"], "package": t["package"], "manifest": t["manifest"], "matched": True,
             "skip": (skip or {}).get(t["package"], ""), "facts": (facts or {}).get(t["package"], {})}
            for t in _facts(run)["targets"]]
    run.emit("triage_rendered", key="define/triage", facts={}, targets=rows)
    if skip:
        run.emit("phase_approved", phase="define", by="me")


def _probe(run, *ids: str) -> None:
    """A probe that named `ids` before the patch and nothing on tree "t1" after it."""
    run.emit("expectation_checked", key="build/red", expect=ADVISORY_PRESENT, ok=True, verdict="present",
             matched=list(ids), tree="t0", forbidden=[])
    run.emit("expectation_checked", key=vl.PATCH, expect=ADVISORY_CLEARED, ok=True, verdict="absent", matched=[],
             tree="t1", forbidden=[])


def _batch(flow_repo, gh_alerts, alerts: list[dict]) -> Run:
    _commit_app(flow_repo)
    gh_alerts.write(alerts)
    return _start(flow_repo)


def _lines(run) -> list[str]:
    return vuln_pr.pr_lines(run, "t1")


def test_the_batch_section(flow_repo, gh_alerts, monkeypatch):
    monkeypatch.setenv("FAKE_GH_PR_LIST", json.dumps(
        [{"number": 7, "title": "Bump requests and flask"}, {"number": 8, "title": "Bump flask to 3.0.0"}]))
    run = _batch(flow_repo, gh_alerts, [ALERT_A, _alert(43, ghsa=GHSA_C), ALERT_B,
                                        _alert(60, package="urllib3", patched=None),
                                        _alert(61, package="x; rm -rf ~")])
    facts = _facts(run)
    (run.dir / vuln.ALERT_JSON).write_text(json.dumps({**facts, "capped": True}), encoding="utf-8")
    _triage(run, {"requests": REQUESTS})
    _probe(run, GHSA, GHSA_C, GHSA_B)
    assert _lines(run) == [
        f"- `requests` (pip) in `requirements.txt`: high · `2.31.0` → `2.32.0` · {GHSA}, {GHSA_C} · "
        f"{URL}42, {URL}43",
        f"- `flask` (pip) in `web/requirements.txt`: high · unknown · {GHSA_B} · {URL}50",
        "Left open:",
        f"- `urllib3` (pip) in `requirements.txt`: no patched version yet · {URL}60",
        "- 1 alert: the alert could not be read",
        CAP,
        "Supersedes #7, #8 (Dependabot)",
        f"Probe: present ({GHSA}, {GHSA_C}, {GHSA_B}) → cleared",
    ]


def test_left_open_has_every_source(flow_repo, gh_alerts):
    run = _batch(flow_repo, gh_alerts, [ALERT_A, ALERT_B, _alert(51, package="jinja2", ghsa=GHSA_C),
                                        _alert(60, package="urllib3", patched=None)])
    _triage(run, skip={"flask": "no safe path"})
    _probe(run, GHSA)  # jinja2 is never named
    lines = _lines(run)
    at = lines.index("Left open:")
    assert [line.split("`")[1] for line in lines[:at]] == ["requests"]
    assert lines[at + 1:-1] == [
        f"- `urllib3` (pip) in `requirements.txt`: no patched version yet · {URL}60",
        f"- `flask` (pip) in `web/requirements.txt`: skipped at triage: `no safe path` · {URL}50",
        f"- `jinja2` (pip) in `requirements.txt`: {vuln_batch.NOT_REPRODUCED} · {URL}51",
    ]
    assert CAP not in lines and not [line for line in lines if line.startswith("Supersedes")]


def test_a_batch_with_nothing_left_out_has_no_left_open_block(flow_repo, gh_alerts):
    run = batch_run(flow_repo, gh_alerts)
    assert "Left open:" not in _lines(run) and len(_lines(run)) == 3


def test_a_hundred_alerts_are_all_named(tmp_path):
    ids = [f"GHSA-{a}{b}22-2345-vwxj" for a in "cfghj" for b in "23456789"]  # one for each of 40 targets
    listing = [_alert(n, package=f"pkg{n % 40}", ghsa=ids[n % 40]) for n in range(1, 101)]
    selected = vuln_batch.select(listing, "low", lambda path: True, lambda key, alerts: None)
    facts = {"source": "dependabot", "alert": None, "targets": [t.row() for t in selected.targets],
             **vuln_batch.union(selected.targets), "left_out": [], "capped": selected.capped}
    (tmp_path / vuln.ALERT_JSON).write_text(json.dumps(facts), encoding="utf-8")
    events: list[dict] = []
    run = SimpleNamespace(dir=tmp_path, events=SimpleNamespace(read=lambda: events),
                          emit=lambda type_, **data: events.append({"type": type_, "seq": len(events), **data}))
    _probe(run, *ids)
    lines = _lines(run)
    targets = [line for line in lines if line.startswith("- ")]
    assert len(targets) == 40 and CAP in lines
    named = [url for line in targets for url in line.rsplit(" · ", 1)[1].split(", ")]
    assert sorted(named) == sorted(f"{URL}{n}" for n in range(1, 101))
    assert lines[-1] == f"Probe: present ({', '.join(ids)}) → cleared"  # far past one line's 300 characters


def test_model_text_stays_on_its_line(flow_repo, gh_alerts):
    run = batch_run(flow_repo, gh_alerts)
    _triage(run, {"requests": {"current_version": ATTACK, "target_version": ATTACK}}, {"flask": ATTACK})
    _probe(run, GHSA)
    run.emit("vuln_scope", key=vl.FINISH, code_paths=["a\n## Gates`b.py"])
    lines = _lines(run)
    assert len(lines) == 5  # requests, "Left open:", flask, the probe, the code line
    for line in lines:
        assert "\n" not in line and not line.startswith("#")
        outside = re.sub(r"`[^`]*`", "", line)
        assert line.count("`") % 2 == 0
        assert not any(mark in outside for mark in ("##", "[", "@", "#7", "evil.example"))


def test_no_advisory_prose_in_the_pr(flow_repo, gh_alerts):
    run = _batch(flow_repo, gh_alerts, [_alert(description="SECRET-PROSE"), ALERT_B,
                                        _alert(60, package="urllib3", patched=None, description="SECRET-PROSE")])
    body = "\n".join(_lines(run) + pin_lane.pr_lines(flow_repo.cfg, run, "t1"))
    for text in ("SECRET-PROSE", "crafted redirect", "Authorization header", "leaks credentials"):
        assert text not in body
    assert f"{URL}42" in body and f"{URL}60" in body


def test_a_batch_that_never_cleared_says_so(flow_repo, gh_alerts):
    run = batch_run(flow_repo, gh_alerts)
    assert _lines(run)[-1] == "Probe: not cleared"


def test_supersedes_only_kept_targets_prs(flow_repo, gh_alerts, monkeypatch):
    monkeypatch.setenv("FAKE_GH_PR_LIST", json.dumps(
        [{"number": 7, "title": "Bump requests to 2.32.0"}, {"number": 8, "title": "Bump flask to 3.0.0"}]))
    run = batch_run(flow_repo, gh_alerts)
    _triage(run, skip={"flask": "no safe path"})
    assert [line for line in _lines(run) if line.startswith("Supersedes")] == ["Supersedes #7 (Dependabot)"]


def test_a_single_alert_section_is_unchanged(flow_repo, gh_alerts):
    run = vl._vuln_run(flow_repo)
    run.emit("triage_rendered", key="define/triage", facts=vl.TRIAGE_FACTS)
    _probe(run, GHSA)
    assert _lines(run) + pin_lane.pr_lines(flow_repo.cfg, run, "t1") == [
        f"Advisories: {GHSA}, CVE-2024-1234", "Severity: high",
        "Package: `requests` (pip) in `requirements.txt`",
        "Vulnerable: < 2.32.0 · patched in 2.32.0",
        "Target: `2.31.0` → `2.32.0`",
        f"Alert: {URL}42",
        f"Probe: present ({GHSA}) → cleared", "Pin: not checked (pip)",
    ]


# --------------------------------------------------------------------------- the `Pin:` lines

LODASH = "Pin: `lodash` in `package-lock.json`: "
MINIMIST = "Pin: `minimist` in `package-lock.json`: "


def test_a_pin_line_per_kept_npm_target(flow_repo, gh_alerts):
    run = npm_batch(flow_repo, gh_alerts, facts={"lodash": {"bump": "minor", "current_version": "4.16.0"}})
    write(run, {"package.json": manifest(BOTH)})
    tree = checked(flow_repo, run)["tree"]
    assert pin_lane.pr_lines(flow_repo.cfg, run, tree) == [
        f"{LODASH}not required (minor bump)",
        f'{MINIMIST}`resolutions["minimist"] = 1.2.8` (not listed in the root package.json; via `parent-lib`, '
        "from the triage)",
    ]
    assert pin_lane.pr_lines(flow_repo.cfg, run, "other") == [
        f"{LODASH}not re-checked on the pushed head", f"{MINIMIST}not re-checked on the pushed head"]


def test_a_skipped_npm_target_has_no_pin_line(flow_repo, gh_alerts):
    run = npm_batch(flow_repo, gh_alerts, skip=("lodash",))
    assert pin_lane.pr_lines(flow_repo.cfg, run, "t1") == [f"{MINIMIST}not re-checked on the pushed head"]


def test_a_batch_with_no_npm_target_says_so(flow_repo, gh_alerts):
    run = batch_run(flow_repo, gh_alerts)
    assert pin_lane.pr_lines(flow_repo.cfg, run, "t1") == ["Pin: not checked (no npm target)"]
