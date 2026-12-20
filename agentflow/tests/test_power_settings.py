from __future__ import annotations

import threading
from pathlib import Path

import pytest

from agentflow import layers, power_settings
from agentflow.power_rules import DEFAULT_POLICY, PowerPolicy


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(power_settings, "_cache", None)
    monkeypatch.setattr(power_settings, "_defaults", None)


@pytest.fixture
def user_file(tmp_path: Path) -> Path:
    return tmp_path / "agentflow" / "config.yaml"


@pytest.fixture
def write(user_file: Path):
    def put(text: str) -> None:
        user_file.parent.mkdir(parents=True, exist_ok=True)
        user_file.write_text(text, encoding="utf-8")

    return put


@pytest.fixture
def parses(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    real = layers.parse_config
    monkeypatch.setattr(power_settings, "_defaults", power_settings._read_defaults())  # not counted: the user file is

    def counting(text):
        seen.append(text)
        return real(text)

    monkeypatch.setattr(layers, "parse_config", counting)
    return seen


def test_no_file_is_the_default_and_silent(capsys):
    assert power_settings.current() == DEFAULT_POLICY
    assert capsys.readouterr().err == ""


def test_no_user_config_dir_is_the_default_and_silent(monkeypatch, capsys):
    def boom():
        raise RuntimeError("no home")

    monkeypatch.setattr(layers, "user_config_path", boom)
    assert power_settings.current() == DEFAULT_POLICY
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("text", ["", "workspace:\n  depth: 2\n"])
def test_an_empty_file_or_one_without_power_is_the_default_and_silent(write, capsys, text):
    write(text)
    assert power_settings.current() == DEFAULT_POLICY
    assert capsys.readouterr().err == ""


def test_both_keys_are_read(write):
    write("power:\n  keep_awake_on_battery: true\n  battery_floor_pct: 25\n")
    assert power_settings.current() == PowerPolicy(True, 25)


def test_a_missing_floor_is_the_default_floor(write):
    write("power:\n  keep_awake_on_battery: true\n")
    assert power_settings.current() == PowerPolicy(True, 10)


@pytest.mark.parametrize("text, reason", [
    ("power: [\n", "is not valid YAML"),
    ("- a\n", "is not a mapping"),
    ("power: 3\n", "has a power value that is not a mapping"),
])
def test_an_unusable_file_is_the_default_with_one_line(write, user_file, capsys, text, reason):
    write(text)
    assert power_settings.current() == DEFAULT_POLICY
    assert capsys.readouterr().err == f"agentflow: {user_file} {reason}; using the default power settings\n"


def test_a_file_over_the_size_cap_is_the_default_with_one_line(write, user_file, capsys):
    write("# " + "x" * layers.MAX_CONFIG_BYTES + "\n")
    assert power_settings.current() == DEFAULT_POLICY
    assert capsys.readouterr().err == (
        f"agentflow: {user_file} is larger than 131072 bytes; using the default power settings\n")


def test_a_directory_at_the_path_cannot_be_read(user_file, capsys):
    user_file.mkdir(parents=True)
    assert power_settings.current() == DEFAULT_POLICY
    assert capsys.readouterr().err == f"agentflow: {user_file} cannot be read; using the default power settings\n"


def test_a_bad_floor_takes_its_default_and_names_the_key(write, user_file, capsys):
    write("power:\n  keep_awake_on_battery: true\n  battery_floor_pct: 70\n")
    assert power_settings.current() == PowerPolicy(True, 10)
    assert capsys.readouterr().err == (
        f"agentflow: power.battery_floor_pct in {user_file} must be a whole number from 5 to 50; using 10\n")


def test_a_bad_switch_takes_its_default_and_names_the_key(write, user_file, capsys):
    write("power:\n  keep_awake_on_battery: maybe\n  battery_floor_pct: 20\n")
    assert power_settings.current() == PowerPolicy(False, 20)
    assert capsys.readouterr().err == (
        f"agentflow: power.keep_awake_on_battery in {user_file} must be true or false; using false\n")


def test_a_key_load_user_settings_refuses_does_not_hide_the_power_keys(write):
    write("workspace:\n  depth: deep\npower:\n  keep_awake_on_battery: true\n  battery_floor_pct: 30\n")
    assert power_settings.current() == PowerPolicy(True, 30)


def test_an_unchanged_file_is_parsed_once_and_warns_once(write, parses, capsys):
    write("power:\n  battery_floor_pct: 70\n")
    first = power_settings.current()
    assert capsys.readouterr().err != ""
    assert power_settings.current() == first
    assert capsys.readouterr().err == ""
    assert len(parses) == 1


def test_a_rewritten_file_is_parsed_again(write, parses):
    write("power:\n  battery_floor_pct: 20\n")
    assert power_settings.current() == PowerPolicy(False, 20)
    write("power:\n  battery_floor_pct: 30\n  keep_awake_on_battery: true\n")
    assert power_settings.current() == PowerPolicy(True, 30)
    assert len(parses) == 2


def test_a_broken_version_then_a_fixed_one(write, user_file, capsys):
    write("power: [\n")
    assert power_settings.current() == DEFAULT_POLICY
    assert capsys.readouterr().err.count("\n") == 1
    write("power:\n  keep_awake_on_battery: true\n  battery_floor_pct: 15\n")
    assert power_settings.current() == PowerPolicy(True, 15)
    assert capsys.readouterr().err == ""


def test_concurrent_calls_parse_once_and_warn_once(write, parses, capsys):
    write("power:\n  keep_awake_on_battery: true\n  battery_floor_pct: 70\n")
    barrier = threading.Barrier(8)
    results: list[PowerPolicy] = []

    def call():
        barrier.wait()
        results.append(power_settings.current())

    threads = [threading.Thread(target=call) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == [PowerPolicy(True, 10)] * 8
    assert len(parses) == 1
    assert capsys.readouterr().err.count("\n") == 1
