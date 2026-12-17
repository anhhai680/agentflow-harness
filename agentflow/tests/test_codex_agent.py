"""The Codex adapter: a read-only role call is held in the read-only sandbox and never resumed, and a Codex
session is priced from its token counts and the configured model's price row."""
from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

import pytest
import yaml

from agentflow.agents import (
    CODEX_READ_ONLY_NOTE,
    AgentCall,
    ClaudeAgent,
    CodexAgent,
    StreamAccumulator,
    parse_codex_line,
)
from agentflow.config import load_config
from conftest import PYTHON_CONFIG

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CODEX_FIX = FIXTURES / "codex"
DEFAULTS = Path(__file__).resolve().parents[1] / "defaults" / "config.yaml"
PRICE = {"input": 1.25, "output": 10.0, "cache_read": 0.125, "cache_write_5m": 0.0, "cache_write_1h": 0.0}


@pytest.fixture
def cfg():
    return load_config(PYTHON_CONFIG)


@pytest.fixture
def codex(cfg) -> CodexAgent:
    return CodexAgent(cfg.agents["codex"], cfg.context)


@pytest.fixture
def call(tmp_path: Path) -> AgentCall:
    runs = tmp_path / "runs"
    wt = tmp_path / "wt"
    runs.mkdir()
    wt.mkdir()
    return AgentCall(
        prompt="Review the change.",
        model="gpt-5-codex",
        effort="medium",
        cwd=wt,
        run_id="20261029-1000-feature-x",
        step_key="review/review/review",
        result_path=runs / "20261029-1000-feature-x" / "results" / "review__review__review.json",
        transcript_path=runs / "20261029-1000-feature-x" / "transcripts" / "review__review__review.jsonl",
        add_dirs=[runs],
        timeout_s=60,
    )


def codex_with(cfg, **spec_changes) -> CodexAgent:
    return CodexAgent(dataclasses.replace(cfg.agents["codex"], **spec_changes), cfg.context)


def pairs(argv: list[str]) -> set[tuple[str, str]]:
    return set(zip(argv, argv[1:]))


def last_usage(path: Path) -> dict:
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [e for e in events if e["type"] == "turn.completed"][-1]["usage"]


def price_of(usage: dict) -> float:
    fresh = usage["input_tokens"] - usage["cached_input_tokens"]
    return (fresh * PRICE["input"] + usage["cached_input_tokens"] * PRICE["cache_read"]
            + usage["output_tokens"] * PRICE["output"]) / 1_000_000


def feed(path: Path, **acc_kwargs) -> tuple[StreamAccumulator, list[tuple[str, dict]]]:
    acc = StreamAccumulator(default_window=200000, **acc_kwargs)
    events: list[tuple[str, dict]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        events.extend(parse_codex_line(line, acc))
    return acc, events


# ----------------------------------------------------------------------------- the read-only role


def test_codex_read_only_role_argv(cfg, call):
    for profile in (None, "agentflow"):
        argv = codex_with(cfg, profile=profile).argv(dataclasses.replace(call, read_only_role=True))
        assert argv[argv.index("-s") + 1] == "read-only"
        assert argv[argv.index("--cd") + 1] == str(call.cwd)
        assert argv[argv.index("--output-last-message") + 1] == str(call.result_path)
        assert argv[argv.index("-m") + 1] == call.model and argv[-1] == call.prompt
        assert "--add-dir" not in argv and "resume" not in argv
        assert (profile is None) == ("-p" not in argv)
        assert profile is None or argv[argv.index("-p") + 1] == profile
    # a call that is not a read-only role keeps its argv: writable `--add-dir`, no result flag, no sandbox flag
    plain = codex_with(cfg).argv(call)
    assert ("--add-dir", str(call.add_dirs[0])) in pairs(plain)
    assert "--output-last-message" not in plain and "-s" not in plain


def test_codex_read_only_call_is_never_resumed(codex, call):
    argv = codex.argv(dataclasses.replace(call, read_only_role=True, resume_session="t-1"))
    assert argv == codex.argv(dataclasses.replace(call, read_only_role=True))
    assert "resume" not in argv and "t-1" not in argv and ("-s", "read-only") in pairs(argv)
    assert not any("writable_roots" in part for part in argv)


def test_codex_takes_read_only_role_and_has_its_own_note():
    assert CodexAgent.takes_read_only_role is True and ClaudeAgent.takes_read_only_role is True
    note = CodexAgent.read_only_note
    assert note == CODEX_READ_ONLY_NOTE and "final message" in note and "{progress}" in note
    assert "code fence" in note and ClaudeAgent.read_only_note is None


# ----------------------------------------------------------------------------- pricing


def test_parse_codex_line_prices_the_recorded_stream():
    acc, events = feed(CODEX_FIX / "fresh.jsonl", model="gpt-5-codex", prices={"gpt-5-codex": PRICE})
    want = price_of(last_usage(CODEX_FIX / "fresh.jsonl"))
    assert want > 0
    assert acc.cost_usd == pytest.approx(want) and not acc.cost_unknown
    turn = next(payload for name, payload in events if name == "agent_turn")
    assert turn["cost"] == pytest.approx(want)


def test_a_cumulative_stream_costs_its_last_turn_only():
    # `usage: cumulative` (the fixtures' README): the thread's later turn.completed already counts the earlier ones
    acc = StreamAccumulator(default_window=200000, model="gpt-5-codex", prices={"gpt-5-codex": PRICE})
    for tokens in (1000, 3000):
        usage = {"input_tokens": tokens, "cached_input_tokens": 0, "output_tokens": 0}
        parse_codex_line(json.dumps({"type": "turn.completed", "usage": usage}), acc)
    assert acc.cost_usd == pytest.approx(3000 * PRICE["input"] / 1_000_000)


def test_parse_codex_line_without_a_price_row_is_cost_unknown():
    for kwargs in ({"model": "gpt-5-codex"}, {"model": "gpt-5-codex", "prices": {"other-model": PRICE}}, {}):
        acc, events = feed(CODEX_FIX / "fresh.jsonl", **kwargs)
        assert acc.cost_usd == 0.0 and acc.cost_unknown is True
        assert next(payload for name, payload in events if name == "agent_turn")["cost"] == 0.0


def test_a_stream_with_no_turn_is_not_cost_unknown():
    acc = StreamAccumulator(default_window=200000, model="gpt-5-codex")
    parse_codex_line(json.dumps({"type": "thread.started", "thread_id": "t"}), acc)
    assert acc.cost_unknown is False


def test_a_codex_accumulator_is_priced_by_the_configured_model(cfg, call):
    agent = codex_with(cfg, prices={"gpt-5-codex": PRICE})
    assert agent._accumulator(call).model == "gpt-5-codex"
    assert agent._accumulator(dataclasses.replace(call, model="gpt-5.1-codex")).model == "gpt-5.1-codex"


def stub_codex(cfg, tmp_path: Path, **spec_changes) -> CodexAgent:
    """A `codex` that ignores its argv and replays the recorded fresh stream."""
    script = tmp_path / "replay.py"
    script.write_text("import sys\nsys.stdout.write(open(sys.argv[1], encoding='utf-8').read())\n", encoding="utf-8")
    command = [sys.executable, str(script), str(CODEX_FIX / "fresh.jsonl")]
    return codex_with(cfg, command=command, **spec_changes)


def test_codex_agent_exited_says_cost_estimated_or_cost_unknown(cfg, call, tmp_path):
    priced = stub_codex(cfg, tmp_path, prices={"gpt-5-codex": PRICE})
    events: list[tuple[str, dict]] = []
    outcome = priced.run(call, lambda name, payload: events.append((name, payload)))
    (exited,) = [payload for name, payload in events if name == "agent_exited"]
    want = price_of(last_usage(CODEX_FIX / "fresh.jsonl"))
    assert exited["cost"] == pytest.approx(want) and outcome.cost_usd == pytest.approx(want)
    assert exited["cost_estimated"] is True and "cost_unknown" not in exited

    unpriced = stub_codex(cfg, tmp_path)
    events = []
    unpriced.run(call, lambda name, payload: events.append((name, payload)))
    (exited,) = [payload for name, payload in events if name == "agent_exited"]
    assert exited["cost"] == 0.0 and exited["cost_estimated"] is False and exited["cost_unknown"] is True


def test_engine_defaults_ship_no_codex_prices():
    assert "prices" not in yaml.safe_load(DEFAULTS.read_text(encoding="utf-8"))["agents"]["codex"]
