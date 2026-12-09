# K9d-topology: gateway fixtures

Toy Envoy configurations for `graph_gateway.extract` (`agentflow/tests/test_graph_gateway.py`). Every host, address and
port in them is made up and must never reach the facts (a test checks it).

- `envoy.yaml`: five routes the reader keeps (a prefix with a rewrite, a prefix, an exact path, a separated prefix, a
  prefix with a longer path), then one of each kind it drops: a regex match, a regex rewrite, a weighted cluster, a
  cluster header, a redirect, a direct response, a cluster written as a host name, and a route a former one shadows.
- `edge.envoy.json`: four of the same routes in one line of JSON (so each route's line is 1).
