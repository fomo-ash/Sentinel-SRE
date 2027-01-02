# Tools: validated I/O boundaries

These files turn outside responses into the `DiagnosticClient` contract consumed by the investigation graph. A client returns a validated health, metrics, or logs snapshot for a requested incident and service, or raises `DiagnosticReadError` with a fixed category. The graph, rather than an individual client, owns read order, retry counts, and the total call budget. The action client is separate and is reachable only from the explicit approved synthetic route.

## Shared contracts and local data

| File | Main functions or classes | What it does and what it rejects |
| --- | --- | --- |
| `diagnostics.py` | `DiagnosticClient`, `DiagnosticReadError`, `validate_diagnostic_request`, `validate_diagnostic_response`, `HTTPDiagnosticClient.read`, `read_bound_health` | Defines strict Pydantic shapes for health checks, metrics, logs, routes, and timestamps. Request validation checks the synthetic incident ID and service. Response validation checks shape and identity before evidence enters state. The HTTP client allows the fixed read routes on a loopback mock origin, maps timeouts/unavailability/not-found/malformed replies to fixed errors, and offers a ledger-bound post-action health read for verification. |
| `snapshot_files.py` | `SnapshotDirectoryClient.read` | Reads `health.json`, `metrics.json`, and `logs.json` from an operator-supplied directory. It caps file size and validates each snapshot through the shared contract. It never connects to a service or offers an action. |
| `local_sources.py` | `LocalSourceConfig`, `MetricField`, `load_local_source_config`, `LocalSourceClient.read`, `_health`, `_metrics`, `_logs` | Configures a loopback health JSON endpoint, optional metrics JSON fields, and an optional local JSONL log file. `_local_url` restricts HTTP origins to loopback. `_field` reads bounded dotted field paths rather than executing expressions. The client maps configured values into snapshots, annotates absent optional data, rejects bad reads and malformed/future logs, and exposes no remediation path. |
| `api_probe.py` | `probe_api` | Makes one bounded GET to HTTPS or loopback HTTP, reports status and elapsed time, and does not save the body or enter the graph. It cannot infer severity or cause from one response. |

## Live observability

| File | Main functions or classes | What it does and what it rejects |
| --- | --- | --- |
| `observability.py` | `ObservabilityConfig`, `load_observability_config`, `ObservabilityClient.read`, `_get`, `_prom_value` | Validates fixed PromQL/LogQL and service policy configuration. Remote origins require HTTPS; bearer tokens come from explicitly named files. `_get` bounds and validates HTTP responses without redirects or ambient proxy settings. `_prom_value` checks instant-query values and source time. `read` assembles health, request counts, error ratio, p95, optional CPU/dependency checks, logs, provenance, and quality notes for the requested incident. Missing values remain missing, not zero. |
| `route_analysis.py` | `RouteAnalysisConfig`, `analyze_routes`, `_series`, `_point`, `_quality_notes` | Validates configured route templates and bounded grouped Prometheus responses. It ranks eligible routes by failed requests, keeps compact sampled trends, and explains exclusion reasons. Inconsistent, stale, sparse, or unexpected route data is withheld while valid service metrics survive. Route findings do not set cause or action authority. |
| `promql_window.py` | `validate_query_window`, `_unquote` | Optional conservative check that supported range selectors match the declared window. Rejects unsupported constructs such as subqueries, offsets, or `@` modifiers when strict mode is selected. It does not parse all PromQL or prove semantic equivalence. |

## MCP and synthetic action

| File | Main functions or classes | What it does and what it rejects |
| --- | --- | --- |
| `diagnostic_mcp.py` | `build_server`, `MCPDiagnosticClient.read`, `main` | Exposes health, metrics, and logs as read-only MCP stdio tools. The synchronous graph adapter launches the stdio server, revalidates returned snapshots and identity, and maps transport failures to diagnostic categories. There is no MCP approval or action tool. |
| `remediation.py` | `RemediationClient`, `DurableRemediationClient`, `HTTPRemediationClient.get_ledger_id`, `get_receipt`, `execute` | Defines the separate local action protocol. It validates action IDs, approval-bound payloads, receipts, and ledger identity. The HTTP implementation uses a private workflow token for Go mutation and receipt routes. A lost response is reconciled through receipt lookup; a write outcome that cannot be known is reported as unknown instead of blindly retried. Only the graph's approved route may call `execute`. |
| `__init__.py` | Package marker | Keeps tool imports side-effect free. |

## Trust boundary

An adapter may report a measurement or a read failure, but cannot make a causal finding or decide severity on its own. That happens in [`nodes/`](../nodes/README.md) after validated evidence is checkpointed. User-controlled summaries never become URLs, PromQL, file paths, or action names. For the exact operator config formats, see [snapshots](../../../../docs/PROJECT_SNAPSHOT_ADAPTER.md), [local sources](../../../../docs/LOCAL_SOURCES.md), and [Prometheus/Loki](../../../../docs/OBSERVABILITY_ADAPTER.md).

### Follow a `read()` result

Every graph diagnostic call names a kind (`health`, `metrics`, or `logs`), incident ID, and service. `validate_diagnostic_request` rejects an invalid target before I/O. The selected client's `read()` returns a snapshot with matching identity and a source observation time. `validate_diagnostic_response` rejects wrong identity, malformed timestamps, unexpected values, or oversized lists before the graph turns anything into evidence. A failed request uses `DiagnosticReadError` (`timeout`, `unavailable`, `incident_not_found`, or `invalid_response`); the graph records it separately and retries only eligible transient failures.

For Prometheus/Loki, `ObservabilityClient.read` combines separately queried values only when the source times and configured windows permit the calculation. It does not present missing request counts as zero traffic. Optional `analyze_routes` may produce per-route evidence and exclusions without discarding sound service-level metrics. For local APIs, `LocalSourceClient` maps explicitly configured JSON fields and JSONL entries; its optional sources can be absent, but malformed configured sources remain visible as failures. A snapshot directory reads the same contract from files without contacting a live target.

The action client has a different method set: `get_ledger_id`, `get_receipt`, and `execute`. The graph's execution node uses the first two to establish ledger identity and reconcile a possible earlier write. Only a valid, persisted, approved simulated workflow calls `execute`. This separation is why a diagnostic MCP tool or a model suggestion cannot mutate the mock service.

The snapshot adapter illustrates the boundary in a small block from `snapshot_files.py`:

```python
_FILENAMES = {"health": "health.json", "metrics": "metrics.json", "logs": "logs.json"}
data["source_type"] = "snapshot"
return validate_diagnostic_response(kind, incident_id, service, data, limit=limit)
```

The real `read` method checks the file type, symlink status, size, and JSON shape before those last two lines. After `sentinel analyze`, the user sees source references marked as snapshots and the same evidence/diagnosis report as a demo. A wrong incident ID in one file is rejected at this boundary, so it cannot be cited as current evidence.
