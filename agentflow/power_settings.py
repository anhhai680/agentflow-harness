"""The keep-awake policy a runner reads while it works: the engine defaults' `power` block, with the user file's
`power` keys over it.

Only the user's own file is read (`layers.read_config_text`, `layers.parse_config`), never a pack or repository
bytes. The user file is cached by its path, modification time and size, so an unchanged file is parsed once and a
Settings change is seen at the next poll. The `power` block alone is taken, so a problem in another key of the file
does not hide it. A file or key that can't be used takes its default, with one stderr line per file version naming
the file and the key (never a value from it). `current()` never raises and is safe to call from several threads."""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import yaml

from agentflow import layers
from agentflow.power_rules import DEFAULT_POLICY, KEY_RULES, PowerPolicy, policy_from

_LOCK = threading.Lock()
_cache: tuple[tuple[str, int, int], PowerPolicy] | None = None  # the latest file version and its policy
_defaults: dict | None = None  # the engine defaults' `power` block, read once


def say(line: str) -> None:
    """Write one line to stderr; a failure to write is ignored."""
    try:
        print(line, file=sys.stderr, flush=True)
    except OSError:
        return


def _read_defaults() -> dict:
    try:
        text = layers.read_config_text(layers.ENGINE_DEFAULTS)
        data = layers.parse_config(text) if text is not None else None
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        return {}
    block = data.get("power") if isinstance(data, dict) else None
    return dict(block) if isinstance(block, dict) else {}


def _default_text(key: str) -> str:
    value = getattr(DEFAULT_POLICY, key.removeprefix("power."))
    return str(value).lower() if isinstance(value, bool) else str(value)


def _policy_of(path: str, text: str) -> tuple[PowerPolicy, list[str]]:
    """The policy the user file's `text` says and the lines to write about it."""
    global _defaults
    unusable = f"agentflow: {path} %s; using the default power settings"
    try:
        data = layers.parse_config(text)
    except (ValueError, yaml.YAMLError, RecursionError):
        return DEFAULT_POLICY, [unusable % "is not valid YAML"]
    if data is None:
        return DEFAULT_POLICY, []
    if not isinstance(data, dict):
        return DEFAULT_POLICY, [unusable % "is not a mapping"]
    user = data.get("power")
    if user is None:
        return DEFAULT_POLICY, []
    if _defaults is None:
        _defaults = _read_defaults()
    block = {**_defaults, **user} if isinstance(user, dict) else user
    policy, bad = policy_from(block)
    if bad == ["power"]:
        return DEFAULT_POLICY, [unusable % "has a power value that is not a mapping"]
    return policy, [f"agentflow: {key} in {path} {KEY_RULES[key]}; using {_default_text(key)}" for key in bad]


def _read_policy(path: Path) -> tuple[PowerPolicy, list[str]]:
    unusable = f"agentflow: {path} %s; using the default power settings"
    try:
        text = layers.read_config_text(path)
    except OSError:
        return DEFAULT_POLICY, [unusable % "cannot be read"]
    except ValueError:  # not UTF-8
        return DEFAULT_POLICY, [unusable % "is not valid YAML"]
    if text is None:
        return DEFAULT_POLICY, [unusable % f"is larger than {layers.MAX_CONFIG_BYTES} bytes"]
    return _policy_of(str(path), text)


def _current() -> PowerPolicy:
    global _cache
    try:
        path = layers.user_config_path()
    except RuntimeError:
        return DEFAULT_POLICY
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except (FileNotFoundError, NotADirectoryError):
        return DEFAULT_POLICY
    except OSError:
        key = (str(path), -1, -1)
    if _cache is not None and _cache[0] == key:
        return _cache[1]
    policy, lines = _read_policy(path)
    for line in lines:
        say(line)
    _cache = (key, policy)
    return policy


def current() -> PowerPolicy:
    """The keep-awake policy now. Never raises: any failure is the default policy."""
    try:
        with _LOCK:
            return _current()
    except Exception:  # a broken settings read must not stop a run
        return DEFAULT_POLICY
