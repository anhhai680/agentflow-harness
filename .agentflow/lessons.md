# Lessons

This project's lessons from earlier agentflow runs, read into the prompt of every step after the engine's own.
Only a merged retro pull request or a human edits this file: no agent in a run may change it, since `.agentflow/**`
is always forbidden in a run, and only the main checkout's copy is ever read.

## L-0001 Make each test assert the behaviour the task names
- applies: build
- source: 20261201-2229-feature-issue-79-ship-auto-merge-the-pr-when-eve#946, 20261202-1107-feature-issue-74-knowledge-graph-k4-precedents-o#1392, 20261202-1525-feature-issue-84-gates-verify-only-what-changed#1192
- review_by: 2027-06-24
- target: review_blocking:build
- baseline: 2.14 over 7 runs to 2026-12-03
Before reporting a task done, check that each listed test fails if the behaviour is removed: no loose `in (...)` or elapsed-time-only asserts, and no listed test missing or weakened.

## L-0002 Update every doc paragraph the change makes stale
- applies: build
- source: 20261202-1107-feature-issue-74-knowledge-graph-k4-precedents-o#1680, 20261202-2051-feature-issue-75-knowledge-graph-k5-precedents-a#1287, 20261202-2051-feature-issue-75-knowledge-graph-k5-precedents-a#1327
- review_by: 2027-06-24
- target: review_blocking:build
- baseline: 2.14 over 7 runs to 2026-12-03
When a task changes behaviour, grep the proposal, playbook and CLAUDE.md for the old wording and edit each hit, including older paragraphs that say 'observe only' or describe the old failure path.

## L-0003 Harden parsers of untrusted input against odd encodings and depth
- applies: build
- source: 20261202-1107-feature-issue-76-knowledge-graph-k6-diagrams-and#1713, 20261202-1525-feature-issue-84-gates-verify-only-what-changed#477, 20261202-1525-feature-issue-84-gates-verify-only-what-changed#612
- review_by: 2027-06-24
- target: review_blocking:build
- baseline: 2.14 over 7 runs to 2026-12-03
Code that reads files or request parameters must catch every parse failure, including RecursionError and ValueError on huge digit strings, and must reject odd spellings such as './.git' and UTF-16 payloads.

## L-0004 Do not grow a file already over 1,000 lines
- applies: plan, build
- source: 20261224-1646-feature-issue-279-gitlab-l1-add-the-two-switches#1270, 20261224-1702-feature-vuln-batch#412, 20261225-0838-feature-issue-281-gitlab-l3-watch-ci-fix-failed#816, 20261225-1348-feature-accept-commits#659, 20261226-1222-feature-issue-283-gitlab-l5-add-the-tracker-so-g#834, 20261226-1223-feature-connect-hosts-h1#314
- review_by: 2027-03-26
- target: permission_denied:Edit
- baseline: 2.74 over 38 runs to 2026-12-26
- enforcement: prose
Check docs/large-files.md before editing. Put new code in a new module and keep a listed file the same length or shorter, moving lines out if needed. If an Edit is denied, restructure; do not retry it or write through Bash.

## L-0005 Search with the Grep tool in read-only review, not git grep
- applies: review
- source: 20261224-1702-feature-vuln-batch#1967, 20261225-1348-feature-accept-commits#2172, 20261225-1348-feature-accept-commits#2237, 20261226-1222-feature-issue-283-gitlab-l5-add-the-tracker-so-g#2053
- review_by: 2027-03-26
- target: permission_denied:Bash
- baseline: 0.53 over 38 runs to 2026-12-26
- enforcement: prose
A read-only session allows git diff, log, show, status and blame, but denies git grep. Use the Grep tool to search the tree.

## L-0006 Run the engine-wide scan tests after adding engine code
- applies: build
- source: 20261225-1415-feature-issue-282-gitlab-l4-auto-merge-the-merge#2194, 20261226-1222-feature-issue-283-gitlab-l5-add-the-tracker-so-g#949
- review_by: 2027-03-26
- target: ci_rounds
- baseline: 0.13 over 38 runs to 2026-12-26
- enforcement: test
- check: check-l-0006
Some tests scan every engine file, such as the merge-word scan in test_autonomy.py and the GitLab sender set. After adding a module or a host call, grep the tests for such scans and run them; the portability gate does not.

## L-0007 Verify each new doc claim against the code
- applies: build
- source: 20261225-0838-feature-issue-281-gitlab-l3-watch-ci-fix-failed#1909, 20261225-1348-feature-accept-commits#1393
- review_by: 2027-03-26
- target: review_blocking:build
- baseline: 1.29 over 14 runs to 2026-12-26
- enforcement: prose
Before writing that a command refuses, stops or reports something, read the code path for every command and case the sentence covers. Narrow the sentence to what the code does.
