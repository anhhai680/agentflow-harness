"""Claims and the other commands on a GitLab repository (issue-280, Design §7 and §9; issue-282, C5, C6 and §8): a claim
push starts no pipeline, "is it merged?" reads the merged merge requests, `sync-prs` with no run says nothing is wrong,
the worktree cleanup asks no host but the run's own, and a dry run names a merge request."""

from __future__ import annotations

from pathlib import Path

import pytest
import test_worktree_cleanup
import yaml
from conftest import run_git, user_config_file
from test_ci import AT_FINISH, EARLY
from test_claims import remote_refs
from test_worktree_cleanup import done_run, gh_views, tree_of

from agentflow import (
    claims,
    config_trust,
    gitlab_http,
    gitops,
    graph_pin,
    integrations_run,
    vuln,
    vuln_start,
    worktree_cleanup_run,
)
from agentflow.conditions import evaluate, make_ctx
from agentflow.flow import main
from agentflow.forge import HostError
from agentflow.integrations import GITLAB_KINDS, Hosts
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

gh = test_worktree_cleanup.gh  # the fake `gh` first on PATH; a fixture of another file, under its own name

URLS = {
    "gitlab": "https://gitlab.com/fabrikam/app.git",
    "gitlab_enterprise": "https://gitlab.contoso.com/fabrikam/app.git",
}
CONNECTIONS = {
    "gitlab": {"path": "fabrikam", "token": "env:GL_PAT"},
    "gitlab_enterprise": {"hostname": "gitlab.contoso.com", "path": "fabrikam", "token": "env:GL_PAT"},
}
GHE = {"hostname": "github.contoso.com", "organization": "fabrikam", "token": "env:GHE_PAT"}
RUN = "20261224-0900-feature-b"
BACKLOG = """version: 1
items:
  - {id: a, title: Alpha, status: done}
  - {id: b, title: Bee, status: ready}
  - {id: c, title: Sea, status: ready, depends_on: [a]}
  - {id: d, title: Dee, status: ready, depends_on: [a, b]}
"""


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(integrations_run, "_ORIGINS", {})  # the origin is read once per path per process
    monkeypatch.setenv("GL_PAT", "glpat-test")
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)  # this suite may itself run inside an agentflow run
    monkeypatch.delenv(graph_pin.ENV, raising=False)


@pytest.fixture
def served(monkeypatch):
    with FakeGitLab() as fake:
        for name, value in fake_gitlab.env(fake).items():
            monkeypatch.setenv(name, value)
        yield fake


def connect(kind: str) -> None:
    """A user file whose switch for `kind` is on and whose one connection serves the repository."""
    block = {kind: {"enabled": True, "connections": [CONNECTIONS[kind]]}}
    user_config_file().write_text(yaml.safe_dump(block), encoding="utf-8")


def fake_origin(monkeypatch, url: str) -> None:
    """`origin` reads as `url` while git itself still talks to the fixture's bare repository."""
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)


# --------------------------------------------------------------------------- claim pushes


@pytest.fixture
def pushes(monkeypatch) -> list[list[str]]:
    """The argv, from `push` on, of every push the claims make; git still runs it."""
    seen: list[list[str]] = []
    real = claims._run

    def spy(repo, *args, **kwargs):
        if "push" in args:
            seen.append(list(args[args.index("push"):]))
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(claims, "_run", spy)
    return seen


def claim_pack(flow_repo, claim_ref: str, **more):
    return flow_repo.configure(
        {"work_source": {"kind": "backlog", "path": None}, "backlog": {"claim_ref": claim_ref}, **more})


def claim_round(cfg, repo: Path):
    """Create, advance and release one claim; the three commits' shas as `(created, moved)`."""
    held = claims.create(cfg, repo, "b", run=RUN, lane="feature", phase="define")
    moved = claims.advance(cfg, repo, held, phase="build", status="running")
    claims.release(cfg, repo, moved)
    return held.sha, moved.sha


def argv(name: str, expected: str, source: str, *options: str) -> list[str]:
    return ["push", "--no-verify", "--no-signed", "--recurse-submodules=no",
            f"--force-with-lease={name}:{expected}", *options, "origin", f"{source}:{name}"]


@pytest.mark.parametrize("claim_ref", ["refs", "branch"])
@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_a_claim_push_skips_ci(kind, claim_ref, flow_repo, pushes, monkeypatch):
    connect(kind)
    fake_origin(monkeypatch, URLS[kind])
    run_git(flow_repo.origin, "config", "receive.advertisePushOptions", "true")
    cfg = claim_pack(flow_repo, claim_ref, forge={"host": "github"})  # the rule reads `origin`, not the pack
    created, moved = claim_round(cfg, flow_repo.root)
    name = claims.ref(cfg, "b")
    skip = "--push-option=ci.skip"
    assert pushes == [argv(name, "", created, skip), argv(name, created, moved, skip), argv(name, moved, "", skip)]
    assert name not in remote_refs(flow_repo)


@pytest.mark.parametrize("url", [
    "https://github.com/fabrikam/app.git",
    "https://github.contoso.com/fabrikam/app.git",
    "https://dev.azure.com/fabrikam/platform/_git/app",
])
def test_no_other_host_gets_the_option(url, flow_repo, pushes, monkeypatch):
    user_config_file().write_text(yaml.safe_dump({"github_enterprise": {"connections": [GHE]}}), encoding="utf-8")
    fake_origin(monkeypatch, url)
    cfg = claim_pack(flow_repo, "branch")  # the bare origin takes no push option, as before
    created, moved = claim_round(cfg, flow_repo.root)
    name = claims.ref(cfg, "b")
    assert pushes == [argv(name, "", created), argv(name, created, moved), argv(name, moved, "")]


@pytest.mark.parametrize("when", ["from the start", "after the header was made"])
@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_a_broken_user_file_pushes_nothing(kind, when, flow_repo, pushes, monkeypatch):
    connect(kind)
    fake_origin(monkeypatch, URLS[kind])
    cfg = claim_pack(flow_repo, "branch")

    def break_file() -> None:
        user_config_file().write_text("gitlab: [\n", encoding="utf-8")

    real = claims._origin_env
    if when == "from the start":
        break_file()
    else:
        def breaks_after(repo):
            env = real(repo)
            break_file()
            return env

        monkeypatch.setattr(claims, "_origin_env", breaks_after)
    with pytest.raises(claims.Unreachable) as caught:
        claims.create(cfg, flow_repo.root, "b", run=RUN, lane="feature", phase="define")
    with pytest.raises(claims.Unreachable) as today:
        real(flow_repo.root)
    assert str(caught.value) == str(today.value)
    assert pushes == []
    assert claims.ref(cfg, "b") not in remote_refs(flow_repo)


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_the_run_branch_is_pushed_without_it(kind, flow_repo, monkeypatch):
    connect(kind)
    fake_origin(monkeypatch, URLS[kind])
    seen: list[tuple] = []
    real = gitops._git

    def spy(cwd, *args, **kwargs):
        if "push" in args:
            seen.append(args[args.index("push"):])
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(gitops, "_git", spy)
    gitops.push(flow_repo.root, "next")
    assert seen == [("push", "--no-verify", "-q", "-u", "origin", "refs/heads/next:refs/heads/next")]


# --------------------------------------------------------------------------- "is it merged?"


def merged_questions(flow_repo):
    """What `modules_done` says of `c` (its dependency is `done` in the file) and of `d` (one is not), and what
    `branch_merged` says of `b`'s branch."""
    (flow_repo.root / "backlog.yml").write_text(BACKLOG, encoding="utf-8")
    cfg = flow_repo.configure({"work_source": {"kind": "backlog", "path": None}})

    def ask(module: str, check: dict) -> tuple[bool | None, str]:
        result = evaluate(cfg, check, make_ctx(cfg, flow_repo.root, "feature", {"module": module}))
        return result.value, result.reason

    done = ask("c", {"check": "modules_done"})
    open_dep = ask("d", {"check": "modules_done"})
    branch = ask("d", {"check": "branch_merged", "branch": "flow/feature/b"})
    return done, open_dep, branch


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_is_it_merged(kind, flow_repo, gh, served, monkeypatch):
    connect(kind)
    fake_origin(monkeypatch, URLS[kind])
    served.serve("fabrikam/app")

    def answers() -> list[bool | None]:
        done, open_dep, branch = merged_questions(flow_repo)
        assert done[0] is True and done[1].startswith("done: a (")
        return [open_dep[0], branch[0]]

    assert answers() == [False, False]
    served.add_merged("flow/feature/b", "next", source_project_id=99)  # a fork's merge request
    assert answers() == [False, False]
    served.add_merged("flow/feature/b", "next")
    assert answers() == [True, True]
    served.reply("GET", "/api/v4/projects/fabrikam%2Fapp/merge_requests", 500)
    _, open_dep, branch = merged_questions(flow_repo)
    assert open_dep == (None, gitlab_http.MESSAGES["server"])
    assert branch == (None, gitlab_http.MESSAGES["server"])
    assert gh.read_text(encoding="utf-8") == ""


def test_on_github_the_unknown_answer_still_names_gh(flow_repo, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    _, open_dep, branch = merged_questions(flow_repo)
    for value, reason in (open_dep, branch):
        assert value is None and reason.startswith("gh failed: ")


# --------------------------------------------------------------------------- sync-prs


def sync_prs(flow_repo, *flags: str) -> int:
    return main(["-C", str(flow_repo.root), "sync-prs", "--config", str(flow_repo.cfg.path), *flags])


@pytest.mark.parametrize("flags", [(), ("--dry-run",), ("--json",)])
@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_sync_prs_with_nothing_to_do(kind, flags, flow_repo, served, monkeypatch, capsys):
    connect(kind)
    fake_origin(monkeypatch, URLS[kind])
    flow_repo.configure({"ci": {"keep_mergeable": ["feature"]}}, autopilot=True)
    assert sync_prs(flow_repo, *flags) == 0
    assert capsys.readouterr().err == ""
    assert served.requests == []


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_sync_prs_with_no_lane_listed_is_as_before(kind, flow_repo, monkeypatch, capsys):
    connect(kind)
    fake_origin(monkeypatch, URLS[kind])
    flow_repo.configure({"ci": {"keep_mergeable": []}}, autopilot=True)
    assert sync_prs(flow_repo) == 0
    said = capsys.readouterr()
    assert (said.out, said.err) == ("ci.keep_mergeable lists no lane: nothing to keep mergeable\n", "")


# --------------------------------------------------------------------------- worktree cleanup


@pytest.mark.parametrize("run_forge, pack_forge", [
    *[(kind, "github") for kind in GITLAB_KINDS],
    *[("github", kind) for kind in GITLAB_KINDS],
    ("gitlab", "gitlab_enterprise"),
])
def test_cleanup_asks_no_other_host(run_forge, pack_forge, flow_repo, gh, served, monkeypatch):
    pr_url = "https://github.com/fabrikam/app/pull/3"
    if run_forge in GITLAB_KINDS:
        pr_url = URLS[run_forge].removesuffix(".git") + "/-/merge_requests/3"
    run = done_run(flow_repo, monkeypatch, pr_url=pr_url)
    run.emit("pr_merged", url=pr_url, head=gitops.head(tree_of(run)))  # a merge already known
    monkeypatch.setattr(config_trust, "run_hosts", lambda _run: Hosts(run_forge, run_forge))
    cfg = flow_repo.cfg
    if pack_forge in GITLAB_KINDS:
        connect(pack_forge)
        fake_origin(monkeypatch, URLS[pack_forge])
        cfg = flow_repo.configure()
    assert cfg.hosts.forge == pack_forge
    for trigger in ("after_merge", "sweep", "archived"):
        assert worktree_cleanup_run.clean(cfg, flow_repo.root, run, trigger, True) == ""
    assert worktree_cleanup_run.sweep(cfg, flow_repo.root) == []
    assert tree_of(run).is_dir()
    assert not [e for e in run.events.read() if e["type"].startswith("worktree_")]
    assert served.requests == [] and gh_views(gh) == 0


# --------------------------------------------------------------------------- dry run


def dry_run(flow_repo, capsys, patch: dict) -> str:
    flow_repo.configure(patch, autopilot=True)
    assert main(["run", "bug", "--task", "x", "--dry-run", "--config", str(flow_repo.cfg.path)]) == 0
    return capsys.readouterr().out


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_dry_run_names_a_merge_request(kind, flow_repo, capsys, monkeypatch):
    connect(kind)
    fake_origin(monkeypatch, URLS[kind])
    early = dry_run(flow_repo, capsys, EARLY)
    assert early.count("  ⇪ early draft PR: git push origin <branch>; open a draft merge request\n") == 1
    at_finish = dry_run(flow_repo, capsys, AT_FINISH)
    assert ("  ship/finish: git pull --no-commit origin next; check the result; git push -u origin <branch>; "
            "open a draft merge request into next\n") in at_finish
    for said in (early, at_finish):
        assert ("  ship/ci: watch the merge request's pipeline; fix what fails and push; mark the merge request "
                "ready\n") in said
    assert "gh pr" not in early + at_finish


def test_dry_run_on_github_is_as_before(flow_repo, capsys):
    early = dry_run(flow_repo, capsys, EARLY)
    assert early.count("  ⇪ early draft PR: git push origin <branch>; gh pr create --draft\n") == 1
    assert ("  ship/finish: git pull --no-commit origin next; check the result; git push -u origin <branch>; "
            "gh pr create --draft --base next --head <branch>\n") in early
    assert "  ship/ci: gh pr checks <pr>; fix what fails and push; gh pr ready <pr>\n" in early


# --------------------------------------------------------------------------- the vuln lane's alerts


@pytest.mark.parametrize("kind", GITLAB_KINDS)
def test_the_alerts_are_refused_before_any_gh_call(kind, flow_repo, gh, monkeypatch):
    """Dependabot is GitHub's: `--all-alerts`, `--alert` and the Dependabot PR list refuse in one line."""
    connect(kind)
    fake_origin(monkeypatch, URLS[kind])
    cfg = flow_repo.configure({"vuln": {"source": "dependabot"}})
    assert cfg.hosts.forge == kind
    for call in (lambda: vuln_start.gather_all(cfg, flow_repo.root, "main"),
                 lambda: vuln.gather_alert(cfg.vuln, "5", flow_repo.root, fork="main", cfg=cfg),
                 lambda: vuln.open_dependabot_prs(flow_repo.root, cfg)):
        with pytest.raises(HostError, match="the vuln lane needs GitHub .* on a GitLab forge"):
            call()
    assert not gh.exists() or gh.read_text(encoding="utf-8") == ""
