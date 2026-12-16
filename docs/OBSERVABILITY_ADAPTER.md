# Read a project's Prometheus metrics and Loki logs

`sentinel observe` runs the existing read-only investigation against configured Prometheus and Loki HTTP APIs. Your application must already publish metrics and send logs to these systems. Sentinel does not install instrumentation or discover query names automatically.

Create `observability.json` outside the repository with queries adapted to your application's metric and label names:

```json
{
  "service": "my-api",
  "prometheus_url": "http://127.0.0.1:9090",
  "loki_url": "http://127.0.0.1:3100",
  "health_query": "min(up{job=\"my-api\"})",
  "total_requests_query": "sum(increase(http_requests_total{job=\"my-api\"}[5m]))",
  "failed_requests_query": "sum(increase(http_requests_total{job=\"my-api\",status=~\"5..\"}[5m]))",
  "latency_p95_query": "histogram_quantile(0.95, sum by (le) (rate(http_request_duration_seconds_bucket{job=\"my-api\"}[5m])))",
  "logs_query": "{job=\"my-api\"}",
  "window_minutes": 5,
  "max_sample_age_seconds": 60,
  "max_metric_skew_seconds": 30,
  "minimum_request_count": 30
}
```

The query names are examples, not universal defaults. The configured service must match `--service`. `health_query` must produce one scalar vector result with `1` for healthy or `0` for unhealthy. Each metric query must produce one vector result. A missing vector produces no evidence. The error ratio is `failed_requests / total_requests` only when both counts are present and `total_requests > 0`; invalid or negative counts fail the read. The p95 value is calculated by the configured PromQL expression and labeled `source-calculated p95`. Sentinel displays `calculated: failed / total` for the ratio. Queries and the window are chosen by the operator, never taken from incident text.

Each Prometheus sample must be no older than `max_sample_age_seconds`. The health evidence uses its actual sample timestamp. Metric evidence includes the query window start and end, source sample time, and total request count. Metric samples more than `max_metric_skew_seconds` apart fail the metrics read as `incompatible_window`. Sentinel withholds the error ratio and p95 when the total request count is missing or below `minimum_request_count`, and adds a quality note to the report. Missing failed counts withhold the ratio; p95 can still appear when request volume is sufficient. A configured query returning no sample is different from a measured zero. Loki entries outside the selected window fail as `stale`; a window with no matching logs produces a quality note.

These checks validate query results and the declared window. Sentinel cannot inspect the PromQL itself to prove that each configured expression actually uses the same range or the same route labels. Configure matching selectors and ranges for your service before relying on comparisons.

From the `python` directory, run:

```powershell
.\.venv-win\Scripts\sentinel.exe observe --config C:\path\to\observability.json --id diag-my-api --service my-api --summary "API requests are slow" --format json
```

The ID must use the existing `diag-` namespace. This command makes read-only GET requests to `/api/v1/query` on Prometheus and `/loki/api/v1/query_range` on Loki. It uses the configured recent time window, limits logs to 20 by default, bounds responses to 256 KB, rejects redirects and stale Prometheus samples, and validates the resulting evidence before the graph uses it. Remote endpoints require HTTPS; loopback HTTP is allowed. HTTP proxy environment variables are ignored.

If a server accepts a Bearer token, put the token alone in a private file and pass `--prometheus-token-file` or `--loki-token-file`. Do not put tokens in the config file, incident description, or command line. The current adapter does not support every provider's authentication scheme. It does not query Grafana dashboards; it queries the underlying Prometheus and Loki APIs.

Current severity still uses report wording. Current deterministic diagnosis still supports only the synthetic API database-login rejection mechanism and will usually be inconclusive for real project data. This adapter does not authorize or execute remediation. Route-level grouping, configurable objectives, richer diagnosis, additional authentication schemes, and real-project recovery are later phases in [NEXT_DIAGNOSTICS_PLAN.md](NEXT_DIAGNOSTICS_PLAN.md).
