"""What the Backlog needs to start an alert, and what `init` decides about alert sync (issue #276). Pure: it reads no
file, clock or host. `validate` names the settings below; `init` writes the `vuln` block and prints why sync is off."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from agentflow.integrations import GITLAB_KINDS

if TYPE_CHECKING:
    from agentflow.doctor import Check

SOURCE = "`vuln.source: dependabot`"
LANE = "`vuln` to `lanes`"
PROBE = "`vuln.probe: <gate>`, naming a gate under `gates` that runs your audit scanner"
ALERTS_ROW = "dependabot alerts"  # the doctor row whose `ok` says the alerts are readable
_GHE_ROWS = ("ghe connection", "ghe token", "ghe token valid")  # a failure here stops the alerts row from running

_TO_ADD = """  To turn alert sync on, add an audit gate and these settings to the pack:
    gates:
      audit:
        run: <your audit scanner's command>
        ok_exit: [0]
        found_exit: [1]
    vuln:
      source: dependabot
      probe: audit
      sync: true"""


def _vuln(data: dict) -> dict:
    found = data.get("vuln")
    return found if isinstance(found, dict) else {}


def vuln_block(probe: str | None, base: dict, *, sync: bool) -> dict[str, Any]:
    """The `vuln` block `init` writes for `probe`, the audit gate it found (None: none), over the starter's merged
    values `base`: the alert source when the starter has another, and `sync` only when there is a gate to prove a patch."""
    below = _vuln(base)
    block: dict[str, Any] = {"probe": probe} if probe else {}
    if not (probe or below.get("probe")):
        return block
    if below.get("source") != "dependabot":
        block["source"] = "dependabot"
    if sync:
        block["sync"] = True
    return block


def alert_sync(forge: str, checks: Sequence[Check]) -> bool:
    """Whether `init` turns `vuln.sync` on: on a GitHub Enterprise forge, when the doctor read the alerts there."""
    return forge == "github_enterprise" and any(c.name == ALERTS_ROW and c.status == "ok" for c in checks)


def init_note(forge: str, data: dict, base: dict, checks: Sequence[Check]) -> str | None:
    """Why the pack `data` (over `base`) leaves `vuln.sync` off, for `init` to print; None when there is nothing to
    say: sync is on, the forge is Azure Repos or GitLab (no vuln lane), or a github.com pack that already has an audit
    gate."""
    if forge in ("azure_repos", *GITLAB_KINDS) or _vuln(data).get("sync"):
        return None
    if not (_vuln(data).get("probe") or _vuln(base).get("probe")):
        return ("vuln.sync is off: no audit gate was found, and the vuln lane needs one to prove a patch worked.\n"
                + _TO_ADD)
    if forge != "github_enterprise":
        return None
    row = next((c for c in checks if c.name == ALERTS_ROW), None)
    row = row or next((c for c in checks if c.name in _GHE_ROWS and c.status == "fail"), None)
    reason = f" ({' '.join(row.detail.split())})" if row is not None else ""
    return (f"vuln.sync is off: Dependabot alerts could not be read on the GitHub Enterprise host{reason}. When "
            "`agentflow doctor` reads them, set `vuln.sync: true`.")
