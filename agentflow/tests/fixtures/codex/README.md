# Recorded Codex `exec` streams

Recorded from real calls with `codex-cli 0.178.0`, run in a scratch directory (`/tmp/scratch`) outside the repository.
`thread_id` is scrubbed to `00000000-0000-4000-8000-000000000001`; every `type` and `usage` number is as recorded.

`codex exec --help` lists the result flag: `-o, --output-last-message <FILE>`. It also lists `-s read-only`, `-C/--cd`,
`--add-dir`, `--json` and the `resume` subcommand.

- `fresh.jsonl`: `codex exec --json -s read-only --skip-git-repo-check -C <scratch> --output-last-message <scratch>/last.json "<prompt>"`.
  The file `last.json` held `{"status": "done", "summary": "ok"}`.
- `resume.jsonl`: `codex exec --json --skip-git-repo-check -C <scratch> resume <thread_id> "Reply with the same JSON again."`.

Deviation from the plan: the recording account is a ChatGPT sign-in, which rejects `-m gpt-5-codex`
("not supported when using Codex with a ChatGPT account"), so both calls used the account's default model.
The stream shape does not depend on the model.

usage: cumulative

Evidence: the resumed turn's `input_tokens` (24289) covers the first turn's (12130) plus its own, and its
`output_tokens` (32) is 16 + 16, so `turn.completed.usage` on a resumed thread is cumulative for the thread.
