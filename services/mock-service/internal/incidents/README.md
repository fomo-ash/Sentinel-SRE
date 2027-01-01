# Go incident store: fixtures, synthetic effect, and ledger

This package owns the observations returned by the Go HTTP service. Embedded JSON fixtures are loaded and validated at startup. The only mutable effect is a synthetic health overlay for `diag-db-auth`; it does not alter metrics, logs, a database, or any real service. With a configured bbolt path, a single committed record restores the receipt, consumed approval, and overlay after restart.

| File | Main types and functions | Responsibility |
| --- | --- | --- |
| `store.go` | `HealthCheck`, `HealthSnapshot`, `Store`, `ValidID`, `LoadHealth`, `loadStoreWithLogs`, `DefaultStore`, `Store.Health` | Defines incident identity and health shape. Load functions reject invalid/duplicate fixtures and mismatch across health, metrics, and logs. `DefaultStore` loads the embedded fixture set. `Health` returns a defensive copy, including the approved overlay if one exists. |
| `metrics.go` | `Metric`, `MetricsSnapshot`, `loadMetrics`, `Store.Metrics` | Validates numeric metric fixtures, units, and duration windows; returns defensive copies. A missing metric list is distinct from a measured zero. |
| `logs.go` | `LogEntry`, `LogSnapshot`, `loadLogs`, `Store.Logs` | Validates bounded timestamps and entries and returns defensive copies. Fixture logs contain observations, not answer labels. |
| `remediation.go` | `ApprovalRecord`, `RemediationRequest`, `RemediationReceipt`, `validApproval`, `Store.ApplyRemediation`, `Store.RemediationReceiptFor` | Enforces the allowlisted incident/action, proposal fingerprint, approved decision, and stable action ID. `ApplyRemediation` applies at most once for an exact request, rejects conflicts or approval reuse, and creates a receipt. `RemediationReceiptFor` supports replay reconciliation without a second effect. |
| `ledger.go` | `OpenDurableStore`, `durableLedger.commit`, `Store.LedgerIdentity`, `Store.Close` | Opens a private bbolt ledger and restores the prior synthetic state. The durable commit couples request, receipt, and overlay. Ledger identity binds Python execution intent and later reads to the same store; replacing the ledger cannot silently count as recovery. |

`fixtures/health_v1.json`, `metrics_v1.json`, and `logs_v1.json` are synthetic observations for six `diag-` IDs. `diag-db-auth` supports the narrow database-login mechanism and the only action. `diag-db-auth-alt` changes wording to expose a rule-coverage limitation. `diag-missing` deliberately has unknown/empty observations. Fixture timestamps are fixed; they are not current monitoring data.

## State and failure invariants

The store uses a lock for concurrent reads and action replay. An accepted action records the approval as consumed, so a second action ID cannot reuse it. An exact action replay returns the original receipt. A conflicting replay fails rather than changing the simulated outcome. In durable mode, the ledger must remain paired with the Python checkpoint; deleting or replacing one side creates an unresolved recovery condition. The health overlay is verified by a separate read through the Python graph.

`store_test.go`, `metrics_test.go`, and `logs_test.go` check fixture validation and defensive copies. `remediation_test.go` checks one effect across concurrent replay and conflict paths. The HTTP tests in [`api`](../api/README.md) check the external contract. The [mock-service guide](../../README.md) documents setup and endpoints.
