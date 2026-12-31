### Changed

- Agent steps send the prompt to Claude Code and Codex on stdin, not as the last word of the command line. A wrapper set as `agents.<name>.command` must pass its stdin on to the agent.

### Fixed

- Native Windows: an agent step with a prompt longer than the 32,767-character command-line limit now starts.
- Native Windows: an agent that `PATH` holds only as a `.cmd` (an npm install) is now refused by `doctor` and before a run starts, with the native installer to use instead.
- Native Windows: `init` and other commands no longer read git output with the Windows code page, so a folder name with Vietnamese letters works.
