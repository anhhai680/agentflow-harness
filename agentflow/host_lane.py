"""The `host_disabled` hold (issue-156, slice A2): a run whose host's switch went off waits instead of calling it.

`HostLane` is a mixin of `Executor`, like `GovernorLane`, whose poll and pause/cancel check it reuses.

`hold_for_hosts` asks the user file's switches (`integrations_run.switches`, read fresh each poll) about the hosts the
run's recorded pair needs (`config_trust.run_hosts`: a run from before A2 needs GitHub only). While one is off it emits
`run_held` (reason `host_disabled`, the first off host in `integrations.HOSTS` order) and polls every `governor.POLL_S`;
when every needed switch is on again (and, for GitHub Enterprise and GitLab, a connection matches the repository: while
none does, the hold carries `cause: "no_connection"`), or a pause or cancel ends the wait, it emits `run_hold_ended`. It
sits before a step's run cap slot (`lanes._loop`), before a `_dispatch`ed agent, gate, `finish` or `ci` step and before
a new run's triage, so a held run takes no slot. It fails open like the governor: a user file that cannot be read never
holds a run, and nothing here raises.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentflow import config_trust, integrations, integrations_run
from agentflow.hitl import notify_run
from agentflow.integrations import (
    GHE,
    GITLAB_KINDS,
    HOSTS,
    NO_GHE_CONNECTION_LINE,
    NO_GITLAB_CONNECTION_LINE,
    PARKED_LINE,
)

HOST_HOLD = "host_disabled"  # the `run_held` reason
NO_CONNECTION_CAUSE = "no_connection"  # the `run_held` cause of a GitHub Enterprise or GitLab run with no connection


class HostLane:
    run: Any  # the `Executor`'s run and config; `_governor_sleep` is `GovernorLane`'s
    cfg: Any

    if TYPE_CHECKING:  # never defined at runtime: it would shadow `GovernorLane`'s in the `Executor`'s MRO

        def _governor_sleep(self) -> bool: ...

    def hold_for_hosts(self, phase: str) -> bool:
        """Hold the run while a host its pair needs is switched off. True to go on; False only when the run was
        paused or cancelled while held. Never raises, and never leaves a `run_held` without its `run_hold_ended`."""
        run = self.run
        key = f"{phase}/host"
        held = False
        try:
            wanted = integrations.needs(config_trust.run_hosts(run))
            gitlab = next((kind for kind in GITLAB_KINDS if kind in wanted), None)
            while True:
                switches = integrations_run.switches()  # a LayerError here fails open, below
                off = next((host for host in HOSTS if host in wanted and not getattr(switches, host)), None)
                extra: dict[str, str] = {}
                line = ""
                if off is not None:
                    line = PARKED_LINE[off]
                elif GHE in wanted and integrations_run.ghe_connection_for(Path(run.repo), self.cfg) is None:
                    off, line, extra = GHE, NO_GHE_CONNECTION_LINE, {"cause": NO_CONNECTION_CAUSE}
                elif gitlab and integrations_run.gitlab_connection_for(Path(run.repo), self.cfg) is None:
                    off, line, extra = gitlab, NO_GITLAB_CONNECTION_LINE[gitlab], {"cause": NO_CONNECTION_CAUSE}
                else:
                    return True
                if not held:  # the first `run_held` stands for the whole wait, whatever later changes its cause
                    run.emit("run_held", key=key, reason=HOST_HOLD, host=off, **extra,
                             until=datetime.now(UTC).isoformat(timespec="seconds"))
                    held = True
                    notify_run(self.cfg, run, f"{key} is held: {line}; it carries on by itself.")
                if not self._governor_sleep():  # one `governor.POLL_S`; False once a human paused or ended the run
                    return False
        except Exception:  # the hold fails open: never a runner_error
            return True
        finally:
            if held:
                try:
                    run.emit("run_hold_ended", key=key)
                except Exception:
                    pass
