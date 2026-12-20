"""The dashboard's battery slowdown (power P2-C2): while the machine runs on battery, the dashboard's polling and
refresh intervals double. `BatteryFlag` is the one answer, `watch` is the one thread that keeps it current (once a
minute, started by `dashboard._bring_up` only), and `scaled` is what a wait or `/api/info` asks. It needs no setting
and does not read `AGENTFLOW_NO_KEEPAWAKE`: it holds no assertion, it only slows the dashboard down. Never raises."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Protocol

from agentflow import power_status
from agentflow.power_rules import PowerStatus

BATTERY_POLL_S = 60.0  # how often `watch` reads the power source
BATTERY_FACTOR = 2.0  # what an interval is multiplied by while on battery

__all__ = ["BATTERY_FACTOR", "BATTERY_POLL_S", "BatteryFlag", "run", "watch"]


class BatteryFlag:
    """Whether the last read found the machine on battery. It reads nothing until `check`, and starts as "not"."""

    def __init__(self, status: Callable[[], PowerStatus] | None = None) -> None:
        self._status = status
        self._on_battery = False  # one assignment, read by other threads: needs no lock

    @property
    def on_battery(self) -> bool:
        return self._on_battery

    def check(self) -> bool:
        """One read. An unknown source and a reader that raises both count as not on battery."""
        try:
            read = self._status if self._status is not None else power_status.read_status
            self._on_battery = read().source == "battery"
        except Exception:  # a failed read must never cost the watcher its thread: assume the wall
            self._on_battery = False
        return self._on_battery

    def scaled(self, seconds: float) -> float:
        """`seconds`, doubled while on battery."""
        return seconds * BATTERY_FACTOR if self._on_battery else seconds


class _Watched(Protocol):
    battery: BatteryFlag
    stopping: threading.Event


def watch(flag: BatteryFlag, stopping: threading.Event, every: float = BATTERY_POLL_S) -> None:
    """Read at once, then once per `every`, until `stopping` is set."""
    flag.check()
    while not stopping.wait(every):
        flag.check()


def run(server: _Watched) -> None:
    """`watch` for a dashboard server's `battery` and `stopping`: the loop target `_bring_up` starts, like the others."""
    watch(server.battery, server.stopping)
