#!/usr/bin/env python3
"""A scripted stand-in for `codex exec --json`, for the tests of a step that runs on Codex.

It shares `fake_agent.py`'s script (`AGENTFLOW_FAKE_SCRIPT`: `{step_key: [act, ...]}`), its cursor and its call log
(`AGENTFLOW_FAKE_CALLS`; a Codex record has `"agent": "codex"`), so one script lists the acts of a step whichever agent
takes them, in the order they are called.

The stream is the recorded one (`tests/fixtures/codex/fresh.jsonl`): `thread.started`, an `item.completed` `agent_message`
whose text is the act's `result` as JSON (or its `result_raw`), then `turn.completed` with the act's `usage`. The final
message is also written to the result: to the file `--output-last-message` names, or else to `$AGENTFLOW_RESULT`.

Act keys: result {...}, result_raw str, usage {...} (a `turn.completed` usage; default 100 input tokens and 20 output),
exit n (the process ends with it after the message, before `turn.completed`), sleep s (before the message), no_result
bool (no message and no result file), write {relpath: text} (the fake's own hand on the tree, as in `fake_agent`).
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path

from fake_agent import DEFAULT_ACT, emit, flag_value, next_act, read_prompt

USAGE = {"input_tokens": 100, "cached_input_tokens": 0, "cache_write_input_tokens": 0, "output_tokens": 20,
         "reasoning_output_tokens": 0}


def thread_id(argv: list[str]) -> str:
    """The thread `codex exec resume <id>` continues, else a new one."""
    if "resume" in argv and argv.index("resume") + 1 < len(argv):
        return argv[argv.index("resume") + 1]
    return str(uuid.uuid4())


def main() -> int:
    argv = sys.argv[1:]
    step = os.environ.get("AGENTFLOW_STEP", "")
    calls_path = os.environ.get("AGENTFLOW_FAKE_CALLS")
    if calls_path:
        prompt = read_prompt()  # `argv` is recorded with it added last, as `fake_agent` does
        record = {"agent": "codex", "argv": [*argv, prompt], "stdin": prompt, "step": step,
                  "env": {k: v for k, v in os.environ.items() if k.startswith("AGENTFLOW_") and not k.startswith("AGENTFLOW_FAKE_")}}
        with open(calls_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")

    act = next_act(step) if "AGENTFLOW_FAKE_SCRIPT" in os.environ else DEFAULT_ACT
    emit({"type": "thread.started", "thread_id": thread_id(argv)})
    emit({"type": "turn.started"})
    for relpath, text in act.get("write", {}).items():
        target = Path(relpath)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    if act.get("sleep"):
        time.sleep(float(act["sleep"]))
    if not act.get("no_result"):
        text = act["result_raw"] if "result_raw" in act else json.dumps(act.get("result", DEFAULT_ACT["result"]))
        emit({"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": text,
                                                 "phase": "final_answer"}})
        target = Path(flag_value(argv, "--output-last-message") or os.environ.get("AGENTFLOW_RESULT", ""))
        if target.name:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
    if int(act.get("exit", 0)):
        return int(act["exit"])
    emit({"type": "turn.completed", "usage": {**USAGE, **act.get("usage", {})}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
