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
