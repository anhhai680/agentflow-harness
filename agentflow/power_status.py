"""Read the machine's power source and battery level, best effort: the OS seam of the keep-awake policy.

- macOS: `pmset -g batt`, one child with an absolute path, no shell, a fixed environment, a timeout, and only the first
  4 KiB of its output parsed;
- Linux: `/sys/class/power_supply/*`, no process: at most 16 entries, only the files in `SYSFS_ATTRS`, 64 bytes each,
  every entry resolving under `/sys`;
- Windows: `GetSystemPowerStatus` through `ctypes`;
- anything else: unknown.

Every function here never raises; whatever fails is `PowerStatus("unknown", None)`, which `power_rules.should_hold`
treats as "hold", as before this module existed. The parsers are pure, so tests feed them fixtures."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from agentflow.power_rules import PowerStatus, Source

SYSFS_ATTRS = ("type", "online", "status", "scope", "capacity",
               "energy_now", "energy_full", "charge_now", "charge_full")
MAX_SUPPLIES = 16
MAX_ATTR_BYTES = 64
PMSET_CHARS = 4096
PMSET_TIMEOUT_S = 5
PMSET_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
UNKNOWN = PowerStatus("unknown", None)
_DRAWING = re.compile(r"Now drawing from '([^']*)'")
_LEVEL = re.compile(r"(\d{1,3})%")
_NO_SYSTEM_BATTERY = 128  # BatteryFlag bit: the machine has no system battery


def _clamp(value: int) -> int:
    return max(0, min(100, value))


def parse_pmset(text: str) -> PowerStatus:
    """The status in the first 4,096 characters of `pmset -g batt` output."""
    text = text[:PMSET_CHARS]
    drawing = _DRAWING.search(text)
    named = drawing.group(1) if drawing else ""
    source: Source = "ac" if named == "AC Power" else "battery" if named == "Battery Power" else "unknown"
    percent: int | None = None
    for line in text.splitlines():
        if "InternalBattery" in line:
            level = _LEVEL.search(line)
            percent = _clamp(int(level.group(1))) if level else None
            break
    return PowerStatus(source, percent)


def _read_pmset() -> PowerStatus:
    pmset = shutil.which("pmset")
    if not pmset:
        return UNKNOWN
    done = subprocess.run([pmset, "-g", "batt"], env=dict(PMSET_ENV), timeout=PMSET_TIMEOUT_S, check=False,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if done.returncode != 0:
        return UNKNOWN
    return parse_pmset(done.stdout.decode("utf-8", errors="replace"))


def read_supplies(sys_root: Path = Path("/sys")) -> list[dict[str, str]]:
    """One dict per power supply under `sys_root/class/power_supply` (at most 16, sorted by name), holding the
    `SYSFS_ATTRS` files that exist and are readable (64 bytes each). An entry that resolves outside `sys_root` is
    skipped."""
    base = Path(sys_root) / "class" / "power_supply"
    real_root = os.path.realpath(sys_root)
    try:
        names = sorted(os.listdir(base))[:MAX_SUPPLIES]
    except OSError:
        return []
    supplies: list[dict[str, str]] = []
    for name in names:
        entry = base / name
        real = os.path.realpath(entry)
        if real != real_root and not real.startswith(real_root.rstrip(os.sep) + os.sep):
            continue
        attrs: dict[str, str] = {}
        for attr in SYSFS_ATTRS:
            try:
                with open(entry / attr, "rb") as handle:
                    raw = handle.read(MAX_ATTR_BYTES)
            except OSError:
                continue
            attrs[attr] = raw.decode("utf-8", errors="replace").strip()
        supplies.append(attrs)
    return supplies


def _whole(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _level(batteries: Sequence[Mapping[str, str]]) -> int | None:
    """The batteries' level: energy (else charge) summed over all, else the mean of their capacities, else None."""
    if not batteries:
        return None
    for unit in ("energy", "charge"):
        now = [_whole(b.get(f"{unit}_now")) for b in batteries]
        full = [_whole(b.get(f"{unit}_full")) for b in batteries]
        have_now = [n for n in now if n is not None]
        have_full = [f for f in full if f is not None]
        if len(have_now) == len(batteries) == len(have_full) and sum(have_full) > 0:
            return _clamp(round(100 * sum(have_now) / sum(have_full)))
    capacities = [c for c in (_whole(b.get("capacity")) for b in batteries) if c is not None and 0 <= c <= 100]
    return _clamp(round(sum(capacities) / len(capacities))) if capacities else None


def status_from_supplies(supplies: Sequence[Mapping[str, str]]) -> PowerStatus:
    """The status the supplies of `read_supplies` say. A `Device`-scope supply (a mouse's battery) is ignored; mains
    online is `ac`; else a discharging system battery is `battery`; anything else is `unknown`."""
    system = [s for s in supplies if s.get("scope") != "Device"]
    batteries = [s for s in system if s.get("type") == "Battery"]
    source: Source = "unknown"
    if any(s.get("type") in ("Mains", "USB") and s.get("online") == "1" for s in system):
        source = "ac"
    elif any(b.get("status") == "Discharging" for b in batteries):
        source = "battery"
    return PowerStatus(source, _level(batteries))


def status_from_windows(ac_line_status: int, battery_flag: int, battery_life_percent: int) -> PowerStatus:
    """The status `GetSystemPowerStatus` says: line 1 is `ac`, 0 `battery`, 255 `unknown`; 255 percent is no level;
    a flag with bit 128 (no system battery) is `unknown`."""
    if battery_flag & _NO_SYSTEM_BATTERY:
        return UNKNOWN
    source: Source = "ac" if ac_line_status == 1 else "battery" if ac_line_status == 0 else "unknown"
    percent = None if battery_life_percent == 255 else _clamp(battery_life_percent)
    return PowerStatus(source, percent)


def _get_system_power_status() -> tuple[int, int, int]:
    """kernel32's `GetSystemPowerStatus`: `(ACLineStatus, BatteryFlag, BatteryLifePercent)`. Raises off Windows."""
    import ctypes

    class SystemPowerStatus(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_uint32), ("BatteryFullLifeTime", ctypes.c_uint32)]

    status = SystemPowerStatus()
    if not ctypes.WinDLL("kernel32", use_last_error=True).GetSystemPowerStatus(ctypes.byref(status)):
        raise OSError("GetSystemPowerStatus failed")
    return status.ACLineStatus, status.BatteryFlag, status.BatteryLifePercent


def read_status(platform: str | None = None) -> PowerStatus:
    """The power source and level now. `platform` is `sys.platform` when None. Never raises."""
    platform = sys.platform if platform is None else platform
    try:
        if platform == "darwin":
            return _read_pmset()
        if platform.startswith("linux"):
            return status_from_supplies(read_supplies())
        if platform == "win32":
            return status_from_windows(*_get_system_power_status())
    except Exception:  # a failed read is "unknown", never a failed run
        return UNKNOWN
    return UNKNOWN
