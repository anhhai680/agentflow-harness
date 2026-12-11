"""The claim on an Azure Boards work item: its progress comment.

This part is pure. A run's claim on a work item is a tag plus one runner-owned comment that is posted at the claim
and edited in place. The comment's text is built here from checked values only (``progress_text``), and read back
here from Azure's untrusted reply (``parse_progress``, ``progress_of``, ``newest_progress``): the fixed last line
``agentflow-claim: v1 run=<id> phase=<phase>`` is the only part ever parsed. Nothing parsed is used as a path, an
argv element, a URL or a query. No function here reads a file, the clock or the network, and none raises.
"""

from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from agentflow import ado_html

if TYPE_CHECKING:
    from agentflow.config import Config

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
        when = datetime.fromisoformat(text[:64].replace("Z", "+00:00"))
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
