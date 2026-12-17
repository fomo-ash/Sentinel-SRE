# Route analysis and sampled trends

Add `route_analysis` to the `observability.json` used by `sentinel observe`. Your application must export a stable, templated route label such as `/orders/{id}` in its Prometheus request metrics. Configure the three grouped expressions for the same service, route label, and measurement window:

```json
"route_analysis": {
  "route_label": "route",
  "allowed_routes": ["/checkout", "/orders/{id}", "/health"],
  "total_requests_query": "sum by (route) (increase(http_requests_total{job=\"my-api\"}[5m]))",
  "failed_requests_query": "sum by (route) (increase(http_requests_total{job=\"my-api\",status=~\"5..\"}[5m]))",
  "latency_p95_query": "histogram_quantile(0.95, sum by (route, le) (rate(http_request_duration_seconds_bucket{job=\"my-api\"}[5m])))",
  "max_routes": 10,
  "trend_points": 5
}
```

This is a JSON fragment to place inside the larger [observability configuration](OBSERVABILITY_ADAPTER.md). Adjust metric names, labels, and queries to your instrumentation. Set `strict_query_windows` to `true` at the top level to reject mismatched range selectors in the service and route queries before connecting. `allowed_routes` must explicitly list the route templates Sentinel may report, with at most 50 entries. Sentinel never builds PromQL from incident text or raw URLs. It accepts at most 100 returned series per query, ranks at most 20 routes, and limits trend points to 3–8. Unknown routes in query results are ignored. Raw IDs such as `/orders/123` should be normalized to `/orders/{id}` by your instrumentation before use.

Sentinel makes three grouped instant queries and, when routes qualify, three grouped range queries for route analysis. The number of queries does not grow with the number of allowlisted routes. It queries all configured routes together and selects only those with current total requests at or above `minimum_request_count`. It ranks candidates by failed request count, then error ratio, then route name. For each selected route it reports:

- `error_ratio = failed_requests / total_requests`, plus the numerator, denominator, p95, source reference, and source sample time.
- A bounded list of matched range samples with their timestamps, request counts, error ratios, p95 values, and whether either value crossed the configured `sev2` threshold.
- `breached_all_sampled_points`, `breached_some_sampled_points`, or `no_sampled_breach` when an impact policy is configured. Missing or low-volume points yield `insufficient_data`. Without an impact policy, the trend is `not_configured`.

“All sampled points” does not prove a continuous breach between samples. Each configured PromQL expression is evaluated at each range point, so a `[5m]` expression is a rolling five-minute calculation. Strict window checks verify supported range-selector durations, but cannot prove equivalent labels or source data. A missing or malformed route query adds a quality note and leaves service-wide metrics available. Quality notes distinguish missing current measurements, stale or misaligned samples, low traffic, incomplete trends, and a disagreement between instant and range values at the same timestamp. An affected route is withheld without erasing other valid routes. The route findings are read-only and do not set severity or authorize actions. The current live diagnosis rules still use service-wide evidence, so a route finding alone is not a causal claim.
