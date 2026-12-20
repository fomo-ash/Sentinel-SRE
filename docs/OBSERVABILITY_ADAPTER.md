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
  "cpu_utilization_query": "avg(process_cpu_utilization{job=\"my-api\"})",
  "logs_query": "{job=\"my-api\"}",
  "window_minutes": 5,
  "strict_query_windows": true,
  "max_sample_age_seconds": 60,
  "max_metric_skew_seconds": 30,
  "minimum_request_count": 30,
  "impact_policy": {
    "scope": "service",
    "window_minutes": 5,
    "minimum_request_count": 30,
    "sev2_error_ratio": 0.05,
    "sev1_error_ratio": 0.20,
    "sev2_p95_seconds": 0.5,
    "sev1_p95_seconds": 2.0
  },
  "diagnosis_policy": {
    "dependency_components": ["database"],
    "cpu_saturation_ratio": 0.9
  }
}
```

The query names are examples, not universal defaults. The configured service must match `--service`. `health_query` must produce one scalar vector result with `1` for healthy or `0` for unhealthy. Each metric query must produce one vector result. A missing vector produces no evidence. The error ratio is `failed_requests / total_requests` only when both counts are present and `total_requests > 0`; invalid or negative counts fail the read. The p95 value is calculated by the configured PromQL expression and labeled `source-calculated p95`. Sentinel displays `calculated: failed / total` for the ratio. Queries and the window are chosen by the operator, never taken from incident text.

Each Prometheus sample must be no older than `max_sample_age_seconds`. The health evidence uses its actual sample timestamp. Metric evidence includes the query window start and end, source sample time, and total request count. Metric samples more than `max_metric_skew_seconds` apart fail the metrics read as `incompatible_window`. Sentinel withholds the error ratio and p95 when the total request count is missing or below `minimum_request_count`, and adds a quality note to the report. Missing failed counts withhold the ratio; p95 can still appear when request volume is sufficient. A configured query returning no sample is different from a measured zero. Loki entries outside the selected window fail as `stale`; a window with no matching logs produces a quality note.

Set `strict_query_windows` to `true` to check the range selectors in all configured request-count and p95 PromQL expressions, including route expressions. Each selector must equal `window_minutes`; mixed ranges, subqueries, `offset`, and `@` modifiers fail configuration validation before any network read. This conservative check is opt-in for compatibility with existing configurations and advanced PromQL. It strips quoted label values before scanning brackets. It does not parse complete PromQL or prove that the selectors cover the same service, labels, status classes, or source data. The result checks still enforce sample freshness and time alignment. Review selectors and metric meaning before relying on comparisons.

`impact_policy` and `diagnosis_policy` are optional. The numbers above illustrate a service-specific choice, not packaged defaults. With `impact_policy`, both error ratio and p95 must be present, current, aligned, and above the minimum request count. Sentinel records `sev1` when either value meets its configured `sev1` threshold, otherwise `sev2` when either meets its `sev2` threshold. Below both thresholds or with insufficient data, severity stays `unknown`. A conflict between an explicit reported severity and the measured severity also stays `unknown` for review. The report lists the exact triggers and evidence IDs. This policy treats the configured queries as service-wide; it cannot infer how many users were affected or classify isolated `sev3` impact.

With `diagnosis_policy`, configured dependency components with timeout or connection-refused logs plus elevated errors become *plausible* hypotheses. A configured CPU utilization query at or above its threshold plus high p95 becomes another plausible hypothesis. The report cites evidence IDs and proposes a read-only check that could distinguish causes. Correlation does not become a supported root-cause claim, so the diagnosis remains `inconclusive` and cannot authorize remediation. Adjust the CPU query to return a ratio from 0 to 1 for your service; not all exporters expose the example metric or `component` log label.

Optional `--model-hypotheses` on `sentinel observe` adds up to three exploratory suggestions to those deterministic checks. Install the `llm` extra and set your own `OPENAI_API_KEY` and `SENTINEL_OPENAI_MODEL`. The model sees current evidence, quality notes, and the measured-impact assessment, so only opt in after reviewing the data your logs may contain. Sentinel validates the response shape, current-incident evidence IDs, and read-only check kind. It labels suggestions as plausible or insufficient evidence, keeps the formal diagnosis inconclusive, and never uses them to select an action. Invalid output or provider failure is reported while deterministic results remain available. The default path makes no provider call.

Each assessment now includes `reasoning`, `supporting_evidence_ids`, `contradicting_evidence_ids`, `missing_evidence`, and a linked `next_check` in JSON and the text report. The measured-impact assessment separately records `trigger_evidence_ids`, so a model suggestion cannot treat a merely present metric as elevated. A model suggestion is `plausible` only when it names a checked component, cites its unhealthy health check or component log, and that signal falls inside the window of a cited threshold-crossing metric. A healthy named-component check weakens the suggestion. Deterministic dependency and CPU rules also require aligned source windows for `plausible`. A local-source model run without a measured impact threshold can still suggest a next check, but its cause remains `insufficient_evidence`. These gates check the *reasoning trace*, not whether the cause is true; independent outcome review is still needed.

To find which routes changed, add the optional grouped `route_analysis` configuration from the [route analysis guide](ROUTE_ANALYSIS.md). It ranks bounded, allowlisted route templates and compares several sampled points without making one request per route. Route quality notes identify missing, stale, misaligned, low-volume, or conflicting samples. A route with instant and range values that disagree at the same timestamp is withheld; other routes and service metrics remain available.

From the `python` directory, run:

```powershell
.\.venv-win\Scripts\sentinel.exe observe --config C:\path\to\observability.json --id diag-my-api --service my-api --summary "API requests are slow" --format json
```

The ID must use the existing `diag-` namespace. This command makes read-only GET requests to `/api/v1/query` on Prometheus and `/loki/api/v1/query_range` on Loki. It uses the configured recent time window, limits logs to 20 by default, bounds responses to 256 KB, rejects redirects and stale Prometheus samples, and validates the resulting evidence before the graph uses it. Remote endpoints require HTTPS; loopback HTTP is allowed. HTTP proxy environment variables are ignored.

If a server accepts a Bearer token, put the token alone in a private file and pass `--prometheus-token-file` or `--loki-token-file`. Do not put tokens in the config file, incident description, or command line. The current adapter does not support every provider's authentication scheme. It does not query Grafana dashboards; it queries the underlying Prometheus and Loki APIs.

Without `impact_policy`, severity still uses report wording. Without `diagnosis_policy`, deterministic diagnosis still uses the narrow synthetic database-login mechanism. This adapter does not authorize or execute remediation. Route-specific causal validation, additional authentication schemes, calibrated evaluation, and real-project recovery remain later work in [NEXT_DIAGNOSTICS_PLAN.md](NEXT_DIAGNOSTICS_PLAN.md).

Sentinel floors the instant-query time to milliseconds before sending it to Prometheus. This keeps a returned evaluation timestamp inside the evidence window while preserving rejection of future samples.

### Optional named dependency health

Set `dependency_health_queries` to a map of up to ten lowercase dependency names and fixed PromQL instant queries, for example `{"redis":"cloudpix_dependency_ready{dependency=\"redis\"}"}`. Each query must return one numeric vector sample. Sentinel adds a named health check with its own cited evidence ID and source sample time. Missing or failed dependency queries become `unknown` checks with a quality note; the primary health read remains available. Configured query text never comes from incident content. A healthy dependency check can be cited as contradictory evidence against a model suggestion naming that dependency. Suggestions naming the same configured dependency, or using the same next-check component, are reduced to one. This lexical deduplication may hide distinct mechanisms and is not causal proof.
