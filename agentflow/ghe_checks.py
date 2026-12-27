"""The rules behind the doctor's `ghe` rows (github-enterprise spec, C9).

Pure: it reads no file, clock, process or network and imports only the standard library. `doctor.py` runs `gh` and
hands the text it got back to these functions, which decide what it means.
"""

from __future__ import annotations

import re
from typing import Iterable, Sequence

SERVER_FLOOR = (3, 14)  # the oldest GitHub Enterprise Server release that is supported
WORKFLOWS_DIR = ".github/workflows/"
_VERSION = re.compile(r"\d+\.\d+(\.\d+)?")
_SCOPES_HEADER = "x-oauth-scopes"
TLS_DETAIL = "the host's TLS certificate is not trusted"
AUTH_DETAIL = "the host refused the token (expired, revoked or made for another host)"
_TOKEN_PAGE = "open_token_page"
_NO_PROGRAM = ("no such file", "cannot find the file")  # how the system says that `gh` is not installed


def connect_fix(name: str, detail: str, hostname: str, organization: str) -> tuple[str, str | None]:
    """`(fix, action)` for a failed `ghe` row as the Connect form words it (the doctor's own fix speaks of a saved
    connection): `name` and `detail` are the row's, `action` is what the form's button does, or None."""
    if name == "ghe token valid":
        if detail == AUTH_DETAIL:
            return f"Make a new token on {hostname} and paste it here.", _TOKEN_PAGE
        if detail == TLS_DETAIL:
            return ("Ask IT for the company's CA certificate and add it to the system trust store. agentflow never "
                    "skips this check."), None
        if any(text in detail.lower() for text in _NO_PROGRAM):
            return "Install the GitHub CLI (gh), then press Connect again.", None
        return "Check the name, your VPN and your proxy, then press Connect again.", None
    return {
        "ghe organization": (f"Check that the token's owner belongs to {organization}. If your company uses single "
                             "sign-on, authorize the token for it on the token page.", _TOKEN_PAGE),
        "ghe scopes": ("Add what is missing on the token page, then press Connect again. Your token is still in the "
                       "field.", _TOKEN_PAGE),
        "ghe git auth": ("The host accepted the token but git did not. Check that the token may read this repository, "
                         "or let your git credential manager sign in, under Advanced.", None),
    }[name]


def oauth_scopes(head: str) -> list[str] | None:
    """The scopes the `X-OAuth-Scopes:` header names, read case-insensitively from the text before the first blank
    line. None when the header is absent: a fine-grained token carries none."""
    for line in head.splitlines():
        if not line.strip():
            return None
        name, colon, value = line.partition(":")
        if colon and name.strip().lower() == _SCOPES_HEADER:
            return [scope for scope in (part.strip() for part in value.split(",")) if scope]
    return None


def missing_scopes(scopes: Sequence[str], needs_workflow: bool) -> list[str]:
    """The scopes a classic token lacks, in the order `repo`, then `workflow` (only when a repository has workflows)."""
    wanted = ["repo", "workflow"] if needs_workflow else ["repo"]
    return [scope for scope in wanted if scope not in scopes]


def version_below(installed: object, floor: tuple[int, int] = SERVER_FLOOR) -> bool | None:
    """Whether `installed` (`3.15.0`) is below `floor`; None when it is not a `major.minor[.patch]` string."""
    if not isinstance(installed, str) or _VERSION.fullmatch(installed) is None:
        return None
    major, minor = (int(part) for part in installed.split(".")[:2])
    return (major, minor) < floor


def refusal_kind(output: str) -> str:
    """Why `gh` was refused: `tls` (a certificate the machine does not trust), `auth` (a token the host refused),
    `not_found`, else `other`."""
    text = output.lower()
    if "x509" in text or "certificate" in text:
        return "tls"
    if "http 401" in text or "bad credentials" in text:
        return "auth"
    if "http 404" in text:
        return "not_found"
    return "other"


def has_workflows(paths: Iterable[str]) -> bool:
    """Whether any of `paths` (a tree's paths) is under `.github/workflows/`."""
    return any(path.startswith(WORKFLOWS_DIR) for path in paths)
