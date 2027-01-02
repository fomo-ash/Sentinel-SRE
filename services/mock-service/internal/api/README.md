# Go HTTP API: routes and access checks

This package is the transport boundary for the loopback mock service. It parses requests, calls the incident store, and returns bounded JSON or fixed error codes. Business rules and deduplication live in [`incidents`](../incidents/README.md). Read routes do not grant action authority.

| File | Main functions | Route behavior |
| --- | --- | --- |
| `health.go` | `NewHandler`, `NewWorkflowHandler`, `requireWorkflow` | Builds the mux. Process `GET /health` reports only whether the process is serving; it is independent of any incident's health. `NewWorkflowHandler` wraps mutation and receipt routes with the configured workflow credential. Read-only incident routes remain loopback-accessible without it. |
| `diagnostics.go` | `incidentHealthHandler` | Serves `GET /incidents/{id}/health` from the fixture store or the approved synthetic overlay. Validates IDs, returns fixed invalid/not-found errors, and never changes state. |
| `metrics.go` | `incidentMetricsHandler` | Serves the fixed incident metrics snapshot. It does not scrape Prometheus or expose process instrumentation. |
| `logs.go` | `incidentLogsHandler`, `writeLogError` | Serves fixed synthetic entries with a default limit of 20 and a maximum of 50. Invalid limits and IDs get fixed JSON errors. Empty entries mean no observations, not healthy behavior. |
| `remediation.go` | `remediationHandler`, `remediationReceiptHandler`, `checkLedger`, `remediationStatus` | Accepts the one allowlisted local action only with a complete approval-bound request and workflow credential. It rejects unknown fields, malformed or mismatched approval, wrong target, changed action replay, and wrong ledger identity. Receipt GET can recover an earlier committed action without repeating it. HTTP status/error mapping is explicit so the Python client can distinguish rejection from an unknown outcome. |

## HTTP request path

The handler validates method and path before calling the store. Diagnostic GETs return defensive snapshot copies. Action POST validates credential, request shape, proposal and approval bindings, and ledger identity before `Store.ApplyRemediation`. An exact replay returns the prior receipt. A different body for an existing action ID or reuse of an approval is a conflict. Python must still independently verify the returned receipt and fresh health; an HTTP success is not the graph's final recovery verdict.

The route split is visible in `health.go`:

```go
mux.Handle("GET /incidents/{id}/health", incidentHealthHandler(store))
mux.Handle("GET /incidents/{id}/metrics", incidentMetricsHandler(store))
mux.Handle("GET /incidents/{id}/logs", incidentLogsHandler(store))
mux.Handle("POST /incidents/{id}/remediations", requireWorkflow(token, remediationHandler(store)))
```

The first three routes supply the user's `Observed evidence` section in a demo. The POST route requires the private workflow token and is reached only by an approved simulated graph run. The router's `GET /health` is process health; it is not an incident diagnosis.

## Tests beside these files

`health_test.go`, `diagnostics_test.go`, `metrics_test.go`, and `logs_test.go` exercise read contracts, bad IDs, and response behavior. `remediation_test.go` covers credential enforcement, replay, receipt lookup, invalid bodies, conflicts, and recovery after a lost response. Run `go test -count=1 ./...` from `services/mock-service`. The [Go store guide](../incidents/README.md) explains the state behind these handlers.
