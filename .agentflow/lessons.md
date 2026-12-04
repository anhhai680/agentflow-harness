# Lessons

This project's lessons from earlier agentflow runs, read into the prompt of every step after the engine's own.
Only a merged retro pull request or a human edits this file: no agent in a run may change it, since `.agentflow/**`
is always forbidden in a run, and only the main checkout's copy is ever read.

## L-0001 Make each test assert the behaviour the task names
- applies: build
- source: 20261201-2229-feature-issue-79-ship-auto-merge-the-pr-when-eve#946, 20261202-1107-feature-issue-74-knowledge-graph-k4-precedents-o#1392, 20261202-1525-feature-issue-84-gates-verify-only-what-changed#1192
- review_by: 2027-03-03
- target: review_blocking:build
- baseline: 2.14 over 7 runs to 2026-12-03
Before reporting a task done, check that each listed test fails if the behaviour is removed: no loose `in (...)` or elapsed-time-only asserts, and no listed test missing or weakened.

## L-0002 Update every doc paragraph the change makes stale
- applies: build
- source: 20261202-1107-feature-issue-74-knowledge-graph-k4-precedents-o#1680, 20261202-2051-feature-issue-75-knowledge-graph-k5-precedents-a#1287, 20261202-2051-feature-issue-75-knowledge-graph-k5-precedents-a#1327
- review_by: 2027-03-03
- target: review_blocking:build
- baseline: 2.14 over 7 runs to 2026-12-03
When a task changes behaviour, grep the proposal, playbook and CLAUDE.md for the old wording and edit each hit, including older paragraphs that say 'observe only' or describe the old failure path.

## L-0003 Harden parsers of untrusted input against odd encodings and depth
- applies: build
- source: 20261202-1107-feature-issue-76-knowledge-graph-k6-diagrams-and#1713, 20261202-1525-feature-issue-84-gates-verify-only-what-changed#477, 20261202-1525-feature-issue-84-gates-verify-only-what-changed#612
- review_by: 2027-03-03
- target: review_blocking:build
- baseline: 2.14 over 7 runs to 2026-12-03
Code that reads files or request parameters must catch every parse failure, including RecursionError and ValueError on huge digit strings, and must reject odd spellings such as './.git' and UTF-16 payloads.
