"""The claim on an Azure Boards work item: its progress comment.

A run's claim on a work item is a tag plus one runner-owned comment that is posted at the claim and edited in place.
The comment's text is built here from checked values only (``progress_text``), and read back here from Azure's
untrusted reply (``parse_progress``, ``progress_of``, ``newest_progress``): the fixed last line
``agentflow-claim: v1 run=<id> phase=<phase>`` is the only part ever parsed. Nothing parsed is used as a path, an
argv element, a URL or a query. Everything down to ``position`` is pure: it reads no file, the clock or the network,
and none of it raises.

The actors below it (``take``, ``confirm``, ``release``, ``release_item``; the issue-160 spec, C3) call Azure Boards
through ``tracker_azure``. They import the Azure client inside their bodies, so loading this module loads no Azure
code and a run with Azure off never reaches them.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

from agentflow import ado_html, untrusted

if TYPE_CHECKING:
    from agentflow.config import Config
    from agentflow.tracker_azure import AzureTracker, Item, Move

TEXT_READ_MAX = 4096  # a comment's text is cut to this after ado_html.to_text, before it is parsed
UNKNOWN = "unknown"
# The name shown for one that holds `@`. Kept here, not imported from `tracker_azure`: that module loads the Azure
# client, and this one must load with Azure off (a test holds it equal to `tracker_azure.FALLBACK_NAME`).
FALLBACK_NAME = "agentflow user"

# The run-id grammar `dashboard.RUN_ID` uses, then an optional phase name. Matched against one line of the comment's
# plain text, never a longer span.
CLAIM_LINE = re.compile(
    r"^agentflow-claim: v1 run=(?P<run>[0-9]{8}-[0-9]{4}-[a-z0-9]+(?:-[a-z0-9]+)*)"
    r"(?: phase=(?P<phase>[a-z][a-z0-9_-]{0,39}))?$",
    re.ASCII,
)

_LINES_READ = 3  # only the last lines of a comment can be the fixed line
_NAME_MAX = 100
_URL_MAX = 2048
_COMMENT_ID = re.compile(r"[0-9]{1,10}")
_PR_ID = re.compile(r"/pullrequest/([0-9]{1,10})/?")
_URL = re.compile(r"https?://[^\s\x00-\x1f\x7f]{1,%d}" % _URL_MAX)
_COMMENTS_READ_MAX = 100  # items of a comments list looked at

_FINAL = {
    "failed": "stopped: failed",
    "cancelled": "cancelled",
    "archived": "stopped: archived",
    "interrupted": "stopped: the start failed",
    "start": "stopped: the start failed",
    "lost": "stopped: claim removed",
}
_FINAL_FALLBACK = "stopped"


@dataclass(frozen=True)
class Progress:
    """One progress comment as read back from Azure."""

    run: str  # matched by the run-id grammar
    phase: str  # the fixed line's phase=, else UNKNOWN
    by: str  # createdBy.displayName, cleaned, else UNKNOWN
    updated: str  # modifiedDate as "YYYY-MM-DD HH:MM UTC", else UNKNOWN
    comment: str  # the comment's id


def clean_name(text: object) -> str:
    """A display name as one printable line of at most 100 characters. `UNKNOWN` for a non-string or an empty name;
    `FALLBACK_NAME` for one that holds `@`, so no email address is ever shown."""
    if not isinstance(text, str):
        return UNKNOWN
    if "@" in text:
        return FALLBACK_NAME
    out: list[str] = []
    gap = False
    for char in unicodedata.normalize("NFC", text[: _NAME_MAX * 8 + 64]):
        if char.isspace():
            gap = bool(out)
        elif char.isprintable():
            if gap:
                out.append(" ")
                gap = False
            out.append(char)
    return "".join(out)[:_NAME_MAX].rstrip() or UNKNOWN


def parse_progress(text: object) -> tuple[str, str] | None:
    """`(run, phase)` from a comment's text, `phase` being "" when the fixed line has none; `None` when none of its last
    3 non-empty lines is the fixed line."""
    lines = [line for line in ado_html.to_text(text)[:TEXT_READ_MAX].split("\n") if line]
    for line in reversed(lines[-_LINES_READ:]):
        found = CLAIM_LINE.match(line)
        if found is not None:
            return found.group("run"), found.group("phase") or ""
    return None


def _utc(text: object) -> str:
    if not isinstance(text, str):
        return UNKNOWN
    try:
        when = untrusted.iso_datetime(text[:64].replace("Z", "+00:00"), 69)  # 64, and a `Z` grows by 5
        if when.tzinfo is None:  # Azure always names the zone; a bare time would be a guess
            return UNKNOWN
        return f"{when.astimezone(UTC):%Y-%m-%d %H:%M} UTC"
    except (ValueError, OverflowError):  # the conversion overflows at the ends of the calendar
        return UNKNOWN


def progress_of(comment: object) -> Progress | None:
    """One comment object of Azure's reply as a `Progress`; `None` for a deleted comment, a bad id or text that holds no
    fixed line."""
    if not isinstance(comment, dict) or comment.get("isDeleted") is True:
        return None
    ident = comment.get("id")
    if isinstance(ident, bool) or not isinstance(ident, (int, str)):
        return None
    ident = str(ident)
    if _COMMENT_ID.fullmatch(ident) is None:
        return None
    found = parse_progress(comment.get("text"))
    if found is None:
        return None
    author = comment.get("createdBy")
    by = clean_name(author.get("displayName") if isinstance(author, dict) else None)
    return Progress(found[0], found[1] or UNKNOWN, by, _utc(comment.get("modifiedDate")), ident)


def newest_progress(comments: object) -> Progress | None:
    """The first of a newest-first list of comments that is a progress comment."""
    if not isinstance(comments, list):
        return None
    for comment in comments[:_COMMENTS_READ_MAX]:
        found = progress_of(comment)
        if found is not None:
            return found
    return None


def _one_line(text: str) -> str:
    return " ".join(text.split())


def progress_text(
    *,
    by: str,
    run: str,
    phase: str,
    position: tuple[int, int] | None,
    when: datetime,
    pr: str | None,
    final: str | None,
) -> str:
    """The comment's text as sent: two lines joined by `<br>`, each `html.escape`d (quotes too), and no other markup.
    `final` replaces the phase part; the fixed last line keeps `phase=` when it fits the grammar."""
    if final:
        part = final
    else:
        part = f"phase {phase or UNKNOWN}" + (f" ({position[0]}/{position[1]})" if position else "")
    stamp = (when.astimezone(UTC) if when.tzinfo else when.replace(tzinfo=UTC)).strftime("%Y-%m-%d %H:%M")
    human = f"🤖 agentflow — {by} · run {run} · {part} · updated {stamp} UTC" + (f" · PR {pr}" if pr else "")
    fixed = f"agentflow-claim: v1 run={run}"
    if re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", phase or "", re.ASCII):
        fixed += f" phase={phase}"
    return "<br>".join(html.escape(_one_line(line), quote=True) for line in (human, fixed))


def pr_ref(url: object, forge_name: str) -> str | None:
    """How the progress comment names a PR: `!N` on Azure Repos, the URL on GitHub (a `#N` in an Azure comment would
    mention work item N). `None` for anything else."""
    if not isinstance(url, str) or len(url) > _URL_MAX + 16:
        return None
    if forge_name == "azure_repos":
        if _URL.fullmatch(url) is None:
            return None
        found = _PR_ID.search(url)
        return f"!{int(found.group(1))}" if found and found.end() == len(url) else None
    if forge_name == "github":
        return url if _URL.fullmatch(url) else None
    return None


def final_line(reason: str, pr: str | None) -> str:
    """The comment's final line for a `claim_released` reason (spec section 8)."""
    if not isinstance(reason, str):
        return _FINAL_FALLBACK
    if reason in _FINAL:
        return _FINAL[reason]
    if reason == "merged":
        return f"done: PR {pr} merged" if pr else "done: PR merged"
    if reason == "closed":
        return f"stopped: PR {pr} closed without merging" if pr else "stopped: PR closed without merging"
    if reason.startswith("released:"):
        return f"released by {clean_name(reason[len('released:'):])}"
    return _FINAL_FALLBACK


def position(cfg: Config, phase: str) -> tuple[int, int] | None:
    """The phase's 1-based place in the pack's `phases` and their count; `None` for a phase the pack does not hold."""
    names = list(cfg.phases)
    if not isinstance(phase, str) or phase not in names:
        return None
    return names.index(phase) + 1, len(names)


_UPDATED = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} UTC", re.ASCII)


def age_s(updated: object, now: datetime) -> float | None:
    """Seconds from a `Progress.updated` text (`YYYY-MM-DD HH:MM UTC`) to `now`; `None` for any other value (`UNKNOWN`,
    "", a non-string). A naive `now` is read as UTC."""
    if not isinstance(updated, str) or _UPDATED.fullmatch(updated) is None:
        return None
    try:
        then = datetime.strptime(updated, "%Y-%m-%d %H:%M UTC").replace(tzinfo=UTC)
    except ValueError:
        return None
    return (now if now.tzinfo is not None else now.replace(tzinfo=UTC)).timestamp() - then.timestamp()


def is_stale(updated: object, stale_h: int, now: datetime) -> bool:
    """The claim was last updated more than `stale_h` hours before `now`; `False` when its age is unknown."""
    age = age_s(updated, now)
    return age is not None and age > stale_h * 3600


def held_text(number: str, claim: Mapping[str, str]) -> str:
    """Why a tagged work item cannot be claimed, from its claim's `by`, `run`, `phase` and `updated`. The claim with no
    owner and no run is the unknown owner (no readable progress comment)."""
    if claim["by"] == UNKNOWN and claim["run"] == "":
        return (
            f"AB#{number} is taken by unknown owner (no agentflow progress comment); "
            f"agentflow backlog release --work-item {number} frees it"
        )
    return (
        f"AB#{number} is taken by {claim['by']}: run {claim['run']}, phase {claim['phase']}, updated {claim['updated']} "
        f"(agentflow backlog release --work-item {number} frees it)"
    )


# ------------------------------------------------------------------------------------------------ the actors


class BoardsClaimed(ValueError):
    """A start refused because the work item is held by someone else, or changed twice while it was claimed.
    `str(exc)` is one of the issue-160 spec's C8 "start refused" texts, built from cleaned values only."""


@dataclass(frozen=True)
class Taken:
    """A claim `take` made."""

    item: str  # the claim's item id (`Place.item`)
    work_item: str  # "N"
    rev: int  # the item's revision after the claim's patch
    comment: str  # the progress comment's id, "" when it could not be posted
    comment_error: str  # "" or why not (recorded as claim_sync_failed, action "comment")
    by: str
    tag: str
    phase: str
    status: str
    move: Move  # tracker_azure's record: work_item_moved when to_state, work_item_not_moved when reason


@dataclass(frozen=True)
class Confirmed:
    """What `confirm` found."""

    kind: str  # "ok" | "reposted" | "lost"
    why: str  # the claim_lost why when "lost", else ""
    comment: str  # the progress comment's id after the confirm, "" when none


def _tracker(cfg: Config, repo: Path) -> AzureTracker:
    from agentflow import tracker  # here: nothing of a run with Azure off reaches this function

    return cast("AzureTracker", tracker.for_repo(repo, cfg))


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _tagged(item: Item, tag: str) -> bool:
    """The item carries `tag` (NFC, case folded: Azure treats `Agentflow:In-Progress` as the same tag)."""
    wanted = _fold(tag)
    return any(_fold(name) == wanted for name in item.tags)


def _shown(number: object) -> str:
    """A work item number as a message shows it: digits only, so nothing odd is ever echoed."""
    return number if isinstance(number, str) and number.isascii() and number.isdecimal() and len(number) <= 10 else "?"


def _now() -> datetime:
    return datetime.now(UTC)


def _refusal(cfg: Config, repo: Path, number: str, exc: Exception) -> ValueError:
    """C8's start refusal for an Azure failure while reading or claiming the item."""
    from agentflow import ado_http, integrations_run

    kind = exc.kind if isinstance(exc, ado_http.AdoError) else "network"
    if kind in ("auth", "policy"):
        return ValueError(ado_http.MESSAGES[kind])
    if kind == "not_found":
        project = integrations_run.boards_project(repo, cfg)
        return ValueError(f"work item AB#{_shown(number)} was not found in {project}")
    return ValueError(
        f"could not reach Azure Boards to claim AB#{_shown(number)}: {kind}; "
        "start again when it is reachable, or set backlog.claims: false"
    )


def _held_text(tr: AzureTracker, number: str) -> str:
    """Why a tagged item cannot be claimed: its progress comment's holder, or `unknown owner`."""
    found = newest_progress(tr.comments(number))
    if found is None:
        return held_text(number, {"by": UNKNOWN, "run": "", "phase": UNKNOWN, "updated": ""})
    return held_text(number, {"by": found.by, "run": found.run, "phase": found.phase, "updated": found.updated})


def take(cfg: Config, repo: Path, number: str, *, item_id: str, run: str, phase: str, status: str) -> Taken:
    """Claim the work item for run `run`: one patch under a `test /rev` guard that adds the in-progress tag (and makes
    the state move when it applies), then the progress comment (spec section 3). Raises `BoardsClaimed` for a held item
    or one that changed twice, and `ValueError` (C8's texts) for an Azure failure; nothing is left behind by either."""
    from agentflow import ado_http

    tr = _tracker(cfg, repo)
    tag = cfg.azure_boards.in_progress_tag
    try:
        item = tr.read_item(number)
        for attempt in range(2):
            if _tagged(item, tag):
                raise BoardsClaimed(_held_text(tr, number))
            move = tr.move(item)
            ops = [tr.tags_op(item, add=tag), *move.ops]
            try:
                patched = tr.patch_item(number, item.rev, ops)
                break
            except ado_http.AdoError as exc:
                if exc.kind != "conflict":
                    raise
                if attempt:
                    raise BoardsClaimed(f"AB#{number} changed while agentflow claimed it; start again") from None
                item = tr.read_item(number)
    except (ado_http.AdoError, OSError) as exc:
        raise _refusal(cfg, repo, number, exc) from None
    by = tr.display_name()
    comment, error = "", ""
    try:
        text = progress_text(
            by=by, run=run, phase=phase, position=position(cfg, phase), when=_now(), pr=None, final=None
        )
        comment = tr.post_comment(number, text)
    except ado_http.AdoError as exc:
        error = exc.message  # the claim stands; the next confirm posts the comment
    except OSError:
        error = ado_http.MESSAGES["network"]
    return Taken(item_id, number, patched.rev, comment, error, by, tag, phase, status, move)


def _recorded_gone(rows: list[dict], comment: str) -> bool:
    """The comment `comment` is in the newest comments and is deleted."""
    return any(str(row.get("id")) == comment and row.get("isDeleted") is True for row in rows)


def _edit(
    tr: AzureTracker, cfg: Config, number: str, comment: str, *, run: str, phase: str, pr: str | None, final: str | None
) -> None:
    text = progress_text(
        by=tr.display_name(), run=run, phase=phase, position=position(cfg, phase), when=_now(), pr=pr, final=final
    )
    tr.edit_comment(number, comment, text)


def confirm(
    cfg: Config, repo: Path, row: dict, *, run: str, phase: str, status: str, pr: str | None
) -> Confirmed:
    """The heartbeat at a phase or status change (spec section 4). In order: the item is gone, the tag is gone, the
    newest progress comment names another run (each `lost`; the comment edit that says so is best effort), then the
    recorded comment is edited in place (`ok`) or, when it is deleted or gone, one is posted (`reposted`). Any other
    `AdoError`, or `OSError`, is raised for the caller to record as `claim_sync_failed`."""
    from agentflow import ado_http

    tr = _tracker(cfg, repo)
    number = row["work_item"]
    recorded = row.get("comment") or ""
    tag = row.get("tag") or cfg.azure_boards.in_progress_tag
    try:
        item = tr.read_item(number)
    except ado_http.AdoError as exc:
        if exc.kind == "not_found":
            return Confirmed("lost", f"AB#{number} no longer exists", recorded)
        raise
    if not _tagged(item, tag):
        if recorded:
            try:
                _edit(tr, cfg, number, recorded, run=run, phase=phase, pr=pr, final=final_line("lost", None))
            except (ado_http.AdoError, OSError):
                pass  # best effort: the claim is lost either way
        return Confirmed("lost", f"the in-progress tag was removed from AB#{number}", recorded)
    rows = tr.comments(number)
    newest = newest_progress(rows)
    if newest is not None and newest.run != run:
        return Confirmed("lost", f"AB#{number} is claimed by run {newest.run}", recorded)
    if recorded and not _recorded_gone(rows, recorded):
        try:
            _edit(tr, cfg, number, recorded, run=run, phase=phase, pr=pr, final=None)
            return Confirmed("ok", "", recorded)
        except ado_http.AdoError as exc:
            if exc.kind != "not_found":
                raise
    text = progress_text(
        by=tr.display_name(), run=run, phase=phase, position=position(cfg, phase), when=_now(), pr=pr, final=None
    )
    return Confirmed("reposted", "", tr.post_comment(number, text))


def _comment_why(number: str, exc: Exception) -> str:
    from agentflow import ado_http

    kind = exc.kind if isinstance(exc, ado_http.AdoError) else "network"
    return f"could not edit the progress comment on AB#{number}: {kind}"


def _finish(tr: AzureTracker, number: str, found: Progress, final: str) -> str:
    """Rewrite the progress comment `found` with its final line, keeping its fixed line and its author's name. Returns
    "" or why the edit failed; never raises."""
    from agentflow import ado_http

    phase = "" if found.phase == UNKNOWN else found.phase
    try:
        text = progress_text(
            by=found.by, run=found.run, phase=phase, position=None, when=_now(), pr=None, final=final
        )
        tr.edit_comment(number, found.comment, text)
    except (ado_http.AdoError, OSError) as exc:
        return _comment_why(number, exc)
    return ""


def release(cfg: Config, repo: Path, row: dict, *, final: str) -> str:
    """Free the claim of `row` (spec section 8): remove the tag the claim recorded (one conflict is read again), then
    rewrite the recorded progress comment to `final`. Raises `AdoError` or `OSError` when the tag cannot be removed (the
    caller records `claim_release_failed` and tries again later); returns "" or why only the comment edit failed. An
    item that no longer carries the tag, or no longer exists, has nothing to remove."""
    from agentflow import ado_http

    tr = _tracker(cfg, repo)
    number = row["work_item"]
    tag = row.get("tag") or cfg.azure_boards.in_progress_tag
    try:
        tr.remove_label(repo, number, tag)
    except ado_http.AdoError as exc:
        if exc.kind == "not_found":
            return ""
        raise
    recorded = row.get("comment") or ""
    if not recorded:
        return ""
    try:
        rows = tr.comments(number)
    except (ado_http.AdoError, OSError) as exc:
        return _comment_why(number, exc)
    found = next((one for one in (progress_of(entry) for entry in rows) if one and one.comment == recorded), None)
    return _finish(tr, number, found, final) if found is not None else ""


def release_item(cfg: Config, repo: Path, number: str) -> list[str]:
    """`agentflow backlog release --work-item N` (spec section 10): free whoever's claim the item carries and say whose
    it was. Raises `AdoError` for an item that cannot be read or untagged; the comment's edit failing only adds a line."""
    tr = _tracker(cfg, repo)
    tag = cfg.azure_boards.in_progress_tag
    item = tr.read_item(number)
    number = item.number
    if not _tagged(item, tag):
        return [f"no claim on AB#{number}"]
    found = newest_progress(tr.comments(number))
    tr.remove_label(repo, number, tag)
    if found is None:
        return [f"AB#{number}: released a claim with no agentflow progress comment"]
    lines = [f"AB#{number}: released the claim of {found.by} (run {found.run}, {found.phase}, updated {found.updated})"]
    why = _finish(tr, number, found, final_line(f"released:{tr.display_name()}", None))
    if why:
        lines.append(f"AB#{number}: {why}")
    return lines
