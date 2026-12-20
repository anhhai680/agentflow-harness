"""`doctor.gate_programs`: the programs a gate command runs, read without running it."""

from __future__ import annotations

import pytest

from agentflow.doctor import gate_programs


@pytest.mark.parametrize("command,programs", [
    ("FOO=1 nosuchtool --x", ["nosuchtool"]), ("cd web && npm test", ["npm"]),
    ("python -c \"import x; y\"", ["python"]), ("set -e\n# note\npytest -q", ["pytest"]),
    ("${PYTHON:-python} -m pytest", []), ("pytest | tee out", ["pytest", "tee"]),
    ("env FOO=1 pytest", []), ("true", []), ("(cd a; make) && ./run.sh", ["make", "./run.sh"])])
def test_gate_programs(command, programs):
    assert gate_programs(command) == programs


def test_gate_programs_on_an_unbalanced_quote_raises_value_error():
    with pytest.raises(ValueError):
        gate_programs("echo 'unterminated")
