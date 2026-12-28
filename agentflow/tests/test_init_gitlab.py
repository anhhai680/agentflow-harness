"""What `agentflow init` writes for a GitLab repository (issue #285): a claim on a branch, the lanes without `vuln`, and
no vuln settings. Every other host's pack and output stay as they were."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from conftest import run_git, user_config_file
from test_detect_gitlab import BAD
from test_init import fakebin, pack_file, run_init, set_ci, toy_repo, written
from test_plug_and_play import add_bug_lane_rule, confirm_gates

from agentflow import backlog_file, config_validate, detect, init, integrations, integrations_run, layers, vuln_setup
from agentflow.config import load_config

__all__ = ["fakebin", "toy_repo"]  # fixtures

BLOCKS = """# this engine keeps a GitLab claim on a branch, and `agentflow validate` asks for this line (playbook section 21)
backlog:
  claim_ref: branch

# the vuln lane is not available on GitLab
lanes: [feature, bug]
"""

HOSTNAMES = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
AUDIT_NOTE = "CI runs an audit step, but the vuln lane isn't available on GitLab, so no audit gate is proposed"


def on_host(monkeypatch: pytest.MonkeyPatch, origin: str, user: dict) -> None:
    user_config_file().write_text(yaml.safe_dump(user), encoding="utf-8")
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: origin)


@pytest.fixture
def on_gitlab(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    """`use(kind)`: that GitLab kind is enabled with one connection, and `origin` reads as its URL. The connection's
    token variable is unset, so no request is made."""
    monkeypatch.delenv("MY_GL", raising=False)

    def use(kind: str) -> None:
        connection = {"path": "contoso", "token": "env:MY_GL"}
        if kind == "gitlab_enterprise":
            connection["hostname"] = HOSTNAMES[kind]
        on_host(monkeypatch, f"https://{HOSTNAMES[kind]}/contoso/web.git",
                {kind: {"enabled": True, "connections": [connection]}})

    return use


def commit(repo: Path, files: dict[str, str]) -> None:
    """Commit `files` and push them: `init` reads the base branch."""
    for name, text in files.items():
        (repo / name).write_text(text, encoding="utf-8")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "files")
    run_git(repo, "push", "-q", "origin", "main")


def set_gitlab(repo: Path, text: str) -> None:
    commit(repo, {".gitlab-ci.yml": text})


def pack_text(repo: Path) -> str:
    return pack_file(repo).read_text(encoding="utf-8")


# --- the two blocks -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", integrations.GITLAB_KINDS)
def test_the_pack_has_the_two_gitlab_blocks(toy_repo, on_gitlab, kind):
    on_gitlab(kind)
    set_gitlab(toy_repo, "unit:\n  script: pytest -q\n")
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert BLOCKS in pack_text(toy_repo)
    assert list(written(toy_repo)["gates"]) == ["unit"]
    assert written(toy_repo)["gates_confirmed"] is False


def test_the_blocks_follow_the_dashboard_block(toy_repo, on_gitlab):
    on_gitlab("gitlab")
    code, out = run_init(toy_repo)
    assert code == 0, out
    keys = list(written(toy_repo))
    assert keys[keys.index("dashboard") + 1:][:2] == ["backlog", "lanes"]


@pytest.mark.parametrize("starter", layers.starter_names())
@pytest.mark.parametrize("scanner", [True, False], ids=["scanner", "no-scanner"])
def test_no_vuln_setting_is_written_or_printed(toy_repo, on_gitlab, starter, scanner):
    on_gitlab("gitlab")
    script = "[pytest -q, pip-audit]" if scanner else "pytest -q"
    commit(toy_repo, {".gitlab-ci.yml": f"unit:\n  script: {script}\n", "uv.lock": "version = 1\n"})
    code, out = run_init(toy_repo, starter=starter)
    assert code == 0, out
    pack = written(toy_repo)
    assert "vuln" not in pack
    assert "audit" not in pack.get("gates", {})
    assert "lockfiles" not in pack.get("gate_sets", {})
    assert "vuln.sync" not in out
    assert out.count(AUDIT_NOTE) == (1 if scanner else 0)


def _frozen_and_audited() -> detect.Detected:
    return detect.Detected(
        base_branch="main", base_ref=None, starter="python-uv", gates={"audit": {"run": "pip-audit"}}, gate_sets={},
        gate_source="ci", docs={}, skills=[], agent_docs=[], notes=[], probe="audit",
        lockfile_gates={"frozen_uv": {"run": "uv sync --frozen"}})


def test_pack_data_leaves_the_vuln_settings_out_whatever_it_is_given():
    base = init.base_of("python-uv")
    # the same input writes them on GitHub, so their absence on GitLab is `gitlab`'s doing
    assert {"vuln"} <= set(init.pack_data(_frozen_and_audited(), base=base))
    assert "lockfiles" in init.pack_data(_frozen_and_audited(), base=base)["gate_sets"]

    data = init.pack_data(_frozen_and_audited(), base=base, gitlab=True, alert_sync=True)

    assert "vuln" not in data
    assert "frozen_uv" not in data.get("gates", {}) and "lockfiles" not in data.get("gate_sets", {})


def test_a_red_baseline_copies_no_lockfile_set_from_the_starter():
    base = init.base_of("python-uv")
    base = {**base, "gate_sets": {**base["gate_sets"], "lockfiles": ["frozen_uv"]}}
    red = frozenset({"test"})

    assert "lockfiles" in init.pack_data(_frozen_and_audited(), base=base, red=red)["gate_sets"]
    assert "lockfiles" not in init.pack_data(_frozen_and_audited(), base=base, red=red, gitlab=True)["gate_sets"]


def test_pack_data_states_neither_lanes_nor_backlog_without_gitlab():
    data = init.pack_data(_frozen_and_audited(), base=init.base_of("python-uv"))
    assert "lanes" not in data and "backlog" not in data


@pytest.mark.parametrize("kind", integrations.GITLAB_KINDS)
def test_init_says_nothing_about_vuln_sync(kind):
    assert vuln_setup.init_note(kind, {}, {}, []) is None


def test_the_host_is_resolved_before_the_repository_is_read(toy_repo, on_gitlab, monkeypatch):
    on_gitlab("gitlab")
    calls: list[tuple] = []
    hosts, read = init._origin_hosts, detect.detect

    def origin_hosts(repo):
        calls.append(("hosts",))
        return hosts(repo)

    def detected(repo, starter=None, *, gitlab=False):
        calls.append(("detect", gitlab))
        return read(repo, starter, gitlab=gitlab)

    monkeypatch.setattr(init, "_origin_hosts", origin_hosts)
    monkeypatch.setattr(detect, "detect", detected)
    code, out = run_init(toy_repo)

    assert code == 0, out
    assert calls == [("hosts",), ("detect", True)]


def test_an_uncommitted_gitlab_file_changes_nothing(toy_repo, on_gitlab):
    on_gitlab("gitlab")
    set_gitlab(toy_repo, "unit:\n  script: pytest -q\n")
    (toy_repo / ".gitlab-ci.yml").write_text("unit:\n  script: npm test\n", encoding="utf-8")
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert written(toy_repo)["gates"]["unit"]["run"] == "pytest -q"
    assert "npm test" not in pack_text(toy_repo)


@pytest.mark.parametrize("kind", integrations.GITLAB_KINDS)
@pytest.mark.parametrize("starter", layers.starter_names())
def test_every_starter_validates_clean_on_gitlab(toy_repo, on_gitlab, kind, starter):
    on_gitlab(kind)
    set_gitlab(toy_repo, "unit:\n  script: pytest -q\n")
    code, out = run_init(toy_repo, starter=starter)
    assert code == 0, out
    add_bug_lane_rule(toy_repo, out)
    confirm_gates(toy_repo)
    issues = config_validate.validate(load_config(pack_file(toy_repo)), toy_repo)
    assert [i for i in issues if i.level in ("error", "warning")] == []


def test_a_numbered_job_alone_gives_no_ci_checks(toy_repo, on_gitlab):
    on_gitlab("gitlab")
    set_gitlab(toy_repo, "t:\n  parallel: 3\n  script: [pytest -q]\n")
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert written(toy_repo)["gates"]["t"]["run"] == "pytest -q"
    assert "ci_checks" not in pack_text(toy_repo)
    assert "t 1/3 to t 3/3" in out


# --- untrusted text -------------------------------------------------------------------------------------------------

def test_job_names_that_are_not_plain_words_stay_out_of_the_pack(toy_repo, on_gitlab):
    on_gitlab("gitlab")
    jobs = {"42": "pytest -q", "a # b": "ruff check .", 'q"uote': "mypy .", "line\nbreak": "npm test"}
    set_gitlab(toy_repo, yaml.safe_dump({name: {"script": run} for name, run in jobs.items()}, sort_keys=False))
    code, out = run_init(toy_repo)

    assert code == 0, out
    load_config(pack_file(toy_repo), user=False)
    gates = written(toy_repo)["gates"]
    assert {name: gate["run"] for name, gate in gates.items()} == dict(zip(
        ("42", "a_b", "q_uote", "line_break"), jobs.values(), strict=True))  # a gate is named by the job's slug
    stated = "\n".join(line for line in pack_text(toy_repo).splitlines() if not line.lstrip().startswith("#"))
    for name in ("a # b", 'q"uote', "line\nbreak"):
        assert name not in stated


INHERITED = ("include:\n  - local: ci/more.yml\n.base:\n  script: [make base]\n"
             "unit:\n  script: [!reference [.base, script]]\n")


@pytest.mark.parametrize("text", [*BAD.values(), INHERITED], ids=[*BAD.keys(), "include, hidden job and reference"])
def test_a_file_that_cannot_be_read_still_exits_zero_with_a_note(toy_repo, on_gitlab, text):
    on_gitlab("gitlab")
    set_gitlab(toy_repo, text)
    code, out = run_init(toy_repo)
    assert code == 0, out
    assert ".gitlab-ci.yml" in out
    assert BLOCKS in pack_text(toy_repo)


# --- the other hosts ------------------------------------------------------------------------------------------------

OTHER_HOSTS = {
    "github": ("https://github.com/fabrikam/toy.git", {}),
    "github_enterprise": ("https://github.contoso.com/fabrikam/toy.git", {"github_enterprise": {
        "enabled": True, "connections": [{"hostname": "github.contoso.com", "organization": "fabrikam",
                                          "token": "env:GHE_PAT"}]}}),
    "azure_repos": ("https://dev.azure.com/contoso/Fabrikam/_git/toy", {"azure_devops": {
        "enabled": True, "connections": [{"url": "https://dev.azure.com/contoso"}]}}),
}


def remove_written(repo: Path) -> None:
    shutil.rmtree(repo / ".agentflow")
    (repo / backlog_file.FILE).unlink(missing_ok=True)


@pytest.mark.parametrize("host", OTHER_HOSTS)
def test_a_gitlab_file_changes_nothing_on_another_host(toy_repo, monkeypatch, host):
    monkeypatch.delenv("GHE_PAT", raising=False)
    on_host(monkeypatch, *OTHER_HOSTS[host])
    set_ci(toy_repo, [{"name": "Tests", "run": "pytest -q"}, {"name": "Lint", "run": "ruff check ."}])
    run_git(toy_repo, "push", "-q", "origin", "main")

    def initialised() -> tuple[str, str]:
        code, out = run_init(toy_repo)
        assert code == 0, out
        text = pack_text(toy_repo)
        remove_written(toy_repo)
        return out, text

    initialised()  # settles the messages only a first run prints
    before = initialised()
    set_gitlab(toy_repo, "unit:\n  script: npm test\n")

    assert initialised() == before
