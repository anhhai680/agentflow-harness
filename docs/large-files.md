# Large files in agentflow (LOC > 1000)

Tracked engine files under `agentflow/` (excluding `agentflow/tests/`) with more than 1,000 lines, largest first. Counted with `wc -l` on 2026-12-14 at commit `2c6196d8`. `flow.py` recounted on 2026-12-17 at commit `59064cc3`, after issue 224 moved its shared helpers into `cli_context.py`.

| # | File name | LOC | Path |
|---:|---|---:|---|
| 1 | `flow.py` | 2387 | `agentflow/flow.py` |
| 2 | `lanes.py` | 2370 | `agentflow/lanes.py` |
| 3 | `backlog.py` | 2289 | `agentflow/backlog.py` |
| 4 | `config.py` | 2098 | `agentflow/config.py` |
| 5 | `feature_lane.py` | 1971 | `agentflow/feature_lane.py` |
| 6 | `graph_walk.py` | 1949 | `agentflow/graph_walk.py` |
| 7 | `dashboard.py` | 1891 | `agentflow/dashboard.py` |
| 8 | `gitops.py` | 1801 | `agentflow/gitops.py` |
| 9 | `config_edit.py` | 1699 | `agentflow/config_edit.py` |
| 10 | `graph_store.py` | 1626 | `agentflow/graph_store.py` |
| 11 | `state.py` | 1571 | `agentflow/state.py` |
| 12 | `retro.py` | 1424 | `agentflow/retro.py` |
| 13 | `hitl.py` | 1368 | `agentflow/hitl.py` |
| 14 | `views.py` | 1367 | `agentflow/views.py` |
| 15 | `pipeline.py` | 1347 | `agentflow/pipeline.py` |
| 16 | `doctor.py` | 1340 | `agentflow/doctor.py` |
| 17 | `graph.js` | 1334 | `agentflow/dashboard_ui/graph.js` |
| 18 | `module_queue.py` | 1311 | `agentflow/module_queue.py` |
| 19 | `agents.py` | 1273 | `agentflow/agents.py` |
| 20 | `graph_map.js` | 1150 | `agentflow/dashboard_ui/graph_map.js` |
| 21 | `graph_http_script.py` | 1136 | `agentflow/graph_http_script.py` |
| 22 | `vuln.py` | 1087 | `agentflow/vuln.py` |
| 23 | `gates.py` | 1066 | `agentflow/gates.py` |
