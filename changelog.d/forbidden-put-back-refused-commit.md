### Fixed

- The runner now puts a forbidden file back when the commit refused it: it restores the refused files, not the refusal's message, and the restore is no longer read as a new forbidden change. The same holds for a forbidden change made by a test command or a vulnerability probe. A guard stop from an older run that names no file is left to you.

### Changed

- Before the runner puts a forbidden change back, it keeps a copy in a `refs/agentflow/shelf/<run>/` ref, named on the `forbidden_reverted` event. If it cannot keep the copy, it restores nothing and asks you.
