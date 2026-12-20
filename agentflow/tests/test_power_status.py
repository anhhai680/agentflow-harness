from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agentflow import power_status
from agentflow.power_rules import PowerStatus

UNKNOWN = PowerStatus("unknown", None)
REAL_READ_STATUS = power_status.read_status  # conftest stubs it for every other test


@pytest.fixture(autouse=True)
def _real_reader(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(power_status, "read_status", REAL_READ_STATUS)

AC_FULL = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%; charged; 0:00 remaining present: true"
AC_CHARGING = "Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t80%; charging; 0:40 remaining present: true"
ON_BATTERY = "Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t54%; discharging; 3:10 remaining"


@pytest.mark.parametrize("text, want", [
    (AC_FULL, ("ac", 100)),
    (AC_CHARGING, ("ac", 80)),
    (ON_BATTERY, ("battery", 54)),
    ("Now drawing from 'UPS Power'", ("unknown", None)),
    ("garbage", ("unknown", None)),
    ("", ("unknown", None)),
    ("x" * (1 << 20) + "Now drawing from 'AC Power'", ("unknown", None)),
    ("Now drawing from 'Battery Power'\n -InternalBattery-0\t150%; discharging", ("battery", 100)),
    ("Now drawing from 'Battery Power'\n -InternalBattery-0\tdischarging", ("battery", None)),
    ("Now drawing from 'AC Power'", ("ac", None)),
])
def test_parse_pmset(text, want):
    assert parse_tuple(power_status.parse_pmset(text)) == want


def parse_tuple(status: PowerStatus) -> tuple[str, int | None]:
    return status.source, status.percent


@pytest.fixture
def pmset(monkeypatch: pytest.MonkeyPatch):
    state: dict = {"which": "/usr/bin/pmset", "calls": []}
    monkeypatch.setattr(power_status.shutil, "which", lambda name: state["which"] if name == "pmset" else None)

    def run(argv, **kw):
        state["calls"].append((argv, kw))
        outcome = state.get("outcome")
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(power_status.subprocess, "run", run)
    return state


def test_darwin_without_pmset_is_unknown(pmset):
    pmset["which"] = None
    assert power_status.read_status("darwin") == UNKNOWN
    assert pmset["calls"] == []


def test_darwin_timeout_is_unknown(pmset):
    pmset["outcome"] = subprocess.TimeoutExpired("pmset", 5)
    assert power_status.read_status("darwin") == UNKNOWN


def test_darwin_failure_exit_is_unknown(pmset):
    pmset["outcome"] = subprocess.CompletedProcess(["pmset"], 1, stdout=ON_BATTERY.encode(), stderr=b"")
    assert power_status.read_status("darwin") == UNKNOWN


def test_darwin_runs_pmset_with_a_fixed_environment_and_no_shell(pmset):
    pmset["outcome"] = subprocess.CompletedProcess(
        ["pmset"], 0, stdout=b"Now drawing from 'Battery Power'\n -InternalBattery-0\t33%", stderr=b"")
    assert power_status.read_status("darwin") == PowerStatus("battery", 33)
    (argv, kw), = pmset["calls"]
    assert argv == ["/usr/bin/pmset", "-g", "batt"]
    assert kw["env"] == {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    assert kw["timeout"] == 5
    assert kw["stdin"] is subprocess.DEVNULL
    assert kw["stderr"] is subprocess.DEVNULL
    assert kw.get("shell", False) is False


def test_another_platform_runs_nothing(pmset):
    pmset["outcome"] = AssertionError("must not run")
    assert power_status.read_status("sunos5") == UNKNOWN
    assert pmset["calls"] == []


def test_linux_reads_the_supplies_with_no_argument(monkeypatch):
    seen: list[tuple] = []

    def fake(*args):
        seen.append(args)
        return [{"type": "Mains", "online": "1"}, {"type": "Battery", "status": "Charging", "capacity": "80"}]

    monkeypatch.setattr(power_status, "read_supplies", fake)
    assert power_status.read_status("linux") == PowerStatus("ac", 80)
    assert seen == [()]


def test_linux_read_failure_is_unknown(monkeypatch):
    def boom():
        raise OSError("no sysfs")

    monkeypatch.setattr(power_status, "read_supplies", boom)
    assert power_status.read_status("linux") == UNKNOWN


def supply(root: Path, name: str, **attrs: str) -> Path:
    directory = root / "class" / "power_supply" / name
    directory.mkdir(parents=True)
    for key, value in attrs.items():
        (directory / key).write_text(value + "\n")
    return directory


def status_at(root: Path) -> PowerStatus:
    return power_status.status_from_supplies(power_status.read_supplies(root))


def test_a_laptop_on_ac(tmp_path):
    supply(tmp_path, "AC", type="Mains", online="1")
    supply(tmp_path, "BAT0", type="Battery", status="Charging", capacity="80")
    assert status_at(tmp_path) == PowerStatus("ac", 80)


def test_a_laptop_on_battery(tmp_path):
    supply(tmp_path, "AC", type="Mains", online="0")
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", capacity="42")
    assert status_at(tmp_path) == PowerStatus("battery", 42)


def test_a_desktop_has_no_supply_dir(tmp_path):
    assert status_at(tmp_path) == UNKNOWN


def test_two_batteries_weigh_by_energy(tmp_path):
    supply(tmp_path, "AC", type="Mains", online="0")
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", energy_now="30", energy_full="50", capacity="60")
    supply(tmp_path, "BAT1", type="Battery", status="Discharging", energy_now="20", energy_full="50", capacity="40")
    assert status_at(tmp_path) == PowerStatus("battery", 50)


def test_two_batteries_weigh_by_charge_when_energy_is_absent(tmp_path):
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", charge_now="10", charge_full="100")
    supply(tmp_path, "BAT1", type="Battery", status="Discharging", charge_now="50", charge_full="100")
    assert status_at(tmp_path) == PowerStatus("battery", 30)


def test_two_batteries_with_only_capacity_use_the_rounded_mean(tmp_path):
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", capacity="40")
    supply(tmp_path, "BAT1", type="Battery", status="Discharging", capacity="61")
    assert status_at(tmp_path) == PowerStatus("battery", round(50.5))


def test_a_device_battery_on_a_desktop_is_ignored(tmp_path):
    supply(tmp_path, "hid-mouse", type="Battery", status="Discharging", scope="Device", capacity="40")
    assert status_at(tmp_path).source == "unknown"


@pytest.mark.parametrize("state", ["Not charging", "Unknown", "Full"])
def test_a_battery_that_is_not_discharging_with_ac_offline_is_unknown(tmp_path, state):
    supply(tmp_path, "AC", type="Mains", online="0")
    supply(tmp_path, "BAT0", type="Battery", status=state, capacity="70")
    assert status_at(tmp_path).source == "unknown"


def test_mains_online_wins_over_a_discharging_battery(tmp_path):
    supply(tmp_path, "AC", type="Mains", online="1")
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", capacity="70")
    assert status_at(tmp_path) == PowerStatus("ac", 70)


def test_a_zero_energy_full_falls_back(tmp_path):
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", energy_now="0", energy_full="0", capacity="70")
    assert status_at(tmp_path) == PowerStatus("battery", 70)
    other = tmp_path / "other"
    supply(other, "BAT0", type="Battery", status="Discharging", energy_now="0", energy_full="0")
    assert status_at(other) == PowerStatus("battery", None)


def test_one_discharging_and_one_not_charging_battery_is_battery(tmp_path):
    supply(tmp_path, "BAT0", type="Battery", status="Discharging", capacity="40")
    supply(tmp_path, "BAT1", type="Battery", status="Not charging", capacity="40")
    assert status_at(tmp_path).source == "battery"


def test_a_symlink_out_of_the_root_is_skipped(tmp_path):
    root = tmp_path / "sys"
    outside = tmp_path / "elsewhere" / "BAT9"
    outside.mkdir(parents=True)
    (outside / "type").write_text("Battery\n")
    supplies = root / "class" / "power_supply"
    supplies.mkdir(parents=True)
    (supplies / "BAT9").symlink_to(outside, target_is_directory=True)
    supply(root, "BAT0", type="Battery")
    assert power_status.read_supplies(root) == [{"type": "Battery"}]


def test_a_symlink_inside_the_root_is_kept(tmp_path):
    real = supply(tmp_path, "BAT0", type="Battery")
    (real.parent / "alias").symlink_to(real, target_is_directory=True)
    assert power_status.read_supplies(tmp_path) == [{"type": "Battery"}, {"type": "Battery"}]


def test_only_sixteen_entries_are_read_in_sorted_order(tmp_path):
    for index in range(17):
        supply(tmp_path, f"BAT{index:02d}", type="Battery", capacity=str(index))
    read = power_status.read_supplies(tmp_path)
    assert [entry["capacity"] for entry in read] == [str(i) for i in range(16)]


def test_a_file_is_capped_at_64_bytes(tmp_path):
    supply(tmp_path, "BAT0", capacity="7" * 200)
    assert power_status.read_supplies(tmp_path) == [{"capacity": "7" * 64}]


def test_an_unreadable_file_is_absent_and_other_names_are_ignored(tmp_path):
    directory = supply(tmp_path, "BAT0", type="Battery", model_name="secret")
    (directory / "status").mkdir()
    assert power_status.read_supplies(tmp_path) == [{"type": "Battery"}]


@pytest.mark.parametrize("args, want", [
    ((1, 0, 80), ("ac", 80)),
    ((0, 0, 33), ("battery", 33)),
    ((255, 0, 50), ("unknown", 50)),
    ((0, 0, 255), ("battery", None)),
    ((0, 128, 50), ("unknown", 50)),
    ((0, 0, 120), ("battery", 100)),
])
def test_status_from_windows(args, want):
    status = power_status.status_from_windows(*args)
    assert status.source == want[0]
    if want[0] != "unknown":
        assert status.percent == want[1]


def test_windows_reads_the_three_fields(monkeypatch):
    monkeypatch.setattr(power_status, "_get_system_power_status", lambda: (0, 0, 33))
    assert power_status.read_status("win32") == PowerStatus("battery", 33)


def test_windows_read_failure_is_unknown(monkeypatch):
    def boom():
        raise OSError("no kernel32")

    monkeypatch.setattr(power_status, "_get_system_power_status", boom)
    assert power_status.read_status("win32") == UNKNOWN
