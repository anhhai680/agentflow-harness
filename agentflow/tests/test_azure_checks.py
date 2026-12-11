"""The pure rules of Azure Repos CI (`azure_checks.py`): buckets, names, links, parameters, requeue decisions."""

import ast
import json
from pathlib import Path

import pytest

from agentflow import azure_checks as ac
from agentflow import forge

GUID = "0a1b2c3d-1111-2222-3333-444455556666"
SHA = "ab" * 20


def ev(status, type_id=ac.BUILD_POLICY, guid=GUID, **context):
    """One evaluation reply row."""
    return {
        "evaluationId": guid,
        "status": status,
        "configuration": {"type": {"id": type_id, "displayName": "Build"}},
        "context": context,
    }


def test_type_ids_pinned():
    assert ac.BUILD_POLICY == "0609b952-1397-4640-95ec-e00a01b2c241"
    assert ac.STATUS_POLICY == "cbdc66da-9728-4af8-aada-9a5a32e4a226"


@pytest.mark.parametrize(
    ("status", "context", "result", "bucket", "expired"),
    [
        ("approved", {}, "succeeded", "pass", False),
        ("approved", {}, None, "pass", False),
        ("approved", {"buildId": 7}, "partiallySucceeded", "fail", False),
        ("approved", {"buildId": 7}, "failed", "fail", False),
        ("approved", {"buildId": 7}, "canceled", "fail", False),
        ("rejected", {"buildId": 7}, "partiallySucceeded", "fail", False),
        ("rejected", {"buildId": 7}, "failed", "fail", False),
        ("rejected", {"buildId": 7}, "canceled", "fail", False),
        ("rejected", {}, "succeeded", "fail", False),
        ("rejected", {}, None, "fail", False),
        ("broken", {}, None, "fail", False),
        ("broken", {}, "succeeded", "fail", False),
        ("queued", {}, None, "pending", False),
        ("running", {}, "failed", "pending", False),
        ("approved", {"isExpired": True}, "succeeded", "pending", True),
        ("approved", {"buildIsNotCurrent": True}, "succeeded", "pending", True),
        ("notApplicable", {}, None, "skipping", False),
        ("notApplicable", {"isExpired": True}, None, "skipping", False),
        ("approved", {}, ac.UNREAD, "pending", False),
        ("approved", {}, "somethingNew", "pending", False),
    ],
)
def test_bucket_table(status, context, result, bucket, expired):
    got = ac.policy(ev(status, **context), result)
    assert got is not None
    assert (got.state, got.expired) == (bucket, expired)


def test_expired_flags_must_be_true_not_just_present():
    got = ac.policy(ev("approved", isExpired=False, buildIsNotCurrent="yes"), "succeeded")
    assert (got.state, got.expired) == ("pass", False)


@pytest.mark.parametrize(
    ("type_id", "kind"),
    [
        (ac.BUILD_POLICY, "build"),
        (ac.STATUS_POLICY, "status"),
        ("fa4e907d-c16b-4a4c-9dfa-4906e5d171dd", "other"),
        (None, "other"),
    ],
)
def test_kind_from_type(type_id, kind):
    row = ev("approved", type_id=type_id)
    if type_id is None:
        del row["configuration"]["type"]
    assert ac.policy(row).kind == kind


def test_policy_without_a_configuration_is_other():
    row = ev("approved")
    del row["configuration"]
    got = ac.policy(row)
    assert got.kind == "other"
    assert got.blocking is True


@pytest.mark.parametrize(
    "row",
    [
        "x",
        None,
        [],
        {"status": "approved"},
        {"evaluationId": "not-a-guid", "status": "approved"},
        {"evaluationId": 7, "status": "approved"},
        {"evaluationId": GUID, "status": "wat"},
        {"evaluationId": GUID},
        {"evaluationId": GUID, "status": ["approved"]},
    ],
)
def test_policy_rejects(row):
    assert ac.policy(row) is None


def test_policy_lowers_the_guid():
    assert ac.policy(ev("approved", guid=GUID.upper())).evaluation == GUID


def test_policy_name_fallbacks():
    row = ev("approved", buildDefinitionName="ctx name", buildDefinitionId=7)
    row["configuration"]["settings"] = {"displayName": "from settings"}
    assert ac.policy(row).name == "from settings"
    del row["configuration"]["settings"]
    assert ac.policy(row).name == "ctx name"
    del row["context"]["buildDefinitionName"]
    assert ac.policy(row).name == "Build"  # type.displayName
    del row["configuration"]["type"]["displayName"]
    assert ac.policy(row).name == "Build 7"


def test_policy_name_is_cleaned():
    row = ev("approved")
    row["configuration"]["settings"] = {"displayName": "\x1b[31mred\x00"}
    assert ac.policy(row).name == "[31mred"
    row["configuration"]["settings"] = {"displayName": "x" * 300}
    assert ac.policy(row).name == "x" * 200


def test_policy_blocking_and_build():
    for value, want in ((None, True), (False, False), (True, True), ("no", True)):
        row = ev("approved")
        if value is not None:
            row["configuration"]["isBlocking"] = value
        assert ac.policy(row).blocking is want
    for value, want in ((12, 12), ("12", None), (True, None), (None, None), (1.5, None)):
        row = ev("approved", buildId=value)
        assert ac.policy(row).build == want


def srow(id_=1, state="succeeded", name="build", genre=None, url=None):
    context = {"name": name}
    if genre is not None:
        context["genre"] = genre
    row = {"id": id_, "state": state, "context": context}
    if url is not None:
        row["targetUrl"] = url
    return row


@pytest.mark.parametrize(
    ("state", "bucket"),
    [
        ("succeeded", "pass"),
        ("failed", "fail"),
        ("error", "fail"),
        ("pending", "pending"),
        ("notSet", "pending"),
        ("notApplicable", "skipping"),
    ],
)
def test_status_check_mapping(state, bucket):
    got = ac.status_check(srow(state=state, genre="ci", name="lint"))
    assert (got.name, got.bucket) == ("ci/lint", bucket)


def test_status_check_name_and_rejects():
    assert ac.status_check(srow(name="lint")).name == "lint"
    assert ac.status_check(srow(id_="1")) is None
    assert ac.status_check(srow(id_=True)) is None
    assert ac.status_check({"state": "succeeded", "context": {"name": "x"}}) is None
    assert ac.status_check(srow(name="")) is None
    assert ac.status_check({"id": 1, "state": "succeeded"}) is None
    assert ac.status_check(srow(state="wat")) is None
    assert ac.status_check("x") is None
    assert ac.status_check(None) is None


def test_status_target_url():
    assert ac.status_check(srow(url="https://ok/x")).link == "https://ok/x"
    for bad in ("http://ok/x", "https://ok/" + "a" * 495, "https://ok/a b", "https://ok/a\nb", "https://ok/\x07", 7):
        assert ac.status_check(srow(url=bad)).link == "", bad
    assert ac.status_check(srow(url="https://ok/" + "a" * 489)).link != ""  # 500 characters exactly


def test_status_checks_newest_per_name():
    rows = [
        srow(3, "failed", "b", genre="a"),
        srow(9, "succeeded", "b", genre="a"),
        srow(4, "pending", "z"),
        srow(5, "succeeded", "c"),
    ]
    got = ac.status_checks(rows)
    assert [(c.name, c.bucket) for c in got] == [("a/b", "pass"), ("c", "pass"), ("z", "pending")]
    # the order of the reply does not matter
    assert ac.status_checks(list(reversed(rows))) == got
    assert ac.status_checks("x") == []
    assert ac.status_checks({"value": 5}) == []
    assert ac.status_checks(None) == []
    assert ac.status_checks(["x", None, srow(2, "failed", "ok")]) == [forge.Check(name="ok", bucket="fail")]


def test_build_link_round_trip():
    remote = forge.Remote(host=forge.AZURE_REPOS, org="contoso", project="Fab rikam", repo="r")
    link = ac.build_link(remote, 42)
    assert link == "https://dev.azure.com/contoso/Fab%20rikam/_build/results?buildId=42"
    assert ac.build_of(link) == "42"
    vs = forge.Remote(host="contoso.visualstudio.com", org="contoso", project="Fab rikam", repo="r")
    vs_link = ac.build_link(vs, 42)
    assert vs_link == "https://contoso.visualstudio.com/Fab%20rikam/_build/results?buildId=42"
    assert ac.build_of(vs_link) == "42"


@pytest.mark.parametrize(
    "link",
    [
        "https://dev.azure.com/contoso/p/_build/results?buildId=42&x=1",
        "https://dev.azure.com/contoso/p/_build/results?buildId=-1",
        "https://dev.azure.com/contoso/p/_build/results?buildId=0",
        "https://dev.azure.com/contoso/p/_build/results?buildId=0x2a",
        "https://dev.azure.com/contoso/p/_build/results?buildId=12345678901",
        "https://dev.azure.com/contoso/p/_build/results?buildId=42\n",
        "http://dev.azure.com/contoso/p/_build/results?buildId=42",
        "https://evil.example/contoso/p/_build/results?buildId=42",
        "",
        "javascript:alert(1)",
        None,
        7,
    ],
)
def test_build_of_refuses(link):
    assert ac.build_of(link) is None


def parameters(**values):
    return json.dumps(values)


@pytest.mark.parametrize(
    ("value", "want"),
    [
        (parameters(**{"system.pullRequest.sourceCommitId": SHA}), SHA),
        (parameters(**{"system.pullRequest.sourceCommitId": SHA.upper()}), SHA),
        (parameters(**{"system.pullRequest.sourceCommitId": "cd" * 20, "other": 1}), "cd" * 20),
        (parameters(other=SHA), None),
        ("not json", None),
        ("", None),
        (None, None),
        ({}, None),
        (b'{"system.pullRequest.sourceCommitId": "' + SHA.encode() + b'"}', None),
        (7, None),
        ("[" + json.dumps(SHA) + "]", None),
        ('"' + SHA + '"', None),
        (parameters(**{"system.pullRequest.sourceCommitId": SHA[:39]}), None),
        (parameters(**{"system.pullRequest.sourceCommitId": SHA + "a"}), None),
        (parameters(**{"system.pullRequest.sourceCommitId": "g" * 40}), None),
        (parameters(**{"system.pullRequest.sourceCommitId": 7}), None),
        (parameters(**{"system.pullRequest.sourceCommitId": None}), None),
        (parameters(**{"system.pullRequest.sourceCommitId": [SHA]}), None),
    ],
)
def test_source_commit(value, want):
    assert ac.source_commit(value) == want


def test_source_commit_bounds():
    key = '"system.pullRequest.sourceCommitId": "' + SHA + '"'
    padding = " " * (ac.PARAMETERS_MAX - len("{" + key + "}"))
    assert ac.source_commit("{" + key + "}" + padding) == SHA  # exactly PARAMETERS_MAX characters
    assert ac.source_commit("{" + key + "}" + padding + " ") is None  # one more
    assert ac.source_commit("x" * (ac.PARAMETERS_MAX + 1)) is None

    def nested(depth):
        text = '"' + SHA + '"'
        for _ in range(depth):
            text = '{"a": ' + text + "}"
        return text

    deep = '{"system.pullRequest.sourceCommitId": "' + SHA + '", "n": ' + nested(ac.PARAMETERS_DEPTH) + "}"
    assert ac.source_commit(deep) is None  # 1 + 8 containers is depth 9, past the limit
    shallow = '{"system.pullRequest.sourceCommitId": "' + SHA + '", "n": ' + nested(ac.PARAMETERS_DEPTH - 1) + "}"
    assert ac.source_commit(shallow) == SHA  # depth 8 exactly
    assert ac.source_commit(nested(9)) is None
    assert ac.source_commit("[" * 10000) is None
    assert ac.source_commit("[" * 10000 + "]" * 10000) is None  # well formed, so the parser itself recurses
    assert ac.source_commit('{"a": ' * 5000 + "1" + "}" * 5000) is None
    assert ac.source_commit("{" + '"a":{' * 10000) is None


@pytest.mark.parametrize(
    ("kind", "status", "want"),
    [
        ("refused", 400, "refused"),
        ("policy", 403, "refused"),
        ("conflict", 409, "refused"),
        ("auth", 401, "auth"),
        ("server", 429, "retry"),
        ("server", 500, "retry"),
        ("server", 503, "retry"),
        ("network", None, "retry"),
        ("not_found", 404, "retry"),
        ("refused", 418, "retry"),
        ("anything", None, "retry"),
    ],
)
def test_requeue_verdict(kind, status, want):
    assert ac.requeue_verdict(kind, status) == want


def build_policy(guid, state="pending", expired=False, kind="build"):
    return forge.Policy(evaluation=guid, kind=kind, name=guid[:4], state=state, expired=expired)


G1, G2, G3 = (f"{n}0000000-0000-0000-0000-000000000000" for n in "abc")


def test_to_queue():
    fresh = build_policy(G2)
    assert ac.to_queue([fresh], [], SHA) == [fresh]
    assert ac.to_queue([fresh], [G2], SHA) == []
    expired = build_policy(G1, "pending", expired=True)
    assert ac.to_queue([expired], [G1, G1], SHA) == [expired]
    assert ac.to_queue([expired], [G1] * ac.QUEUE_MAX, SHA) == []
    assert ac.QUEUE_MAX == 3
    for never in (
        build_policy(G1, "skipping"),
        build_policy(G1, "skipping", expired=True),
        build_policy(G1, "pending", kind="status"),
        build_policy(G1, "pending", kind="other"),
    ):
        assert ac.to_queue([never], [], SHA) == []
    assert ac.to_queue([build_policy(G3), build_policy(G1), build_policy(G2)], [], SHA) == [
        build_policy(G1),
        build_policy(G2),
        build_policy(G3),
    ]


def test_to_queue_matches_upper_case_guid():
    made = ac.policy(ev("queued", guid=GUID.upper()))
    assert made.evaluation == GUID
    assert ac.to_queue([made], [GUID], SHA) == []
    assert ac.to_queue([made], [], SHA) == [made]


def test_other_rows():
    mixed = [
        build_policy(G1),
        forge.Policy(evaluation=G2, kind="other", name="Min reviewers", state="pending", blocking=True),
        forge.Policy(evaluation=G3, kind="other", name="Comments", state="pass", blocking=False),
    ]
    assert ac.other_rows(mixed) == [
        {"name": "Min reviewers", "state": "pending", "blocking": True},
        {"name": "Comments", "state": "pass", "blocking": False},
    ]
    many = [forge.Policy(evaluation=G1, kind="other", name=f"p{n}", state="pending") for n in range(25)]
    got = ac.other_rows(many)
    assert len(got) == ac.POLICIES_MAX == 20
    assert [row["name"] for row in got] == [f"p{n}" for n in range(20)]


def test_waiting_line():
    rows = [{"name": f"r{n}", "state": "pending", "blocking": True} for n in range(7)]
    assert ac.waiting_line(rows) == "r0, r1, r2, r3, r4 and 2 more"
    assert ac.waiting_line(rows[:5]) == "r0, r1, r2, r3, r4"
    mixed = [
        {"name": "done", "state": "pass"},
        {"name": "wait", "state": "pending"},
        "x",
        {"name": 5, "state": "pending"},
        {"state": "fail"},
        {"name": "bad", "state": "fail"},
    ]
    assert ac.waiting_line(mixed) == "wait, bad"
    assert ac.waiting_line([{"name": "a", "state": "pass"}]) == ""
    assert ac.waiting_line(None) == ""
    assert ac.waiting_line("abc") == ""
    assert ac.waiting_line({"name": "a"}) == ""


def test_imports_no_host_module():
    tree = ast.parse(Path(ac.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imported.add(module)
            imported.update(f"{module}.{alias.name}" for alias in node.names)
    banned = {
        "agentflow.forge_azure",
        "agentflow.ado_http",
        "agentflow.ado_auth",
        "agentflow.forge_github",
        "subprocess",
        "socket",
        "urllib.request",
    }
    assert not imported & banned, imported & banned
    assert not {name.split(".")[0] for name in imported} & {"subprocess", "socket"}
    assert ast.get_docstring(tree)


def _mp(kind, state, *, blocking=True, build=None):
    return forge.Policy(evaluation="e", kind=kind, name="n", state=state, blocking=blocking, build=build)


def _units(text):
    return len(text.encode("utf-16-le")) // 2


@pytest.mark.parametrize(
    "policies, proven, mergeable, want",
    [
        ([_mp("build", "fail", build=1)], {1}, "MERGEABLE", "FAILING"),
        ([_mp("status", "fail", blocking=False)], set(), "MERGEABLE", "FAILING"),
        ([_mp("build", "pending")], set(), "MERGEABLE", "PENDING"),
        ([_mp("status", "pending")], set(), "MERGEABLE", "PENDING"),
        ([_mp("build", "pass", build=1)], set(), "MERGEABLE", "PENDING"),
        ([_mp("build", "pass", build=None)], set(), "MERGEABLE", "PENDING"),
        ([_mp("other", "pending")], set(), "MERGEABLE", "BLOCKED"),
        ([_mp("other", "pending", blocking=False)], set(), "MERGEABLE", "CLEAN"),
        ([_mp("build", "skipping")], set(), "MERGEABLE", "CLEAN"),
        ([_mp("status", "pass")], set(), "MERGEABLE", "CLEAN"),
        ([_mp("build", "pass", build=1)], {1}, "MERGEABLE", "CLEAN"),
        ([], set(), "MERGEABLE", "CLEAN"),
        ([], set(), "CONFLICTING", "UNKNOWN"),
        ([], set(), "UNKNOWN", "UNKNOWN"),
        ([_mp("build", "fail", build=1), _mp("build", "pending"), _mp("other", "pending")], set(), "MERGEABLE", "FAILING"),
        ([_mp("build", "pending"), _mp("other", "pending")], set(), "MERGEABLE", "PENDING"),
    ],
)
def test_merge_state_rows(policies, proven, mergeable, want):
    assert ac.merge_state(policies, proven, mergeable) == want


def test_merge_state_never_raises():
    assert ac.merge_state(None, set(), "MERGEABLE") == "UNKNOWN"
    assert ac.merge_state("abc", set(), "MERGEABLE") == "UNKNOWN"
    assert ac.merge_state([object()], set(), "MERGEABLE") == "UNKNOWN"
    assert ac.merge_state([_mp("build", "pass", build=1)], None, "MERGEABLE") == "UNKNOWN"
    assert ac.merge_state([], set(), 5) == "UNKNOWN"


@pytest.mark.parametrize(
    "settings, want",
    [
        (
            {"allowNoFastForward": True, "allowSquash": False, "allowRebase": True, "allowRebaseMerge": True},
            frozenset({"merge", "rebase"}),
        ),
        ({"allowSquash": True}, frozenset({"squash"})),
        ({"allowRebaseMerge": True}, frozenset()),
        ({"allowNoFastForward": False, "allowSquash": False, "allowRebase": False}, frozenset()),
        ({"useSquashMerge": True}, frozenset({"squash"})),
        ({"useSquashMerge": False}, frozenset({"merge"})),
        ({}, None),
        ({"allowSquash": "yes"}, None),
        ("x", None),
        (None, None),
        ([True], None),
    ],
)
def test_allowed_methods(settings, want):
    assert ac.allowed_methods(settings) == want


def test_merge_message_shapes():
    assert ac.merge_message("Add x", 7, "Co-Authored-By: A <a@b>", "squash") == "Add x (!7)\n\nCo-Authored-By: A <a@b>"
    assert ac.merge_message("Add x", 7, "T", "merge") == "Add x (!7)\n\nT"
    assert ac.merge_message("Add x", 7, "", "squash") == "Add x (!7)"
    assert ac.merge_message("Add x", 7, "T", "rebase") is None
    assert ac.merge_message("Add x", 7, "T", "octopus") is None
    assert "(#7)" not in ac.merge_message("Add x", 7, "T", "squash")


def test_merge_message_cuts_the_title_keeps_suffix_and_trailer():
    out = ac.merge_message("t" * 5000, 12, "TRAILER", "squash")
    assert out.endswith(" (!12)\n\nTRAILER") and _units(out) == ac.MERGE_MESSAGE_MAX


def test_merge_message_cuts_at_a_code_point():
    out = ac.merge_message("\U0001f600" * 3000, 1, "T", "squash")
    assert out.endswith(" (!1)\n\nT") and _units(out) <= ac.MERGE_MESSAGE_MAX
    assert _units(out) >= ac.MERGE_MESSAGE_MAX - 1
    out.encode("utf-8")


def test_merge_message_trailer_too_long_is_none():
    assert ac.merge_message("t", 1, "x" * ac.MERGE_MESSAGE_MAX, "squash") is None


def test_merge_message_never_raises():
    assert ac.merge_message(None, 7, "T", "squash") is None
    assert ac.merge_message("t", "7", "T", "squash") is None
    assert ac.merge_message("t", 7, 3, "squash") is None
    assert ac.merge_message("t", True, "T", "squash") is None
