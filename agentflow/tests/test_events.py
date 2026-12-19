"""The event log under concurrent appenders: the one lock every platform must give (`EventLog.locked`)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
EACH = 200
APPENDER = (
    "import sys, time\n"
    f"sys.path.insert(0, {str(REPO_ROOT)!r})\n"
    "from pathlib import Path\n"
    "from agentflow.events import EventLog\n"
    "log, who, start = Path(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])\n"
    "while time.time() < start:\n"
    "    pass\n"
    f"for i in range({EACH}):\n"
    "    EventLog(log).append('tick', n=i, who=who)\n"
)


def test_two_processes_appending_to_one_log_lose_and_interleave_nothing(tmp_path):
    path = tmp_path / "events.jsonl"
    start = time.time() + 1.5  # the children import first, then append at the same moment
    children = [subprocess.Popen([sys.executable, "-I", "-c", APPENDER, str(path), str(who), str(start)],
                                 stderr=subprocess.PIPE, text=True) for who in (0, 1)]
    errors = [child.communicate(timeout=300)[1] for child in children]
    assert [child.returncode for child in children] == [0, 0], errors

    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(events) == 2 * EACH
    assert [e["seq"] for e in events] == list(range(1, 2 * EACH + 1))
    for who in (0, 1):
        assert [e["n"] for e in events if e["who"] == who] == list(range(EACH))
