# Inspect a local API without Prometheus or Loki

`sentinel inspect` runs the existing read-only investigation graph against a configured loopback HTTP health endpoint. A JSON metrics endpoint and a local JSONL log file are optional. The default command needs no model package or key and does not expose a remediation route.

Save a local config such as:

```json
{
  "service": "tcs-api",
  "health_url": "http://127.0.0.1:8000/health",
  "health_status_field": "status",
  "healthy_values": ["ok"],
  "unhealthy_values": ["no_model", "error"]
}
```

Run:

```powershell
sentinel inspect --config C:\path\to\local-sources.json --id diag-tcs-check --service tcs-api --summary "Planning API unavailable" --format json
```

The health response must be a JSON object when `health_status_field` is set. That field is a dotted object path, such as `status` or `health.state`, not executable code or general JSONPath. A mapped value becomes `healthy` or `unhealthy`; a missing or unmapped value becomes `unknown` with a quality note. A server error is `unhealthy`; missing endpoints, redirects, malformed JSON, timeouts, and transport failures are separate diagnostic failures. Set `health_status_field` to `null` to use HTTP status alone. The adapter only accepts loopback HTTP, makes GET requests without redirects or credentials, and caps each JSON response at 64 KB.

Optional metrics can map numeric fields from one JSON object:

```json
{
  "service": "my-api",
  "health_url": "http://127.0.0.1:8000/health",
  "metrics_url": "http://127.0.0.1:8000/stats",
  "metrics": [
    {"id": "queue_depth", "field": "runtime.queue_depth", "unit": "jobs", "window": "instant"}
  ]
}
```

Metric values are source-supplied; Sentinel does not derive an error ratio or p95 from them. Missing or nonnumeric configured fields become quality notes. A metric without a source sample timestamp has unverified freshness and cannot establish duration or user impact. A broken configured metrics endpoint produces a diagnostic failure without erasing valid health evidence.

`logs_file` may point to an operator-owned UTF-8 JSONL file, either absolute or relative to the config. Each nonblank line must have a timezone-aware `timestamp`, `level` (`debug`, `info`, `warn`, or `error`; `warning` is normalized to `warn`), and `message`; `component` is optional and defaults to the configured service. The file must be a regular file, not a symlink, and no larger than 256 KB. Sentinel keeps at most 20 entries from the configured `log_window_minutes` (default 5). Malformed or future-dated entries fail the log read. Review and redact logs before using a cloud model.

With `sentinel-sre[llm]` installed and your own `OPENAI_API_KEY` and `SENTINEL_OPENAI_MODEL` set, add `--model-hypotheses` for cited read-only suggestions. The model receives current evidence and quality notes; it cannot set severity, confirm a cause, or authorize an action. An absent model configuration fails before any diagnostic read. Missing optional metrics or logs are stated in `quality_notes`, and the formal diagnosis may remain inconclusive.

This adapter is local by design. For remote services with Prometheus and Loki, use [`sentinel observe`](OBSERVABILITY_ADAPTER.md). For offline exports, use [`sentinel analyze`](PROJECT_SNAPSHOT_ADAPTER.md). The Tcs-day pilot can use its existing `/health` route without changing project code; it currently has no aggregate metrics or structured JSONL log feed for this adapter.

The [local measurement review](LOCAL_SOURCES_REVIEW.md) records ten repeated reads in each of two controlled Tcs-day states and distinguishes improved access from unmeasured diagnosis quality.
