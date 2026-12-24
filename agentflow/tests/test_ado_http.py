"""`ado_http`: the one HTTPS client for Azure DevOps, against `fake_ado` (issue-156, slice A2, C5)."""

from __future__ import annotations

import base64
import json
import ssl
import types
import urllib.error

import fake_az
import pytest

from agentflow import ado_auth, ado_http, host_http
from agentflow.ado_http import AdoError
from agentflow.integrations import Connection
from agentflow.tests import fake_ado
from agentflow.tests.fake_ado import AZ_SENTINEL, AZ_SENTINEL2, SENTINEL, FakeAdo, leaks

TOKEN = "tok0123456789abcdefghij"


def conn(project: str | None = "Fabrikam", origin: str = "https://dev.azure.com", org: str = "contoso") -> Connection:
    return Connection(index=0, org=org, project=project, origin=origin, token="env:ADO_PAT", git_auth="pat")


def az_conn() -> Connection:
    return Connection(index=0, org="contoso", project="Fabrikam", origin="https://dev.azure.com", token="az_cli", git_auth="pat")


@pytest.fixture
def fake(monkeypatch):
    with FakeAdo() as served:
        for name, value in fake_ado.env(served).items():
            monkeypatch.setenv(name, value)
        yield served


def test_url_layout(fake):
    fake.reply("GET", "/contoso/Fabrikam/_apis/git/repositories/r", 200, {"id": "r"})
    fake.reply("GET", "/contoso/_apis/git/repositories/r", 200, {"id": "org-level"})
    assert ado_http.request(conn(), TOKEN, "GET", ["git", "repositories", "r"], query={"x": "1"}) == {"id": "r"}
    assert ado_http.request(conn(), TOKEN, "GET", ["git", "repositories", "r"], project=False) == {"id": "org-level"}
    first, second = fake.requests
    assert (first["path"], first["query"]) == ("/contoso/Fabrikam/_apis/git/repositories/r", "api-version=7.1&x=1")
    assert (second["path"], second["query"]) == ("/contoso/_apis/git/repositories/r", "api-version=7.1")
    assert first["auth"] is True


def test_visualstudio_origin_has_no_org_segment_without_the_seam(monkeypatch):
    monkeypatch.delenv("AGENTFLOW_ADO_BASE", raising=False)
    assert ado_http.base_url(conn(origin="https://contoso.visualstudio.com")) == "https://contoso.visualstudio.com/"
    assert ado_http.base_url(conn()) == "https://dev.azure.com/contoso/"


def test_hostile_project_is_one_segment(fake):
    project = "Fa?b #c%d"
    raw = "/contoso/Fa%3Fb%20%23c%25d/_apis/..%2Fx"
    fake.reply("GET", raw, 200, {"ok": True})
    assert ado_http.request(conn(project), TOKEN, "GET", ["../x"]) == {"ok": True}
    assert [r["path"] for r in fake.requests] == [raw]


@pytest.mark.parametrize("segment, raw", [("..", "%2E%2E"), (".", "%2E")])
def test_a_dot_segment_is_never_sent_as_one(fake, segment, raw):
    fake.reply("GET", f"/contoso/Fabrikam/_apis/{raw}", 200, {"ok": True})
    assert ado_http.request(conn(), TOKEN, "GET", [segment]) == {"ok": True}


def test_redirect_is_refused(fake):
    with FakeAdo() as elsewhere:
        fake.reply("GET", "/contoso/Fabrikam/_apis/x", 302, None, {"Location": elsewhere.url + "stolen"})
        with pytest.raises(AdoError) as caught:
            ado_http.request(conn(), TOKEN, "GET", ["x"])
        assert (caught.value.kind, caught.value.status) == ("refused", None)
        assert elsewhere.requests == []


@pytest.mark.parametrize(
    "status, body, kind",
    [
        (401, {"message": "TF400813: The user is not authorized to access this resource."}, "auth"),
        (403, {"message": "No access."}, "auth"),
        (403, {"typeKey": "AccessDenied", "message": "Your tenant restricts creation of global personal access tokens."}, "policy"),
        (401, "not json at all", "auth"),
        (404, {"message": "gone"}, "not_found"),
        (409, None, "conflict"),
        (412, None, "conflict"),
        (400, {"message": "bad"}, "refused"),
        (500, {"message": "boom"}, "server"),
        (503, None, "server"),
    ],
)
def test_status_kinds(fake, status, body, kind):
    fake.reply("GET", "/contoso/Fabrikam/_apis/x", status, body)
    with pytest.raises(AdoError) as caught:
        ado_http.request(conn(), TOKEN, "GET", ["x"])
    assert (caught.value.kind, caught.value.status) == (kind, status)
    assert caught.value.message == ado_http.MESSAGES[kind]


def test_a_closed_port_is_network(monkeypatch):
    with FakeAdo() as gone:
        for name, value in fake_ado.env(gone).items():
            monkeypatch.setenv(name, value)
    with pytest.raises(AdoError) as caught:
        ado_http.request(conn(), TOKEN, "GET", ["x"])
    assert (caught.value.kind, caught.value.status) == ("network", None)


UNTRUSTED = ssl.SSLCertVerificationError(1, "certificate verify failed: secret")


@pytest.mark.parametrize("raised", [UNTRUSTED, urllib.error.URLError(UNTRUSTED)])
def test_an_untrusted_certificate_is_still_network(monkeypatch, raised):
    def fails(request, timeout):
        raise raised

    monkeypatch.setattr(host_http, "_opener", lambda direct: types.SimpleNamespace(open=fails))
    with pytest.raises(AdoError) as caught:
        ado_http.request(conn(), TOKEN, "GET", ["x"])
    assert (caught.value.kind, str(caught.value)) == ("network", ado_http.MESSAGES["network"])


def test_the_azure_kinds_have_no_tls():
    assert "tls" not in ado_http.KINDS and "tls" not in ado_http.MESSAGES


@pytest.mark.parametrize(
    "reply",
    [
        {"typeKey": "x", "message": "The global PAT policy of your tenant refuses this token."},
        {"message": "Creation of full-scoped personal access tokens is restricted by your tenant."},
        {"message": "The token lifetime exceeds the maximum lifespan your tenant allows."},
        {"message": "This personal access token was revoked as a leaked token."},
        {"message": "Your organization applies the Restrict personal access token creation policy."},
        {"typeKey": "GlobalPatPolicyException", "message": "refused"},
    ],
)
def test_each_documented_policy_is_named(fake, reply):
    fake.reply("GET", "/contoso/Fabrikam/_apis/x", 401, reply)
    with pytest.raises(AdoError) as caught:
        ado_http.request(conn(), TOKEN, "GET", ["x"])
    assert caught.value.kind == "policy"


def test_policy_words_in_other_fields_do_not_count(fake):
    fake.reply("GET", "/contoso/Fabrikam/_apis/x", 401, {"detail": "global personal access tokens", "message": "denied"})
    with pytest.raises(AdoError) as caught:
        ado_http.request(conn(), TOKEN, "GET", ["x"])
    assert caught.value.kind == "auth"


def test_retry_after_once(fake):
    path = "/contoso/Fabrikam/_apis/x"
    fake.reply("GET", path, 429, None, {"Retry-After": "0"})
    fake.reply("GET", path, 200, {"done": 1})
    assert ado_http.request(conn(), TOKEN, "GET", ["x"]) == {"done": 1}
    assert len(fake.requests) == 2


def test_throttled_twice_stops_after_two_requests(fake):
    fake.reply("GET", "/contoso/Fabrikam/_apis/x", 429, None, {"Retry-After": "0"})
    with pytest.raises(AdoError) as caught:
        ado_http.request(conn(), TOKEN, "GET", ["x"])
    assert (caught.value.kind, caught.value.status) == ("throttled", 429)
    assert len(fake.requests) == 2


@pytest.mark.parametrize("value", ["Wed, 21 Oct 2026 07:28:00 GMT", "-1", "abc", "1.5", "", "5 s"])
def test_retry_after_odd_values_do_not_retry(fake, monkeypatch, value):
    slept = []
    monkeypatch.setattr(ado_http.time, "sleep", slept.append)
    fake.reply("GET", "/contoso/Fabrikam/_apis/x", 429, None, {"Retry-After": value})
    with pytest.raises(AdoError) as caught:
        ado_http.request(conn(), TOKEN, "GET", ["x"])
    assert caught.value.kind == "throttled"
    assert len(fake.requests) == 1
    assert slept == []


@pytest.mark.parametrize("value, waited", [("3600", 60), ("61", 60), ("60", 60), ("7", 7)])
def test_retry_after_is_capped_at_sixty_seconds(fake, monkeypatch, value, waited):
    slept = []
    monkeypatch.setattr(ado_http.time, "sleep", slept.append)
    fake.reply("GET", "/contoso/Fabrikam/_apis/x", 429, None, {"Retry-After": value})
    with pytest.raises(AdoError):
        ado_http.request(conn(), TOKEN, "GET", ["x"])
    assert slept == [waited]
    assert len(fake.requests) == 2


def test_reply_cap_and_depth(fake):
    fake.reply("GET", "/contoso/Fabrikam/_apis/fits", 200, b"[" + b" " * 98 + b"]")  # exactly 100 bytes
    assert ado_http.request(conn(), TOKEN, "GET", ["fits"], limit=100) == []
    fake.reply("GET", "/contoso/Fabrikam/_apis/big", 200, b"[" + b" " * 99 + b"]")  # 101 bytes
    with pytest.raises(AdoError) as big:
        ado_http.request(conn(), TOKEN, "GET", ["big"], limit=100)
    assert big.value.kind == "refused"

    fake.reply("GET", "/contoso/Fabrikam/_apis/deep", 200, "[" * 64 + "]" * 64)
    assert ado_http.request(conn(), TOKEN, "GET", ["deep"]) is not None
    fake.reply("GET", "/contoso/Fabrikam/_apis/deeper", 200, "[" * 65 + "]" * 65)
    with pytest.raises(AdoError) as nested:
        ado_http.request(conn(), TOKEN, "GET", ["deeper"])
    assert nested.value.kind == "refused"

    absurd = "/contoso/Fabrikam/_apis/absurd"
    fake.reply("GET", absurd, 200, "[" * 200000)
    with pytest.raises(AdoError) as recursion:
        ado_http.request(conn(), TOKEN, "GET", ["absurd"])
    assert recursion.value.kind == "refused"


def test_non_json_is_refused_and_an_empty_2xx_is_none(fake):
    fake.reply("GET", "/contoso/Fabrikam/_apis/html", 200, "<html>sign in</html>")
    fake.reply("GET", "/contoso/Fabrikam/_apis/empty", 200, None)
    fake.reply("DELETE", "/contoso/Fabrikam/_apis/gone", 204, None)
    with pytest.raises(AdoError) as caught:
        ado_http.request(conn(), TOKEN, "GET", ["html"])
    assert caught.value.kind == "refused"
    assert ado_http.request(conn(), TOKEN, "GET", ["empty"]) is None
    assert ado_http.request(conn(), TOKEN, "DELETE", ["gone"]) is None


def _page_replies(fake, count: int, *, more_after_last: bool) -> None:
    path = "/contoso/Fabrikam/_apis/git/repositories"
    for number in range(count):
        last = number == count - 1
        headers = {} if last and not more_after_last else {"x-ms-continuationtoken": f"t{number}"}
        fake.reply("GET", path, 200, {"value": [number]}, headers)


def test_pages(fake):
    _page_replies(fake, 10, more_after_last=False)
    assert ado_http.pages(conn(), TOKEN, ["git", "repositories"]) == list(range(10))
    queries = [r["query"] for r in fake.requests]
    assert queries[0] == "api-version=7.1"
    assert queries[1] == "api-version=7.1&continuationToken=t0"
    assert len(queries) == 10


def test_an_eleventh_page_is_refused(fake):
    _page_replies(fake, 10, more_after_last=True)
    with pytest.raises(AdoError) as caught:
        ado_http.pages(conn(), TOKEN, ["git", "repositories"])
    assert caught.value.kind == "refused"
    assert len(fake.requests) == 10


@pytest.mark.parametrize("page", [{"value": {"a": 1}}, {"count": 0}, [1, 2]])
def test_a_page_without_a_list_of_values_is_refused(fake, page):
    fake.reply("GET", "/contoso/Fabrikam/_apis/git/repositories", 200, page)
    with pytest.raises(AdoError) as caught:
        ado_http.pages(conn(), TOKEN, ["git", "repositories"])
    assert caught.value.kind == "refused"


def test_errors_hold_no_token(fake):
    def echo(request):
        return {"message": request["headers"]["authorization"], "again": SENTINEL, "typeKey": SENTINEL}

    for status in (401, 403, 404, 500, 429):
        fake.reply("GET", f"/contoso/Fabrikam/_apis/s{status}", status, echo)
        with pytest.raises(AdoError) as caught:
            ado_http.request(conn(), SENTINEL, "GET", [f"s{status}"])
        err = caught.value
        assert not leaks(str(err), repr(err), err.args, err.message)
        assert err.__cause__ is None and err.__context__ is None
    assert any(r["auth"] for r in fake.requests)  # the fake did get the header it echoed


def test_redact_is_public():
    assert ado_http.redact(f"x {SENTINEL} y", SENTINEL) == "x [redacted] y"
    assert ado_http._redact is ado_http.redact


def test_a_reply_is_redacted_before_it_is_returned(fake):
    def echo(request):
        header = request["headers"]["authorization"]
        return {"header": header, "token": SENTINEL, "fine": "kept"}

    fake.reply("GET", "/contoso/Fabrikam/_apis/echo", 200, echo)
    got = ado_http.request(conn(), SENTINEL, "GET", ["echo"])
    assert not leaks(json.dumps(got))
    assert got["fine"] == "kept"
    assert got["token"] == "[redacted]"


PATH_X = "/contoso/Fabrikam/_apis/x"


def az_reply(token: str) -> dict:
    return {"reply": {"accessToken": token, "tokenType": "Bearer", "expires_on": 1_900_003_600}}


def test_az_cli_sends_bearer(fake):
    fake.reply("GET", PATH_X, 200, {"ok": True})
    fake.require_auth(f"Bearer {AZ_SENTINEL}")
    assert ado_http.request(az_conn(), AZ_SENTINEL, "GET", ["x"]) == {"ok": True}
    assert fake.requests[0]["headers"]["authorization"] == f"Bearer {AZ_SENTINEL}"


def test_a_wrong_bearer_is_refused_by_the_fake(fake):
    fake.reply("GET", PATH_X, 200, {"ok": True})
    fake.require_auth(f"Bearer {AZ_SENTINEL2}")
    with pytest.raises(AdoError) as caught:
        ado_http.request(az_conn(), AZ_SENTINEL, "GET", ["x"])
    assert (caught.value.kind, caught.value.status) == ("auth", 401)


def test_pat_still_sends_basic(fake):
    fake.reply("GET", PATH_X, 200, {"ok": True})
    fake.require_auth("Basic " + base64.b64encode(f":{SENTINEL}".encode()).decode())
    assert ado_http.request(conn(), SENTINEL, "GET", ["x"]) == {"ok": True}


@pytest.mark.parametrize("status", [401, 403])
def test_401_and_403_drop_the_kept_token(fake, monkeypatch, tmp_path, status):
    az = fake_az.install(monkeypatch, tmp_path / "azcfg")
    az.script([az_reply(AZ_SENTINEL), az_reply(AZ_SENTINEL2)])
    c = az_conn()
    assert ado_auth.token(c) == AZ_SENTINEL
    if status == 401:
        fake.require_auth(f"Bearer {AZ_SENTINEL2}")
        fake.reply("GET", PATH_X, 200, {"ok": True})
    else:
        fake.reply("GET", PATH_X, 403, {"message": "No access."})
        fake.reply("GET", PATH_X, 200, {"ok": True})
    with pytest.raises(AdoError) as caught:
        ado_http.request(c, AZ_SENTINEL, "GET", ["x"])
    assert (caught.value.kind, caught.value.status) == ("auth", status)
    assert len(fake.requests) == 1  # no retry
    fresh = ado_auth.token(c)  # the kept token is gone, so `az` runs again
    assert fresh == AZ_SENTINEL2
    assert ado_http.request(c, fresh, "GET", ["x"]) == {"ok": True}


def test_a_pat_401_drops_nothing(fake, monkeypatch, tmp_path):
    az = fake_az.install(monkeypatch, tmp_path / "azcfg")
    az.script([az_reply(AZ_SENTINEL)])
    assert ado_auth.token(az_conn()) == AZ_SENTINEL
    kept = dict(ado_auth._KEPT)
    assert kept
    fake.reply("GET", PATH_X, 401, {"message": "no"})
    with pytest.raises(AdoError):
        ado_http.request(conn(), SENTINEL, "GET", ["x"])
    assert ado_auth._KEPT == kept


def test_a_reply_echoing_the_bearer_token_is_redacted(fake):
    def echo(request):
        header = request["headers"]["authorization"]
        return {"header": header, "token": AZ_SENTINEL, "fine": "kept"}

    fake.reply("GET", "/contoso/Fabrikam/_apis/echo", 200, echo)
    got = ado_http.request(az_conn(), AZ_SENTINEL, "GET", ["echo"])
    assert not leaks(json.dumps(got))
    assert got["fine"] == "kept"
    assert got["token"] == "[redacted]"


@pytest.mark.parametrize(
    "base",
    [
        "http://localhost:1/",
        "https://127.0.0.1:1/",
        "http://10.0.0.1:1/",
        "http://127.0.0.1:0/",
        "http://127.0.0.1:65536/",
        "http://127.0.0.1:01/",
        "http://127.0.0.1:1/x",
        "http://127.0.0.1:1",
        "http://user@127.0.0.1:1/",
    ],
)
def test_seam_rules_ignore_every_other_form(monkeypatch, base):
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    monkeypatch.setenv("AGENTFLOW_ADO_BASE", base)
    assert ado_http.base_url(conn()) == "https://dev.azure.com/contoso/"
    assert ado_http.seam_ignored() is True


@pytest.mark.parametrize("testing", [None, "0", "true", ""])
def test_seam_needs_the_testing_switch(monkeypatch, testing):
    monkeypatch.setenv("AGENTFLOW_ADO_BASE", "http://127.0.0.1:1/")
    if testing is None:
        monkeypatch.delenv("AGENTFLOW_TESTING", raising=False)
    else:
        monkeypatch.setenv("AGENTFLOW_TESTING", testing)
    assert ado_http.base_url(conn()) == "https://dev.azure.com/contoso/"
    assert ado_http.seam_ignored() is True


@pytest.mark.parametrize("port", ["1", "8080", "65535"])
def test_seam_exact_form_is_used(monkeypatch, port):
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    monkeypatch.setenv("AGENTFLOW_ADO_BASE", f"http://127.0.0.1:{port}/")
    assert ado_http.base_url(conn()) == f"http://127.0.0.1:{port}/contoso/"
    assert ado_http.base_url(conn(origin="https://contoso.visualstudio.com")) == f"http://127.0.0.1:{port}/contoso/"
    assert ado_http.seam_ignored() is False


def test_seam_unset_is_not_ignored(monkeypatch):
    monkeypatch.delenv("AGENTFLOW_ADO_BASE", raising=False)
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    assert ado_http.seam_ignored() is False


def test_body_is_json_for_post_only(fake):
    fake.reply("POST", "/contoso/Fabrikam/_apis/wit/wiql", 200, {"workItems": []})
    ado_http.request(conn(), TOKEN, "POST", ["wit", "wiql"], body={"query": "select 'é'"})
    sent = fake.requests[0]
    assert sent["headers"]["content-type"] == "application/json"
    assert json.loads(sent["body"]) == {"query": "select 'é'"}

    with pytest.raises(ValueError):
        ado_http.request(conn(), TOKEN, "GET", ["x"], body={"a": 1})
    assert len(fake.requests) == 1  # the GET never went out


def test_a_bad_call_raises_before_any_request(fake):
    for bad in (
        lambda: ado_http.request(conn(), TOKEN, "TRACE", ["x"]),
        lambda: ado_http.request(conn(), TOKEN, "GET", "git/repositories"),
        lambda: ado_http.request(conn(), TOKEN, "GET", ["a", ""]),
        lambda: ado_http.request(conn(), TOKEN, "POST", ["x"], body={"a": object()}),
    ):
        with pytest.raises(ValueError):
            bad()
    assert fake.requests == []


def test_patch_sends_json_patch_content_type(fake):
    fake.reply("PATCH", "/contoso/Fabrikam/_apis/wit/workitems/1", 200, {"id": 1})
    body = [{"op": "test", "path": "/rev", "value": 1}]
    ado_http.request(conn(), TOKEN, "PATCH", ["wit", "workitems", "1"], body=body, patch=True)
    sent = fake.requests[-1]
    assert sent["headers"]["content-type"] == "application/json-patch+json"
    assert json.loads(sent["body"]) == body


def test_patch_content_type_also_on_a_post_that_creates(fake):
    fake.reply("POST", "/contoso/Fabrikam/_apis/wit/workitems/%24Task", 200, {"id": 1})
    ado_http.request(conn(), TOKEN, "POST", ["wit", "workitems", "$Task"], body=[{"op": "add", "path": "/x"}], patch=True)
    assert fake.requests[-1]["headers"]["content-type"] == "application/json-patch+json"


def test_patch_needs_patch_or_post_method_and_list_body(fake):
    for method, body in (("POST", {"a": 1}), ("POST", None), ("GET", []), ("PATCH", {"a": 1}), ("PATCH", None)):
        with pytest.raises(ValueError):
            ado_http.request(conn(), TOKEN, method, ["x"], body=body, patch=True)
    assert fake.requests == []


def test_api_version_override_and_refusal(fake):
    fake.reply("GET", "/contoso/Fabrikam/_apis/wit/workItems/1/comments", 200, {"comments": []})
    ado_http.request(
        conn(),
        TOKEN,
        "GET",
        ["wit", "workItems", "1", "comments"],
        api_version=ado_http.COMMENTS_API_VERSION,
        query={"api-version": "9.9"},
    )
    assert fake.requests[-1]["query"] == "api-version=7.1-preview.4"
    with pytest.raises(ValueError):
        ado_http.request(conn(), TOKEN, "GET", ["x"], api_version="6.0")
    assert len(fake.requests) == 1


def test_default_content_type_unchanged(fake):
    fake.reply("POST", "/contoso/Fabrikam/_apis/x", 200, {"ok": True})
    ado_http.request(conn(), TOKEN, "POST", ["x"], body={"a": 1})
    sent = fake.requests[-1]
    assert sent["headers"]["content-type"] == "application/json"
    assert sent["query"] == "api-version=7.1"
