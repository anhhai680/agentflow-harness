"""The prompt reaches an agent on stdin: Windows refuses a command line over 32,767 characters (issue 341)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from agentflow.agents import AgentCall, ClaudeAgent, CodexAgent
from agentflow.config import load_config
from conftest import PYTHON_CONFIG

WINDOWS_COMMAND_LINE_LIMIT = 32767
# Records what it was started with. It reads stdin as bytes, so no code page or newline translation touches them.
STAND_IN = """\
import json, sys
received = sys.stdin.buffer.read().decode("utf-8")
with open(sys.argv[1], "w", encoding="utf-8") as out:
    json.dump({"argv": sys.argv[2:], "stdin": received}, out)
"""


def test_a_long_prompt_reaches_each_agent_on_stdin_and_not_on_the_command_line(tmp_path: Path):
    cfg = load_config(PYTHON_CONFIG)
    script = tmp_path / "stand_in.py"
    script.write_text(STAND_IN, encoding="utf-8")
    prompt = "Sửa lỗi trong thư mục Đồ án.\n" * 1500
    assert len(prompt) > 40_000

    for name, agent_class in (("claude", ClaudeAgent), ("codex", CodexAgent)):
        seen = tmp_path / f"{name}.json"
        spec = cfg.agents[name]
        spec.command = [sys.executable, str(script), str(seen)]
        call = AgentCall(
            prompt=prompt,
            model="sonnet",
            effort="medium",
            cwd=tmp_path,
            run_id="20261029-1000-feature-x",
            step_key="build/build/task-3/implement",
            result_path=tmp_path / f"{name}.result.json",
            transcript_path=tmp_path / f"{name}.jsonl",
            add_dirs=[],
            timeout_s=60,
        )

        agent_class(spec, cfg.context).run(call, lambda *_: None)

        received = json.loads(seen.read_text(encoding="utf-8"))
        command_line = subprocess.list2cmdline([*spec.command, *received["argv"]])
        assert len(command_line) < WINDOWS_COMMAND_LINE_LIMIT, f"{name}: {len(command_line)} characters"
        assert received["stdin"] == prompt, f"{name}: stdin holds {len(received['stdin'])} characters"
