"""`gitlab_http`: the one HTTPS client for GitLab, against `fake_gitlab` (issue-279, C6 and Design §7; its writes are
issue-280, C2).

It runs on Windows too: it needs a loopback server and nothing else.
"""

from __future__ import annotations

import email.message
import ssl
import time
import types
import urllib.error

import pytest

from agentflow import gitlab_http, gitlab_text, host_http
from agentflow.gitlab_http import GitLabError
from agentflow.integrations_gitlab import GitLabConnection
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

CONN = GitLabConnection(0, "gitlab", "gitlab.com", "fabrikam", "env:GL_PAT", "token")
SENTINEL = "GITLAB-SENTINEL.token_9f3a7c"
VERSION = "/api/v4/version"
PROJECT = "/api/v4/projects/fabrikam%2Fplatform"
ITEMS = "/api/v4/items"


@pytest.fixture
def fake(monkeypatch):
    with FakeGitLab() as served:
        for name, value in fake_gitlab.env(served).items():
            monkeypatch.setenv(name, value)
        yield served


def get(path=("version",), **more):
    return gitlab_http.get(CONN, SENTINEL, list(path), **more)


def pages(path=("items",), **more):
    return gitlab_http.pages(CONN, SENTINEL, list(path), **more)


def error_of(call) -> GitLabError:
    with pytest.raises(GitLabError) as caught:
        call()
    return caught.value


def record(monkeypatch, status: int = 200, body: bytes = b"{}") -> list:
    """`host_http.exchange` replaced by one that keeps what it was given and sends nothing."""
    seen: list = []

    def exchange(request, cap, fail, *, direct=False):
        seen.append((request, direct))
        return status, email.message.Message(), body

    monkeypatch.setattr(host_http, "exchange", exchange)
    return seen


def raising(monkeypatch, raised: BaseException) -> None:
    def fails(request, timeout):
        raise raised

    monkeypatch.setattr(host_http, "_opener", lambda direct: types.SimpleNamespace(open=fails))


def test_the_contract():
    assert gitlab_http.KINDS == ("auth", "scope", "forbidden", "not_found", "conflict", "throttled", "server", "network",
                                 "tls", "moved", "refused")
    assert set(gitlab_http.MESSAGES) == set(gitlab_http.KINDS)
    assert (gitlab_http.REPLY_MAX, gitlab_http.PAGES_MAX, gitlab_http.PER_PAGE) == (8 * 1024 * 1024, 10, 100)
    assert gitlab_http.MESSAGES["moved"] == "GitLab says this project has moved; update the repository's `origin`."


def test_a_call(fake):
    fake.reply("GET", PROJECT, 200, {"id": 7})
    assert get(["projects", "fabrikam/platform"], query={"a": "b c"}) == {"id": 7}
    assert fake.requests == [{"method": "GET", "path": PROJECT, "query": "a=b%20c", "token": True, "body": None}]


@pytest.mark.parametrize("conn", [CONN, GitLabConnection(0, "gitlab_enterprise", "gitlab.contoso.com", "fabrikam",
                                                         "env:GL_PAT", "token")])
def test_the_real_url_and_headers(monkeypatch, conn):
    monkeypatch.delenv("AGENTFLOW_GITLAB_BASE", raising=False)
    seen = record(monkeypatch)
    assert gitlab_http.get(conn, SENTINEL, ["version"]) == {}
    [(request, direct)] = seen
    assert request.full_url == f"https://{conn.hostname}/api/v4/version"
    assert (request.get_method(), direct) == ("GET", False)
    assert {name.lower(): value for name, value in request.header_items()} == {
        "private-token": SENTINEL, "accept": "application/json", "user-agent": "agentflow"}


@pytest.mark.parametrize("kind, hostname", [
    ("gitlab", "evil.example"), ("gitlab_enterprise", "a.example/x"), ("gitlab_enterprise", "a.example:8443"),
    ("gitlab_enterprise", "a@b.example"), ("gitlab_enterprise", "gitlab.com"),
])
def test_a_bad_hostname_is_refused_before_any_request(monkeypatch, kind, hostname):
    seen = record(monkeypatch)
    conn = GitLabConnection(0, kind, hostname, "fabrikam", "env:GL_PAT", "token")
    error = error_of(lambda: gitlab_http.get(conn, SENTINEL, ["version"]))
    assert (error.kind, error.status, seen) == ("refused", None, [])


@pytest.mark.parametrize("status, body, kind", [
    (401, {}, "auth"), (403, {"error": "insufficient_scope"}, "scope"), (403, {"message": "403 Forbidden"}, "forbidden"),
    (403, b"<html>", "forbidden"), (403, ["insufficient_scope"], "forbidden"), (404, {}, "not_found"),
    (409, {}, "conflict"), (412, {}, "conflict"), (500, {}, "server"), (503, b"", "server"), (400, {}, "refused"),
    (418, {}, "refused"),
])
def test_status_kinds(fake, status, body, kind):
    fake.reply("GET", VERSION, status, body)
    error = error_of(get)
    assert (error.kind, error.status, error.message) == (kind, status, gitlab_http.MESSAGES[kind])
    assert str(error) == error.message


def test_only_the_first_64_kib_of_an_error_body_are_read(fake):
    body = b'{"error": "insufficient_scope", "pad": "' + b"x" * (64 * 1024) + b'"}'
    fake.reply("GET", VERSION, 403, body)
    assert error_of(get).kind == "forbidden"


@pytest.mark.parametrize("path, kind", [(["projects", "a/b"], "moved"), (["version"], "refused")])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("location", [True, False])
def test_a_redirect(fake, path, kind, status, location):
    with FakeGitLab() as elsewhere:
        headers = {"Location": elsewhere.url + "stolen"} if location else {}
        fake.reply("GET", "/api/v4/" + "/".join(host_http.segment(item) for item in path), status, None, headers)
        error = error_of(lambda: get(path))
        assert (error.kind, error.status, error.message) == (kind, None, gitlab_http.MESSAGES[kind])
        assert len(fake.requests) == 1 and elsewhere.requests == []


def test_304_of_a_project_call_is_refused(fake):
    fake.reply("GET", PROJECT, 304)
    error = error_of(lambda: get(["projects", "fabrikam/platform"]))
    assert (error.kind, error.status) == ("refused", None)


@pytest.mark.parametrize("raised, kind", [
    (ssl.SSLCertVerificationError(1, "certificate verify failed"), "tls"),
    (urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed")), "tls"),
    (urllib.error.URLError(OSError("refused")), "network"),
    (TimeoutError(), "network"),
])
def test_tls_and_network(monkeypatch, raised, kind):
    raising(monkeypatch, raised)
    error = error_of(get)
    assert (error.kind, error.status, error.message) == (kind, None, gitlab_http.MESSAGES[kind])


@pytest.mark.parametrize("body", [b"[" * 65 + b"]" * 65, b"x"], ids=["too_deep", "not_json"])
def test_a_reply_too_deep_or_not_json(fake, body):
    fake.reply("GET", VERSION, 200, body)
    error = error_of(get)
    assert (error.kind, error.status) == ("refused", None)


def test_a_reply_over_the_size_limit_is_refused(fake):
    fake.reply("GET", VERSION, 200, b'"123456789"')  # 11 bytes of valid JSON: only the limit can refuse it
    error = error_of(lambda: get(limit=10))
    assert (error.kind, error.status) == ("refused", None)
    assert get(limit=11) == "123456789"


def test_an_empty_reply_is_none(fake):
    fake.reply("GET", VERSION, 200)
    assert get() is None


def sleeps(monkeypatch) -> list:
    waited: list = []
    monkeypatch.setattr(gitlab_http.time, "sleep", waited.append)
    return waited


def test_429(fake, monkeypatch):
    waited = sleeps(monkeypatch)
    fake.reply("GET", VERSION, 429, {}, {"Retry-After": "2"})
    fake.reply("GET", VERSION, 200, {"version": "17.0"})
    assert get() == {"version": "17.0"}
    assert waited == [2] and len(fake.requests) == 2


def test_429_twice(fake, monkeypatch):
    waited = sleeps(monkeypatch)
    fake.reply("GET", VERSION, 429, {}, {"Retry-After": "2"})
    error = error_of(get)
    assert (error.kind, error.status) == ("throttled", 429)
    assert str(error) == "GitLab is throttling requests. Retry after 2 seconds."
    assert waited == [2] and len(fake.requests) == 2


@pytest.mark.parametrize("headers", [{}, {"Retry-After": "soon"}, {"Retry-After": "-1"}])
def test_429_without_a_usable_wait(fake, monkeypatch, headers):
    waited = sleeps(monkeypatch)
    fake.reply("GET", VERSION, 429, {}, headers)
    error = error_of(get)
    assert (error.kind, str(error)) == ("throttled", "GitLab is throttling requests.")
    assert waited == [] and len(fake.requests) == 1


def test_pages(fake):
    fake.reply("GET", ITEMS, 200, [1, 2], {"x-next-page": "2"})
    fake.reply("GET", ITEMS, 200, [3], {"x-next-page": ""})
    assert pages(query={"state": "all"}) == [1, 2, 3]
    assert [r["query"] for r in fake.requests] == ["state=all&per_page=100&page=1", "state=all&per_page=100&page=2"]


def test_no_next_page_header_ends_the_list(fake):
    fake.reply("GET", ITEMS, 200, [1])
    assert pages() == [1]
    assert len(fake.requests) == 1


@pytest.mark.parametrize("value", ["1", "0", "-2", "2x", "https://x", "²"])
def test_a_bad_next_page_is_refused(fake, value):
    fake.reply("GET", ITEMS, 200, [1], {"x-next-page": value})
    error = error_of(pages)
    assert (error.kind, error.status) == ("refused", None)
    assert len(fake.requests) == 1


def test_an_eleventh_page_is_refused(fake):
    for number in range(2, 12):
        fake.reply("GET", ITEMS, 200, [number], {"x-next-page": str(number)})
    assert error_of(pages).kind == "refused"
    assert len(fake.requests) == 10


def test_an_error_on_a_later_page_raises(fake):
    fake.reply("GET", ITEMS, 200, [1], {"x-next-page": "2"})
    fake.reply("GET", ITEMS, 500, {})
    assert error_of(pages).kind == "server"


@pytest.mark.parametrize("body", [{"items": []}, b"", b'"x"'], ids=["object", "empty", "text"])
def test_a_page_that_is_not_a_list_is_refused(fake, body):
    fake.reply("GET", ITEMS, 200, body)
    assert error_of(pages).kind == "refused"


def test_link_is_never_read(fake):
    fake.reply("GET", ITEMS, 200, [1], {"Link": f'<{fake.url}api/v4/items?page=2>; rel="next"'})
    assert pages() == [1]
    assert len(fake.requests) == 1


@pytest.mark.parametrize("path", ["version", [""], []])
def test_a_bad_path_is_a_value_error(fake, path):
    for call in (gitlab_http.get, gitlab_http.pages):
        with pytest.raises(ValueError):
            call(CONN, SENTINEL, path)
    assert fake.requests == []


@pytest.mark.parametrize("key", ["page", "per_page"])
def test_pages_sets_the_page_itself(fake, key):
    with pytest.raises(ValueError):
        pages(query={key: "2"})
    assert fake.requests == []


@pytest.mark.parametrize("base", [
    "http://127.0.0.1:1", "http://localhost:80/", "https://127.0.0.1:80/", "http://127.0.0.1:80/x",
    "http://127.0.0.1:99999/", "http://evil.example/",
])
def test_the_seam_takes_one_form_only(monkeypatch, base):
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    monkeypatch.setenv("AGENTFLOW_GITLAB_BASE", base)
    seen = record(monkeypatch)
    get()
    assert [(request.full_url, direct) for request, direct in seen] == [("https://gitlab.com/api/v4/version", False)]


@pytest.mark.parametrize("testing", [None, "", "0"])
def test_the_seam_needs_agentflow_testing(monkeypatch, testing):
    monkeypatch.setenv("AGENTFLOW_GITLAB_BASE", "http://127.0.0.1:80/")
    monkeypatch.delenv("AGENTFLOW_TESTING", raising=False)
    if testing is not None:
        monkeypatch.setenv("AGENTFLOW_TESTING", testing)
    seen = record(monkeypatch)
    get()
    assert [request.full_url for request, _ in seen] == ["https://gitlab.com/api/v4/version"]


def assert_no_token(error: GitLabError) -> None:
    assert SENTINEL not in f"{error} {error!r} {error.args} {vars(error)}"
    assert error.__cause__ is None and error.__context__ is None


@pytest.mark.parametrize("status", [302, 400, 401, 403, 404, 409, 429, 500])
def test_no_error_holds_the_token(fake, status):
    body = {"message": SENTINEL, "error": SENTINEL}
    fake.reply("GET", VERSION, status, body, {"Location": f"/{SENTINEL}"} if status == 302 else {})
    assert_no_token(error_of(get))


def test_no_fault_holds_the_token(monkeypatch):
    raising(monkeypatch, ValueError(f"Invalid header value {SENTINEL}"))
    assert_no_token(error_of(get))


def test_a_reply_that_echoes_the_token_is_redacted(fake):
    fake.reply("GET", VERSION, 200, {"note": f"seen {SENTINEL}"})
    assert get() == {"note": "seen [redacted]"}
    assert gitlab_http.redact(f"a {SENTINEL} b", SENTINEL) == "a [redacted] b"


def test_send_is_the_only_way_to_write():
    assert not {"post", "put", "patch", "delete", "request"} & {name.lower() for name in vars(gitlab_http)}
    assert callable(gitlab_http.send)
    assert gitlab_http.PLAIN_FIELDS == ("source_branch", "target_branch")


MRS = ["projects", "fabrikam/platform", "merge_requests"]
MRS_PATH = PROJECT + "/merge_requests"


def send(method="POST", body=None):
    return gitlab_http.send(CONN, SENTINEL, method, MRS, {"squash": True} if body is None else body)


@pytest.mark.parametrize("method", ["POST", "PUT"])
def test_send(fake, method):
    fake.reply(method, MRS_PATH, 201, {"iid": 4})
    assert send(method, {"squash": True, "milestone_id": 7}) == {"iid": 4}
    assert fake.requests == [{"method": method, "path": MRS_PATH, "query": "", "token": True,
                              "body": {"squash": True, "milestone_id": 7}}]


def test_send_headers(monkeypatch):
    monkeypatch.delenv("AGENTFLOW_GITLAB_BASE", raising=False)
    seen = record(monkeypatch)
    send()
    [(request, _)] = seen
    assert {name.lower(): value for name, value in request.header_items()} == {
        "private-token": SENTINEL, "accept": "application/json", "user-agent": "agentflow",
        "content-type": "application/json"}


@pytest.mark.parametrize("status", [200, 204])
def test_send_returns_none_for_an_empty_reply(fake, status):
    fake.reply("PUT", MRS_PATH, status)
    assert send("PUT") is None


def test_send_keeps_the_text(fake):
    fake.reply("POST", MRS_PATH, 201, {})
    send(body={"description": gitlab_text.safe("é 🎉\r\nb"), "source_branch": "flow/é", "target_branch": "main"})
    assert fake.requests[0]["body"] == {"description": "é 🎉\r\nb", "source_branch": "flow/é", "target_branch": "main"}


@pytest.mark.parametrize("value", ["raw", None, 1.5, {"a": 1}, ["x"], b"x"])
def test_send_refuses_other_values_before_any_request(fake, value):
    with pytest.raises(ValueError) as caught:
        gitlab_http.send(CONN, SENTINEL, "POST", MRS, {"description": value})
    assert "description" in str(caught.value) and repr(value) not in str(caught.value) and fake.requests == []


@pytest.mark.parametrize("method", ["GET", "DELETE", "post"])
def test_send_refuses_other_methods_before_any_request(fake, method):
    with pytest.raises(ValueError):
        send(method)
    assert fake.requests == []


def test_send_retries_a_429_once_with_the_same_body(fake, monkeypatch):
    waited = sleeps(monkeypatch)
    fake.reply("POST", MRS_PATH, 429, {}, {"Retry-After": "2"})
    fake.reply("POST", MRS_PATH, 201, {"iid": 4})
    assert send() == {"iid": 4}
    assert waited == [2] and [r["body"] for r in fake.requests] == [{"squash": True}, {"squash": True}]


@pytest.mark.parametrize("status, kind", [(500, "server"), (409, "conflict")])
def test_send_is_not_repeated_after_an_error(fake, status, kind):
    fake.reply("POST", MRS_PATH, status, {}, {"Retry-After": "0"})
    error = error_of(send)
    assert (error.kind, error.status) == (kind, status)
    assert len(fake.requests) == 1


def test_send_is_not_repeated_after_a_network_fault(monkeypatch):
    opened: list = []

    def fails(request, timeout):
        opened.append(request)
        raise urllib.error.URLError(OSError("reset"))

    monkeypatch.setattr(host_http, "_opener", lambda direct: types.SimpleNamespace(open=fails))
    assert error_of(send).kind == "network"
    assert len(opened) == 1


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_send_never_follows_a_redirect(fake, status):
    with FakeGitLab() as elsewhere:
        fake.reply("POST", MRS_PATH, status, None, {"Location": elsewhere.url + "stolen"})
        assert error_of(send).kind == "moved"
        assert len(fake.requests) == 1 and elsewhere.requests == []


TRACE = ["projects", "fabrikam/platform", "jobs", "7", "trace"]
TRACE_PATH = PROJECT + "/jobs/7/trace"


def trace():
    return gitlab_http.trace(CONN, SENTINEL, TRACE)


@pytest.mark.parametrize("body, wanted", [
    (b"", ("", True)), (b"plain\n", ("plain\n", True)), (b"a\xffb", ("a\ufffdb", True)),
])
def test_trace(fake, body, wanted):
    fake.reply("GET", TRACE_PATH, 200, body)
    assert trace() == wanted
    assert fake.requests == [{"method": "GET", "path": TRACE_PATH, "query": "", "token": True, "body": None}]


def test_a_long_trace_keeps_its_end(fake, monkeypatch):
    monkeypatch.setattr(gitlab_http, "TRACE_KEEP", 100)
    body = b"".join(b"%09d\n" % number for number in range(100))
    fake.reply("GET", TRACE_PATH, 200, body)
    text, ended = trace()
    assert ended and text == body[-100:].decode()


def test_a_trace_over_the_read_limit_says_its_end_is_missing(fake, monkeypatch):
    monkeypatch.setattr(gitlab_http, "TRACE_READ_MAX", 500)
    body = b"".join(b"%09d\n" % number for number in range(100))
    fake.reply("GET", TRACE_PATH, 200, body)
    assert trace() == (body[:500].decode(), False)


def test_a_trace_of_exactly_the_read_limit_is_whole(fake, monkeypatch):
    monkeypatch.setattr(gitlab_http, "TRACE_READ_MAX", 500)
    fake.reply("GET", TRACE_PATH, 200, b"y" * 500)
    assert trace() == ("y" * 500, True)


def test_a_slow_trace_stops_at_the_time_limit(fake, monkeypatch):
    monkeypatch.setattr(gitlab_http, "TRACE_SECONDS", 0.3)
    body = b"y" * 3200  # 200 pieces of 16 bytes: 10 seconds in all
    fake.reply("GET", TRACE_PATH, 200, body, pause_s=0.05)
    started = time.monotonic()
    text, ended = trace()
    assert time.monotonic() - started < 3
    assert not ended and 0 < len(text) < len(body) and set(text) == {"y"}


@pytest.mark.parametrize("second", [False, True], ids=["one_token", "two_tokens"])
@pytest.mark.parametrize("window", [100, 100 + len(SENTINEL)], ids=["the_kept_end", "the_bytes_asked_for"])
def test_no_part_of_the_token_is_left_at_the_edge(fake, monkeypatch, window, second):
    monkeypatch.setattr(gitlab_http, "TRACE_KEEP", 100)
    for start in range(len(SENTINEL)):  # the last `window` bytes of the log start at this character of the token
        tail = window - len(SENTINEL) + start
        later = SENTINEL if second else ""
        body = "x" * 200 + SENTINEL + "x" * (tail - len(later) - 5) + later + "x" * 5
        assert body[-window:].startswith(SENTINEL[start:])
        fake.reply("GET", TRACE_PATH, 200, body.encode())
        text, ended = trace()
        fake._replies.clear()
        assert ended and len(text) <= 100 and text.endswith("x" * 5)
        assert SENTINEL not in text
        assert not any(text.startswith(SENTINEL[-size:]) for size in range(4, len(SENTINEL) + 1)), (start, text)


def test_no_part_of_the_token_is_left_where_the_read_stopped(fake, monkeypatch):
    monkeypatch.setattr(gitlab_http, "TRACE_READ_MAX", 50)
    fake.reply("GET", TRACE_PATH, 200, b"x" * 40 + SENTINEL.encode() + b"x" * 40)
    assert trace() == ("x" * 40, False)


def test_a_redirected_trace_is_moved(fake):
    with FakeGitLab() as elsewhere:
        fake.reply("GET", TRACE_PATH, 302, None, {"Location": elsewhere.url + "stolen"})
        error = error_of(trace)
        assert (error.kind, error.status) == ("moved", None)
        assert len(fake.requests) == 1 and elsewhere.requests == []
        assert_no_token(error)


def test_a_refused_trace_makes_no_request(fake):
    conn = GitLabConnection(0, "gitlab", "evil.example", "fabrikam", "env:GL_PAT", "token")
    assert error_of(lambda: gitlab_http.trace(conn, SENTINEL, TRACE)).kind == "refused"
    for path in ("version", [""], []):
        with pytest.raises(ValueError):
            gitlab_http.trace(CONN, SENTINEL, path)
    assert fake.requests == []


@pytest.mark.parametrize("status, body, kind", [
    (401, {}, "auth"), (403, {"error": "insufficient_scope"}, "scope"), (403, {}, "forbidden"), (404, {}, "not_found"),
    (500, {}, "server"),
    (403, b'{"error": "insufficient_scope", "pad": "' + b"x" * (64 * 1024) + b'"}', "forbidden"),
], ids=["401", "403_scope", "403", "404", "500", "403_over_64_kib"])
def test_trace_keeps_the_rules_of_get(fake, monkeypatch, status, body, kind):
    monkeypatch.setattr(gitlab_http, "TRACE_KEEP", 4)  # an error reply is read from its start, whatever the log keeps
    monkeypatch.setattr(gitlab_http, "TRACE_READ_MAX", 4)
    fake.reply("GET", TRACE_PATH, status, body)
    error = error_of(trace)
    assert (error.kind, error.status) == (kind, status)
    assert_no_token(error)


def test_a_throttled_trace_is_read_again_once(fake, monkeypatch):
    waited = sleeps(monkeypatch)
    fake.reply("GET", TRACE_PATH, 429, {}, {"Retry-After": "2"})
    fake.reply("GET", TRACE_PATH, 200, b"done\n")
    assert trace() == ("done\n", True)
    assert waited == [2] and len(fake.requests) == 2


def test_a_trace_throttled_twice_raises(fake, monkeypatch):
    waited = sleeps(monkeypatch)
    fake.reply("GET", TRACE_PATH, 429, {}, {"Retry-After": "2"})
    error = error_of(trace)
    assert (error.kind, error.status) == ("throttled", 429)
    assert waited == [2] and len(fake.requests) == 2


def test_a_dropped_trace_is_a_network_error(fake):
    fake.reply("GET", TRACE_PATH, 200, b"the start of the log", {"Content-Length": "1000"})
    error = error_of(trace)
    assert (error.kind, error.status) == ("network", None)
    assert_no_token(error)
