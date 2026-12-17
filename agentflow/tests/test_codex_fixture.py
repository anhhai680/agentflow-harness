"""The recorded Codex `exec` streams the cost and read-only tests rely on."""

import json
from pathlib import Path

FIX = Path(__file__).parent / "fixtures" / "codex"


def test_fresh_stream_has_a_session_a_final_message_and_usage():
    events = [json.loads(line) for line in (FIX / "fresh.jsonl").read_text().splitlines() if line.strip()]
    types = [e["type"] for e in events]
    assert types[0] == "thread.started" and "turn.completed" in types
    final = [
        e["item"]["text"]
        for e in events
        if e["type"] == "item.completed" and e["item"].get("type") == "agent_message"
    ]
    assert json.loads(final[-1]) == {"status": "done", "summary": "ok"}
    usage = [e for e in events if e["type"] == "turn.completed"][-1]["usage"]
    assert {"input_tokens", "cached_input_tokens", "output_tokens"} <= set(usage)


def test_readme_pins_the_usage_semantics():
    text = (FIX / "README.md").read_text()
    assert "--output-last-message" in text
    assert "usage: per_turn" in text or "usage: cumulative" in text
    for name in ("fresh.jsonl", "resume.jsonl"):
        raw = (FIX / name).read_text()
        assert "/Users/" not in raw and "/home/" not in raw
