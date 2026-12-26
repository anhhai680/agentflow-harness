"""`forge_gitlab`: merge requests of a run on GitLab, against `fake_gitlab` (issue-280, C4 and Design §1 and §3)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qsl

import pytest
from conftest import user_config_file

from agentflow import forge_gitlab, gitlab_auth, gitlab_http, integrations, integrations_run, layers
from agentflow.forge import Check, HostError, MergeSkipped, MergeState, MergeTimeout, PrRef
from agentflow.gitlab_http import GitLabError
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

SENTINEL = "glpat-SENTINELsentinel01234"
TOKEN_ENV = "MY_GL"
HOSTS = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
PROJECT = "fabrikam/platform/api"
MRS = "/api/v4/projects/fabrikam%2Fplatform%2Fapi/merge_requests"
USER = "/api/v4/user"
BRANCH = "flow/feature/x"


class World:
    """One repository on one kind of GitLab: the fake server, the `origin` the engine reads and a forge."""

    def __init__(self, fake: FakeGitLab, kind: str, root: Path) -> None:
        self.fake = fake
        self.kind = kind
        self.host = HOSTS[kind]
        self.root = root
        self.origin: str | None = f"https://{self.host}/{PROJECT}.git"
        self.cfg = SimpleNamespace(hosts=integrations.Hosts(kind, kind),
                                   context=SimpleNamespace(gate_output_lines=200),
                                   project=SimpleNamespace(fork_from="main"),
                                   ci={"poll_s": 0, "timeout_min": 0})
        self.forge = forge_gitlab.forge_for(root, self.cfg)
        self.token_calls = 0

    def url(self, iid: int = 1) -> str:
        return f"https://{self.host}/{PROJECT}/-/merge_requests/{iid}"

    def body(self, text: str = "Summary\n") -> Path:
        path = self.root / "body.md"
        path.write_text(text, encoding="utf-8")
        return path

    def create(self, text: str = "Summary\n", title: str = "Add it") -> str:
        return self.forge.create_draft_pr(self.root, "main", BRANCH, title, self.body(text))

    def sent(self, method: str) -> list[dict]:
        return [one for one in self.fake.requests if one["method"] == method]


@pytest.fixture(params=list(HOSTS))
def world(request, tmp_path, monkeypatch):
    kind = request.param
    hostname = f"      hostname: {HOSTS[kind]}\n" if kind == "gitlab_enterprise" else ""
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


# -- opening the draft, and taking over an earlier one --------------------------------------------------------------


def test_create(world):
    url = world.forge.create_draft_pr(world.root, "main", BRANCH, "Draft: Add it", world.body("Summary\n/merge\n"),
                                      work_item="5")
    assert url == world.url(1)  # from `origin`: the reply's `web_url` names another host
    assert world.fake.requests == [{
        "method": "POST", "path": MRS, "query": "", "token": True,
        "body": {"source_branch": BRANCH, "target_branch": "main", "title": "Draft: Add it",
                 "description": "Summary\n\\/merge\n", "remove_source_branch": False},
    }]
    assert world.fake.requests[0]["body"]["remove_source_branch"] is False


@pytest.mark.parametrize("reply", [
    {"draft": True}, {"iid": 0, "draft": True}, {"iid": -1, "draft": True}, {"iid": True, "draft": True},
    {"iid": "7", "draft": True}, {"iid": 7}, {"iid": 7, "draft": False}, [{"iid": 7, "draft": True}],
])
def test_an_unusable_create_reply_is_refused(world, reply):
    world.fake.reply("POST", MRS, 201, reply)
    with pytest.raises(GitLabError) as found:
        world.create()
    assert found.value.kind == "refused"


def test_only_a_conflict_starts_the_search_for_an_earlier_draft(world):
    world.fake.reply("POST", MRS, 500)
    with pytest.raises(GitLabError) as found:
        world.create()
    assert found.value.kind == "server"
    assert not world.sent("GET")


def test_an_earlier_draft_is_taken_over(world):
    first = world.create("old\n")
    assert world.create("new\n/close\n") == first
    assert len(world.fake.mrs) == 1
    assert world.fake.mrs[0]["description"] == "new\n\\/close\n"
    listed = [one for one in world.sent("GET") if one["path"] == MRS]
    assert len(listed) == 1
    assert sorted(listed[0]["query"].split("&")) == sorted(
        ["state=opened", "source_branch=flow%2Ffeature%2Fx", "target_branch=main", "per_page=100", "page=1"])


def _two(fake: FakeGitLab) -> None:
    fake.mrs.append({**fake.mrs[0], "iid": 2})


STANDS = {
    "two open": _two,
    "none": lambda fake: fake.reply("GET", MRS, 200, []),
    "another author": lambda fake: fake.mrs[0].update(author={"id": 8}),
    "a fork": lambda fake: fake.mrs[0].update(source_project_id=99),
    "not a draft": lambda fake: fake.mrs[0].update(draft=False),
    "the list fails": lambda fake: fake.reply("GET", MRS, 500),
    "the user is refused": lambda fake: fake.reply("GET", USER, 401),
    "iid is a boolean": lambda fake: fake.mrs[0].update(iid=True),
}


@pytest.mark.parametrize("name", list(STANDS))
def test_the_conflict_stands(world, name):
    world.create()
    STANDS[name](world.fake)
    with pytest.raises(GitLabError) as found:
        world.create("new\n")
    assert (found.value.kind, found.value.status) == ("conflict", 409)
    assert not world.sent("PUT") and len(world.sent("POST")) == 2


def test_a_description_that_cannot_be_written_raises_its_own_error(world):
    world.create()
    world.fake.reply("PUT", f"{MRS}/1", 500)
    with pytest.raises(GitLabError) as found:
        world.create("new\n")
    assert found.value.kind == "server"


# -- marking ready ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("edited, wanted", [
    ("Draft: A person's title", "A person's title"), ("[Draft] /merge now", "\\/merge now"),
])
def test_mark_ready(world, edited, wanted):
    url = world.create()
    world.fake.mrs[0]["title"] = edited
    world.forge.mark_ready(world.root, url)
    assert [one["body"] for one in world.sent("PUT")] == [{"title": wanted}]
    assert world.fake.mrs[0]["draft"] is False


def test_mark_ready_writes_nothing_when_it_is_not_a_draft(world):
    url = world.create()
    world.fake.mrs[0]["draft"] = False
    world.forge.mark_ready(world.root, url)
    assert not world.sent("PUT")


@pytest.mark.parametrize("draft", [True, False])
@pytest.mark.parametrize("state", ["closed", "merged", "locked"])
def test_mark_ready_refuses_an_mr_that_is_not_open(world, state, draft):
    url = world.create()
    world.fake.mrs[0].update(state=state, draft=draft)
    with pytest.raises(HostError) as found:
        world.forge.mark_ready(world.root, url)
    assert str(found.value) == forge_gitlab.MR_NOT_OPEN
    assert not world.sent("PUT")


@pytest.mark.parametrize("change", [{"state": None}, {"draft": "yes"}, {"title": 7}, {"iid": 2}])
def test_mark_ready_refuses_an_unusable_read(world, change):
    url = world.create()
    world.fake.mrs[0].update(change)
    if "iid" in change:
        world.fake.reply("GET", f"{MRS}/1", 200, world.fake.mrs[0])
    with pytest.raises(GitLabError) as found:
        world.forge.mark_ready(world.root, url)
    assert found.value.kind == "refused"
    assert not world.sent("PUT")


@pytest.mark.parametrize("reply", [{"draft": True}, {}, {"draft": 0}, None])
def test_a_reply_that_is_still_a_draft_is_an_error(world, reply):
    url = world.create()
    world.fake.reply("PUT", f"{MRS}/1", 200, reply)
    with pytest.raises(GitLabError) as found:
        world.forge.mark_ready(world.root, url)
    assert found.value.kind == "refused"


# -- reading ----------------------------------------------------------------------------------------------------------


def _mr(**change: object) -> dict:
    return {"iid": 1, "sha": "AB" * 20, "title": "Draft: Add it", "state": "opened", "draft": True,
            "source_branch": BRANCH, "has_conflicts": False, "detailed_merge_status": "draft_status", **change}


@pytest.mark.parametrize("state, wanted", [("opened", "OPEN"), ("locked", "OPEN"), ("closed", "CLOSED"),
                                           ("merged", "MERGED")])
def test_merge_state(world, state, wanted):
    world.fake.reply("GET", f"{MRS}/1", 200, _mr(state=state))
    assert world.forge.pr_merge_state(world.root, world.url(), policies=True) == MergeState(
        mergeable="MERGEABLE", merge_state="DRAFT", head="ab" * 20, title="Add it", number=1, state=wanted,
        draft=True, branch=BRANCH,
    )


@pytest.mark.parametrize("change", [
    {"state": "reopened"}, {"state": []}, {"sha": "abc"}, {"sha": None}, {"sha": "g" * 40}, {"iid": 2},
    {"iid": True}, {"title": None}, {"draft": None}, {"source_branch": None},
])
def test_an_unusable_merge_state_reply_is_refused(world, change):
    world.fake.reply("GET", f"{MRS}/1", 200, _mr(**change))
    with pytest.raises(GitLabError) as found:
        world.forge.pr_merge_state(world.root, world.url())
    assert found.value.kind == "refused"


def test_mergeable_never_raises(world, monkeypatch):
    url = world.create()
    assert world.forge.pr_mergeable(world.root, url) == "MERGEABLE"
    world.fake.reply("GET", f"{MRS}/1", 500)
    assert world.forge.pr_mergeable(world.root, url) == "UNKNOWN"
    assert world.forge.pr_mergeable(world.root, "https://elsewhere.invalid/a/b/-/merge_requests/1") == "UNKNOWN"
    monkeypatch.delenv(TOKEN_ENV)
    gitlab_auth._CACHE.clear()
    assert world.forge.pr_mergeable(world.root, url) == "UNKNOWN"


def test_pr_head(world):
    world.fake.reply("GET", f"{MRS}/1", 200, _mr())
    world.fake.reply("GET", f"{MRS}/1", 200, _mr(sha=None))
    world.fake.reply("GET", f"{MRS}/1", 200, {"iid": 1})
    world.fake.reply("GET", f"{MRS}/1", 200, _mr(sha=7))
    assert world.forge.pr_head(world.root, world.url()) == "ab" * 20
    assert world.forge.pr_head(world.root, world.url()) == ""
    assert world.forge.pr_head(world.root, world.url()) == ""
    with pytest.raises(GitLabError):
        world.forge.pr_head(world.root, world.url())


def test_comment_is_escaped(world):
    url = world.create()
    world.forge.comment(world.root, url, "done\n/close\n")
    assert world.fake.mrs[0]["notes"] == ["done\n\\/close\n"]


def test_update_pr_body_is_escaped(world):
    url = world.create()
    world.forge.update_pr_body(world.root, url, world.body("```\n/merge\n```\n"))
    assert world.fake.mrs[0]["description"] == "```\n\\/merge\n```\n"


def test_a_description_file_that_cannot_be_read(world):
    with pytest.raises(HostError) as found:
        world.forge.update_pr_body(world.root, world.url(), world.root / "absent.md")
    assert str(found.value) == forge_gitlab.BODY_UNREADABLE
    assert not world.fake.requests


# -- which branches are merged ----------------------------------------------------------------------------------------


def _query(request: dict) -> dict[str, str]:
    return dict(parse_qsl(request["query"]))


def test_merged_branches(world):
    world.fake.add_merged("flow/feature/a")
    world.fake.add_merged("flow/feature/fork", source_project_id=99)
    world.fake.add_merged("flow/feature/gone", source_project_id=None)  # a deleted fork
    world.fake.add_merged("flow/feature/other", "release")
    world.fake.add_merged("has space")
    assert world.forge.merged_branches(world.root, 200) == {"flow/feature/a"}
    [request] = world.fake.requests
    assert _query(request) == {
        "state": "merged", "target_branch": "main", "order_by": "updated_at", "sort": "desc",
        "per_page": "100", "page": "1"}


@pytest.mark.parametrize("limit, pages, found", [
    (5000, ["1", "2"], 200), (200, ["1", "2"], 200), (100, ["1"], 100), (50, ["1"], 50), (1, ["1"], 1),
    (0, ["1"], 1),
])
def test_merged_branches_reads_what_the_limit_needs(world, limit, pages, found):
    for number in range(1200):  # more than the ten pages `gitlab_http.pages` takes
        world.fake.add_merged(f"flow/feature/{number}")
    assert len(world.forge.merged_branches(world.root, limit)) == found
    assert [_query(one)["page"] for one in world.fake.requests] == pages


def test_merged_branches_stops_at_a_page_that_is_not_full(world):
    for number in range(60):
        world.fake.add_merged(f"flow/feature/{number}")
    assert len(world.forge.merged_branches(world.root, 200)) == 60
    assert [_query(one)["page"] for one in world.fake.requests] == ["1"]


def _row(**change: object) -> dict:
    return {"source_branch": BRANCH, "source_project_id": 11, "target_project_id": 11, **change}


def test_odd_rows_are_left_out(world):
    odd = _row(source_branch="flow/feature/bool", source_project_id=True, target_project_id=True)
    world.fake.reply("GET", MRS, 200, [None, 3, [], {}, odd, _row()])
    assert world.forge.merged_branches(world.root, 200) == {BRANCH}


def test_branch_merged(world):
    world.fake.add_merged(BRANCH)
    world.fake.add_merged("flow/feature/open", state="opened")
    world.fake.add_merged("flow/feature/fork", source_project_id=99)
    world.fake.add_merged("flow/feature/other", "release")
    assert world.forge.branch_merged(world.root, BRANCH) is True
    [request] = world.fake.requests
    assert _query(request) == {
        "state": "merged", "source_branch": BRANCH, "target_branch": "main", "order_by": "updated_at", "sort": "desc",
        "per_page": "100", "page": "1"}
    for name in ("flow/feature/open", "flow/feature/fork", "flow/feature/other"):
        assert world.forge.branch_merged(world.root, name) is False
    world.fake.reply("GET", MRS, 200, [_row(source_branch="flow/feature/another")])
    assert world.forge.branch_merged(world.root, BRANCH) is False


@pytest.mark.parametrize("branch", ["-x", "a b", ""])
def test_a_branch_that_is_not_plain_is_not_merged(world, branch):
    assert world.forge.branch_merged(world.root, branch) is False
    assert world.token_calls == 0 and not world.fake.requests


@pytest.mark.parametrize("status, body, kind", [(500, None, "server"), (401, None, "auth"), (200, {}, "refused")])
def test_merged_reads_fail(world, status, body, kind):
    world.fake.reply("GET", MRS, status, body)
    for call in (lambda: world.forge.merged_branches(world.root, 200),
                 lambda: world.forge.branch_merged(world.root, BRANCH)):
        with pytest.raises(GitLabError) as found:
            call()
        assert found.value.kind == kind


# -- what isn't built, and what is refused ----------------------------------------------------------------------------

LATER = [
    (forge_gitlab.NOT_ON_GITLAB, lambda f, wt, url: f.requeue(wt, url, "1")),
    (forge_gitlab.NOT_ON_GITLAB, lambda f, wt, url: f.publish_wip(wt, url, "t")),
    (forge_gitlab.NOT_ON_GITLAB, lambda f, wt, url: f.mark_ready(wt, url, title="t")),
]


def test_later_slices(world):
    for text, call in LATER:
        with pytest.raises(HostError) as found:
            call(world.forge, world.root, world.url())
        assert str(found.value) == text
    assert world.forge.job_of(Check("build", "fail", world.url())) is None
    assert world.forge.policies(world.root, world.url()) is None
    assert world.forge.body_thread(world.root, world.url()) == ""
    assert not world.fake.requests and world.token_calls == 0


BY_URL = [
    lambda w, url: w.forge.update_pr_body(w.root, url, w.body()),
    lambda w, url: w.forge.pr_head(w.root, url),
    lambda w, url: w.forge.pr_merge_state(w.root, url),
    lambda w, url: w.forge.comment(w.root, url, "x"),
    lambda w, url: w.forge.mark_ready(w.root, url),
    lambda w, url: w.forge.checks(w.root, url),
    lambda w, url: w.forge.merge(w.root, url, "a" * 40, "squash", "t", 1, ""),
]


@pytest.mark.parametrize("call", BY_URL)
def test_errors_before_a_token_is_read(world, call):
    wrong = "https://elsewhere.invalid/x/-/merge_requests/1"
    own = world.origin

    def refusal(url: str) -> str:
        world.forge = forge_gitlab.forge_for(world.root, world.cfg)
        with pytest.raises(HostError) as found:
            call(world, url)
        return str(found.value)

    world.origin = "https://github.com/fabrikam/platform/api.git"
    assert refusal(wrong) == forge_gitlab.NOT_GITLAB_ORIGIN
    world.origin = None
    assert refusal(wrong) == forge_gitlab.NOT_GITLAB_ORIGIN
    world.origin = f"https://{world.host}/fabrikam-labs/platform/api.git"
    assert refusal(wrong) == integrations.NO_GITLAB_CONNECTION_LINE[world.kind]
    world.origin = own
    for url in (f"https://{world.host}/fabrikam/platform/other/-/merge_requests/1", wrong, f"{world.url()}?a=1"):
        assert refusal(url) == forge_gitlab.OTHER_PROJECT_URL
    assert world.token_calls == 0 and not world.fake.requests


@pytest.mark.parametrize("origin, line", [
    ("https://github.com/fabrikam/platform/api.git", "origin"),
    ("https://{host}/fabrikam-labs/platform/api.git", "connection"),
])
def test_no_draft_is_opened_for_another_repository(world, origin, line):
    world.origin = origin.format(host=world.host)
    with pytest.raises(HostError) as found:
        world.create()
    wanted = {"origin": forge_gitlab.NOT_GITLAB_ORIGIN, "connection": integrations.NO_GITLAB_CONNECTION_LINE[world.kind]}
    assert str(found.value) == wanted[line]
    assert world.token_calls == 0 and not world.fake.requests


def test_a_user_file_that_cannot_be_read_gives_its_own_text(world):
    user_config_file().write_text("gitlab: [\n", encoding="utf-8")
    with pytest.raises(layers.LayerError) as wanted:
        layers.load_user_settings()
    with pytest.raises(HostError) as found:
        world.forge.pr_head(world.root, world.url())
    assert str(found.value) == str(wanted.value)
    assert not world.forge.pr_url_pattern().fullmatch("")  # never raises
    assert world.token_calls == 0 and not world.fake.requests


# -- URLs and tokens --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("world", ["gitlab"], indirect=True)
@pytest.mark.parametrize("origin", ["https://GITLAB.com/Fabrikam/Platform/API.git",
                                    "https://gitlab.com/fabrikam/platform/api/",
                                    "git@gitlab.com:fabrikam/platform/api.git"])
def test_the_run_recognises_its_own_url(origin, world):
    world.origin = origin
    url = world.create()
    assert url.lower() == world.url(1)
    for own in (url, url.lower()):
        world.fake.mrs[0]["draft"] = True
        world.forge.update_pr_body(world.root, own, world.body("again\n"))
        world.forge.mark_ready(world.root, own)
        assert world.fake.mrs[0]["draft"] is False
        assert world.forge.pr_url_pattern().fullmatch(own)


REFUSED_FIRST = {  # the request GitLab answers 401, the call that makes it and the kind that call raises
    "read": ("GET", f"{MRS}/1", "auth", lambda w, url: w.forge.pr_head(w.root, url)),
    "write": ("POST", f"{MRS}/1/notes", "auth", lambda w, url: w.forge.comment(w.root, url, "x")),
    "search": ("GET", USER, "conflict", lambda w, url: w.create()),
}


@pytest.mark.parametrize("first", list(REFUSED_FIRST))
def test_a_replaced_token_is_read_again(world, monkeypatch, first):
    url = world.create()
    seen: list[str] = []
    real = gitlab_http.get

    def recording(conn, token, path, **more):
        seen.append(token)
        return real(conn, token, path, **more)

    monkeypatch.setattr(gitlab_http, "get", recording)
    method, path, kind, call = REFUSED_FIRST[first]
    world.fake.reply(method, path, 401)
    world.fake.reply("GET", f"{MRS}/1", 200, _mr())  # for "read", served after the 401: the last reply stays
    with pytest.raises(GitLabError) as found:
        call(world, url)
    assert found.value.kind == kind
    monkeypatch.setenv(TOKEN_ENV, "glpat-REPLACEDreplaced567")
    seen.clear()
    assert world.forge.pr_head(world.root, url) == "ab" * 20
    assert seen == ["glpat-REPLACEDreplaced567"]


def test_pr_ref_and_pattern(world):
    url = world.url(3)
    pattern = world.forge.pr_url_pattern()
    assert pattern.fullmatch(url) and pattern.fullmatch(url.upper())
    other = f"https://{world.host}/fabrikam/platform/other/-/merge_requests/3"
    for wrong in (other, f"{url}?a=1", f"{url}/", url.replace("https", "http"), world.url(0), f"{url}4x",
                  url.replace(world.host, f"{world.host}.example"), url.replace("i", "\u0131", 1),
                  url.replace("/api/", "/a.i/")):
        assert not pattern.fullmatch(wrong), wrong
    assert world.forge.pr_ref(url) == PrRef("3", url)
    assert world.forge.pr_ref(other) == PrRef("3", "")
    for none in (None, "", 7, "https://github.com/a/b/pull/3", f"{url}/diffs", world.url(0)):
        assert world.forge.pr_ref(none) is None
    assert world.token_calls == 0


@pytest.mark.parametrize("origin", [None, "https://github.com/fabrikam/platform/api.git", "not a url"])
def test_without_a_gitlab_origin_the_pattern_matches_nothing(world, origin):
    world.origin = origin
    pattern = world.forge.pr_url_pattern()
    assert not pattern.fullmatch(world.url(3)) and not pattern.fullmatch("")
    assert world.forge.pr_ref(world.url(3)) == PrRef("3", "")


@pytest.mark.parametrize("kind", list(HOSTS))
def test_forge_for_reads_nothing(kind, tmp_path, monkeypatch):
    def fail(*args, **more):
        raise AssertionError("nothing is read")

    monkeypatch.setattr(integrations_run, "_origin_url", fail)
    monkeypatch.setattr(layers, "load_user_settings", fail)
    monkeypatch.setattr(gitlab_auth, "token", fail)
    assert forge_gitlab.forge_for(tmp_path, SimpleNamespace(hosts=integrations.Hosts(kind, kind))).name == kind


# -- the merge call (issue-282, C3 and Design 1, 3 and 4) -------------------------------------------------------------

SHA = "a" * 40
TRAILER = "Co-Authored-By: A <a@example.com>"
PROJECT_PATH = MRS.removesuffix("/merge_requests")
FITS = {"merge_method": "merge", "squash_option": "default_off", "merge_trains_enabled": False}
OPEN = {"iid": 1, "state": "opened", "sha": SHA, "squash_on_merge": False}
MOVED = {**OPEN, "sha": "b" * 40}
SECRET = {"message": "SECRET-WORDS"}
TEXTS = gitlab_http.MESSAGES
FF_FOR_MERGE = "the project's `merge_method` is `ff`, which `ci.merge_method: merge` can't use"
USES_TRAINS = "the project uses merge trains (`merge_trains_enabled: true`)"
WOULD_SQUASH = "GitLab would squash this merge request, which `ci.merge_method: {}` doesn't ask for"
NO_METHOD_READ = "the project's `merge_method` is missing or has a value agentflow doesn't know"


def ready(world) -> str:
    url = world.create()
    world.fake.mrs[0].update(draft=False, title="Add it")
    world.fake._requests.clear()
    world.token_calls = 0
    return url


def merge(world, url, *, sha=SHA, method="squash", title="Add it", number=1, trailer=TRAILER) -> None:
    world.forge.merge(world.root, url, sha, method, title, number, trailer)


def merges(world) -> list[dict]:
    return [r["body"] for r in world.fake.requests if r["path"].endswith("/merge")]


def reads_after_the_call(world) -> int:
    requests = world.fake.requests
    at = next(i for i, r in enumerate(requests) if r["path"].endswith("/merge"))
    return sum(r["path"] == f"{MRS}/1" for r in requests[at + 1 :])


def script(world, path: str, *replies: object) -> None:
    """The replies of the next GETs of `path`: a JSON value, or a status; the last one stays."""
    for one in replies:
        world.fake.reply("GET", path, *((one, None) if isinstance(one, int) else (200, one)))


def refused(world, url, **kwargs) -> HostError:
    """The error of a merge that fails: a plain one, with no text of a reply."""
    with pytest.raises(HostError) as found:
        merge(world, url, **kwargs)
    assert not isinstance(found.value, (MergeSkipped, MergeTimeout))
    assert "SECRET-WORDS" not in str(found.value)
    return found.value


def skipped(world, url, **kwargs) -> tuple[str, str]:
    with pytest.raises(MergeSkipped) as found:
        merge(world, url, **kwargs)
    return found.value.reason, str(found.value)


def timed_out(world, url) -> None:
    with pytest.raises(MergeTimeout) as found:
        merge(world, url)
    assert str(found.value) == forge_gitlab.MERGE_TIMEOUT
    assert found.value.cancelled is False


@pytest.fixture
def clock(world, monkeypatch):
    """Waits take no time: a sleep moves the forge's monotonic clock on."""
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(forge_gitlab, "time", SimpleNamespace(sleep=sleep, monotonic=lambda: now[0]))
    world.cfg.ci = {"poll_s": 30, "timeout_min": 2}


def test_merge(world):
    url = ready(world)
    merge(world, url)
    assert [(r["method"], r["path"]) for r in world.fake.requests] == [
        ("GET", f"{MRS}/1"), ("GET", PROJECT_PATH), ("PUT", f"{MRS}/1/merge")]
    message = f"Add it (!1)\n\n{TRAILER}"
    assert merges(world) == [{"sha": SHA, "should_remove_source_branch": False, "squash": True,
                              "merge_commit_message": message, "squash_commit_message": message}]
    assert world.fake.mrs[0]["state"] == "merged"


@pytest.mark.parametrize("bad", [
    {"method": "octopus"}, {"sha": "a" * 39}, {"sha": None}, {"number": 0}, {"number": True}, {"number": "1"},
    {"title": None}, {"trailer": 3},
])
def test_bad_input(world, bad):
    url = ready(world)
    with pytest.raises(ValueError):
        merge(world, url, **bad)
    assert world.token_calls == 0 and not world.fake.requests


def test_another_projects_url(world):
    ready(world)
    with pytest.raises(HostError) as found:
        merge(world, f"https://{world.host}/fabrikam/platform/other/-/merge_requests/1")
    assert str(found.value) == forge_gitlab.OTHER_PROJECT_URL
    assert world.token_calls == 0 and not world.fake.requests


@pytest.mark.parametrize("settings, change, method, reason, detail", [
    ({**FITS, "merge_method": "ff"}, {}, "merge", "project_settings", FF_FOR_MERGE),
    ({**FITS, "merge_trains_enabled": True}, {}, "squash", "merge_train", USES_TRAINS),
    ({**FITS, "merge_method": "ff"}, {"squash": True}, "rebase", "project_settings", WOULD_SQUASH.format("rebase")),
    ({}, {}, "squash", "unknown", NO_METHOD_READ),
    ([], {}, "squash", "unknown", "GitLab's reply holds no project settings"),
])
def test_a_misfit_is_a_skip(world, settings, change, method, reason, detail):
    url = ready(world)
    world.fake.settings = settings
    world.fake.mrs[0].update(change)
    assert skipped(world, url, method=method) == (reason, detail)
    assert not merges(world)


def test_an_unread_project_is_a_skip(world):
    url = ready(world)
    script(world, PROJECT_PATH, 500)
    assert skipped(world, url) == (
        "unknown", "the project's settings could not be read: GitLab reported a server error.")
    assert not merges(world)


@pytest.mark.parametrize("state, word", [("merged", "MERGED"), ("closed", "CLOSED")])
def test_already_settled(world, state, word):
    url = ready(world)
    world.fake.mrs[0]["state"] = state
    assert skipped(world, url) == ("closed", word)
    assert [r["path"] for r in world.fake.requests] == [f"{MRS}/1"]


def test_a_moved_head(world):
    url = ready(world)
    world.fake.mrs[0]["sha"] = "b" * 40
    assert str(refused(world, url)) == forge_gitlab.HEAD_MOVED
    assert not merges(world)


@pytest.mark.parametrize("reply, kind", [
    ({**OPEN, "iid": 2}, "refused"), ({**OPEN, "state": "odd"}, "refused"), ({**OPEN, "sha": None}, "refused"),
    (500, "server"),
])
def test_an_unusable_first_read(world, reply, kind):
    url = ready(world)
    script(world, f"{MRS}/1", reply)
    assert str(refused(world, url)) == TEXTS[kind]
    assert not merges(world)


@pytest.mark.parametrize("after, word", [("merged", "MERGED"), ("closed", "CLOSED"), ("opened", None)])
def test_locked_before_the_call(world, clock, after, word):
    url = ready(world)
    world.fake.show(1, "locked", "locked", after)
    if word is None:
        merge(world, url)
        assert len(merges(world)) == 1
    else:
        assert skipped(world, url) == ("closed", word)
        assert not merges(world)


def test_locked_for_ever(world, clock):
    url = ready(world)
    world.fake.show(1, "locked")
    timed_out(world, url)
    assert not merges(world)


@pytest.mark.parametrize("answer", [{}, {"body": None}], ids=["the MR", "empty"])
def test_a_slow_merge(world, clock, answer):
    url = ready(world)
    world.fake.on_merge(200, reads=("opened", "locked", "merged"), **answer)
    merge(world, url)
    assert len(merges(world)) == 1
    assert reads_after_the_call(world) == 3


def test_a_merge_of_another_mr_is_no_merge(world, clock):
    url = ready(world)
    world.fake.on_merge(200, body={"iid": 2, "state": "merged"}, reads=("opened",))
    timed_out(world, url)


def test_a_failed_read_is_not_yet(world, clock):
    url = ready(world)
    world.fake.on_merge(200, body={"iid": 1, "state": "opened"})
    script(world, f"{MRS}/1", OPEN, 500, {**OPEN, "state": "merged"})
    merge(world, url)
    assert reads_after_the_call(world) == 2


def test_an_accepted_merge_that_never_lands(world, clock):
    url = ready(world)
    world.fake.on_merge(200, reads=("opened",))
    timed_out(world, url)
    assert len(merges(world)) == 1
    assert reads_after_the_call(world) == 4  # one each 30 seconds of the 2 minutes


def test_while_waiting_the_mr_closes(world, clock):
    url = ready(world)
    world.fake.on_merge(200, reads=("closed",))
    assert skipped(world, url) == ("closed", "CLOSED")


def test_while_waiting_the_head_changes(world, clock):
    url = ready(world)
    world.fake.on_merge(200, body=None)
    script(world, f"{MRS}/1", OPEN, MOVED)
    assert str(refused(world, url)) == forge_gitlab.HEAD_MOVED


@pytest.mark.parametrize("status, body, reads", [
    (500, None, ("merged",)), (502, None, ("merged",)), (200, b"<html>", ("merged",)),
    (500, None, ("locked", "merged")),
])
def test_an_unclear_answer_that_merged(world, clock, status, body, reads):
    url = ready(world)
    world.fake.on_merge(status, body=body, reads=reads)
    merge(world, url)
    assert len(merges(world)) == 1


@pytest.mark.parametrize("status, body, kind", [(500, SECRET, "server"), (200, b"SECRET-WORDS", "refused")])
def test_an_unclear_answer_that_did_not_merge(world, clock, status, body, kind):
    url = ready(world)
    world.fake.on_merge(status, body=body, reads=("opened",))
    assert str(refused(world, url)) == TEXTS[kind]
    assert len(merges(world)) == 1


def test_an_unclear_answer_and_a_failed_read(world, clock):
    url = ready(world)
    world.fake.on_merge(500)
    script(world, f"{MRS}/1", OPEN, 500, {**OPEN, "state": "merged"})
    assert str(refused(world, url)) == TEXTS["server"]
    assert len(merges(world)) == 1 and reads_after_the_call(world) == 1


def test_an_unclear_answer_is_read_once(world, clock):
    url = ready(world)
    world.fake.on_merge(500, reads=("opened", "merged"))
    assert str(refused(world, url)) == TEXTS["server"]
    assert reads_after_the_call(world) == 1


@pytest.mark.parametrize("status, text", [
    (401, forge_gitlab.MAY_NOT_MERGE.format(branch="main")), (405, forge_gitlab.NOT_NOW), (422, forge_gitlab.NOT_NOW),
    (403, TEXTS["forbidden"]), (404, TEXTS["not_found"]), (409, TEXTS["conflict"]),
])
def test_a_refusal(world, status, text):
    url = ready(world)
    world.fake.on_merge(status, body=SECRET, reads=())
    assert str(refused(world, url)) == text
    assert len(merges(world)) == 1
    assert [r["path"] for r in world.fake.requests][-2:] == [f"{MRS}/1", PROJECT_PATH]


@pytest.mark.parametrize("status, text", [(401, TEXTS["auth"]), (409, forge_gitlab.HEAD_MOVED)])
def test_a_refusal_that_cannot_be_read_again(world, status, text):
    url = ready(world)
    world.fake.on_merge(status, body=SECRET)
    script(world, f"{MRS}/1", OPEN, 500)
    assert str(refused(world, url)) == text


def _refused_merge(world, *, status: int = 405, reads=(), mrs=(), projects=()) -> str:
    """A ready MR whose merge call for `merge` is refused, with what the reads after it find."""
    url = ready(world)
    world.fake.on_merge(status, body=SECRET, reads=reads)
    if mrs:
        script(world, f"{MRS}/1", OPEN, *mrs)
    if projects:
        script(world, PROJECT_PATH, FITS, *projects)
    return url


@pytest.mark.parametrize("found, reason, detail", [
    ({"reads": ("merged",)}, "closed", "MERGED"),
    ({"projects": ({**FITS, "merge_method": "ff"},)}, "project_settings", FF_FOR_MERGE),
    ({"projects": ({**FITS, "merge_trains_enabled": True},)}, "merge_train", USES_TRAINS),
    ({"mrs": ({**OPEN, "squash_on_merge": True},)}, "project_settings", WOULD_SQUASH.format("merge")),
    ({"mrs": ({**OPEN, "squash_on_merge": True},), "projects": (500,)}, "project_settings",
     WOULD_SQUASH.format("merge")),
    ({"mrs": (500,), "projects": ({**FITS, "merge_trains_enabled": True},)}, "merge_train", USES_TRAINS),
])
def test_a_refusal_with_a_cause(world, found, reason, detail):
    url = _refused_merge(world, **found)
    assert skipped(world, url, method="merge") == (reason, detail)
    assert len(merges(world)) == 1


@pytest.mark.parametrize("found, text", [
    ({"mrs": (MOVED,)}, forge_gitlab.HEAD_MOVED),
    ({"projects": ({},)}, forge_gitlab.NOT_NOW),
    ({"projects": (500,)}, forge_gitlab.NOT_NOW),
])
def test_a_refusal_whose_cause_is_no_skip(world, found, text):
    url = _refused_merge(world, **found)
    assert str(refused(world, url, method="merge")) == text
    assert len(merges(world)) == 1


def test_locked_after_a_refusal_then_merged(world, clock):
    url = _refused_merge(world, reads=("locked", "merged"))
    assert skipped(world, url) == ("closed", "MERGED")
    assert len(merges(world)) == 1


def test_locked_after_a_refusal_then_opened(world, clock):
    url = _refused_merge(world, reads=("locked", "opened"))
    assert str(refused(world, url)) == forge_gitlab.NOT_NOW
    assert len(merges(world)) == 1


def test_the_merge_calls_401_keeps_the_token(world, monkeypatch):
    dropped = []
    monkeypatch.setattr(gitlab_auth, "drop_cached", dropped.append)
    url = ready(world)
    world.fake.on_merge(401, reads=())
    assert str(refused(world, url)) == forge_gitlab.MAY_NOT_MERGE.format(branch="main")
    assert dropped == []

