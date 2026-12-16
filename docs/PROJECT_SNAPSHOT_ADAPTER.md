# Probe an API or analyze exported project snapshots

If your API is reachable, you can measure one response without preparing files:

```powershell
.\.venv-win\Scripts\sentinel.exe probe --url https://your-service.example.com/health
```

`probe` sends one GET, reports HTTP status and elapsed time, does not follow redirects or save the response body, and strips query parameters from displayed output. It accepts HTTPS or loopback HTTP, with no credentials embedded in the URL. A single response can confirm that a request failed or was slow. It cannot identify the cause, user impact, error ratio, or p95 latency. To analyze those, the service must expose diagnostic data through an adapter, or you can export the three snapshots below. The probe does not call the incident graph or approve actions.

The `analyze` command accepts read-only snapshots exported from another project. It runs the existing bounded investigation and deterministic diagnosis locally. It does not query a live system. Exporting or redacting the data is the user's responsibility. No workflow action is available from this command.

Create a directory containing exactly the three named files below. Each file is a single JSON object, at most 256,000 bytes. Use the same `incident_id` and `service` in all three. The incident ID must match `diag-` followed by lowercase letters, digits, and hyphen-separated segments. Use a timezone-aware ISO 8601 `observed_at`. Metrics are supplied observations; Sentinel does not recalculate ratios or percentiles from source data yet.

`health.json`:

```json
{
  "incident_id": "diag-my-api",
  "service": "my-api",
  "observed_at": "2026-12-16T10:00:00Z",
  "status": "degraded",
  "checks": [
    {"id": "readiness", "status": "degraded", "detail": "Readiness probe exceeded its local target."}
  ]
}
```

`metrics.json`:

```json
{
  "incident_id": "diag-my-api",
  "service": "my-api",
  "observed_at": "2026-12-16T10:00:00Z",
  "metrics": [
    {"id": "http_error_ratio", "name": "http_error_ratio", "value": 0.12, "unit": "ratio", "window": "5m"},
    {"id": "request_latency_p95_seconds", "name": "request_latency_p95_seconds", "value": 1.9, "unit": "seconds", "window": "5m"}
  ]
}
```

`logs.json`:

```json
{
  "incident_id": "diag-my-api",
  "service": "my-api",
  "observed_at": "2026-12-16T10:00:00Z",
  "entries": [
    {"id": "request-timeout", "timestamp": "2026-12-16T09:59:30Z", "component": "api", "level": "error", "message": "Request exceeded deadline."}
  ]
}
```

Run from the `python` directory with the installed CLI:

```powershell
.\.venv-win\Scripts\sentinel.exe analyze --snapshot-dir ..\examples\project-snapshot --id diag-my-api --service my-api --summary "API requests are slow"
```

The `examples/project-snapshot` directory is fictional sample data included in this repository. For your own project, replace it with a directory of exported snapshots:

```powershell
.\.venv-win\Scripts\sentinel.exe analyze --snapshot-dir C:\path\to\snapshots --id diag-my-api --service my-api --summary "API requests are slow"
```

Add `--format json` for machine-readable output. Every item cites `file:health.json`, `file:metrics.json`, or `file:logs.json` and its item ID. The command checks exact incident and service identity, bounded item counts, numeric values, timestamps, duplicate IDs, and log chronology. Missing or invalid files are reported as diagnostic read failures; they do not become evidence. The source directory files are not modified.

Severity still comes from the reported impact phrases in `--summary`, not the snapshot metrics. Diagnosis still supports only the narrow API database login rejection mechanism from the synthetic policy, so most real project inputs will be inconclusive. Staleness, compatible metric windows, service objectives, broad causal rules, and live adapters are planned in [NEXT_DIAGNOSTICS_PLAN.md](NEXT_DIAGNOSTICS_PLAN.md).
