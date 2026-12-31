"""The pure rules of CI on Azure Repos (`docs/agentflow-issue-158-proposal.md`, section 1).

It reads no file, clock, process or network, and imports no host module (`forge_azure`, `ado_http`, `ado_auth`), so
`ci_lane.py`, the queue mixin and `forge_azure.py` can all use it. Every reply it reads is untrusted: each function
accepts any input and never raises.

- `policy`, `status_check`, `status_checks`: an evaluation row or a pull request status as a `forge.Policy` or
  `forge.Check`, bucketed by the rule of decision D3/D4.
- `build_link`, `build_of`: a build's web link, made by the engine from the origin and an integer id, and read back.
- `source_commit`: the sha a build's `parameters` prove it ran for.
- `all_proven`: whether a conflicting pull request's builds are all there for its head.
- `requeue_verdict`, `to_queue`: what to do with a refused requeue, and which build policies to requeue now.
- `merge_state`, `allowed_methods`, `merge_message`: the merge state the policies give, the merge methods a repository
  allows, and the completion commit message.
- `other_rows`, `waiting_line`: the reviewer policies, for the `ci_policies` event and the run card.
"""

from __future__ import annotations

import functools
import json
import re
import urllib.parse
from collections.abc import Callable, Collection, Iterable, Sequence
from typing import Literal

from agentflow import forge
from agentflow.ci_evidence import _text

BUILD_KIND = "build"  # a `Policy.kind`: a build validation policy (not a pipeline phase)
BUILD_POLICY = "0609b952-1397-4640-95ec-e00a01b2c241"
STATUS_POLICY = "cbdc66da-9728-4af8-aada-9a5a32e4a226"
PARAMETERS_MAX = 64 * 1024
PARAMETERS_DEPTH = 8
QUEUE_MAX = 3
POLICIES_MAX = 20
FAILED_RECORDS_MAX = 5
LOG_LINES_MAX = 2000
UNREAD = "unread"  # the `result` a failed build read passes to `policy`
MERGE_STRATEGY_TYPE = "fa4e907d-c16b-4a4c-9dfa-4916e5d171ab"  # the branch policy type that limits merge strategies
STRATEGIES = {"merge": "noFastForward", "squash": "squash", "rebase": "rebase"}  # `ci.merge_method` -> Azure's word
MERGE_MESSAGE_MAX = 4000  # UTF-16 code units, Azure's limit on a completion commit message

_WAITING_MAX = 5
_LINK_MAX = 500
_STATUSES = {"approved", "rejected", "queued", "running", "broken", "notApplicable"}
_FAILING_RESULTS = {"partiallySucceeded", "failed", "canceled"}
_STATUS_BUCKETS = {
    "succeeded": "pass",
    "failed": "fail",
    "error": "fail",
    "pending": "pending",
    "notSet": "pending",
    "notApplicable": "skipping",
}
_GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_SHA = re.compile(r"[0-9a-fA-F]{40}")
_SEGMENT = r"[A-Za-z0-9._~%-]+"
_BUILD_ID = r"[1-9][0-9]{0,9}"
_BUILD_LINKS = (
    re.compile(rf"https://dev\.azure\.com/{_SEGMENT}/{_SEGMENT}/_build/results\?buildId=({_BUILD_ID})"),
    re.compile(rf"https://[a-z0-9][a-z0-9-]{{0,49}}\.visualstudio\.com/{_SEGMENT}/_build/results\?buildId=({_BUILD_ID})"),
)
_VS_SUFFIX = ".visualstudio.com"
_PARAMETER_KEY = "system.pullRequest.sourceCommitId"


def _never_raises(default: Callable[[], object]):
    """Make a function total: any exception on odd input gives `default()`."""

    def wrap(fn):
        @functools.wraps(fn)
        def guarded(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except Exception:  # the replies read here are untrusted; a rule never raises on them
                return default()

        return guarded

    return wrap


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _flag(value: object, event: bool) -> bool:
    return value if isinstance(value, bool) else event


def _name(configuration: dict, context: dict) -> str:
    settings = _dict(configuration.get("settings"))
    definition = _int(context.get("buildDefinitionId"))
    candidates = (
        settings.get("displayName"),
        context.get("buildDefinitionName"),
        _dict(configuration.get("type")).get("displayName"),
        f"Build {definition}" if definition is not None else None,
    )
    for candidate in candidates:
        text = _text(candidate)
        if text and text.strip():
            return text
    return "Policy"


def _bucket(status: str, kind: str, expired: bool, result: object) -> str:
    if status == "notApplicable":
        return "skipping"
    if expired or status in ("queued", "running"):
        return "pending"
    if status in ("rejected", "broken"):
        return "fail"
    # approved: a build policy is judged by what its build ended as
    if kind != "build":
        return "pass"
    if result in _FAILING_RESULTS:
        return "fail"
    return "pass" if result is None or result == "succeeded" else "pending"


@_never_raises(lambda: None)
def policy(row: object, result: object = None) -> forge.Policy | None:
    """One evaluation reply row as a `forge.Policy`, or None for a row that is not a usable evaluation. `result` is
    the build's `result` word when the forge read the build (`UNREAD` when that read failed, else None)."""
    if not isinstance(row, dict):
        return None
    guid, status = row.get("evaluationId"), row.get("status")
    if not isinstance(guid, str) or _GUID.fullmatch(guid) is None or status not in _STATUSES:
        return None
    configuration, context = _dict(row.get("configuration")), _dict(row.get("context"))
    type_id = _dict(configuration.get("type")).get("id")
    kind = "build" if type_id == BUILD_POLICY else "status" if type_id == STATUS_POLICY else "other"
    expired = status != "notApplicable" and (
        context.get("isExpired") is True or context.get("buildIsNotCurrent") is True
    )
    return forge.Policy(
        evaluation=guid.lower(),
        kind=kind,
        name=_name(configuration, context),
        state=_bucket(status, kind, expired, result),
        blocking=_flag(configuration.get("isBlocking"), True),
        expired=expired,
        build=_int(context.get("buildId")),
    )


def _link(value: object) -> str:
    """A status's `targetUrl` as a link: an `https://` URL of at most 500 printable characters with no whitespace."""
    if not isinstance(value, str) or not value.startswith("https://") or len(value) > _LINK_MAX:
        return ""
    return value if all(ch.isprintable() and not ch.isspace() for ch in value) else ""


@_never_raises(lambda: None)
def status_check(row: object) -> forge.Check | None:
    """One pull request status as a `forge.Check` named `genre/name`, or None for a row that is not a usable one."""
    if not isinstance(row, dict) or _int(row.get("id")) is None:
        return None
    bucket = _STATUS_BUCKETS.get(row.get("state")) if isinstance(row.get("state"), str) else None
    context = _dict(row.get("context"))
    name = _text(context.get("name"))
    if bucket is None or not name or not name.strip():
        return None
    genre = _text(context.get("genre"))
    return forge.Check(name=f"{genre}/{name}"[:200] if genre else name, bucket=bucket, link=_link(row.get("targetUrl")))


@_never_raises(list)
def status_checks(rows: object) -> list[forge.Check]:
    """`status_check` over a reply's `value` list, keeping the newest row (highest id) of each name, sorted by name."""
    if not isinstance(rows, list):
        return []
    newest: dict[str, tuple[int, forge.Check]] = {}
    for row in rows:
        check = status_check(row)
        if check is None:
            continue
        number = _int(_dict(row).get("id"))
        if number is not None and (check.name not in newest or number > newest[check.name][0]):
            newest[check.name] = (number, check)
    return [newest[name][1] for name in sorted(newest)]


@_never_raises(lambda: "")
def build_link(remote: forge.Remote, build_id: int) -> str:
    """The web link of a build, made from the origin and its integer id (never from a reply)."""
    number = _int(build_id)
    if number is None or number < 1:
        return ""
    org, project = urllib.parse.quote(remote.org, safe=""), urllib.parse.quote(remote.project, safe="")
    host = f"{org}.visualstudio.com" if remote.host.endswith(_VS_SUFFIX) else f"dev.azure.com/{org}"
    return f"https://{host}/{project}/_build/results?buildId={number}"


@_never_raises(lambda: None)
def build_of(link: str) -> str | None:
    """The decimal build id a `build_link` names, or None for any other string (a status's `targetUrl` included)."""
    if not isinstance(link, str):
        return None
    for pattern in _BUILD_LINKS:
        found = pattern.fullmatch(link)
        if found is not None:
            return found.group(1)
    return None


def _too_deep(value: object) -> bool:
    """Whether parsed JSON nests containers deeper than `PARAMETERS_DEPTH`; an iterative walk, no recursion."""
    stack: list[tuple[object, int]] = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, dict):
            children = list(node.values())
        elif isinstance(node, list):
            children = node
        else:
            continue
        if depth > PARAMETERS_DEPTH:
            return True
        stack.extend((child, depth + 1) for child in children)
    return False


@_never_raises(lambda: None)
def source_commit(parameters: object) -> str | None:
    """The sha a build's `parameters` value (untrusted JSON text) names as `system.pullRequest.sourceCommitId`,
    lower-cased, or None."""
    if not isinstance(parameters, str) or len(parameters) > PARAMETERS_MAX:
        return None
    if len(parameters.encode("utf-8", "replace")) > PARAMETERS_MAX:
        return None
    try:
        parsed = json.loads(parameters)
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, dict) or _too_deep(parsed):
        return None
    sha = parsed.get(_PARAMETER_KEY)
    return sha.lower() if isinstance(sha, str) and _SHA.fullmatch(sha) else None


def requeue_verdict(kind: str, status: int | None) -> Literal["refused", "retry", "auth"]:
    """What a failed requeue means, from the HTTP status first: 400, 403 and 409 are a definite refusal, 401 is an
    authentication failure, and anything else (429, 5xx, no status for a network fault) is worth another poll."""
    del kind  # the status decides; a kind with no status (network, timeout) is a retry too
    if status in (400, 403, 409):
        return "refused"
    return "auth" if status == 401 else "retry"


@_never_raises(list)
def to_queue(policies: Sequence[forge.Policy], queued: Sequence[str], sha: str) -> list[forge.Policy]:
    """The build policies to requeue now. `queued` holds the evaluation of each `ci_queued` event of the step for
    `sha` since the last approval, one entry per event; a policy is due when it was not queued yet, or when it is
    expired and was queued fewer than `QUEUE_MAX` times. Sorted by evaluation id."""
    counts: dict[str, int] = {}
    for evaluation in queued:
        if isinstance(evaluation, str):
            counts[evaluation.lower()] = counts.get(evaluation.lower(), 0) + 1
    due: dict[str, forge.Policy] = {}
    for one in policies:
        if one.kind != "build" or one.state == "skipping":
            continue
        times = counts.get(one.evaluation.lower(), 0)
        if times == 0 or (one.expired and times < QUEUE_MAX):
            due[one.evaluation] = one
    return [due[evaluation] for evaluation in sorted(due)]


@_never_raises(lambda: False)
def all_proven(policies: Iterable[forge.Policy], proven: Collection[int]) -> bool:
    """Whether every build policy that applies has a current build in `proven`, the ids of the builds proven for the
    pull request's head (True with no such policy). A conflicting pull request gets no new build, so one that is
    missing, expired or for another commit would never come."""
    proven_ids = set(proven)
    return all(
        not one.expired and one.build in proven_ids
        for one in policies
        if one.kind == "build" and one.state != "skipping"
    )


@_never_raises(lambda: "UNKNOWN")
def merge_state(policies: Sequence[forge.Policy], proven: Collection[int], mergeable: str) -> str:
    """The `MergeState` string the policies give: `FAILING`, `PENDING`, `BLOCKED`, `CLEAN` or `UNKNOWN`. A build or
    status policy that failed (optional or not) is `FAILING`; one pending, or a build that passed but is not in
    `proven` (the builds proven for the pushed head), is `PENDING`; a blocking `other` policy that has not passed is
    `BLOCKED`; otherwise `CLEAN` when the PR is `MERGEABLE`, else `UNKNOWN`."""
    if not isinstance(mergeable, str) or not isinstance(policies, (list, tuple)):
        return "UNKNOWN"
    proven_ids = set(proven)
    rows = list(policies)
    if any(one.kind in ("build", "status") and one.state == "fail" for one in rows):
        return "FAILING"
    for one in rows:
        if one.kind in ("build", "status") and one.state == "pending":
            return "PENDING"
        if one.kind == "build" and one.state == "pass" and one.build not in proven_ids:
            return "PENDING"
    if any(one.kind == "other" and one.blocking and one.state != "pass" for one in rows):
        return "BLOCKED"
    return "CLEAN" if mergeable == "MERGEABLE" else "UNKNOWN"


_ALLOW_KEYS = {"allowNoFastForward": "merge", "allowSquash": "squash", "allowRebase": "rebase", "allowRebaseMerge": None}


@_never_raises(lambda: None)
def allowed_methods(settings: object) -> frozenset[str] | None:
    """The `ci.merge_method` words a repository's merge-strategy settings allow, or `None` when they are unreadable."""
    if not isinstance(settings, dict):
        return None
    if any(isinstance(settings.get(key), bool) for key in _ALLOW_KEYS):
        return frozenset(word for key, word in _ALLOW_KEYS.items() if word and settings.get(key) is True)
    if isinstance(settings.get("useSquashMerge"), bool):
        return frozenset({"squash"} if settings["useSquashMerge"] else {"merge"})
    return None


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


@_never_raises(lambda: None)
def merge_message(title: str, number: int, trailer: str, method: str) -> str | None:
    """The completion commit message: `<title> (!N)`, a blank line and the trailer. The title is cut by whole code
    points so the whole fits `MERGE_MESSAGE_MAX` UTF-16 units; `None` for a method with no message or odd input."""
    if method not in ("merge", "squash") or not isinstance(title, str) or not isinstance(trailer, str):
        return None
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        return None
    tail = f" (!{number})" + ("\n\n" + trailer if trailer else "")
    room = MERGE_MESSAGE_MAX - _units(tail)
    if room < 0:
        return None
    while title and _units(title) > room:
        title = title[:-1]
    return title + tail


@_never_raises(list)
def other_rows(policies: Sequence[forge.Policy]) -> list[dict]:
    """The `ci_policies` event's rows: one `{"name", "state", "blocking"}` per `other` policy, at most `POLICIES_MAX`."""
    rows = [{"name": one.name, "state": one.state, "blocking": one.blocking} for one in policies if one.kind == "other"]
    return rows[:POLICIES_MAX]


@_never_raises(lambda: "")
def waiting_line(rows: object) -> str:
    """The run card's "waiting on reviewers" text from a `ci_policies` event's rows: the names of those not in state
    `pass`, at most five, then ` and N more`; `""` when none."""
    if not isinstance(rows, list):
        return ""
    names = []
    for row in rows:
        if not isinstance(row, dict) or row.get("state") == "pass":
            continue
        name = _text(row.get("name"))
        if name and name.strip():
            names.append(name)
    line = ", ".join(names[:_WAITING_MAX])
    return f"{line} and {len(names) - _WAITING_MAX} more" if len(names) > _WAITING_MAX else line
