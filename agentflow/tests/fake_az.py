"""The helper for tests of `token: az_cli` (issue-163, slice A9): it puts the fake `az` (`tests/bin/az`) first on `PATH`,
scripts it through `AZURE_CONFIG_DIR` and freezes the clock `ado_auth` reads, so a token's expiry is exact.

`install(monkeypatch, folder)` returns a `FakeAz`. `FakeAz.script(...)` rewrites what `az` plays, `calls()` reads what it
was asked (argv and environment names, never values) and `at(t)` moves the frozen clock.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from fake_ado import AZ_SENTINEL

from agentflow import ado_auth

BIN = Path(__file__).parent / "bin"


class FakeAz:
    def __init__(self, folder: Path, now: float) -> None:
        self.folder = folder
        self.now = now

    def script(self, token: list[dict], show_exit: int = 0, show_sleep: float = 0) -> None:
        """What `az` plays from now on: one entry of `token` per `get-access-token` (the last repeats)."""
        self.folder.mkdir(parents=True, exist_ok=True)
        show = {"exit": show_exit, "sleep": show_sleep}
        (self.folder / "fake-az.json").write_text(json.dumps({"show": show, "token": token}))
        (self.folder / "fake-az.cursor").unlink(missing_ok=True)

    def calls(self) -> list[dict]:
        log = self.folder / "fake-az-calls.jsonl"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def at(self, t: float) -> None:
        """Move the frozen clock."""
        self.now = t


def install(monkeypatch, folder: Path, *, now: float = 1_900_000_000.0) -> FakeAz:
    fake = FakeAz(folder, now)
    monkeypatch.setenv("PATH", os.pathsep.join([str(BIN), os.environ.get("PATH", "")]))
    monkeypatch.setenv("AZURE_CONFIG_DIR", str(folder))
    monkeypatch.setattr(ado_auth, "_KEPT", {})
    monkeypatch.setattr(ado_auth, "_KNOWN", {})
    monkeypatch.setattr(ado_auth, "_now", lambda: fake.now)
    reply = {"accessToken": AZ_SENTINEL, "tokenType": "Bearer", "expires_on": int(now) + 3600}
    fake.script([{"reply": reply}])
    return fake
