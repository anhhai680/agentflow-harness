"""The `codex exec` command line of one call (`agents.CodexAgent.argv`) and what a read-only Codex session is told: pure,
so a test can read every flag."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .agents import AgentCall
    from .config import AgentSpec

# A Codex role call runs in the `read-only` sandbox, which has no writable place. The CLI itself writes its final message to
# the result file (`--output-last-message`), so the note replaces any instruction above to write that file.
CODEX_READ_ONLY_NOTE = (
    "## This session is read-only\n\n"
    "You can read files, search and run read-only commands such as `git diff`, `log`, `show`, `status` and `blame`. "
    "The sandbox lets nothing be written: do not edit the code, run tests, linters or builds, and do not try to write "
    "any file. A refused command is expected: do not stop as `blocked` for it and do not rephrase it; carry on with "
    "what you can read. Your final message is your result: the result JSON object and nothing else, with no code fence "
    "and no text around it. The runner writes it to the result file, and this replaces any instruction above to write "
    "the result file yourself. Do not write `{progress}`: a read-only step leaves it to the steps that change the code. "
    "Judge whether a test is real by reading it and the code it covers."
)


def codex_argv(spec: AgentSpec, call: AgentCall, effort_args: list[str]) -> list[str]:
    """A `read_only_role` call holds the read-only sandbox for its whole session: it is always a fresh session (`codex exec
    resume` takes no `-s`, so a resumed one would keep a sandbox the runner did not set), it has no writable directory
    (no `--add-dir`), and the CLI itself writes its final message to the result file (`--output-last-message`).
    Any other call is unchanged: a resumed one takes the profile and the writable directories through `-c`.
    The line ends with `-`, not the prompt: Codex then reads it from stdin, where `_CliAgent.run` puts it."""
    resume = None if call.read_only_role else call.resume_session
    base = list(spec.base_args)
    if resume:
        at = base.index("exec") + 1 if "exec" in base else len(base)
        base[at:at] = ["resume", resume]
    argv = [*spec.command, *base, "-m", call.model, *effort_args]
    if resume:
        # `codex exec resume` takes neither --profile, --cd nor --add-dir: the profile and the extra writable
        # directories (the runs dir holding $AGENTFLOW_RESULT) go through config, the working directory is the cwd.
        if spec.profile:
            argv += ["-c", f'profile="{spec.profile}"']
        if call.add_dirs:
            roots = json.dumps([str(directory) for directory in call.add_dirs])
            argv += ["-c", f"sandbox_workspace_write.writable_roots={roots}"]
    else:
        if spec.profile:
            argv += ["-p", spec.profile]
        if call.read_only or call.read_only_role:
            argv += ["-s", "read-only"]
        argv += ["--cd", str(call.cwd)]
        if call.read_only_role:
            argv += ["--output-last-message", str(call.result_path)]
        else:
            for directory in call.add_dirs:
                argv += ["--add-dir", str(directory)]
    argv.append("-")
    return argv
