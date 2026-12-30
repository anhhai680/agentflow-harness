# Large files in agentflow (LOC > 1000)

Tracked engine files under `agentflow/` (excluding `agentflow/tests/`) with more than 1,000 lines, largest first. Counted with `wc -l` on 2026-12-14 at commit `2c6196d8`. `flow.py` recounted on 2026-12-17 at commit `59064cc3`, after issue 224 moved its shared helpers into `cli_context.py`, and again on 2026-12-18, after issue 225 moved its graph commands into `graph_cli.py`, and again on 2026-12-19, after issue 226 moved its run lifecycle commands into `run_cli.py` (1299 lines), and again on 2026-12-19, after issue 227 moved its read-only commands into `views_cli.py` (`flow.py` 930 lines, under 1,000, so it has no row; the commit is this change's own), and again on 2026-12-20, after issue 228 moved the flags of the commands it no longer handles into their command modules (`flow.py` 723 lines). `lanes.py` recounted on 2026-12-21, after issue 256 moved the step's state types and event readers into `step_state.py` (2227 lines). `lanes.py` recounted again on 2026-12-22, after issue 262 moved the cap decisions into `cap_rules.py` (2166 lines). `lanes.py` recounted again on 2026-12-22, after issue 257 moved the prompt and brief builders into `prompt_build.py` (1733 lines). `lanes.py` recounted again on 2026-12-22, after issue 258 moved the step's prompt methods into `prompt_lane.py` (1515 lines). `lanes.py` recounted again on 2026-12-23, after issue 259 moved the step's brief and read-only session methods into `brief_lane.py` (1290 lines). `lanes.py` recounted again on 2026-12-23, after issue 260 moved the in-step gate methods into `step_gates_lane.py` (1076 lines). `lanes.py` recounted again on 2026-12-23, after issue 261 moved the step's start-baseline and finish methods into `step_output_lane.py` (`lanes.py` 874 lines, under 1,000, so it has no row; the commit is this change's own). `config.py`, `config_edit.py` and `feature_lane.py` recounted on 2026-12-22 for issue 266, which moved the `vuln` block of `config.py` into `vuln_policy.py`. `feature_lane.py`, `state.py` and `pipeline.py` recounted on 2026-12-24 for issue 280, which made each a few lines shorter. Recounted on 2026-12-24 for the vuln batch (`docs/specs/agentflow-vuln-batch.md`), which moved lines out of `vuln.py` (988 lines, under 1,000, so it has no row) and `backlog.py`; the counts that had fallen were updated in the same pass. Rows 9 to 17 recounted on 2026-12-25, after both changes were merged. `state.py` and `hitl.py` recounted on 2026-12-25 for issue 281, which made each a few lines shorter. `config_edit.py` and `feature_lane.py` recounted on 2026-12-26 for `docs/specs/agentflow-settings-coverage.md`, which moved the menu groups into `config_groups.py`. `config.py` and `doctor.py` recounted on 2026-12-27 for issue 306, which moved the `gates` block into `gate_config.py` (`gates.py` is under 1,000, so it has no row). `backlog.py` recounted on 2026-12-29, after issue 324 moved the synced issues into `synced_issues.py` (1765 lines). `backlog.py` recounted on 2026-12-30, after issue 325 moved the card log and the form-card rules into `backlog_cards.py` (1444 lines). `backlog.py` recounted again on 2026-12-30, after issue 327 moved the display of other machines' claims into `claim_cards.py` (1662 lines). `backlog.py` recounted again on 2026-12-30, after both changes were merged (1341 lines).

| # | File name | LOC | Path |
|---:|---|---:|---|
| 1 | `graph_walk.py` | 1949 | `agentflow/graph_walk.py` |
| 2 | `feature_lane.py` | 1948 | `agentflow/feature_lane.py` |
| 3 | `dashboard.py` | 1886 | `agentflow/dashboard.py` |
| 4 | `config.py` | 1877 | `agentflow/config.py` |
| 5 | `gitops.py` | 1801 | `agentflow/gitops.py` |
| 6 | `graph_store.py` | 1626 | `agentflow/graph_store.py` |
| 7 | `state.py` | 1567 | `agentflow/state.py` |
| 8 | `config_edit.py` | 1540 | `agentflow/config_edit.py` |
| 9 | `retro.py` | 1423 | `agentflow/retro.py` |
| 10 | `hitl.py` | 1363 | `agentflow/hitl.py` |
| 11 | `views.py` | 1361 | `agentflow/views.py` |
| 12 | `backlog.py` | 1341 | `agentflow/backlog.py` |
| 13 | `graph.js` | 1334 | `agentflow/dashboard_ui/graph.js` |
| 14 | `doctor.py` | 1315 | `agentflow/doctor.py` |
| 15 | `pipeline.py` | 1311 | `agentflow/pipeline.py` |
| 16 | `module_queue.py` | 1310 | `agentflow/module_queue.py` |
| 17 | `agents.py` | 1188 | `agentflow/agents.py` |
| 18 | `graph_map.js` | 1150 | `agentflow/dashboard_ui/graph_map.js` |
| 19 | `graph_http_script.py` | 1136 | `agentflow/graph_http_script.py` |