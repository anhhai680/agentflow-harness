"""Every config key the repository knows, for the test that each one has a decision about the Settings page
(spec settings-coverage §7). A key is a tuple of segments; `*` stands for a name the pack chooses.

Five sources name keys: the engine defaults and starters; the fixture packs and this repository's pack; the `*_KEYS`
tuples of `config.py`; the literal `_optional` reads of `config.py`; the literal `.get` reads of `cfg.hitl` and
`cfg.dashboard`. What none of them covers (a `.get` with a computed name) is not seen here."""
from __future__ import annotations

import ast
from pathlib import Path

from agentflow import config_edit, config_keys, layers
from agentflow.config import load_config

Key = tuple[str, ...]

# Maps whose entries are named by the pack, so an entry counts as one key.
OPEN_MAPS = frozenset({"gates", "gate_sets", "conditions", "phases", "record_step", "resolve_step", "retro_step",
                       "prices", "models", "skills", "checkpoints", "route", "policy.obligations", "lanes"})
# Those shown as one value: the map itself is the key. Only a pack fills `new_task` and `module_row`.
VALUE_MAPS = frozenset({"record_step", "resolve_step", "retro_step", "prices", "models", "checkpoints", "lanes",
                        "new_task", "module_row"})

TUPLE_BLOCKS = {
    "BACKLOG_KEYS": "dashboard.backlog", "BACKLOG_POLICY_KEYS": "backlog", "PHASE_KEYS": "phases.*",
    "APPROVAL_PHASE_KEYS": "phases.*", "PHASE_APPROVAL_KEYS": "phase_approval", "AUTONOMY_KEYS": "autonomy",
    "CI_KEYS": "ci", "PARALLEL_KEYS": "parallel", "SLOTS_KEYS": "slots", "QUEUE_KEYS": "queue", "USAGE_KEYS": "usage",
    "CONSTRAINT_KEYS": "guardrails.constraint_override", "SKILLS_MAP_KEYS": "skills.map",
    "PREFLIGHT_KEYS": "preflight", "WATCHDOG_KEYS": "watchdog", "AFFECTED_KEYS": "gates.*.affected",
    "CARRY_KEYS": "phases.*.steps.carry",
}
EXEMPT_TUPLES = frozenset({"STEP_KEYS", "PRICE_KEYS", "ROUTE_PROFILE_KEYS"})  # their keys sit inside one shown value
_PACK_SOURCES = (".agentflow/", "agentflow/tests/")  # a source under these is a pack, not the engine's code


def _truncate(key: Key) -> Key:
    """`key` cut to what the page shows as one thing."""
    for n in range(1, len(key) + 1):
        if key[n - 1] in VALUE_MAPS:
            return key[:n]
        if ".".join(key[:n]) in OPEN_MAPS:
            return key[:n + (2 if key[:n] == ("phases",) else 1)]  # a phase's entry holds a fixed set of keys
    return key


def yaml_keys(data: dict) -> set[Key]:
    """The keys a config file states."""
    found: set[Key] = set()

    def walk(node: object, prefix: Key) -> None:
        if isinstance(node, dict) and node:
            for name, value in node.items():
                walk(value, (*prefix, str(name)))
        elif prefix:
            found.add(_truncate(prefix))

    walk(data, ())
    return found


def tuple_keys(source: str) -> dict[Key, str]:
    """The keys the module-level `*_KEYS` tuples of `source` name, each with its tuple. A tuple that neither
    `TUPLE_BLOCKS` nor `EXEMPT_TUPLES` lists fails, so a new one can't be missed."""
    found: dict[Key, str] = {}
    for node in ast.parse(source).body:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        for target in targets:
            name = target.id if isinstance(target, ast.Name) else ""
            if not name.endswith("_KEYS") or name in EXEMPT_TUPLES:
                continue
            if name not in TUPLE_BLOCKS:
                raise AssertionError(f"`{name}` in config.py is in neither TUPLE_BLOCKS nor EXEMPT_TUPLES of "
                                     "agentflow/tests/config_key_scan.py: say which block its keys belong to")
            for key in ast.literal_eval(node.value):
                found[_truncate((*TUPLE_BLOCKS[name].split("."), key))] = name
    return found


def _calls(source: str):
    return (node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Call))


def _text(node: ast.expr) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def optional_keys(source: str) -> set[Key]:
    """The `_optional(…, "<key>", "<block>", …)` reads of `source` whose key and block are both written out."""
    found = set()
    for call in _calls(source):
        if isinstance(call.func, ast.Name) and call.func.id == "_optional" and len(call.args) >= 3:
            key, block = _text(call.args[1]), _text(call.args[2])
            if key is not None and block is not None:
                found.add(_truncate((*block.split("."), key) if block else (key,)))
    return found


def get_keys(source: str) -> set[Key]:
    """The `cfg.hitl.get("<key>")` and `cfg.dashboard.get("<key>")` reads of `source`: both blocks are untyped."""
    found = set()
    for call in _calls(source):
        func = call.func
        if not (isinstance(func, ast.Attribute) and func.attr == "get" and call.args):
            continue
        block = func.value
        if not (isinstance(block, ast.Attribute) and block.attr in ("hitl", "dashboard")):
            continue
        owner = block.value
        name = owner.id if isinstance(owner, ast.Name) else owner.attr if isinstance(owner, ast.Attribute) else ""
        key = _text(call.args[0])
        if name == "cfg" and key is not None:
            found.add((block.attr, key))
    return found


def _pack_files(repo: Path) -> list[Path]:
    packs = sorted((repo / "agentflow" / "tests" / "fixtures" / "packs").glob("*/.agentflow/config.yaml"))
    return [repo / ".agentflow" / "config.yaml", *packs]


def known_keys(repo: Path) -> dict[Key, list[str]]:
    """Every key the five sources name, each with the sources that name it. A block that holds another known key is
    not a key itself."""
    found: dict[Key, list[str]] = {}

    def add(keys, source: str) -> None:
        for key in keys:
            if source not in found.setdefault(key, []):
                found[key].append(source)

    engine = repo / "agentflow"
    files = [engine / "defaults" / "config.yaml", *sorted((engine / "starters").glob("*/config.yaml")),
             *_pack_files(repo)]
    for path in files:
        add(yaml_keys(layers.parse_config(path.read_text(encoding="utf-8"))), path.relative_to(repo).as_posix())
    config = (engine / "config.py").read_text(encoding="utf-8")
    for key, name in tuple_keys(config).items():
        add([key], f"agentflow/config.py: {name}")
    add(optional_keys(config), "agentflow/config.py: _optional")
    for path in sorted(engine.rglob("*.py")):
        if "tests" not in path.relative_to(engine).parts:
            add(get_keys(path.read_text(encoding="utf-8")), f"{path.relative_to(repo).as_posix()}: .get")
    blocks = {key[:n] for key in found for n in range(1, len(key))}
    return {key: sources for key, sources in found.items() if key not in blocks}


def code_sourced(sources: list[str]) -> bool:
    """Whether the engine itself, not only a pack, names the key."""
    return any(not source.startswith(_PACK_SOURCES) for source in sources)


def form_field_keys(repo: Path) -> set[Key]:
    """Every form field of every pack here, on both pages. It reads the catalog, so a field counts even where
    `form_fields` drops it for an absent parent block."""
    keys = set(config_edit.USER_FIELD_KEYS)
    for path in _pack_files(repo):
        raw = load_config(path, user=False).raw
        keys |= {tuple(f["key"]) for section in config_edit._catalog(raw, boards=True) for f in section["fields"]}
    return keys


def _under_field(key: Key, fields: set[Key]) -> bool:
    return any(len(field) <= len(key) and all(k in ("*", f) for f, k in zip(field, key)) for field in fields)


def undecided(keys, fields: set[Key]) -> list[Key]:
    """The keys that are no form field and that no `Locked` entry matches."""
    return sorted(key for key in keys if not _under_field(key, fields) and config_keys.decision(key) is None)


def message(key: Key, sources: list[str]) -> str:
    name = ".".join(key)
    block = next((p for p in config_edit._PROTECTED_KEYS if name.startswith(p + ".")), None)
    if block is None and len(key) > 2 and key[0] == "agents" and key[2] not in config_edit.AGENT_FREE_KEYS:
        block = ".".join(key[:2])
    protected = (f"  Being under the protected block `{block}` is not a decision: the page needs this key's own label "
                 "and reason.\n") if block else ""
    return (f"config key `{name}` has no decision about the Settings page.\n"
            f"  found in: {', '.join(sources)}\n"
            f"{protected}"
            "Do one of these, as the spec's \"Settings page\" section says:\n"
            "  - add a form field for it in agentflow/config_edit.py, or\n"
            f"  - add `Locked(\"{name}\", section=..., label=..., why=...)` in agentflow/config_keys.py.")
