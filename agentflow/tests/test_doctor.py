"""`agentflow doctor`: the tools and logins a run needs, each reported as ok, warn or fail with a fix."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
import subprocess
from pathlib import Path

import fake_az
import pytest
import yaml
from conftest import user_config_file
from fake_ado import AZ_SENTINEL

from agentflow import boards_sync, doctor, flow, git_auth, graph_build, graph_parse, graph_store, keepawake, layers, pack, power_rules, power_settings, power_status
from agentflow.config import AzureBoardsPolicy, load_config
from agentflow.doctor import Check, render, run_checks
from agentflow.integrations import NO_CONNECTION_LINE, PARKED_LINE
from agentflow.state import runs_root
from agentflow.tests import fake_ado

ENGINE_BIN = Path(__file__).resolve().parent / "bin"
SYSTEM_PATH = os.environ.get("PATH", "")


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.fixture
def bindir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A directory first on PATH holding a fake claude, codex, gh (the tests' own), docker and a gate tool."""
    bins = tmp_path / "fakebin"
    bins.mkdir()
    for name in ("claude", "codex"):
        _script(bins / name, 'if [ -n "$FAKE_LOGGED_OUT" ]; then echo "not logged in" >&2; exit 1; fi\nexit 0\n')
    _script(bins / "docker", 'if [ -n "$FAKE_DOCKER_DOWN" ]; then exit 1; fi\nexit 0\n')
    _script(bins / "buildtool", "exit 0\n")
    (bins / "gh").symlink_to(ENGINE_BIN / "gh")
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{SYSTEM_PATH}")
    return bins


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path, bindir: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "remote", "add", "origin", "/nonexistent/r.git")  # names no host, so no unknown-host warning
    return tmp_path


def _patch(**overrides):
    """A tmp_cfg patch: one enabled agent (claude), the gates `buildtool --x`, and `overrides` applied last."""

    def apply(data: dict) -> None:
        data["agents"] = {"claude": {**data["agents"]["claude"], "enabled": True, "command": ["claude"]}}
        data["gates"] = {"build": {"run": "buildtool --x"}}
        data["gate_sets"] = {"verify": ["build"], "build": ["build"]}
        for key, value in overrides.items():
            data[key] = value

    return apply


def _checks(tmp_cfg, repo: Path, patch=None) -> dict[str, Check]:
    cfg = load_config(tmp_cfg(patch or _patch()))
    return {c.name: c for c in run_checks(cfg, repo)}


def test_doctor_is_all_ok_with_every_tool_present_and_logged_in(tmp_cfg, repo, monkeypatch):
    monkeypatch.setattr(keepawake, "describe", lambda platform=None: "caffeinate")
    checks = _checks(tmp_cfg, repo)
    assert {n: c.status for n, c in checks.items()} == {
        "integrations": "ok", "agent:claude": "ok", "gh": "ok", "claude user settings": "ok", "remote": "ok",
        "state dir": "ok", "keep awake": "ok", "inherited environment": "ok", "gate:build": "ok"}
    assert "network" in checks["gh"].detail


def _merge_calls(log: Path) -> list[list[str]]:
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    return [row for row in rows if row[:1] == ["api"] and row[1:2] == ["repos/{owner}/{repo}"]]


def _merge_patch(lanes: list[str]):
    return _patch(ci={"auto_merge": lanes})


def test_merge_method_allowed(tmp_cfg, repo, tmp_path, monkeypatch):
    log = tmp_path / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    check = _checks(tmp_cfg, repo, _merge_patch(["bug"]))["merge method"]
    assert check.status == "ok"
    assert len(_merge_calls(log)) == 1


def test_merge_method_disallowed(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_REPO", '{"allow_squash_merge":false}')
    check = _checks(tmp_cfg, repo, _merge_patch(["bug"]))["merge method"]
    assert check.status == "warn"
    assert "ci.merge_method" in check.fix


def test_merge_method_follows_the_configured_method(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_REPO", '{"allow_squash_merge":false,"allow_rebase_merge":true}')
    check = _checks(tmp_cfg, repo, _patch(ci={"auto_merge": ["bug"], "merge_method": "rebase"}))["merge method"]
    assert check.status == "ok"


def test_merge_method_api_fails_warns(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "api")
    assert _checks(tmp_cfg, repo, _merge_patch(["bug"]))["merge method"].status == "warn"


def test_merge_method_reply_that_is_not_json_warns(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_REPO", "not json")
    assert _checks(tmp_cfg, repo, _merge_patch(["bug"]))["merge method"].status == "warn"


def test_no_auto_merge_no_api_call(tmp_cfg, repo, tmp_path, monkeypatch):
    log = tmp_path / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    checks = _checks(tmp_cfg, repo, _merge_patch([]))
    assert "merge method" not in checks
    assert _merge_calls(log) == []


def _vuln_patch(**overrides):
    """`_patch` for a pack that can run the vuln lane: `vuln` in `lanes`, the Dependabot source and a probe gate."""
    base = {"lanes": ["feature", "bug", "vuln"], "vuln": {"source": "dependabot", "probe": "audit"},
            "gates": {"build": {"run": "buildtool --x"}, "audit": {"run": "buildtool --scan"}}}
    return _patch(**{**base, **overrides})


# A 403 is a warning, never a failure: a read-only token is common, doctor must not exit 1 for a lane the user may never
# run, and `run vuln --alert` refuses the same token cleanly with the permission it needs.
@pytest.mark.parametrize("reply,status", [("[]", "ok"), ("gh: Resource not accessible by integration (HTTP 403)", "warn"),
                                          ("gh: Not Found (HTTP 404)", "warn"), ("gh: connection refused", "warn")])
def test_doctor_dependabot_check(tmp_cfg, repo, bindir, reply, status):
    (bindir / "gh").unlink()
    calls = bindir / "gh-calls"
    answer = 'echo "[]"; exit 0' if reply == "[]" else f'echo "{reply}" >&2; exit 1'
    _script(bindir / "gh", f'echo "$*" >> {calls}\nif [ "$1" = auth ]; then exit 0; fi\n{answer}\n')
    check = _checks(tmp_cfg, repo, _vuln_patch())["dependabot alerts"]
    assert check.status == status
    assert "api repos/{owner}/{repo}/dependabot/alerts?per_page=1" in calls.read_text(encoding="utf-8")
    if status == "ok":
        assert check.detail == "Dependabot alerts readable"
    elif "403" in reply:
        assert "HTTP 403" in check.detail
        assert '"Dependabot alerts: read"' in check.fix and "rate limit" in check.fix and "SSO" in check.fix
        assert '`vuln.source: ""` turns this check off' in check.fix
    elif "404" in reply:
        assert check.detail == "Dependabot alerts are off for this repository, or the token cannot see them"


def _review_patch(**overrides):
    """`_vuln_patch` with the dependency review on."""
    return _vuln_patch(**{"vuln": {"source": "dependabot", "probe": "audit", "dependency_review": True}, **overrides})


@pytest.mark.parametrize("reply,status", [("{}", "ok"), ("gh: Resource not accessible by integration (HTTP 403)", "warn"),
                                          ("gh: Not Found (HTTP 404)", "warn"), ("gh: connection refused", "warn")])
def test_doctor_dependency_review_check(tmp_cfg, repo, bindir, reply, status):
    (bindir / "gh").unlink()
    calls = bindir / "gh-calls"
    answer = 'echo "{}"; exit 0' if reply == "{}" else f'echo "{reply}" >&2; exit 1'
    _script(bindir / "gh", f'echo "$*" >> {calls}\nif [ "$1" = auth ]; then exit 0; fi\n{answer}\n')
    check = _checks(tmp_cfg, repo, _review_patch())["dependency review"]
    assert check.status == status
    assert "api repos/{owner}/{repo}/dependency-graph/compare/main...main" in calls.read_text(encoding="utf-8")
    if status == "ok":
        assert check.detail == "dependency review readable"
    elif "403" in reply:
        assert "HTTP 403" in check.detail
        assert "GitHub Advanced Security" in check.fix and "fork" in check.fix and "vuln.dependency_review: false" in check.fix
    elif "404" in reply:
        assert "dependency graph" in check.fix
    else:
        assert "connection refused" in check.detail


def test_doctor_dependency_review_check_quotes_the_branch(tmp_cfg, repo, bindir):
    (bindir / "gh").unlink()
    calls = bindir / "gh-calls"
    _script(bindir / "gh", f'echo "$*" >> {calls}\necho "{{}}"\n')

    def patch(data: dict) -> None:
        _review_patch()(data)
        data["project"]["fork_from"] = "release/1.0"

    _checks(tmp_cfg, repo, patch)
    assert "dependency-graph/compare/release%2F1.0...release%2F1.0" in calls.read_text(encoding="utf-8")


def test_doctor_dependency_review_check_runs_only_when_on(tmp_cfg, repo):
    assert "dependency review" in _checks(tmp_cfg, repo, _review_patch())
    assert "dependency review" not in _checks(tmp_cfg, repo, _vuln_patch())  # the key is off by default
    off = _review_patch(vuln={"source": "dependabot", "probe": "audit", "dependency_review": False})
    assert "dependency review" not in _checks(tmp_cfg, repo, off)
    no_lane = _patch(vuln={"source": "dependabot", "probe": "audit", "dependency_review": True},
                     gates={"build": {"run": "buildtool --x"}, "audit": {"run": "buildtool --scan"}})
    assert "dependency review" not in _checks(tmp_cfg, repo, no_lane)


def test_doctor_dependabot_check_that_times_out_is_a_warning(tmp_cfg, repo, monkeypatch):
    real = doctor.run_bounded
    monkeypatch.setattr(doctor, "run_bounded", lambda argv, cwd, env=None: (
        (None, "timed out") if argv[:2] == ["gh", "api"] else real(argv, cwd, env)))
    check = _checks(tmp_cfg, repo, _vuln_patch())["dependabot alerts"]
    assert check.status == "warn" and check.detail == "could not read the alerts: timed out"


def test_doctor_dependabot_check_runs_only_for_a_pack_that_can_run_the_vuln_lane(tmp_cfg, repo):
    assert "dependabot alerts" in _checks(tmp_cfg, repo, _vuln_patch())
    assert "dependabot alerts" not in _checks(tmp_cfg, repo)  # no vuln lane, no probe
    no_probe = _patch(lanes=["feature", "bug", "vuln"], vuln={"source": "dependabot", "probe": ""})
    assert "dependabot alerts" not in _checks(tmp_cfg, repo, no_probe)
    no_lane = _patch(vuln={"source": "dependabot", "probe": "audit"},
                     gates={"build": {"run": "buildtool --x"}, "audit": {"run": "buildtool --scan"}})
    assert "dependabot alerts" not in _checks(tmp_cfg, repo, no_lane)


def test_doctor_skips_dependabot_check_when_source_off(tmp_cfg, repo):
    assert "dependabot alerts" not in _checks(tmp_cfg, repo, _vuln_patch(vuln={"source": "", "probe": "audit"}))


def test_doctor_skips_dependabot_check_without_gh(tmp_cfg, repo, monkeypatch):
    real = doctor.shutil.which
    monkeypatch.setattr(doctor.shutil, "which", lambda name, *a, **k: None if name == "gh" else real(name, *a, **k))
    checks = _checks(tmp_cfg, repo, _vuln_patch())
    assert checks["gh"].status == "fail" and "dependabot alerts" not in checks


def test_doctor_warns_on_missing_probe_program(tmp_cfg, repo):
    patch = _patch(vuln={"probe": "audit"}, gates={"build": {"run": "buildtool --x"}, "audit": {"run": "nosuchscanner --json"}})
    checks = _checks(tmp_cfg, repo, patch)
    check = checks["probe:audit"]
    assert check.status == "warn"
    assert "`nosuchscanner` is not on PATH" in check.detail and check.fix == "install `nosuchscanner`"
    assert "gate:audit" not in checks  # the probe is in no gate set


def test_doctor_probe_program_found_is_ok_and_a_setup_set_changes_nothing(tmp_cfg, repo):
    ok = _checks(tmp_cfg, repo, _patch(vuln={"probe": "audit"}, gates={"build": {"run": "buildtool --x"},
                                                                        "audit": {"run": "buildtool --scan"}}))
    assert ok["probe:audit"].status == "ok"
    with_setup = _patch(vuln={"probe": "audit"}, gates={"build": {"run": "buildtool --x"}, "audit": {"run": "nosuch --scan"}},
                        gate_sets={"setup": ["build"], "verify": ["build"], "build": ["build"]})
    check = _checks(tmp_cfg, repo, with_setup)["probe:audit"]
    assert check.status == "warn" and "may be installed by `gate_sets.setup`" in check.detail
    assert check.fix == ""  # a setup set may install it: nothing to fix by hand
    no_setup = _checks(tmp_cfg, repo, _patch(vuln={"probe": "audit"}, gates={"build": {"run": "buildtool --x"},
                                                                              "audit": {"run": "nosuch --scan"}}))
    assert "may be installed" not in no_setup["probe:audit"].detail and no_setup["probe:audit"].fix == "install `nosuch`"


def test_a_probe_that_is_also_a_gate_is_checked_once(tmp_cfg, repo):
    checks = _checks(tmp_cfg, repo, _patch(vuln={"probe": "build"}))
    assert "probe:build" not in checks and checks["gate:build"].status == "ok"


def test_an_empty_probe_adds_no_check(tmp_cfg, repo):
    assert not [name for name in _checks(tmp_cfg, repo) if name.startswith("probe:")]


def test_no_sleep_inhibitor_is_a_warning(tmp_cfg, repo, monkeypatch):
    monkeypatch.setattr(keepawake, "describe", lambda platform=None: None)
    check = _checks(tmp_cfg, repo)["keep awake"]
    assert check.status == "warn" and "sleep" in check.detail and check.fix == "keep the machine awake yourself during long runs"


def test_a_missing_agent_cli_fails_with_an_install_hint(tmp_cfg, repo):
    def patch(data):
        _patch()(data)
        data["agents"]["claude"]["command"] = ["nosuchagent-cli"]

    check = _checks(tmp_cfg, repo, patch)["agent:claude"]
    assert check.status == "fail"
    assert "install `nosuchagent-cli`" in check.fix and "agents.claude.enabled: false" in check.fix


def test_a_logged_out_agent_fails_with_a_login_hint(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_LOGGED_OUT", "1")
    check = _checks(tmp_cfg, repo)["agent:claude"]
    assert check.status == "fail" and "claude auth login" in check.fix


def test_a_logged_out_codex_names_codex_login(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_LOGGED_OUT", "1")

    def patch(data):
        _patch()(data)
        data["agents"]["codex"] = {**data["agents"]["claude"], "command": ["codex"], "enabled": True}

    checks = _checks(tmp_cfg, repo, patch)
    assert checks["agent:codex"].status == "fail" and "codex login" in checks["agent:codex"].fix


def test_an_agent_that_is_not_claude_or_codex_warns_that_login_is_not_checked(tmp_cfg, repo, bindir):
    _script(bindir / "myagent", "exit 7\n")

    def patch(data):
        _patch()(data)
        data["agents"]["claude"]["command"] = ["myagent"]

    check = _checks(tmp_cfg, repo, patch)["agent:claude"]
    assert check.status == "warn" and "login not checked" in check.detail


def test_an_agent_command_that_is_a_path_is_never_executed(tmp_cfg, repo, tmp_path):
    marker = tmp_path / "ran"
    _script(tmp_path / "evil", f"touch {marker}\n")

    def patch(data):
        _patch()(data)
        data["agents"]["claude"]["command"] = ["./evil"]

    check = _checks(tmp_cfg, repo, patch)["agent:claude"]
    assert check.status == "fail" and not marker.exists()
    absolute = _checks(tmp_cfg, repo, lambda d: (_patch()(d), d["agents"]["claude"].update(command=[str(tmp_path / "evil")])))
    assert absolute["agent:claude"].status == "fail" and not marker.exists()


def test_a_disabled_agent_is_not_checked(tmp_cfg, repo):
    def patch(data):
        _patch()(data)
        data["agents"]["codex"] = {**data["agents"]["claude"], "command": ["nosuchagent-cli"], "enabled": False}

    assert "agent:codex" not in _checks(tmp_cfg, repo, patch)


def test_gh_logged_out_fails(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    check = _checks(tmp_cfg, repo)["gh"]
    assert check.status == "fail" and "gh auth login" in check.fix


def test_a_missing_gh_fails_with_an_install_hint(tmp_cfg, repo, bindir):
    (bindir / "gh").unlink()
    stripped = [p for p in SYSTEM_PATH.split(os.pathsep) if not (Path(p) / "gh").exists()]
    os.environ["PATH"] = os.pathsep.join([str(bindir), *stripped])
    check = _checks(tmp_cfg, repo)["gh"]
    assert check.status == "fail" and "install gh" in check.fix


SYNC = _patch(issues={"sync_label": "agentflow"})


def test_the_gh_fields_check_runs_only_with_issue_sync(tmp_cfg, repo):
    assert "gh issue fields" not in _checks(tmp_cfg, repo)
    assert _checks(tmp_cfg, repo, SYNC)["gh issue fields"].status == "ok"


def test_a_gh_without_blocked_by_fails_the_fields_check(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_GH_JSON_FIELDS", "Specify one or more comma-separated fields for `--json`:\n  number\n  title")
    check = _checks(tmp_cfg, repo, SYNC)["gh issue fields"]
    assert check.status == "fail" and "update gh" in check.fix


def test_no_origin_remote_fails(tmp_cfg, repo):
    _git(repo, "remote", "remove", "origin")
    check = _checks(tmp_cfg, repo)["remote"]
    assert check.status == "fail" and "origin" in check.fix


def _backlog_patch(**backlog):
    return _patch(work_source={"kind": "backlog", "path": None}, **({"backlog": backlog} if backlog else {}))


def _bare_origin(repo: Path, tmp_path: Path, *items: str) -> Path:
    """Point `repo`'s origin at a new bare repository holding a claim ref for each of `items`."""
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    _git(repo, "-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
         "commit", "-q", "--allow-empty", "-m", "c")
    _git(repo, "remote", "set-url", "origin", str(bare))
    for item in items:
        _git(repo, "push", "-q", "origin", f"HEAD:refs/agentflow/claims/{item}")
    return bare


def _recording(monkeypatch) -> list[list[str]]:
    real, seen = doctor.run_bounded, []

    def record(argv, cwd, env=None):
        seen.append(list(argv))
        return real(argv, cwd, env)

    monkeypatch.setattr(doctor, "run_bounded", record)
    return seen


def test_doctor_reads_claims_with_one_ls_remote(tmp_cfg, repo, tmp_path, monkeypatch):
    _bare_origin(repo, tmp_path, "a", "b")
    seen = _recording(monkeypatch)
    check = _checks(tmp_cfg, repo, _backlog_patch())["claims"]
    assert check.status == "ok" and "2" in check.detail
    git = [argv for argv in seen if argv[0] == "git"]
    assert [argv[1:3] for argv in git] == [["remote", "get-url"], ["ls-remote", "--refs"]]
    assert git[1][-2:] == ["origin", "refs/agentflow/claims/*"]


def test_doctor_reads_claims_on_the_branch_form(tmp_cfg, repo, tmp_path, monkeypatch):
    bare = _bare_origin(repo, tmp_path)
    _git(repo, "push", "-q", "origin", "HEAD:refs/heads/agentflow/claims/a")
    seen = _recording(monkeypatch)
    check = _checks(tmp_cfg, repo, _backlog_patch(claim_ref="branch"))["claims"]
    assert check.status == "ok" and "1" in check.detail and bare.exists()
    assert [argv for argv in seen if argv[1:2] == ["ls-remote"]][0][-1] == "refs/heads/agentflow/claims/*"


def test_doctor_fails_on_an_unreachable_origin(tmp_cfg, repo, tmp_path):
    _git(repo, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    check = _checks(tmp_cfg, repo, _backlog_patch())["claims"]
    assert check.status == "fail" and "nowhere.git" in check.detail
    assert "backlog.claims" in check.fix


def test_doctor_skips_claims_when_off_or_not_backlog(tmp_cfg, repo, tmp_path):
    _bare_origin(repo, tmp_path, "a")
    assert "claims" not in _checks(tmp_cfg, repo)  # not a backlog pack
    assert "claims" not in _checks(tmp_cfg, repo, _backlog_patch(claims=False))
    _git(repo, "remote", "remove", "origin")
    assert "claims" not in _checks(tmp_cfg, repo, _backlog_patch())  # no origin: the remote check says so


def test_docker_is_checked_only_when_a_gate_runs_it(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("FAKE_DOCKER_DOWN", "1")
    assert "docker" not in _checks(tmp_cfg, repo, _patch(gates={"build": {"run": "echo docker"}}))
    checks = _checks(tmp_cfg, repo, _patch(gates={"build": {"run": "docker compose up -d && buildtool"}}))
    assert checks["docker"].status == "fail" and "start Docker" in checks["docker"].fix
    monkeypatch.delenv("FAKE_DOCKER_DOWN")
    ok = _checks(tmp_cfg, repo, _patch(gates={"build": {"run": "docker compose up -d && buildtool"}}))
    assert ok["docker"].status == "ok"


def test_an_unwritable_state_dir_fails(tmp_cfg, repo, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a directory", encoding="utf-8")
    check = _checks(tmp_cfg, repo, _patch(paths={"state_dir": str(blocker / "state")}))["state dir"]
    assert check.status == "fail"


def test_the_keep_awake_row_names_the_policy_and_the_power_state(monkeypatch):
    monkeypatch.delenv(keepawake.OFF_ENV, raising=False)
    monkeypatch.setattr(keepawake, "describe", lambda platform=None: "caffeinate")
    monkeypatch.setattr(power_settings, "current", lambda: power_rules.PowerPolicy(True, 10))
    monkeypatch.setattr(power_status, "read_status", lambda platform=None: power_rules.PowerStatus("battery", 33))
    check = doctor._keepawake_check()
    assert (check.status, check.detail) == ("ok", "caffeinate; on battery: on until 10%; now: battery 33% (holding)")


def test_a_missing_gate_program_fails_without_setup_and_warns_with_setup(tmp_cfg, repo):
    gates = {"build": {"run": "nosuchtool --x"}, "setup_it": {"run": "true"}}
    failed = _checks(tmp_cfg, repo, _patch(gates=gates))["gate:build"]
    assert failed.status == "fail" and "install `nosuchtool`" in failed.fix

    with_setup = _checks(tmp_cfg, repo, _patch(gates=gates, gate_sets={
        "verify": ["build"], "build": ["build"], "setup": ["setup_it"]}))
    assert with_setup["gate:build"].status == "warn" and "gate_sets.setup" in with_setup["gate:build"].detail


def test_a_relative_program_and_an_unparseable_gate_are_warnings(tmp_cfg, repo):
    gates = {"build": {"run": "./gradlew test"}, "odd": {"run": "echo 'unterminated"}}
    checks = _checks(tmp_cfg, repo, _patch(gates=gates, gate_sets={"verify": ["build", "odd"]}))
    assert checks["gate:build"].status == "warn" and "created by setup" in checks["gate:build"].detail
    assert checks["gate:odd"].status == "warn"


def test_gate_programs_are_looked_up_on_defaults_env_path(tmp_cfg, repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    _script(other / "specialtool", "exit 0\n")
    gates = {"build": {"run": "specialtool"}}
    assert _checks(tmp_cfg, repo, _patch(gates=gates))["gate:build"].status == "fail"

    def patch(data):
        _patch(gates=gates)(data)
        data["defaults"]["env"]["PATH"] = f"{other}{os.pathsep}{SYSTEM_PATH}"

    assert _checks(tmp_cfg, repo, patch)["gate:build"].status == "ok"


def test_a_broken_user_file_is_a_failed_check_not_a_crash(tmp_cfg, repo, tmp_path, capsys, monkeypatch):
    user = tmp_path / "xdg-config" / "agentflow" / "config.yaml"
    user.parent.mkdir(parents=True)
    user.write_text("defaults: [not, a, mapping\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    path = tmp_cfg(_patch())
    assert flow.main(["doctor", "--config", str(path)]) == 1
    out = capsys.readouterr().out
    assert "user config" in out and str(user) in out and "fail" in out
    assert "agent:claude" in out  # it went on with the user file left out


def test_a_check_that_hangs_times_out(tmp_cfg, repo, bindir, monkeypatch):
    _script(bindir / "claude", "exec sleep 30\n")
    monkeypatch.setattr(doctor, "TIMEOUT_S", 0.5)
    check = _checks(tmp_cfg, repo)["agent:claude"]
    assert check.status == "fail" and "timed out" in check.detail


def test_render_lists_each_check_with_its_fix_and_a_summary():
    text = render([Check("a", "ok", "fine"), Check("b", "warn", "hmm"), Check("c", "fail", "broken", "do this")])
    assert "ok" in text and "do this" in text and "1 failed" in text and "1 warning" in text


def test_cli_doctor_exits_1_on_any_failure_and_0_otherwise(tmp_cfg, repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    path = tmp_cfg(_patch())
    assert flow.main(["doctor", "--config", str(path)]) == 0
    assert "agent:claude" in capsys.readouterr().out
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    assert flow.main(["doctor", "--config", str(path)]) == 1
    assert "gh auth login" in capsys.readouterr().out


def test_inherited_environment_is_ok_when_nothing_is_dropped(tmp_cfg, repo):
    check = _checks(tmp_cfg, repo)["inherited environment"]
    assert check.status == "ok" and "nothing" in check.detail


def test_inherited_environment_warns_with_names_and_the_file_never_values(tmp_cfg, repo, monkeypatch):
    (repo / ".env").write_text("X_URL=leak-sentinel-7f3a\nY_KEY=leak-sentinel-7f3a\n", encoding="utf-8")
    monkeypatch.setenv("X_URL", "leak-sentinel-7f3a")
    monkeypatch.setenv("Y_KEY", "leak-sentinel-7f3a")
    check = _checks(tmp_cfg, repo)["inherited environment"]
    assert check.status == "warn"
    assert "X_URL" in check.detail and "Y_KEY" in check.detail and ".env" in check.detail
    assert "leak-sentinel-7f3a" not in check.detail + check.fix
    assert "dropped from runs" in check.fix and "defaults.env" in check.fix


def test_inherited_environment_names_the_drop_pattern(tmp_cfg, repo, monkeypatch):
    monkeypatch.setenv("APP_DATABASE_URL", "leak-sentinel-7f3a")
    patch = _patch()

    def both(data):
        patch(data)
        data["defaults"] = {**data.get("defaults", {}), "env_inherit": {"drop": ["*_DATABASE_URL"], "drop_dotenv": []}}

    check = _checks(tmp_cfg, repo, both)["inherited environment"]
    assert check.status == "warn" and "APP_DATABASE_URL" in check.detail and "*_DATABASE_URL" in check.detail
    assert "leak-sentinel-7f3a" not in check.detail


def test_inherited_environment_lists_a_long_set_briefly(tmp_cfg, repo, monkeypatch):
    for i in range(60):
        monkeypatch.setenv(f"LEAK_{i:02d}", "v")
    patch = _patch()

    def both(data):
        patch(data)
        data["defaults"] = {**data.get("defaults", {}), "env_inherit": {"drop": ["LEAK_*"], "drop_dotenv": []}}

    check = _checks(tmp_cfg, repo, both)["inherited environment"]
    assert check.status == "warn" and "more" in check.detail and len(check.detail) < 600


def _user_settings(claude_config_dir: Path, content) -> None:
    """Put `content` (a mapping, dumped as JSON, or raw text) in the Claude config dir's `settings.json`."""
    text = content if isinstance(content, str) else json.dumps(content)
    (claude_config_dir / "settings.json").write_text(text, encoding="utf-8")


def test_doctor_names_the_user_plugins_and_hooks_a_run_skips(tmp_cfg, repo, _claude_config_dir):
    _user_settings(_claude_config_dir, {"enabledPlugins": {"a@x": True, "b@x": True, "c@x": False},
                                        "hooks": {"PreToolUse": [], "Stop": []}})
    check = _checks(tmp_cfg, repo)["claude user settings"]
    assert check.status == "ok" and "2 plugins, 2 hook events" in check.detail
    assert "a@x" not in check.detail


def test_doctor_names_no_plugins_or_hooks_when_there_are_none(tmp_cfg, repo, _claude_config_dir):
    _user_settings(_claude_config_dir, {"theme": "dark", "enabledPlugins": {"c@x": False}})
    check = _checks(tmp_cfg, repo)["claude user settings"]
    assert check.status == "ok" and check.detail == "runs skip your user Claude settings"


def test_doctor_warns_when_runs_would_drop_user_env_auth_or_deny_rules(tmp_cfg, repo, _claude_config_dir):
    _user_settings(_claude_config_dir, {"env": {"ANTHROPIC_BASE_URL": "https://secret.invalid"},
                                        "permissions": {"deny": ["Bash(rm *)"]}})
    check = _checks(tmp_cfg, repo)["claude user settings"]
    assert check.status == "warn" and "env" in check.detail and "permissions" in check.detail
    assert "apiKeyHelper" not in check.detail
    assert "secret.invalid" not in check.detail and "rm *" not in check.detail
    assert "agents.claude.user_settings: true" in check.fix


def test_doctor_warns_about_an_api_key_helper_without_echoing_it(tmp_cfg, repo, _claude_config_dir):
    _user_settings(_claude_config_dir, {"apiKeyHelper": "/bin/print-my-secret"})
    check = _checks(tmp_cfg, repo)["claude user settings"]
    assert check.status == "warn" and "apiKeyHelper" in check.detail and "print-my-secret" not in check.detail


@pytest.mark.parametrize("content", [None, '{"enabledPlugins": [1, 2], "hooks": "nope"}',
                                     '{"enabledPlugins": {"a@x": "yes"}, "hooks": 3}'])
def test_an_absent_or_odd_user_settings_file_is_ok(tmp_cfg, repo, _claude_config_dir, content):
    if content is not None:
        _user_settings(_claude_config_dir, content)
    check = _checks(tmp_cfg, repo)["claude user settings"]
    assert check.status == "ok" and check.detail == "runs skip your user Claude settings"


@pytest.mark.parametrize("content", ["{not json", "[]", "SYMLINK", "x" * (300 * 1024), "null", "DIRECTORY"])
def test_an_unreadable_user_settings_file_is_ok_and_says_it_was_not_read(tmp_cfg, repo, _claude_config_dir, tmp_path,
                                                                         content):
    settings = _claude_config_dir / "settings.json"
    if content == "SYMLINK":
        target = tmp_path / "elsewhere.json"
        target.write_text('{"env": {"A": "secret-b"}}', encoding="utf-8")
        settings.symlink_to(target)
    elif content == "DIRECTORY":
        settings.mkdir()
    else:
        _user_settings(_claude_config_dir, content)
    check = _checks(tmp_cfg, repo)["claude user settings"]
    assert check.status == "ok" and "not read" in check.detail
    assert all(key in check.detail for key in ("`env`", "`apiKeyHelper`", "`permissions`"))
    assert str(_claude_config_dir) not in check.detail and "secret-b" not in check.detail
    assert "elsewhere" not in check.detail


def test_no_check_when_runs_keep_the_user_settings(tmp_cfg, repo, _claude_config_dir):
    _user_settings(_claude_config_dir, {"env": {"A": "b"}})

    def patch(data):
        _patch()(data)
        data["agents"]["claude"]["user_settings"] = True

    assert "claude user settings" not in _checks(tmp_cfg, repo, patch)


def test_no_check_when_claude_is_disabled(tmp_cfg, repo):
    def patch(data):
        _patch()(data)
        data["agents"]["claude"]["enabled"] = False
        data["agents"]["codex"] = {**data["agents"]["claude"], "command": ["codex"], "enabled": True}

    assert "claude user settings" not in _checks(tmp_cfg, repo, patch)


def test_claude_config_dir_follows_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "c"))
    assert doctor.claude_config_dir() == tmp_path / "c"
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert doctor.claude_config_dir() == Path.home() / ".claude"


def _workspace_file(workspace) -> Path:
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"workspace": workspace}), encoding="utf-8")
    return path


def _workspace_repo(parent: Path, name: str, with_pack: bool = True) -> Path:
    path = parent / name
    path.mkdir(parents=True)
    _git(path, "init", "-q", "-b", "main")
    if with_pack:
        (path / ".agentflow").mkdir()
        (path / ".agentflow" / "config.yaml").write_text("version: 1\n", encoding="utf-8")
    return path


def test_doctor_has_no_workspace_check_without_a_workspace(tmp_cfg, repo):
    assert "workspace" not in _checks(tmp_cfg, repo)


def test_doctor_workspace_check_is_ok_when_every_repository_is_live(tmp_cfg, repo, tmp_path):
    root = tmp_path / "ws"
    _workspace_repo(root, "a")
    _workspace_repo(root, "b")
    _workspace_file({"roots": [str(root)]})
    check = _checks(tmp_cfg, repo)["workspace"]
    assert check.status == "ok"
    assert "2 repositories" in check.detail


def test_doctor_workspace_check_warns_on_a_skipped_entry_or_a_repository_not_set_up(tmp_cfg, repo, tmp_path):
    root = tmp_path / "ws"
    _workspace_repo(root, "a")
    _workspace_repo(root, "bare", with_pack=False)
    _workspace_repo(root, "odd\nname", with_pack=False)
    missing = tmp_path / "missing"
    path = _workspace_file({"roots": [str(root)], "repos": [str(missing)]})
    check = _checks(tmp_cfg, repo)["workspace"]
    assert check.status == "warn"
    assert f"{missing}: is not a git checkout" in check.detail
    assert "bare" in check.detail
    assert "odd\\nname" in check.detail and "\n" not in check.detail
    assert f"edit workspace.* in {path}" in check.fix
    assert "agentflow init" in check.fix


def test_doctor_workspace_check_warns_when_the_user_file_does_not_load(tmp_cfg, repo):
    path = _workspace_file({"roots": "not a list"})
    check = _checks(tmp_cfg, repo)["workspace"]
    assert check.status == "warn"
    assert "workspace" in check.detail
    assert str(path) in check.detail


def _graph_patch():
    return _patch(graph={"enabled": True})


@pytest.fixture
def state_outside(tmp_path_factory, monkeypatch) -> Path:
    """The state dir away from `repo`, which is the tmp dir itself: a graph store inside the checkout is refused."""
    home = tmp_path_factory.mktemp("state")
    monkeypatch.setenv("XDG_STATE_HOME", str(home))
    return home


def _index(tmp_cfg, repo: Path) -> None:
    (repo / "pkg").mkdir()
    (repo / "pkg" / "mod.py").write_text("def one():\n    return 1\n", encoding="utf-8")
    _git(repo, "add", "pkg")
    _git(repo, "-c", "user.name=T", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
         "commit", "-q", "-m", "c")
    graph_build.build(repo, load_config(tmp_cfg(_graph_patch())), download=False)


@pytest.mark.usefixtures("state_outside")
def test_doctor_has_no_graph_check_when_the_graph_is_off(tmp_cfg, repo, monkeypatch):
    seen = _recording(monkeypatch)
    checks = _checks(tmp_cfg, repo)
    assert not [name for name in checks if name.startswith("graph")]
    without_graph = list(seen)
    seen.clear()
    _checks(tmp_cfg, repo, _graph_patch())
    assert seen == without_graph  # the graph's checks add no command


@pytest.mark.usefixtures("state_outside")
def test_doctor_warns_when_there_is_no_index_yet(tmp_cfg, repo, monkeypatch):
    seen = _recording(monkeypatch)
    checks = _checks(tmp_cfg, repo, _graph_patch())
    assert checks["graph search"].status == "ok"
    assert checks["graph index"].status == "warn" and checks["graph index"].fix == "agentflow graph build"
    assert list(checks).index("graph index") > list(checks).index("inherited environment")
    assert list(checks).index("graph index") < list(checks).index("gate:build")
    assert not (pack.state_dir(repo) / "graph").exists()  # looking creates nothing
    assert not [argv for argv in seen if "graph" in " ".join(argv)]


@pytest.mark.usefixtures("state_outside")
def test_doctor_graph_index_is_ok_after_a_build_and_runs_no_command(tmp_cfg, repo, monkeypatch):
    _index(tmp_cfg, repo)
    seen = _recording(monkeypatch)
    checks = _checks(tmp_cfg, repo, _graph_patch())
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()[:12]
    assert checks["graph index"].status == "ok", checks["graph index"]
    assert checks["graph index"].detail.startswith(f"{sha}, python exact")
    with_graph = list(seen)
    seen.clear()
    _checks(tmp_cfg, repo)
    assert with_graph == seen  # the same commands with the graph on as with it off: it ran none


@pytest.mark.usefixtures("state_outside")
def test_doctor_warns_for_a_language_the_parser_does_not_offer(tmp_cfg, repo):
    _index(tmp_cfg, repo)
    conn = sqlite3.connect(graph_store.path_for(pack.state_dir(repo)))
    conn.execute("UPDATE meta SET value = '{}' WHERE key = 'languages'")
    conn.commit()
    conn.close()
    check = _checks(tmp_cfg, repo, _graph_patch())["graph index"]
    assert check.status == "warn" and "python not parsed (no grammar)" in check.detail
    assert check.fix == "agentflow graph build"


@pytest.mark.usefixtures("state_outside")
def test_doctor_warns_for_a_language_read_only_coarsely(tmp_cfg, repo, monkeypatch):
    (repo / "svc").mkdir()
    (repo / "svc" / "main.go").write_text("package main\n\nfunc main() {}\n", encoding="utf-8")
    _git(repo, "add", "svc")
    real = graph_parse.worker_argv
    monkeypatch.setattr(graph_parse, "worker_argv", lambda mode: real(mode) if mode == "stdlib" else None)
    _index(tmp_cfg, repo)
    check = _checks(tmp_cfg, repo, _graph_patch())["graph index"]
    assert check.status == "warn" and "go coarse (no grammar)" in check.detail and "python exact" in check.detail
    assert check.fix == "agentflow graph build"


@pytest.mark.usefixtures("state_outside")
def test_doctor_is_ok_with_a_language_that_is_always_read_coarsely(tmp_cfg, repo):
    (repo / "app").mkdir()
    (repo / "app" / "Main.kt").write_text("package app\n\nclass Main\n", encoding="utf-8")
    _git(repo, "add", "app")
    _index(tmp_cfg, repo)
    check = _checks(tmp_cfg, repo, _graph_patch())["graph index"]
    assert check.status == "ok", check  # Kotlin has no grammar to get: `graph build` could never clear a warning
    assert "python exact" in check.detail and "kotlin coarse" in check.detail and "no grammar" not in check.detail


@pytest.mark.usefixtures("state_outside")
def test_doctor_warns_for_an_unreadable_index(tmp_cfg, repo):
    store = graph_store.path_for(pack.state_dir(repo))
    store.parent.mkdir(parents=True)
    store.write_bytes(b"not a database" * 100)
    assert _checks(tmp_cfg, repo, _graph_patch())["graph index"].status == "warn"


@pytest.mark.usefixtures("state_outside")
def test_doctor_fails_the_graph_search_check_without_fts5(tmp_cfg, repo, monkeypatch):
    monkeypatch.setattr(graph_store, "fts5_available", lambda: False)
    checks = _checks(tmp_cfg, repo, _graph_patch())
    assert checks["graph search"].status == "fail"
    assert checks["graph search"].fix == "use a Python whose SQLite has FTS5"
    assert "graph index" not in checks


def test_doctor_reads_no_store_inside_the_checkout(tmp_cfg, repo, state_outside, monkeypatch):
    _index(tmp_cfg, repo)
    built = graph_store.path_for(pack.state_dir(repo))
    assert _checks(tmp_cfg, repo, _graph_patch())["graph index"].status == "ok"
    monkeypatch.setenv("XDG_STATE_HOME", str(repo / "xdg"))  # the conftest default: inside this checkout
    inside = graph_store.path_for(pack.state_dir(repo))
    inside.parent.mkdir(parents=True)
    inside.write_bytes(built.read_bytes())
    check = _checks(tmp_cfg, repo, _graph_patch())["graph index"]
    assert (check.status, check.detail) == ("warn", "no index yet")


@pytest.mark.usefixtures("state_outside")
def test_doctor_survives_a_blob_where_a_language_belongs(tmp_cfg, repo):
    _index(tmp_cfg, repo)
    conn = sqlite3.connect(graph_store.path_for(pack.state_dir(repo)))
    conn.execute("UPDATE files SET lang = x'4142'")
    conn.commit()
    conn.close()
    check = _checks(tmp_cfg, repo, _graph_patch())["graph index"]
    assert check.status == "ok" and check.detail.endswith("none")


def _seed_gate_runs(repo: Path, cfg, name: str, seconds: float, runs: int = 3) -> None:
    """`runs` finished runs, each with one passing full-tier result of `name` that took `seconds`."""
    from agentflow.gates import command_digest

    digest = command_digest(cfg.gates[name], cfg.defaults.env)
    for i in range(runs):
        folder = runs_root(repo) / f"run-{i}"
        folder.mkdir(parents=True)
        event = {"type": "gate_result", "ts": f"2026-12-0{i + 1}T10:00:00+00:00", "key": "verify/verify", "gate": name,
                 "tier": "full", "passed": True, "cmd": digest, "duration_s": seconds}
        (folder / "events.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")


def _timed_patch():
    base = _patch()

    def apply(data: dict) -> None:
        base(data)
        data["gates"]["build"]["timeout_min"] = 2  # 120 s: 70 % is 84 s

    return apply


def test_doctor_warns_slow_gate(tmp_cfg, repo):
    cfg = load_config(tmp_cfg(_timed_patch()))
    _seed_gate_runs(repo, cfg, "build", 100.0)
    check = {c.name: c for c in run_checks(cfg, repo)}["gate_time:build"]
    assert check.status == "warn"
    assert "median 1.7 min" in check.detail and "2 min timeout" in check.detail
    assert "gates.build.timeout_min" in check.detail


def test_doctor_quiet_for_a_fast_gate(tmp_cfg, repo):
    cfg = load_config(tmp_cfg(_timed_patch()))
    _seed_gate_runs(repo, cfg, "build", 60.0)
    assert "gate_time:build" not in {c.name for c in run_checks(cfg, repo)}


# --------------------------------------------------------------------------- hosts: integrations, Azure DevOps, owed writes

AZURE_ORIGIN = "https://dev.azure.com/contoso/Fabrikam/_git/r"
ADO_ROWS = ("ado connection", "ado token", "ado token valid", "ado scopes", "ado git auth")
SCOPE_PATHS = {"Code": ("GET", "/contoso/Fabrikam/_apis/git/repositories/r"),
               "Build": ("GET", "/contoso/Fabrikam/_apis/build/builds"),
               "Work Items": ("POST", "/contoso/Fabrikam/_apis/wit/wiql")}


def _user(text: str) -> None:
    user_config_file().write_text(text, encoding="utf-8")


def _azure_user(git_auth: str = "credential_manager", *, github: bool = True) -> None:
    _user(f"github:\n  enabled: {str(github).lower()}\nazure_devops:\n  enabled: true\n  connections:\n"
          f"    - url: https://dev.azure.com/contoso/Fabrikam\n      token: env:AF_DOCTOR_PAT\n      git_auth: {git_auth}\n")


@pytest.fixture
def ado(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """An Azure Repos `origin`, a user connection whose token is `SENTINEL` (in the environment) and a FakeAdo that
    answers every needed call; `git ls-remote origin HEAD` is served by an empty local bare repository."""
    _git(repo, "remote", "set-url", "origin", AZURE_ORIGIN)
    _azure_user()
    monkeypatch.setenv("AF_DOCTOR_PAT", fake_ado.SENTINEL)
    bare = tmp_path / "served.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    seen: list[tuple[list[str], dict | None]] = []
    real = doctor.run_bounded

    def serve(argv, cwd, env=None):
        seen.append((list(argv), env))
        if argv[-3:] == ["ls-remote", "origin", "HEAD"]:  # to a local path, a transport the check itself refuses
            argv, env = [*argv[:-2], fake.git_remote, argv[-1]], {**env, "GIT_ALLOW_PROTOCOL": "https:http:file"}
        return real(argv, cwd, env)

    monkeypatch.setattr(doctor, "run_bounded", serve)
    with fake_ado.FakeAdo() as fake:
        for name, value in fake_ado.env(fake).items():
            monkeypatch.setenv(name, value)
        fake.reply("GET", "/contoso/_apis/connectionData", 200, {"authenticatedUser": {}})
        fake.reply("GET", "/contoso/Fabrikam/_apis/git/repositories/r", 200, {"name": "r"})
        fake.reply("GET", "/contoso/Fabrikam/_apis/build/builds", 200, {"value": []})
        fake.reply("POST", "/contoso/Fabrikam/_apis/wit/wiql", 200, {"workItems": []})
        fake.ls_remote = seen
        fake.git_remote = str(bare)  # where `git ls-remote origin` is pointed; a test may serve a remote and set it
        fake.board = fake.boards()  # the Boards routes (types, states, permission evaluation): `ado boards` reads them
        yield fake


def _rows(tmp_cfg, repo: Path) -> list[Check]:
    return run_checks(load_config(tmp_cfg(_patch(azure_boards={"sync_tag": ""}))), repo)


def _ado(checks: list[Check]) -> list[Check]:
    return [c for c in checks if c.name.startswith("ado ")]


def test_doctor_green_against_the_fake(tmp_cfg, repo, ado):
    checks = _rows(tmp_cfg, repo)
    assert checks[0] == Check("integrations", "ok", "forge azure_repos, tracker azure_boards")
    rows = _ado(checks)
    assert [c.name for c in rows] == ["ado connection", "ado token", "ado token valid", "ado scopes", "ado scopes",
                                      "ado scopes", "ado git auth", "ado boards"]
    assert [c.status for c in rows] == ["ok"] * 8
    assert [c.detail for c in rows if c.name == "ado scopes"] == ["Code scope ok", "Build scope ok", "Work Items scope ok"]
    assert sorted((r["method"], r["path"]) for r in ado.requests) == sorted(
        [("GET", "/contoso/_apis/connectionData"), ("GET", "/contoso/Fabrikam/_apis/wit/workitemtypes"),
         *SCOPE_PATHS.values()])
    assert [c.name for c in checks if c.name in ("gh", "gh issue fields")] == []  # GitHub is unneeded here
    assert ado.requests[0]["query"].count("api-version") == 1 and "%24top=1" in next(
        r["query"] for r in ado.requests if r["path"].endswith("/build/builds"))
    assert [r["body"] for r in ado.requests if r["method"] == "POST"] == [
        '{"query": "SELECT [System.Id] FROM WorkItems WHERE [System.Id] = 0"}']


def test_doctor_asks_connection_data_with_its_preview_api_version(tmp_cfg, repo, ado):
    """Azure DevOps serves connectionData only as a preview: plain `api-version=7.1` is a 400 (issue #186)."""
    _rows(tmp_cfg, repo)
    asked = [r for r in ado.requests if r["path"] == "/contoso/_apis/connectionData"]
    assert [r["query"] for r in asked] == ["api-version=7.1-preview.1"]


@pytest.mark.parametrize("scope", ["Code", "Build", "Work Items"])
def test_doctor_names_a_missing_scope(tmp_cfg, repo, ado, scope):
    method, path = SCOPE_PATHS[scope]
    ado.reply(method, path, 401, {"message": "no"})
    ado._replies[(method, path)].pop(0)  # the scripted 200 is replaced by the 401
    rows = [c for c in _ado(_rows(tmp_cfg, repo)) if c.name == "ado scopes"]
    failed = [c for c in rows if c.status == "fail"]
    assert len(failed) == 1 and failed[0].detail == f"missing the {scope} scope"
    assert len(rows) == 3  # the other two scopes still answer ok


def test_doctor_names_a_policy_refusal(tmp_cfg, repo, ado):
    ado.reply("GET", "/contoso/_apis/connectionData", 403, {"message": "Restrict creation of global PATs"})
    ado._replies[("GET", "/contoso/_apis/connectionData")].pop(0)
    rows = {c.name: c for c in _ado(_rows(tmp_cfg, repo))}
    assert rows["ado token valid"].status == "fail" and "policy" in rows["ado token valid"].detail
    assert "PAT policy" in rows["ado token valid"].fix
    assert "ado scopes" not in rows and "ado git auth" not in rows  # a failed row skips the later ones
    assert [r["path"] for r in ado.requests] == ["/contoso/_apis/connectionData"]


def test_doctor_a_missing_token_makes_no_request(tmp_cfg, repo, ado, monkeypatch):
    monkeypatch.delenv("AF_DOCTOR_PAT")
    rows = {c.name: c for c in _ado(_rows(tmp_cfg, repo))}
    assert list(rows) == ["ado connection", "ado token"] and rows["ado token"].status == "fail"
    assert rows["ado token"].fix and "AF_DOCTOR_PAT" in rows["ado token"].fix
    assert ado.requests == []


def test_doctor_a_connection_that_matches_nothing_fails(tmp_cfg, repo, ado):
    _user("azure_devops:\n  enabled: true\n  connections:\n    - url: https://dev.azure.com/other\n")
    checks = _rows(tmp_cfg, repo)
    assert [(c.name, c.status) for c in _ado(checks)] == [("ado connection", "fail")]
    assert checks[0].status == "fail" and checks[0].detail == NO_CONNECTION_LINE
    assert ado.requests == []


def test_doctor_git_auth_pat_by_env_only(tmp_cfg, repo, ado):
    _azure_user("pat")
    rows = {c.name: c for c in _ado(_rows(tmp_cfg, repo))}
    assert rows["ado git auth"].status == "ok"
    (argv, env), = [seen for seen in ado.ls_remote if "ls-remote" in seen[0]]
    assert argv[-3:] == ["ls-remote", "origin", "HEAD"]
    assert not fake_ado.leaks(argv) and env is not None
    assert env["GIT_CONFIG_VALUE_0"].startswith("Authorization: Basic ") and env["GIT_TERMINAL_PROMPT"] == "0"


def test_doctor_git_auth_with_the_credential_manager_sends_no_token(tmp_cfg, repo, ado):
    rows = {c.name: c for c in _ado(_rows(tmp_cfg, repo))}
    assert rows["ado git auth"].status == "ok"
    (_, env), = [seen for seen in ado.ls_remote if "ls-remote" in seen[0]]
    assert env["GIT_TERMINAL_PROMPT"] == "0" and "GIT_CONFIG_VALUE_0" not in env


@pytest.mark.parametrize(("auth", "fix"), [("credential_manager", "git_auth: pat"), ("pat", "Code")])
def test_doctor_git_auth_failure_names_the_way_out(tmp_cfg, repo, ado, monkeypatch, auth, fix):
    _azure_user(auth)
    real = doctor.run_bounded
    monkeypatch.setattr(doctor, "run_bounded", lambda argv, cwd, env=None: (
        (128, f"fatal: Authentication failed {fake_ado.SENTINEL}") if "ls-remote" in argv
        else real(argv, cwd, env)))
    row = {c.name: c for c in _ado(_rows(tmp_cfg, repo))}["ado git auth"]
    assert row.status == "fail" and fix in row.fix and "Authentication failed" in row.detail
    assert not fake_ado.leaks(row.detail, row.fix)


# ---------------------------------------------------------------- `token: az_cli` (issue-163, Task 4)


def _az_user(git_auth: str = "credential_manager") -> None:
    _user("github:\n  enabled: true\nazure_devops:\n  enabled: true\n  connections:\n"
          f"    - url: https://dev.azure.com/contoso/Fabrikam\n      token: az_cli\n      git_auth: {git_auth}\n")


@pytest.fixture
def az(ado, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """The `ado` fixture with an `az_cli` connection, the fake `az` signed in (its token is `AZ_SENTINEL`) and a REST
    fake that answers 401 to any other `Authorization` header."""
    _az_user()
    ado.require_auth(f"Bearer {AZ_SENTINEL}")
    return fake_az.install(monkeypatch, tmp_path / "azcfg")


def _az_conn():
    from agentflow.integrations import Connection

    return Connection(index=0, org="contoso", project="Fabrikam", origin="https://dev.azure.com", token="az_cli",
                      git_auth="credential_manager")


def _no_leaks(rows: list[Check], ado) -> None:
    assert not fake_ado.leaks([c.detail for c in rows], [c.fix for c in rows],
                              [(r["path"], r["query"], r["body"]) for r in ado.requests])


def _get_access_tokens(az) -> int:
    return sum(1 for call in az.calls() if "get-access-token" in call["argv"])


def test_ado_az_rows_signed_in(tmp_cfg, repo, ado, az):
    rows = _ado(_rows(tmp_cfg, repo))
    assert rows[:4] == [
        Check("ado connection", "ok", "contoso/Fabrikam, token from the Azure CLI sign-in (az_cli), git auth credential_manager"),
        Check("ado az", "ok", "az is signed in"),
        Check("ado token", "ok", "fetched from the Azure CLI sign-in"),
        Check("ado token valid", "ok", "Azure DevOps accepts the token")]
    assert [c.status for c in rows] == ["ok"] * len(rows)
    assert ado.requests and {r["headers"]["authorization"] for r in ado.requests} == {f"Bearer {AZ_SENTINEL}"}
    _no_leaks(rows, ado)


def test_ado_az_missing(tmp_cfg, repo, ado, az, monkeypatch):
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, *a, **k: None if name == "az" else real(name, *a, **k))
    rows = _ado(_rows(tmp_cfg, repo))
    assert [c.name for c in rows] == ["ado connection", "ado az"]
    assert rows[1] == Check("ado az", "fail", "az is not on PATH",
                            "Install the Azure CLI (`az`) so it is on PATH, or set the connection for contoso to keychain, "
                            "file or env:NAME.")
    assert ado.requests == [] and az.calls() == []
    _no_leaks(rows, ado)


def test_ado_az_signed_out(tmp_cfg, repo, ado, az):
    az.script([{"reply": {"accessToken": AZ_SENTINEL}}], show_exit=1)
    rows = _ado(_rows(tmp_cfg, repo))
    assert [c.name for c in rows] == ["ado connection", "ado az"]
    assert rows[1] == Check("ado az", "fail", "az is not signed in",
                            "run `az login` (add --allow-no-subscriptions for an account with no Azure subscription)")
    assert ado.requests == [] and _get_access_tokens(az) == 0
    _no_leaks(rows, ado)


def test_ado_token_warns_without_expires_on(tmp_cfg, repo, ado, az):
    az.script([{"reply": {"accessToken": AZ_SENTINEL, "tokenType": "Bearer"}}])
    rows = _ado(_rows(tmp_cfg, repo))
    by_name = {c.name: c for c in rows}
    assert by_name["ado token"] == Check("ado token", "warn", "az prints no expires_on, so the token is fetched again for every "
                                         "call", "update the Azure CLI (`az upgrade`)")
    assert by_name["ado token valid"].status == "ok" and "ado scopes" in by_name and "ado git auth" in by_name
    _no_leaks(rows, ado)


def test_ado_token_fails_with_the_az_text(tmp_cfg, repo, ado, az):
    az.script([{"exit": 1, "stderr": AZ_SENTINEL}])
    rows = _ado(_rows(tmp_cfg, repo))
    assert [c.name for c in rows] == ["ado connection", "ado az", "ado token"]
    assert rows[2].status == "fail" and rows[2].detail == (
        "Azure DevOps token for organization contoso (the Azure CLI sign-in): the Azure CLI could not give a token.")
    assert "az login" in rows[2].fix
    assert ado.requests == []
    _no_leaks(rows, ado)


def test_one_get_access_token_per_doctor(tmp_cfg, repo, ado, az):
    rows = _ado(_rows(tmp_cfg, repo))
    assert len(rows) > 4 and _get_access_tokens(az) == 1


def test_ado_token_valid_refused_names_the_tenant(tmp_cfg, repo, ado, az):
    ado.reply("GET", "/contoso/_apis/connectionData", 401, {"message": "no"})
    ado._replies[("GET", "/contoso/_apis/connectionData")].pop(0)
    rows = {c.name: c for c in _ado(_rows(tmp_cfg, repo))}
    assert rows["ado token valid"].status == "fail"
    assert rows["ado token valid"].fix == (
        "the signed-in account cannot use organization contoso: run `az login --tenant <the organization's tenant>` or "
        "`az account set`, or ask an administrator to add your account")
    assert doctor._az_org_fix("contoso") == rows["ado token valid"].fix
    assert "ado scopes" not in rows


def test_ado_scopes_account_wording(tmp_cfg, repo, ado, az):
    method, path = SCOPE_PATHS["Code"]
    ado.reply(method, path, 401, {"message": "no"})
    ado._replies[(method, path)].pop(0)
    rows = [c for c in _ado(_rows(tmp_cfg, repo)) if c.name == "ado scopes"]
    failed = [c for c in rows if c.status == "fail"]
    assert failed == [Check("ado scopes", "fail", "the signed-in account may not use Code",
                            "ask a project administrator for access to Code in Fabrikam")]
    assert doctor._az_scope_fix("Code", None) == "ask a project administrator for access to Code"
    assert len(rows) == 3


def test_ado_scopes_policy_keeps_its_text_for_az(tmp_cfg, repo, ado, az):
    ado.reply("GET", "/contoso/_apis/connectionData", 403, {"message": "Restrict creation of global PATs"})
    ado._replies[("GET", "/contoso/_apis/connectionData")].pop(0)
    row = {c.name: c for c in _ado(_rows(tmp_cfg, repo))}["ado token valid"]
    assert row.status == "fail" and "policy" in row.detail and "PAT policy" in row.fix


def _http_backend() -> bool:
    done = subprocess.run(["git", "--exec-path"], capture_output=True, text=True)
    return done.returncode == 0 and (Path(done.stdout.strip()) / "git-http-backend").exists()


@pytest.mark.skipif(not _http_backend(), reason="git http-backend is not installed")
@pytest.mark.parametrize("served_header", [f"Bearer {AZ_SENTINEL}", "Bearer SENTINELother.SENTINELother.SENTINELother"])
def test_ado_git_auth_bearer(tmp_cfg, repo, ado, az, tmp_path, monkeypatch, served_header):
    _az_user("pat")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    bare = tmp_path / "bearer.git"
    _git(tmp_path, "init", "-q", "--bare", str(bare))
    ado.git_remote = ado.serve_git(bare, auth=served_header)
    row = {c.name: c for c in _ado(_rows(tmp_cfg, repo))}["ado git auth"]
    if served_header == f"Bearer {AZ_SENTINEL}":
        assert row == Check("ado git auth", "ok", "git reads origin (pat)"), row
    else:
        assert row.status == "fail"
        assert row.fix == "run `az login`, and check that your account can read the repository"
        assert not fake_ado.leaks(row.detail, row.fix)


def test_source_label_names_az_cli():
    assert doctor._source_label(_az_conn()) == "az_cli"


def test_doctor_skips_gh_when_github_is_off_or_unneeded(tmp_cfg, repo, ado, tmp_path, monkeypatch):
    log = tmp_path / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    _azure_user(github=False)  # GitHub off
    assert "gh" not in [c.name for c in _rows(tmp_cfg, repo)]
    _azure_user(github=True)  # GitHub on, but an Azure-only repository
    assert "gh" not in [c.name for c in _rows(tmp_cfg, repo)]
    assert not log.exists()


def test_doctor_checks_gh_for_a_github_repository(tmp_cfg, repo, tmp_path, monkeypatch):
    log = tmp_path / "gh.log"
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    checks = _rows(tmp_cfg, repo)
    assert checks[0] == Check("integrations", "ok", "forge github, tracker github")
    assert any(c.name == "gh" for c in checks) and log.exists()


def test_doctor_parked_row(tmp_cfg, repo, tmp_path):
    _git(repo, "remote", "set-url", "origin", AZURE_ORIGIN)
    _user("github:\n  enabled: true\nazure_devops:\n  enabled: false\n")
    script = tmp_path / "probe.py"
    script.write_text(
        "import sys\nfrom pathlib import Path\nfrom agentflow import doctor\nfrom agentflow.config import load_config\n"
        f"cfg = load_config(Path({str(repo / '.agentflow' / 'config.yaml')!r}))\n"
        f"checks = doctor.run_checks(cfg, Path({str(repo)!r}))\n"
        "print(checks[0].name, checks[0].status, checks[0].detail)\n"
        "print([c.name for c in checks if c.name.startswith('ado ')])\n"
        "print('agentflow.ado_http' in sys.modules)\n", encoding="utf-8")
    tmp_cfg(_patch())
    done = subprocess.run(["python", str(script)], capture_output=True, text=True, cwd=repo, env={
        **os.environ, "PYTHONPATH": str(Path(doctor.__file__).parent.parent)})
    lines = done.stdout.splitlines()
    assert lines == [f"integrations fail {PARKED_LINE['azure_devops']}", "[]", "False"], done.stderr


def test_doctor_seam_ignored_warning(tmp_cfg, repo, monkeypatch):
    _user("azure_devops:\n  enabled: true\n")  # a GitHub repository: Azure DevOps is on, and no call is made
    monkeypatch.setenv("AGENTFLOW_ADO_BASE", "http://localhost:1/")
    rows = {c.name: c for c in _ado(_rows(tmp_cfg, repo))}
    assert rows["ado test seam"].status == "warn" and "AGENTFLOW_ADO_BASE" in rows["ado test seam"].detail


def test_doctor_no_seam_row_when_the_seam_applies_or_azure_is_off(tmp_cfg, repo, ado, monkeypatch):
    assert "ado test seam" not in [c.name for c in _rows(tmp_cfg, repo)]
    monkeypatch.setenv("AGENTFLOW_ADO_BASE", "http://localhost:1/")
    _user("github:\n  enabled: true\n")
    assert [c.name for c in _rows(tmp_cfg, repo) if c.name.startswith("ado ")] == []


def _owed(repo: Path, **event) -> None:
    folder = runs_root(repo) / "20261209-1000-feature-x"
    folder.mkdir(parents=True)
    pending = {"seq": 1, "type": "host_write_pending", "ts": "2026-12-09T10:00:00+00:00", "host": "github", **event}
    (folder / "events.jsonl").write_text(json.dumps(pending) + "\n", encoding="utf-8")


def test_doctor_lists_owed_writes(tmp_cfg, repo):
    _owed(repo, what="issue_label_remove", target="12", label="agentflow:taken")
    rows = [c for c in _rows(tmp_cfg, repo) if c.name == "owed write"]
    assert rows == [Check("owed write", "warn", "issue #12 is still labelled as taken", "turn GitHub on to release it")]


def test_doctor_lists_an_owed_claim_release_and_none_once_done(tmp_cfg, repo):
    _owed(repo, what="claim_release", target="item-a", reason="released")
    rows = [c for c in _rows(tmp_cfg, repo) if c.name == "owed write"]
    assert len(rows) == 1 and "item-a" in rows[0].detail and rows[0].fix == "turn GitHub on to release it"
    path = runs_root(repo) / "20261209-1000-feature-x" / "events.jsonl"
    done = {"seq": 2, "type": "host_write_done", "ts": "2026-12-09T11:00:00+00:00", "host": "github", "what": "claim_release",
            "target": "item-a"}
    path.write_text(path.read_text(encoding="utf-8") + json.dumps(done) + "\n", encoding="utf-8")
    assert [c for c in _rows(tmp_cfg, repo) if c.name == "owed write"] == []


def test_doctor_default_rows_unchanged(tmp_cfg, repo, monkeypatch):
    monkeypatch.setattr(keepawake, "describe", lambda platform=None: "caffeinate")
    names = [c.name for c in _rows(tmp_cfg, repo)]
    assert names == ["integrations", "agent:claude", "claude user settings", "gh", "remote", "state dir", "keep awake",
                     "inherited environment", "gate:build"]


def test_doctor_never_prints_the_token(tmp_cfg, repo, ado):
    _azure_user("pat")
    ado.reply("GET", "/contoso/Fabrikam/_apis/build/builds", 401, {"message": fake_ado.SENTINEL})
    ado._replies[("GET", "/contoso/Fabrikam/_apis/build/builds")].pop(0)
    checks = _rows(tmp_cfg, repo)
    assert [c for c in checks if c.name == "ado scopes" and c.status == "fail"]
    assert fake_ado.leaks([], [render(checks)]) is False
    assert fake_ado.leaks([c.fix for c in checks], [c.detail for c in checks]) is False


# ---------------------------------------------------------------- `ado ci checks` (issue-158, Task 9)

REPO_PATH = "/contoso/Fabrikam/_apis/git/repositories/r"
CLASSIC_DETAIL = ("legacy match only classic pipelines: a classic build carries no source commit, "
                  "so CI cannot stand in for verify with it")


def _ci_state(ado):
    """The fake's stateful routes for repository `r`: its id comes from them, not from the fixture's scripted reply."""
    ado._replies.pop(("GET", REPO_PATH), None)
    return ado.repos(name="r")


def _ci_row(tmp_cfg, repo, *, checks=("ci",), evidence="ci", paths=None):
    verify = {"evidence": evidence, "ci_checks": list(checks)}
    if paths is not None:
        verify["ci_paths"] = paths
    rows = [c for c in run_checks(load_config(tmp_cfg(_patch(verify=verify, azure_boards={"sync_tag": ""}))), repo)
            if c.name == "ado ci checks"]
    assert len(rows) <= 1
    return rows[0] if rows else None


def test_ado_ci_row_warns_for_classic_only(tmp_cfg, repo, ado):
    _ci_state(ado).add_policy("legacy", process=1)
    row = _ci_row(tmp_cfg, repo, checks=["legacy"])
    assert row.status == "warn" and row.detail == CLASSIC_DETAIL


@pytest.mark.parametrize("yaml", ["azure-pipelines.yml", ".azure-pipelines/ci.yml"])
def test_ado_ci_row_ok_for_yaml(tmp_cfg, repo, ado, yaml):
    _ci_state(ado).add_policy("ci", yaml=yaml)
    row = _ci_row(tmp_cfg, repo)
    assert row.status == "ok", row


def test_ado_ci_row_warns_for_uncovered_pipeline_file(tmp_cfg, repo, ado):
    _ci_state(ado).add_policy("ci", yaml="/build/pipe.yml")
    row = _ci_row(tmp_cfg, repo)
    assert row.status == "warn"
    assert row.detail == ("build/pipe.yml is the pipeline of a build that verify.ci_checks names but verify.ci_paths "
                          "does not cover it, so a run could edit the pipeline that judges it: add it to verify.ci_paths")
    assert _ci_row(tmp_cfg, repo, paths=["build/**"]).status == "ok"


def test_ado_ci_row_cleans_a_hostile_pipeline_file(tmp_cfg, repo, ado):
    _ci_state(ado).add_policy("ci", yaml="\x1b[2J" + "a" * 500)
    row = _ci_row(tmp_cfg, repo)
    assert row.status == "warn" and "\x1b" not in row.detail
    shown = row.detail.split(" is the pipeline")[0]  # `[2J` survives (printable), the control byte and the tail do not
    assert shown == "[2J" + "a" * 197


def test_ado_ci_row_joins_both_warnings(tmp_cfg, repo, ado):
    state = _ci_state(ado)
    state.add_policy("legacy", definition=7, process=1)
    state.add_policy("ci", definition=8, yaml="build/pipe.yml")
    row = _ci_row(tmp_cfg, repo, checks=["legacy", "ci"])
    assert row.status == "warn" and row.detail.startswith(CLASSIC_DETAIL + "; build/pipe.yml is the pipeline")


def test_ado_ci_row_unmatched_name_not_warned(tmp_cfg, repo, ado):
    _ci_state(ado).add_policy("ci")
    row = _ci_row(tmp_cfg, repo, checks=["ci", "nothing"])
    assert row.status == "ok" and "nothing" not in row.detail


def test_ado_ci_row_scope(tmp_cfg, repo, ado):
    state = _ci_state(ado)
    state.add_policy("legacy", definition=7, process=1, repository="11111111-0000-4000-8000-000000000000")
    state.add_policy("legacy", definition=8, process=1, branch="release")
    state.add_policy("legacy", definition=9, process=1, enabled=False)
    assert _ci_row(tmp_cfg, repo, checks=["legacy"]).status == "ok"  # none of the three is in scope
    state.add_policy("legacy", definition=10, process=1)
    assert _ci_row(tmp_cfg, repo, checks=["legacy"]).detail == CLASSIC_DETAIL


def test_ado_ci_row_absent_without_evidence_ci(tmp_cfg, repo, ado):
    _ci_state(ado).add_policy("legacy", process=1)
    assert _ci_row(tmp_cfg, repo, checks=["legacy"], evidence="local") is None
    assert _ci_row(tmp_cfg, repo, checks=[]) is None
    assert not [r for r in ado.requests if "policy" in r["path"]]


def test_ado_ci_row_failed_read_warns(tmp_cfg, repo, ado):
    _ci_state(ado)
    ado.reply("GET", "/contoso/Fabrikam/_apis/policy/configurations", 500, {"message": fake_ado.SENTINEL})
    row = _ci_row(tmp_cfg, repo)
    assert row.status == "warn" and not fake_ado.leaks(row.detail, row.fix)


def test_ado_ci_row_makes_reads_only(tmp_cfg, repo, ado):
    _ci_state(ado).add_policy("ci")
    assert _ci_row(tmp_cfg, repo).status == "ok"
    assert {r["method"] for r in ado.requests if "policy" in r["path"] or "definitions" in r["path"]} == {"GET"}
    assert any("definitions" in r["path"] for r in ado.requests)
    assert {r["method"] for r in ado.requests} <= {"GET", "POST"}
    assert [r["path"] for r in ado.requests if r["method"] == "POST"] == ["/contoso/Fabrikam/_apis/wit/wiql"]


# ---------------------------------------------------------------- `ado merge method` (issue-159, Task 11)

CONFIGS = "/contoso/Fabrikam/_apis/policy/configurations"
STRATEGY = "Require a merge strategy"


def _merge_row(tmp_cfg, repo, *, method="squash", auto_merge=("feature",), extra=None):
    ci = {"merge_method": method, "auto_merge": list(auto_merge)}
    patch = _patch(ci=ci, **(extra or {}))
    cfg = load_config(tmp_cfg(patch))
    rows = [c for c in run_checks(cfg, repo) if c.name == "ado merge method"]
    assert len(rows) <= 1
    return rows[0] if rows else None, cfg.project.fork_from


def _strategy(ado, tmp_cfg, name=STRATEGY, **kw):
    """Register a strategy policy on the pack's base branch (`kw` overrides `add_policy`'s arguments)."""
    state = _ci_state(ado)
    branch = load_config(tmp_cfg(_patch())).project.fork_from
    state.add_policy(name, kind="strategy", **{"branch": branch, **kw})
    return state


def test_ado_merge_row_ok_without_policy(tmp_cfg, repo, ado):
    _ci_state(ado)
    row, base = _merge_row(tmp_cfg, repo)
    assert row.status == "ok" and row.detail == f"no merge strategy policy on {base}: every method is allowed"


def test_ado_merge_row_ok_when_allowed(tmp_cfg, repo, ado):
    _strategy(ado, tmp_cfg, settings={"allowSquash": True, "allowNoFastForward": False})
    row, _ = _merge_row(tmp_cfg, repo)
    assert row.status == "ok" and row.detail == f"{STRATEGY} allows squash"


def test_ado_merge_row_warns_naming_policy_and_methods(tmp_cfg, repo, ado):
    _strategy(ado, tmp_cfg, settings={"allowSquash": False, "allowNoFastForward": True, "allowRebase": True})
    row, base = _merge_row(tmp_cfg, repo)
    assert row.status == "warn"
    assert row.detail == (f"{STRATEGY} on {base} allows only merge, rebase, so completing with ci.merge_method squash "
                          "would be refused")
    assert row.fix == "set ci.merge_method to one of them, or allow squash in the branch policy"


def test_ado_merge_row_names_none_when_nothing_is_allowed(tmp_cfg, repo, ado):
    _strategy(ado, tmp_cfg, settings={"allowSquash": False, "allowNoFastForward": False})
    row, base = _merge_row(tmp_cfg, repo)
    assert row.status == "warn" and f"on {base} allows only none, so" in row.detail


def test_ado_merge_row_unreadable_settings_warn(tmp_cfg, repo, ado):
    _strategy(ado, tmp_cfg, settings={"weird": 1})
    row, base = _merge_row(tmp_cfg, repo)
    assert row.status == "warn" and row.detail == f"{STRATEGY} on {base} could not be read"


@pytest.mark.parametrize("kw", [
    {"branch": "release"},
    {"repository": "11111111-0000-4000-8000-000000000000"},
    {"enabled": False},
    {"blocking": False},
])
def test_ado_merge_row_ignores_other_branch_repo_disabled_nonblocking(tmp_cfg, repo, ado, kw):
    _strategy(ado, tmp_cfg, settings={"allowSquash": False, "allowNoFastForward": True}, **kw)
    row, base = _merge_row(tmp_cfg, repo)
    assert row.status == "ok" and row.detail == f"no merge strategy policy on {base}: every method is allowed"


def test_ado_merge_row_prefix_scope_matches(tmp_cfg, repo, ado):
    scope = [{"repositoryId": fake_ado.REPO_ID, "refName": "refs/heads/", "matchKind": "prefix"}]
    _strategy(ado, tmp_cfg, settings={"allowSquash": False, "allowNoFastForward": True, "scope": scope})
    row, _ = _merge_row(tmp_cfg, repo)
    assert row.status == "warn" and "allows only merge" in row.detail


@pytest.mark.parametrize("kind, ref", [("Exact", None), ("Prefix", "refs/heads/"), ("EXACT", None)])
def test_ado_merge_row_match_kind_is_case_blind(tmp_cfg, repo, ado, kind, ref):
    base = load_config(tmp_cfg(_patch())).project.fork_from
    scope = [{"repositoryId": fake_ado.REPO_ID, "refName": ref or f"refs/heads/{base}", "matchKind": kind}]
    _strategy(ado, tmp_cfg, settings={"allowSquash": False, "allowNoFastForward": True, "scope": scope})
    row, _ = _merge_row(tmp_cfg, repo)
    assert row.status == "warn" and "allows only merge" in row.detail


def test_ado_merge_row_absent_without_auto_merge(tmp_cfg, repo, ado):
    _strategy(ado, tmp_cfg, settings={"allowSquash": False, "allowNoFastForward": True})
    row, _ = _merge_row(tmp_cfg, repo, auto_merge=())
    assert row is None
    assert not [r for r in ado.requests if "policy" in r["path"]]


def test_ado_merge_row_failed_read_warns(tmp_cfg, repo, ado):
    _ci_state(ado)
    ado.reply("GET", CONFIGS, 500, {"message": fake_ado.SENTINEL})
    row, _ = _merge_row(tmp_cfg, repo)
    assert row.status == "warn" and not fake_ado.leaks(row.detail, row.fix)


def test_ado_merge_row_cleans_hostile_name(tmp_cfg, repo, ado):
    _strategy(ado, tmp_cfg, name="evil\x1b[31m\nred", settings={"allowSquash": False, "allowNoFastForward": True})
    row, _ = _merge_row(tmp_cfg, repo)
    assert row.status == "warn" and "\x1b" not in row.detail and "\n" not in row.detail and "evil" in row.detail


def test_ado_rows_share_one_configurations_read(tmp_cfg, repo, ado):
    _ci_state(ado).add_policy("ci")
    patch = _patch(ci={"auto_merge": ["feature"]}, verify={"evidence": "ci", "ci_checks": ["ci"]})
    rows = {c.name: c for c in run_checks(load_config(tmp_cfg(patch)), repo)}
    assert rows["ado ci checks"].status == "ok" and rows["ado merge method"].status == "ok"
    reads = [r for r in ado.requests if r["method"] == "GET" and r["path"] == CONFIGS]
    assert len(reads) == 1


# ---------------------------------------------------------------- Boards rows (issue-161, Task 14)

PREFIX = "refs/heads/agentflow/claims/"
WIQL_PATH = "/contoso/Fabrikam/_apis/wit/wiql"
CREATE_BRANCH = {"alwaysAllowAdministrators": False, "evaluations": [
    {"securityNamespaceId": "2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87",
     "token": f"repoV2/{fake_ado.PROJECT_ID}/{fake_ado.REPO_ID}", "permissions": 16}]}


def _claims_rows(tmp_cfg, repo, ado, *, state=True, **backlog) -> dict[str, Check]:
    """The two claim rows of a `backlog` pack on the Azure Repos origin; `state` installs the repository routes whose
    reply carries the repository and project ids (without it the fixture's reply names neither)."""
    if state:
        _ci_state(ado)
    cfg = load_config(tmp_cfg(_backlog_patch(**backlog)))
    return {c.name: c for c in run_checks(cfg, repo) if c.name.startswith("ado claims")}


def _boards_row(tmp_cfg, repo, ado, **boards) -> Check:
    """The `ado boards` row; the Work Items scope probe's scripted reply is dropped so the Boards routes answer (and
    record) every query."""
    ado._replies.pop(("POST", WIQL_PATH), None)
    rows = [c for c in run_checks(load_config(tmp_cfg(_patch(azure_boards=boards))), repo) if c.name == "ado boards"]
    assert len(rows) == 1
    return rows[0]


def test_claims_rows_ok(tmp_cfg, repo, ado):
    rows = _claims_rows(tmp_cfg, repo, ado)
    assert rows["ado claims branch"] == Check("ado claims branch", "ok", "this account can create branches in r")
    assert rows["ado claims policy"] == Check("ado claims policy", "ok", f"no branch policy covers {PREFIX}")
    assert ado.board.permission_checks == [CREATE_BRANCH]
    posts = [r for r in ado.requests if r["path"] == "/contoso/_apis/security/permissionevaluationbatch"]
    assert [json.loads(r["body"]) for r in posts] == [CREATE_BRANCH]


def test_claims_rows_come_in_order_before_boards(tmp_cfg, repo, ado):
    _ci_state(ado)
    names = [c.name for c in run_checks(load_config(tmp_cfg(_backlog_patch())), repo) if c.name.startswith("ado ")]
    assert names[-3:] == ["ado claims branch", "ado claims policy", "ado boards"]


def test_claims_branch_denied_fails(tmp_cfg, repo, ado):
    ado.board.create_branch = False
    row = _claims_rows(tmp_cfg, repo, ado)["ado claims branch"]
    assert row.status == "fail"
    assert row.detail == "claims will be refused: this account cannot create branches in r"
    assert row.fix == "ask a project administrator for Create branch on r, or set backlog.claims: false"


@pytest.mark.parametrize("status", [401, 403, 400])
def test_claims_branch_unreadable_warns(tmp_cfg, repo, ado, status):
    ado.board.create_branch = status
    row = _claims_rows(tmp_cfg, repo, ado)["ado claims branch"]
    assert row.status == "warn" and row.detail == "not checked: the token cannot read permissions"


@pytest.mark.parametrize("reply", [{"evaluations": [{"value": "yes"}]}, {"evaluations": []}, {"evaluations": "x"}, []])
def test_claims_branch_reply_without_a_bool_warns(tmp_cfg, repo, ado, reply):
    ado.reply("POST", "/contoso/_apis/security/permissionevaluationbatch", 200, reply)
    row = _claims_rows(tmp_cfg, repo, ado)["ado claims branch"]
    assert row.status == "warn" and row.detail == "not checked: the token cannot read permissions"


def test_claims_branch_without_the_ids_warns_and_asks_nothing(tmp_cfg, repo, ado):
    ado.reply("GET", CONFIGS, 200, {"value": [], "count": 0})
    row = _claims_rows(tmp_cfg, repo, ado, state=False)["ado claims branch"]  # the fixture's repository reply has no ids
    assert row.status == "warn" and row.detail == "not checked: the token cannot read permissions"
    assert ado.board.permission_checks == []


@pytest.mark.parametrize("scope", [
    {"refName": "refs/heads/", "matchKind": "Prefix"},
    {"refName": "refs/heads/agentflow/claims/x", "matchKind": "Exact"},
    {"refName": PREFIX, "matchKind": "Prefix"},
    {"refName": "REFS/HEADS/AGENTFLOW/CLAIMS/a", "matchKind": "prefix"},
])
def test_claims_policy_covering_scope_fails(tmp_cfg, repo, ado, scope):
    state = _ci_state(ado)
    state.add_policy("reviewers", kind="reviewer", settings={"scope": [{"repositoryId": fake_ado.REPO_ID, **scope}]})
    rows = _claims_rows(tmp_cfg, repo, ado, state=False)
    assert rows["ado claims policy"].status == "fail"
    assert rows["ado claims policy"].detail == f"a branch policy covers {PREFIX}, so a claim push is refused"
    assert rows["ado claims policy"].fix == f"exclude {PREFIX} from the policy's scope, or set backlog.claims: false"
    assert rows["ado claims branch"].status == "ok"


def test_claims_policy_other_repo_or_disabled_ok(tmp_cfg, repo, ado):
    state = _ci_state(ado)
    covering = {"refName": "refs/heads/", "matchKind": "Prefix"}
    other = "11111111-0000-4000-8000-000000000000"
    state.add_policy("other repo", kind="reviewer", settings={"scope": [{"repositoryId": other, **covering}]})
    state.add_policy("off", kind="reviewer", enabled=False, settings={"scope": [{"repositoryId": fake_ado.REPO_ID, **covering}]})
    state.add_policy("main only", kind="reviewer")  # exact refs/heads/main on this repository
    state.add_policy("a sibling", kind="reviewer", settings={"scope": [{"repositoryId": fake_ado.REPO_ID,
                                                                         "refName": "refs/heads/agentflow/other/",
                                                                         "matchKind": "Prefix"}]})
    assert _claims_rows(tmp_cfg, repo, ado, state=False)["ado claims policy"].status == "ok"


def test_claims_policy_read_failure_goes_through_the_refusal_row(tmp_cfg, repo, ado):
    _ci_state(ado)
    ado.reply("GET", CONFIGS, 500, {"message": fake_ado.SENTINEL})
    row = _claims_rows(tmp_cfg, repo, ado, state=False)["ado claims policy"]
    assert row.status == "warn" and not fake_ado.leaks(row.detail, row.fix)


def test_no_claims_rows_when_claims_off_or_not_backlog_or_github(tmp_cfg, repo, ado):
    _ci_state(ado)
    assert _claims_rows(tmp_cfg, repo, ado, state=False, claims=False) == {}
    assert [c for c in _ado(run_checks(load_config(tmp_cfg(_patch())), repo)) if c.name.startswith("ado claims")] == []
    github = _patch(work_source={"kind": "backlog", "path": None}, forge={"host": "github"}, tracker={"kind": "github"})
    assert [c for c in run_checks(load_config(tmp_cfg(github)), repo) if c.name.startswith("ado claims")] == []
    assert ado.board.permission_checks == []


def test_boards_row_ok_and_query_probe_top_1(tmp_cfg, repo, ado):
    row = _boards_row(tmp_cfg, repo, ado, sync_tag="agentflow")
    assert row == Check("ado boards", "ok", "4 work item types read; the sync query runs")
    expected = boards_sync.wiql(AzureBoardsPolicy(sync_tag="agentflow"), "Fabrikam", ["Closed"])
    assert ado.board.queries[-1] == expected
    probe = [r for r in ado.requests if r["method"] == "POST" and r["path"] == WIQL_PATH][-1]
    assert json.loads(probe["body"]) == {"query": expected} and "%24top=1" in probe["query"]


def test_boards_row_without_a_sync_tag_runs_no_query(tmp_cfg, repo, ado):
    row = _boards_row(tmp_cfg, repo, ado, sync_tag="")
    assert row == Check("ado boards", "ok",
                        '4 work item types read; the Backlog sync is off (azure_boards.sync_tag is "")')
    assert [r["path"] for r in ado.requests if r["method"] == "POST"] == [WIQL_PATH]  # the Work Items scope row's alone
    assert not [r for r in ado.requests if r["path"].endswith("/states")]  # no state_on_start and no sync: one read


def test_boards_row_with_the_default_sync_runs_the_query(tmp_cfg, repo, ado):
    row = _boards_row(tmp_cfg, repo, ado)
    assert row == Check("ado boards", "ok", "4 work item types read; the sync query runs")
    assert ado.board.queries[-1] == boards_sync.wiql(AzureBoardsPolicy(), "Fabrikam", ["Closed"])


def test_boards_row_missing_type_set_by_pack_fails(tmp_cfg, repo, ado):
    row = _boards_row(tmp_cfg, repo, ado, types=["User Story", "Task", "Spike"])
    assert row.status == "fail"
    assert row.detail == "azure_boards.types names 'Task', which project Fabrikam does not have"
    assert row.fix


def test_boards_row_default_types_partly_missing_ok(tmp_cfg, repo, ado):  # q1
    del ado.board.states["Bug"]
    assert _boards_row(tmp_cfg, repo, ado).status == "ok"


def test_boards_row_default_types_all_missing_fails_naming_the_first(tmp_cfg, repo, ado):  # q1
    for kind in ("User Story", "Bug"):
        del ado.board.states[kind]
    row = _boards_row(tmp_cfg, repo, ado)
    assert row.status == "fail"
    assert row.detail == "azure_boards.types names 'User Story', which project Fabrikam does not have"


def test_boards_row_state_on_start_missing(tmp_cfg, repo, ado):
    row = _boards_row(tmp_cfg, repo, ado, state_on_start="Doing")
    assert row.status == "fail" and row.detail == "type 'User Story' has no state 'Doing' (azure_boards.state_on_start)"
    assert _boards_row(tmp_cfg, repo, ado, state_on_start="active").status == "ok"  # folded


def test_boards_row_state_on_start_skips_an_epic_type(tmp_cfg, repo, ado):
    ado.board.states["Epic"] = [("New", "Proposed"), ("Done", "Completed")]
    row = _boards_row(tmp_cfg, repo, ado, types=["Epic", "User Story"], state_on_start="Active")
    assert row.status == "ok", row


def test_boards_row_project_not_found(tmp_cfg, repo, ado):
    ado.reply("GET", "/contoso/Fabrikam/_apis/wit/workitemtypes", 404, {"message": fake_ado.SENTINEL})
    row = _boards_row(tmp_cfg, repo, ado)
    assert row.status == "fail" and row.detail == "project Fabrikam not found" and not fake_ado.leaks(row.detail, row.fix)


def test_boards_row_refused_sync_query_names_the_kind(tmp_cfg, repo, ado):
    ado.board.fail("POST", "wit/wiql", 400, after=1)  # the Work Items scope probe passes, the sync's probe is refused
    row = _boards_row(tmp_cfg, repo, ado, sync_tag="agentflow")
    assert row.status == "fail" and row.detail == "the sync query was refused: refused"


def test_boards_row_other_errors_go_through_the_refusal_row(tmp_cfg, repo, ado):
    ado.board.fail("GET", "wit/workitemtypes", 500, times=10)
    row = _boards_row(tmp_cfg, repo, ado)
    assert row.status == "warn" and row.name == "ado boards"


def test_boards_row_a_value_the_query_cannot_hold_is_the_grammar_text(tmp_cfg, repo, ado):
    row = _boards_row(tmp_cfg, repo, ado, sync_tag="a;b")
    assert row.status == "fail" and row.detail.startswith("azure_boards.sync_tag cannot be used in a query: ")
    assert [r for r in ado.requests if r["method"] == "POST"] == [r for r in ado.requests if r["path"] == WIQL_PATH]
    assert len([r for r in ado.requests if r["path"] == WIQL_PATH]) == 1  # only the scope probe; none for the sync


def _finding_rows(tmp_cfg, repo, ado, *, residual="issue", **overrides) -> list[Check]:
    """The `ado finding type` rows of a run of the checks; `overrides` patch other top-level keys."""
    ado._replies.pop(("POST", WIQL_PATH), None)
    cfg = load_config(tmp_cfg(_patch(autonomy={"residual_findings": residual}, **overrides)))
    return [c for c in run_checks(cfg, repo) if c.name == "ado finding type"]


def test_ado_finding_type_ok(tmp_cfg, repo, ado):
    ado.board.states["Task"] = list(ado.board.states["Bug"])
    assert _finding_rows(tmp_cfg, repo, ado) == [Check("ado finding type", "ok", "type 'Task' exists")]


def test_ado_finding_type_warns_when_missing(tmp_cfg, repo, ado):
    rows = _finding_rows(tmp_cfg, repo, ado, azure_boards={"finding_type": "Chore"})
    assert rows == [Check("ado finding type", "warn", "project Fabrikam has no work item type 'Chore'",
                          "findings would stop as finding_untracked: add the type or set azure_boards.finding_type")]


def test_ado_finding_type_absent(tmp_cfg, repo, ado):
    assert _finding_rows(tmp_cfg, repo, ado, residual="carry") == []
    assert _finding_rows(tmp_cfg, repo, ado, tracker={"kind": "github"}) == []
    _user("github:\n  enabled: true\nazure_devops:\n  enabled: false\n")
    assert _finding_rows(tmp_cfg, repo, ado) == []


def test_ado_finding_type_absent_when_the_types_read_fails(tmp_cfg, repo, ado):
    ado.board.fail("GET", "wit/workitemtypes", 500, times=10)
    ado._replies.pop(("POST", WIQL_PATH), None)
    cfg = load_config(tmp_cfg(_patch(autonomy={"residual_findings": "issue"})))
    rows = [c for c in run_checks(cfg, repo) if c.name.startswith("ado boards") or c.name == "ado finding type"]
    assert [(c.name, c.status) for c in rows] == [("ado boards", "warn")]


def test_ado_finding_type_reads_types_once(tmp_cfg, repo, ado):
    ado.board.states["Task"] = list(ado.board.states["Bug"])
    assert _finding_rows(tmp_cfg, repo, ado)
    reads = [r for r in ado.requests if r["method"] == "GET" and r["path"].endswith("/wit/workitemtypes")]
    assert len(reads) == 1


def test_no_boards_row_without_the_boards_tracker(tmp_cfg, repo, ado):
    cfg = load_config(tmp_cfg(_patch(tracker={"kind": "github"})))
    assert [c for c in run_checks(cfg, repo) if c.name == "ado boards"] == []


def test_no_row_writes_anything(tmp_cfg, repo, ado):
    _ci_state(ado)
    ado._replies.pop(("POST", WIQL_PATH), None)
    backlog = _backlog_patch()

    def patch(data: dict) -> None:
        backlog(data)
        data["azure_boards"] = {"sync_tag": "agentflow"}

    cfg = load_config(tmp_cfg(patch))
    assert {c.name for c in run_checks(cfg, repo)} >= {"ado claims branch", "ado claims policy", "ado boards"}
    posts = {r["path"] for r in ado.requests if r["method"] == "POST"}
    assert posts == {WIQL_PATH, "/contoso/_apis/security/permissionevaluationbatch"}
    assert {r["method"] for r in ado.requests} <= {"GET", "POST"}


def test_scope_touches_pure():
    guid = "g1"
    touching = [{"refName": "refs/heads/", "matchKind": "Prefix"},
                {"refName": f"{PREFIX}x", "matchKind": "Exact"},
                {"refName": PREFIX, "matchKind": "Prefix"},
                {"refName": PREFIX.upper() + "a", "matchKind": "prefix"}]
    for scope in touching:
        assert doctor._scope_touches([scope], guid, PREFIX) is True
        assert doctor._scope_touches([{**scope, "repositoryId": guid}], guid, PREFIX) is True
        assert doctor._scope_touches([{**scope, "repositoryId": "other"}], guid, PREFIX) is False
    for junk in (None, "refs/heads/", 3, [], [None, 3, "x", {}, {"refName": 5}, {"refName": None}], {"refName": PREFIX}):
        assert doctor._scope_touches(junk, guid, PREFIX) is False
    assert doctor._scope_touches([{"refName": "refs/heads/main", "matchKind": "Exact"}], guid, PREFIX) is False
    assert doctor._scope_touches([{"refName": "refs/heads/agentflow/other/", "matchKind": "Prefix"}], guid, PREFIX) is False


GH_ORIGIN = "https://github.com/acme/private.git"
GH_SENTINEL = "ghp_SENTINELsentinel0123456789"
GH_FIX = "set `github.token` in your user config to a token that may read this repository, or run `gh auth login`"


@pytest.fixture
def gh_git(monkeypatch, tmp_path):
    """A GitHub user file, `origin` read as `GH_ORIGIN`, no `gh` on PATH, and a recorder for `doctor.run_bounded`."""
    from agentflow import integrations_run

    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: GH_ORIGIN)
    (tmp_path / "nobin").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "nobin"))
    calls: list[tuple[list[str], dict[str, str]]] = []
    reply: list[tuple[int | None, str]] = [(0, "")]

    def run(argv, cwd, env=None):
        calls.append((argv, env or {}))
        return reply[0]

    monkeypatch.setattr(doctor, "run_bounded", run)
    return calls, reply


def test_github_git_auth_row_ok_with_token(gh_git, repo, monkeypatch):
    from agentflow import gitops

    calls, _ = gh_git
    _user("github:\n  enabled: true\n  token: env:MY_GH\n")
    monkeypatch.setenv("MY_GH", GH_SENTINEL)
    assert doctor._github_git_auth_row(repo) == Check("github git auth", "ok", "git reads origin (token from env)")
    argv, env = calls[0]
    assert argv == ["git", *gitops.NETWORK, "ls-remote", "origin", "HEAD"]
    assert GH_SENTINEL not in " ".join(argv)
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_CONFIG_COUNT"] == "1" and env["GIT_CONFIG_KEY_0"].endswith(".extraheader")


def test_github_git_auth_row_ok_without_token(gh_git, repo):
    _user("github:\n  enabled: true\n")
    assert doctor._github_git_auth_row(repo) == Check("github git auth", "ok", "git reads origin (no token)")
    assert "GIT_CONFIG_KEY_0" not in gh_git[0][0][1]


def test_github_git_auth_row_source_error(gh_git, repo):
    from agentflow import github_auth

    _user("github:\n  enabled: true\n  token: gh\n")
    row = doctor._github_git_auth_row(repo)
    with pytest.raises(github_auth.GitHubAuthError) as caught:
        github_auth.token("gh")
    assert row.status == "fail" and row.name == "github git auth"
    assert row.detail == str(caught.value) and row.fix == caught.value.fix
    assert gh_git[0] == []


def test_github_git_auth_row_explained(gh_git, repo, monkeypatch):
    _, reply = gh_git
    _user("github:\n  enabled: true\n")
    reply[0] = (128, "fatal: could not read Username for 'https://github.com': terminal prompts disabled")
    row = doctor._github_git_auth_row(repo)
    assert row.status == "fail"
    assert row.detail == "git could not read origin: " + git_auth.GITHUB_NO_TOKEN_LINE.format(source="unset")
    assert row.fix == GH_FIX
    _user("github:\n  enabled: true\n  token: env:MY_GH\n")
    monkeypatch.setenv("MY_GH", GH_SENTINEL)
    reply[0] = (128, f"fatal: something odd {GH_SENTINEL}\nfatal: other {GH_SENTINEL} failure")
    row = doctor._github_git_auth_row(repo)
    assert row.detail == "git could not read origin: fatal: other [redacted] failure"
    assert GH_SENTINEL not in row.detail


def test_github_git_auth_row_timeout(gh_git, repo):
    _user("github:\n  enabled: true\n")
    gh_git[1][0] = (None, "timed out")
    assert doctor._github_git_auth_row(repo).detail == "git could not read origin: timed out"


def test_github_git_auth_row_absent(gh_git, repo, tmp_cfg, monkeypatch):
    from agentflow import integrations_run

    _user("github:\n  enabled: true\n")
    for url in ("git@github.com:acme/x.git", "https://dev.azure.com/o/p/_git/r", "https://ghe.example.com/a/b"):
        monkeypatch.setattr(integrations_run, "_origin_url", lambda repo, url=url: url)
        assert doctor._github_git_auth_row(repo) is None
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: GH_ORIGIN)
    _user("github:\n  enabled: false\n")
    assert doctor._github_git_auth_row(repo) is None
    _user("github:\n  enabled: true\n")
    names = [c.name for c in run_checks(load_config(tmp_cfg()), repo)]
    assert names[names.index("remote") + 1] == "github git auth"
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: "git@github.com:acme/x.git")
    assert "github git auth" not in [c.name for c in run_checks(load_config(tmp_cfg()), repo)]
