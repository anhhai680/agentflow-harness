"""The Azure Boards `Tracker` (issue-160, slice A6; the issue-160 spec, C2). It reads a work item, writes
it under a revision test (JSON Patch whose first operation is `test /rev`), moves its state, edits its tags, links a pull
request and posts and edits its comments, all through `ado_http`.

`for_config` reads nothing and calls nothing: the connection (`integrations_run.connection_for`) and the token
(`ado_auth.token`) are resolved at the first call, and a missing one is `AdoError("auth")`. The token is a local of each
call, never an attribute. Everything read from Azure is untrusted text: it is cleaned (NFC, printable, one line, cut)
before it is kept, and nothing parsed from a reply becomes a path, a query value, an argv element or a URL the engine
follows; the work item's web URL is built from the connection and the checked number.
"""

from __future__ import annotations

import dataclasses
import html
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit

from agentflow import ado_auth, ado_html, ado_http, boards_sync, claims_boards, integrations, integrations_run
from agentflow.ado_http import AdoError
from agentflow.tracker import Filed

if TYPE_CHECKING:
    from agentflow.config import AzureBoardsPolicy, Config
    from agentflow.tracker import Filing, FindingLink

RELATIONS_MAX = 200  # relations of an item kept in Item.links; more is AdoError("refused")
COMMENT_MAX = 64_000  # characters of a plain comment (`comment`) sent; a longer body is cut with "(cut)"
COMMENTS_TOP = 20  # how many of an item's newest comments `comments` asks for
FALLBACK_NAME = "agentflow user"  # the name shown when Azure's cannot be read or is an email address

_TITLE_MAX = 256
_LINE_MAX = 256
_NAME_MAX = 100
_URL_MAX = 2048
_NUMBER_MAX = 2_147_483_647
_NUMBER = re.compile(r"[1-9][0-9]{0,9}")
_COMMENT_ID = re.compile(r"[0-9]{1,10}")
_PR_ID = re.compile(r"/pullrequest/([0-9]{1,10})/?", re.IGNORECASE)
_LINK_URL = re.compile(r"https?://[^\s\x00-\x1f\x7f]{1,%d}" % _URL_MAX)
_CUT = "(cut)"
_PARTIAL_TAIL = re.compile(r"(?:&[#A-Za-z0-9]*|<b?r?)$")  # an entity or a `<br>` that a cut left half written
_RELATION_KINDS = ("ArtifactLink", "Hyperlink")
PARENT = "System.LinkTypes.Hierarchy-Reverse"  # the relation that makes the other end the item's parent
RELATED = "System.LinkTypes.Related"
_TAGS = "/fields/System.Tags"
_STATE = "/fields/System.State"
SYNC_REPLY_MAX = 8 * 1024 * 1024  # bytes of a workitemsbatch reply (a reply with every field of up to 101 items)
_LINKED_FIELDS = ["System.Id", "System.WorkItemType", "System.State"]
_NOT_READABLE = ("not_found", "refused")  # the AdoError kinds that leave one work item type out of a read

# Per process: a work item type's states (the type's workflow does not change under a run) and the user's display name.
_STATES: dict[tuple[str, str, str, str], list[tuple[str, str]]] = {}
_NAMES: dict[tuple[str, str], str] = {}


@dataclass(frozen=True)
class Item:
    number: str  # "123"
    rev: int  # System.Rev
    title: str  # cleaned
    kind: str  # System.WorkItemType, cleaned
    state: str  # System.State, cleaned
    tags: tuple[str, ...]  # System.Tags split on ";", each stripped, empty ones dropped, Azure's order
    links: tuple[tuple[str, str], ...]  # (rel, url) of each ArtifactLink and Hyperlink relation
    predecessors: tuple[str, ...] = ()  # Predecessor numbers on the connection's host, reply order, deduplicated
    predecessor_bad: bool = False  # a Predecessor relation whose url is not a work item url on that host
    area: str = ""  # System.AreaPath, cleaned; "" when the item has none


@dataclass(frozen=True)
class Move:
    ops: tuple[dict, ...]  # the JSON Patch ops of the state move, () when nothing moves
    from_state: str  # "" when nothing moves
    to_state: str  # "" when nothing moves
    reason: str  # "" | "unknown_state" | "no_in_progress_state": a work_item_not_moved is due


NO_MOVE = Move((), "", "", "")


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _clean(text: object, limit: int) -> str:
    """`text` as one printable line (NFC; non-printable characters dropped; a run of whitespace one space) of at most
    `limit` characters. A non-string is empty."""
    if not isinstance(text, str):
        return ""
    out: list[str] = []
    gap = False
    for char in unicodedata.normalize("NFC", text[: limit * 8 + 64]):
        if char.isspace():
            gap = bool(out)
        elif char.isprintable():
            if gap:
                out.append(" ")
                gap = False
            out.append(char)
    return "".join(out)[:limit].rstrip()


def _number(number: object) -> str:
    """A work item number: 1 to 2147483647, written without a sign or leading zero. Anything else is refused, before any
    call is made."""
    if not isinstance(number, str) or _NUMBER.fullmatch(number) is None or int(number) > _NUMBER_MAX:
        raise AdoError("refused")
    return number


def _dict(value: object) -> dict:
    if not isinstance(value, dict):
        raise AdoError("refused")
    return value


def _rev(fields: dict) -> int:
    rev = fields.get("System.Rev")
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 0:
        raise AdoError("refused")
    return rev


def _tags(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, str):
        return ()
    return tuple(tag for tag in (_clean(part, _LINE_MAX) for part in raw.split(";")) if tag)


def _links(raw: object) -> tuple[tuple[str, str], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or len(raw) > RELATIONS_MAX:
        raise AdoError("refused")
    found = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        rel, url = row.get("rel"), row.get("url")
        if rel in _RELATION_KINDS and isinstance(url, str) and 0 < len(url) <= _URL_MAX:
            found.append((rel, url))
    return tuple(found)


def _predecessors(raw: object, host: str) -> tuple[tuple[str, ...], bool]:
    """The Predecessor numbers of a reply's relations (those whose url names a work item on `host`) and whether one
    relation's url did not. `_links` has already refused an absurd list."""
    found: dict[str, None] = {}
    bad = False
    for row in raw if isinstance(raw, list) else []:
        if isinstance(row, dict) and row.get("rel") == boards_sync.PREDECESSOR:
            number = boards_sync.relation_number(row.get("url"), host)
            if number is None:
                bad = True
            else:
                found.setdefault(number)
    return tuple(found), bad


@dataclass(frozen=True)
class Status:
    """What a start asks of one work item (spec section 5)."""

    closed: bool  # its state is in a Completed or Removed category
    tags: tuple[str, ...]  # Item.tags
    blocked_by: tuple[dict, ...]  # refs `{"number", "state", "repo"}` of its Predecessors
    deps_note: str  # "" or one of backlog.UNKNOWN_REASONS


def _item(number: str, reply: object, host: str = "") -> Item:
    """The `Item` of one work item reply; an odd reply is `AdoError("refused")`. `host` is the connection's host, which
    the Predecessor relations are read against."""
    data = _dict(reply)
    fields = _dict(data.get("fields"))
    kind = _clean(fields.get("System.WorkItemType"), _LINE_MAX)
    state = _clean(fields.get("System.State"), _LINE_MAX)
    if not kind or not state:
        raise AdoError("refused")
    links = _links(data.get("relations"))
    predecessors, bad = _predecessors(data.get("relations"), host)
    return Item(
        number,
        _rev(fields),
        _clean(fields.get("System.Title"), _TITLE_MAX),
        kind,
        state,
        _tags(fields.get("System.Tags")),
        links,
        predecessors,
        bad,
        _clean(fields.get("System.AreaPath"), _LINE_MAX),
    )


def _tag(label: object) -> str:
    tag = _clean(label, _LINE_MAX)
    if not tag or ";" in tag:
        raise ValueError("a tag is one non-empty name with no ';'")
    return tag


def _cut(text: str) -> str:
    if len(text) <= COMMENT_MAX:
        return text
    return _PARTIAL_TAIL.sub("", text[: COMMENT_MAX - len(_CUT)]) + _CUT


class AzureTracker(integrations.UnbuiltTracker):
    """Implements `tracker.Tracker` for Azure Boards. `open_issues` and `issue_status_facts` are the empty replies of
    `UnbuiltTracker` (no Boards caller reaches them: `read_cards` and `status` are the Boards reads), and a finding is
    filed as a work item by `file_finding`. Every `number` is the bare work item number."""

    name = "azure_boards"
    finding_format = "html"  # a finding's body file holds HTML (System.Description)
    ref_prefix = "AB#"

    def __init__(self, repo: Path, cfg: Config) -> None:
        self._repo = repo
        self._cfg = cfg
        self._conn: integrations.Connection | None = None

    # ------------------------------------------------------------------ the connection

    def _connection(self) -> integrations.Connection:
        if self._conn is None:
            conn = integrations_run.connection_for(self._repo, self._cfg)
            project = integrations_run.boards_project(self._repo, self._cfg)
            if conn is None or not project:
                raise AdoError("auth")
            self._conn = dataclasses.replace(conn, project=project)
        return self._conn

    def _call(
        self,
        method: str,
        path: Sequence[str],
        *,
        query: Mapping[str, str] | None = None,
        body: object | None = None,
        project: bool = True,
        patch: bool = False,
        api_version: str | None = None,
        limit: int = ado_http.REPLY_MAX,
    ) -> object:
        conn = self._connection()
        token = ado_auth.token(conn)  # a local of this call, never kept
        return ado_http.request(
            conn,
            token,
            method,
            path,
            query=query,
            body=body,
            project=project,
            patch=patch,
            api_version=api_version,
            limit=limit,
        )

    def _host(self) -> str:
        """The connection's host name, which a relation's url must carry (`dev.azure.com`, or a server's)."""
        return urlsplit(self._connection().origin).hostname or ""

    def _policy(self) -> AzureBoardsPolicy:
        policy = getattr(self._cfg, "azure_boards", None)
        if policy is None:
            from agentflow.config import AzureBoardsPolicy  # here: config imports integrations_run

            policy = AzureBoardsPolicy()
        return policy

    def web_url(self, number: str) -> str:
        """`<base_url>/<project>/_workitems/edit/<N>`, built from the connection and the checked number."""
        conn = self._connection()
        return f"{ado_http.base_url(conn)}{quote(conn.project or '', safe='')}/_workitems/edit/{_number(number)}"

    # ------------------------------------------------------------------ reading

    def _get(self, number: str) -> object:
        return self._call("GET", ["wit", "workitems", _number(number)], query={"$expand": "relations"})

    def read_item(self, number: str) -> Item:
        return _item(_number(number), self._get(number), self._host())

    def issue(self, repo: Path, number: str) -> dict:
        """The dict `intake` reads: `title`, `url`, `body`, `kind` and `labels` (always empty). Raises `AdoError`."""
        reply = self._get(number)
        item = _item(number, reply, self._host())
        fields = _dict(_dict(reply).get("fields"))
        head = [("Type", item.kind), ("State", item.state)]
        head.append(("Area", _clean(fields.get("System.AreaPath"), _LINE_MAX)))
        head.append(("Iteration", _clean(fields.get("System.IterationPath"), _LINE_MAX)))
        head.append(("Tags", _clean("; ".join(item.tags), _LINE_MAX)))
        lines = [f"{label}: {value}" for label, value in head if value]
        sections = []
        for heading, field in (
            ("Description", "System.Description"),
            ("Acceptance criteria", "Microsoft.VSTS.Common.AcceptanceCriteria"),
            ("Repro steps", "Microsoft.VSTS.TCM.ReproSteps"),
        ):
            text = ado_html.to_text(fields.get(field))
            if text:
                sections.append(f"## {heading}\n\n{text}")
        body = "\n".join(lines) + ("\n\n" + "\n\n".join(sections) if sections else "")
        return {"title": item.title, "url": self.web_url(number), "body": body, "kind": item.kind, "labels": []}

    # ------------------------------------------------------------------ writing

    def patch_item(self, number: str, rev: int, ops: Sequence[dict]) -> Item:
        """Send `ops` under a `test /rev` guard and return the item as Azure now reports it (its `links` are whatever
        the reply holds: read the item again when they matter). A failed test is `AdoError("conflict")`."""
        number = _number(number)
        if not isinstance(rev, int) or isinstance(rev, bool):
            raise ValueError("rev is an integer")
        body = [{"op": "test", "path": "/rev", "value": rev}, *ops]
        try:
            reply = self._call("PATCH", ["wit", "workitems", number], body=body, patch=True)
        except AdoError as exc:
            # Azure has answered a failed `test` with a 400 (and a TF code): a 400 is a conflict only when the item moved on
            if exc.kind == "refused" and exc.status == 400 and self._moved_on(number, rev):
                raise AdoError("conflict", 400) from None
            raise
        return _item(number, reply, self._host())

    def _moved_on(self, number: str, rev: int) -> bool:
        try:
            return self.read_item(number).rev != rev
        except AdoError:
            return False

    def tags_op(self, item: Item, *, add: str = "", remove: str = "") -> dict | None:
        """The `replace /fields/System.Tags` op that removes `remove` and adds `add`, or None when nothing changes.
        Tags compare NFC and case folded."""
        tags = list(item.tags)
        if remove:
            gone = _fold(remove)
            tags = [tag for tag in tags if _fold(tag) != gone]
        if add:
            new = _tag(add)
            if not any(_fold(tag) == _fold(new) for tag in tags):
                tags.append(new)
        if tags == list(item.tags):
            return None
        return {"op": "replace", "path": _TAGS, "value": "; ".join(tags)}

    def _edit_tags(self, number: str, *, add: str = "", remove: str = "") -> None:
        for attempt in range(2):
            item = self.read_item(number)
            op = self.tags_op(item, add=add, remove=remove)
            if op is None:
                return
            try:
                self.patch_item(number, item.rev, [op])
                return
            except AdoError as exc:
                if exc.kind != "conflict" or attempt:
                    raise

    def add_label(self, repo: Path, number: str, label: str) -> None:
        self._edit_tags(number, add=label)

    def remove_label(self, repo: Path, number: str, label: str) -> None:
        self._edit_tags(number, remove=label)

    def create_label(self, repo: Path, label: str, description: str | None = None) -> None:
        return None  # an Azure tag needs no creation

    # ------------------------------------------------------------------ the state move

    def _states(self, kind: str) -> list[tuple[str, str]]:
        conn = self._connection()
        key = (conn.origin, conn.org, conn.project or "", kind)
        if key not in _STATES:
            reply = _dict(self._call("GET", ["wit", "workitemtypes", kind, "states"]))
            rows = reply.get("value")
            if not isinstance(rows, list):
                raise AdoError("refused")
            states = []
            for row in rows[:200]:
                if isinstance(row, dict):
                    name, category = _clean(row.get("name"), _LINE_MAX), _clean(row.get("category"), _LINE_MAX)
                    if name and category:
                        states.append((name, category))
            _STATES[key] = states
        return _STATES[key]

    def move(self, item: Item) -> Move:
        """The state move a run's start makes (spec section 6): only an item of a non-epic type in a `Proposed`-category
        state moves, to `azure_boards.state_on_start` or else the type's first `InProgress` state."""
        policy = self._policy()
        kind = _fold(item.kind)
        if any(_fold(epic) == kind for epic in policy.epic_types):
            return NO_MOVE
        states = self._states(item.kind)
        current = _fold(item.state)
        if not any(_fold(name) == current and category == "Proposed" for name, category in states):
            return NO_MOVE
        if policy.state_on_start:
            wanted = _fold(policy.state_on_start)
            target = next((name for name, _ in states if _fold(name) == wanted), "")
            reason = "unknown_state"
        else:
            target = next((name for name, category in states if category == "InProgress"), "")
            reason = "no_in_progress_state"
        if not target:
            return Move((), "", "", reason)
        return Move(({"op": "add", "path": _STATE, "value": target},), item.state, target, "")

    # ------------------------------------------------------------------ the Backlog's reads (issue-161, slice A7)

    def _categories(self, kind: str) -> dict[str, str]:
        """`{folded state: category}` of a type; `AdoError` when its states cannot be read."""
        return {boards_sync.fold(name): category for name, category in self._states(kind)}

    def _closed(self, item: Item) -> bool:
        """The item's state is in a `Completed` or `Removed` category. A type whose states are not served is
        `AdoError("refused")`; a state its type does not list counts as open."""
        try:
            categories = self._categories(item.kind)
        except AdoError as exc:
            if exc.kind in _NOT_READABLE:
                raise AdoError("refused") from None
            raise
        return categories.get(boards_sync.fold(item.state)) in boards_sync.CLOSED_CATEGORIES

    def issue_state(self, repo: Path, number: str) -> dict:
        """`{"state": "CLOSED"|"OPEN"}` for `module_queue.issue_is_closed`; raises `AdoError`."""
        return {"state": "CLOSED" if self._closed(self.read_item(number)) else "OPEN"}

    def _linked(self, numbers: Sequence[str]) -> dict[str, str]:
        """`{number: "open"|"closed"}` for work items read in one `fields` batch. An item the token cannot read, or whose
        type's states cannot be read, is left out, and a failed batch leaves every one out: never raises `AdoError`."""
        if not numbers:
            return {}
        try:
            reply = self._call(
                "POST",
                ["wit", "workitemsbatch"],
                body={"ids": [int(n) for n in numbers], "fields": list(_LINKED_FIELDS), "errorPolicy": "Omit"},
                limit=SYNC_REPLY_MAX,
            )
        except AdoError:
            return {}
        rows = reply.get("value") if isinstance(reply, dict) else None
        asked = set(numbers)
        known: dict[str, dict[str, str] | None] = {}
        out: dict[str, str] = {}
        for row in rows[: boards_sync.REPLY_ITEMS_MAX] if isinstance(rows, list) else []:
            fields = row.get("fields") if isinstance(row, dict) else None
            ident = row.get("id") if isinstance(row, dict) else None
            if isinstance(ident, bool) or not isinstance(ident, int) or not isinstance(fields, dict):
                continue
            kind, state = fields.get("System.WorkItemType"), fields.get("System.State")
            if str(ident) not in asked or not isinstance(kind, str) or not isinstance(state, str):
                continue
            folded = boards_sync.fold(kind)
            if folded not in known:
                try:
                    known[folded] = self._categories(_clean(kind, _LINE_MAX))
                except AdoError:
                    known[folded] = None
            categories = known[folded]
            if categories is not None:
                closed = categories.get(boards_sync.fold(state)) in boards_sync.CLOSED_CATEGORIES
                out.setdefault(str(ident), "closed" if closed else "open")
        return out

    def status(self, number: str) -> Status:
        """What a start asks of the item: closed, its tags and its Predecessors' states. Raises `AdoError` for the item or
        its type's states; a Predecessor read that fails is `deps_note` `UNKNOWN_BAD`, never a raise."""
        item = self.read_item(number)
        closed = self._closed(item)
        read = item.predecessors[: boards_sync.REFS_MAX]
        states = self._linked(read)
        blocked_by = tuple({"number": n, "state": states[n], "repo": None} for n in read if n in states)
        if item.predecessor_bad or len(blocked_by) < len(read):
            note = boards_sync.UNKNOWN_BAD
        elif len(item.predecessors) > boards_sync.REFS_MAX:
            note = boards_sync.UNKNOWN_TRUNCATED
        else:
            note = ""
        return Status(closed, item.tags, blocked_by, note)

    def read_cards(self) -> tuple[list[dict], str, str]:
        """The Backlog's entries: one WIQL query, one batch of its first `ISSUES_MAX` ids and at most one batch of the
        linked items outside them. `(entries, cache_key, note)`; every claim is `None`. `ValueError` (a grammar's text, or
        an empty `sync_tag`) before any request; raises `AdoError`."""
        policy = self._policy()
        if policy.sync_tag == "":
            raise ValueError('set azure_boards.sync_tag to a tag, or "*", to choose what to import')
        project = self._connection().project or ""
        boards_sync.wiql(policy, project, ())  # the grammar of every value, before any request
        categories: dict[str, dict[str, str]] = {}
        closed: list[str] = []
        for kind in policy.types:
            try:
                states = self._states(kind)
            except AdoError as exc:
                if exc.kind in _NOT_READABLE:
                    continue
                raise
            categories[boards_sync.fold(kind)] = {boards_sync.fold(name): category for name, category in states}
            closed.extend(name for name, category in states if category in boards_sync.CLOSED_CATEGORIES)
        query = boards_sync.wiql(policy, project, closed)
        reply = _dict(
            self._call("POST", ["wit", "wiql"], body={"query": query}, query={"$top": str(boards_sync.WIQL_TOP)})
        )
        rows = reply.get("workItems")
        if not isinstance(rows, list):
            raise AdoError("refused")
        ids: dict[str, None] = {}
        for row in rows[: boards_sync.REPLY_ITEMS_MAX]:
            found = row.get("id") if isinstance(row, dict) else None
            if isinstance(found, int) and not isinstance(found, bool) and found > 0:
                try:
                    ids.setdefault(_number(str(found)))
                except AdoError:
                    continue
        wanted = list(ids)[: boards_sync.ISSUES_MAX]
        key = boards_sync.cache_key(policy)
        if not wanted:
            return [], key, ""
        batch = self._call(
            "POST",
            ["wit", "workitemsbatch"],
            body={"ids": [int(n) for n in wanted], "$expand": "Relations", "errorPolicy": "Omit"},
            limit=SYNC_REPLY_MAX,
        )
        host = self._host()
        outside = boards_sync.linked_outside(batch, wanted, host)[: boards_sync.PREDECESSORS_MAX]
        entries = boards_sync.entries(
            policy, self._cfg.issues, list(self._cfg.lanes), batch, wanted, categories, self._linked(outside), host,
            self.web_url,
        )
        note = ""
        if len(ids) > boards_sync.ISSUES_MAX:
            words = "" if policy.sync_tag == boards_sync.ALL_ITEMS else f" tagged {policy.sync_tag!r}"
            note = f"only the first {boards_sync.ISSUES_MAX} work items{words} are shown"
        return entries, key, note

    # ------------------------------------------------------------------ the claim's helpers

    def display_name(self) -> str:
        """The user's Azure display name, cleaned; `FALLBACK_NAME` when it is unreadable or holds `@` (never an email
        address). Never raises."""
        try:
            conn = self._connection()
            key = (conn.origin, conn.org)
            if key in _NAMES:
                return _NAMES[key]
            reply = self._call(
                "GET", ["connectionData"], project=False, api_version=ado_http.CONNECTION_DATA_API_VERSION
            )
            user = reply.get("authenticatedUser") if isinstance(reply, dict) else None
            raw = user.get("providerDisplayName") if isinstance(user, dict) else None
        except (integrations.HostError, ValueError, OSError):
            return FALLBACK_NAME
        name = _clean(raw, _NAME_MAX)
        if not name or "@" in str(raw):
            return FALLBACK_NAME
        _NAMES[key] = name
        return name

    def comments(self, number: str) -> list[dict]:
        """The newest `COMMENTS_TOP` comment objects, newest first."""
        reply = _dict(
            self._call(
                "GET",
                ["wit", "workItems", _number(number), "comments"],
                query={"$top": str(COMMENTS_TOP), "order": "desc"},
                api_version=ado_http.COMMENTS_API_VERSION,
            )
        )
        rows = reply.get("comments")
        if not isinstance(rows, list):
            raise AdoError("refused")
        return [row for row in rows[:COMMENTS_TOP] if isinstance(row, dict)]

    def post_comment(self, number: str, text: str) -> str:
        """Post `text` (HTML) as a comment and return its id."""
        reply = _dict(
            self._call(
                "POST",
                ["wit", "workItems", _number(number), "comments"],
                body={"text": text},
                api_version=ado_http.COMMENTS_API_VERSION,
            )
        )
        found = reply.get("id")
        if isinstance(found, bool) or not isinstance(found, (int, str)) or _COMMENT_ID.fullmatch(str(found)) is None:
            raise AdoError("refused")
        return str(found)

    def edit_comment(self, number: str, comment: str, text: str) -> None:
        if not isinstance(comment, str) or _COMMENT_ID.fullmatch(comment) is None:
            raise AdoError("refused")
        self._call(
            "PATCH",
            ["wit", "workItems", _number(number), "comments", comment],
            body={"text": text},
            api_version=ado_http.COMMENTS_API_VERSION,
        )

    def comment(self, repo: Path, number: str, body_file: Path) -> None:
        """One plain comment from a file: its text escaped, newlines as `<br>`, cut to `COMMENT_MAX`."""
        with open(body_file, encoding="utf-8", errors="replace") as handle:
            text = handle.read(COMMENT_MAX * 4)
        escaped = html.escape(text.replace("\r\n", "\n").replace("\r", "\n"), quote=True).replace("\n", "<br>")
        self.post_comment(number, _cut(escaped))

    # ------------------------------------------------------------------ the pull request

    def closing_line(self, number: str, epic: bool) -> str:
        """The line of a pull request's body that names the work item (on a GitHub forge); it calls nothing."""
        if self._policy().complete_on_merge and not epic:
            return f"Fixes AB#{number}"
        return f"AB#{number}"

    @staticmethod
    def _links_to(item: Item, url: str) -> bool:
        """The item has a relation to the pull request at `url`: a `Hyperlink` to that URL, or an `ArtifactLink` whose
        `vstfs:///Git/PullRequestId/` id ends in the PR's id."""
        pr = _PR_ID.search(url)
        ends = pr is not None and pr.end() == len(url)
        for rel, link in item.links:
            if rel == "Hyperlink" and link == url:
                return True
            if rel == "ArtifactLink" and pr is not None and ends:
                if re.fullmatch(rf"vstfs:///Git/PullRequestId/.+%2F{pr.group(1)}", link, re.IGNORECASE):
                    return True
        return False

    def link_pr(self, repo: Path, number: str, url: str) -> str:
        """Add one `Hyperlink` relation to the pull request unless the item already links it: `relation` or `present`.
        A conflict is re-read once. Besides `AdoError` it raises `ValueError` for a URL that is not one http(s) line."""
        if not isinstance(url, str) or _LINK_URL.fullmatch(url) is None:
            raise ValueError("a pull request URL is one http(s) URL")
        for attempt in range(2):
            item = self.read_item(number)
            if self._links_to(item, url):
                return "present"
            op = {"op": "add", "path": "/relations/-", "value": {"rel": "Hyperlink", "url": url}}
            try:
                self.patch_item(number, item.rev, [op])
                return "relation"
            except AdoError as exc:
                if exc.kind != "conflict" or attempt:
                    raise
        raise AdoError("conflict")  # unreachable: the second attempt always returns or raises


    # ------------------------------------------------------------------ findings

    def _relate(self, number: str, rev: int, rel: str, url: str) -> None:
        """Add one relation of type `rel` to `url` on item `number` at `rev`; a conflict re-reads the item once."""
        op = {"op": "add", "path": "/relations/-", "value": {"rel": rel, "url": url}}
        try:
            self.patch_item(number, rev, [op])
        except AdoError as exc:
            if exc.kind != "conflict":
                raise
            self.patch_item(number, self.read_item(number).rev, [op])

    def _link_finding(self, item: Item, url: str, epic: bool) -> tuple[FindingLink, str]:
        """Link the new `item` to its parent's `url`: a Related link for an epic, else its parent (a Related link when
        the type refuses that). A failure is `("failed", reason)`: the item itself exists."""
        try:
            if epic:
                self._relate(item.number, item.rev, RELATED, url)
                return "related", ""
            try:
                self._relate(item.number, item.rev, PARENT, url)
                return "parent", ""
            except AdoError as exc:
                if exc.kind not in ("refused", "conflict"):
                    raise
            self._relate(item.number, item.rev, RELATED, url)
            return "related", ""
        except (AdoError, ValueError) as exc:
            return "failed", str(exc)

    def file_finding(self, repo: Path, filing: Filing) -> Filed:
        """File one review finding as a work item of `azure_boards.finding_type`, in the parent's area path (else the
        pack's), carrying the pull request as a `Hyperlink` and linked to the item the run started from. A failed create
        raises (`AdoError`, or `ValueError` for a reply with no integer `id`); a failed link is `Filed.link == "failed"`."""
        policy = self._policy()
        parent: Item | None = None
        error = ""
        if filing.parent:
            try:
                parent = self.read_item(filing.parent)
            except (AdoError, ValueError) as exc:
                error = str(exc)
        area = ""
        if parent is not None and parent.area and boards_sync.path_problem(parent.area) is None:
            area = parent.area
        area = area or policy.area_path
        with open(filing.body_file, encoding="utf-8", errors="replace") as handle:
            text = handle.read(COMMENT_MAX * 4)
        fields = [("System.Title", _clean(filing.title, _TITLE_MAX - 1)), ("System.Description", _cut(text))]
        if filing.labels:
            fields.append(("System.Tags", "; ".join(_tag(label) for label in filing.labels)))
        if area:
            fields.append(("System.AreaPath", area))
        ops = [{"op": "add", "path": f"/fields/{name}", "value": value} for name, value in fields]
        if isinstance(filing.pr_url, str) and _LINK_URL.fullmatch(filing.pr_url) is not None:
            ops.append({"op": "add", "path": "/relations/-", "value": {"rel": "Hyperlink", "url": filing.pr_url}})
        reply = self._call("POST", ["wit", "workitems", "$" + policy.finding_type], body=ops, patch=True)
        made = reply.get("id") if isinstance(reply, dict) else None
        if not isinstance(made, int) or isinstance(made, bool):
            raise ValueError("the created work item has no integer id")
        number = _number(str(made))
        item = _item(number, reply, self._host())
        link: FindingLink = "none"
        if parent is not None:
            epic = boards_sync.fold(parent.kind) in {boards_sync.fold(kind) for kind in policy.epic_types}
            url = f"{ado_http.base_url(self._connection())}_apis/wit/workItems/{parent.number}"
            link, error = self._link_finding(item, url, epic)
        elif filing.parent:
            link = "failed"
        return Filed(made, self.web_url(number), link, error)


def for_config(repo: Path, cfg: Config) -> AzureTracker:
    """The Azure Boards tracker for `repo`. It reads nothing and calls nothing; see the module docstring."""
    return AzureTracker(Path(repo), cfg)


def sync(cfg: Config, repo: Path) -> tuple[list[dict], str, str]:
    """`(entries, cache key, note)` for the Backlog: `read_cards` and, with `backlog.claims` on, the claim of each entry
    carrying the in-progress tag, read from its newest progress comment. A comment that cannot be read is the unknown
    owner and counted in the note, never raised. Raises what `read_cards` raises (`AdoError`, `ValueError`)."""
    tracker = for_config(repo, cfg)
    entries, key, note = tracker.read_cards()
    notes = [note] if note else []
    if cfg.backlog.claims:
        failed = 0
        for entry in entries:
            if not entry["in_progress"]:
                continue
            try:
                found = claims_boards.newest_progress(tracker.comments(entry["number"]))
            except AdoError:
                failed += 1
                found = None
            claim = {"by": found.by, "run": found.run, "phase": found.phase, "updated": found.updated} if found else None
            entry["claim"] = boards_sync.cached_claim(claim)
        if failed:
            notes.append(f"the progress of {failed} taken work items could not be read")
    return entries, key, "; ".join(notes)
