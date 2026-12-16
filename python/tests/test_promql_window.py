"""Strict configuration checks reject incomparable PromQL ranges."""

import pytest

from sentinel.tools.observability import ObservabilityConfig
from sentinel.tools.promql_window import validate_query_window


def test_matching_composite_ranges_ignore_brackets_in_quoted_labels():
    validate_query_window(
        'sum(increase(http_requests_total{route=~"/[a-z]+"}[4m60s]))', 5
    )


@pytest.mark.parametrize(
    "query",
    [
        "sum(increase(http_requests_total[10m]))",
        "sum(rate(http_requests_total[5m:1m]))",
        "sum(increase(http_requests_total[5m] offset 1m))",
        "sum(increase(http_requests_total[5m] @ 123))",
        "sum(http_requests_total)",
        "sum(increase(http_requests_total[5m])) + rate(other[10m])",
    ],
)
def test_strict_window_rejects_unsupported_or_mismatched_queries(query):
    with pytest.raises(ValueError):
        validate_query_window(query, 5)


def test_strict_config_reports_the_offending_route_query():
    config = {
        "service": "my-api",
        "prometheus_url": "https://metrics.example.test",
        "loki_url": "https://logs.example.test",
        "health_query": "up",
        "total_requests_query": "sum(increase(requests[5m]))",
        "failed_requests_query": "sum(increase(failures[5m]))",
        "latency_p95_query": "histogram_quantile(0.95, sum(rate(bucket[5m])))",
        "logs_query": '{job="my-api"}',
        "window_minutes": 5,
        "strict_query_windows": True,
        "route_analysis": {
            "route_label": "route",
            "allowed_routes": ["/checkout"],
            "total_requests_query": "sum by (route) (increase(requests[5m]))",
            "failed_requests_query": "sum by (route) (increase(failures[10m]))",
            "latency_p95_query": "sum by (route) (rate(bucket[5m]))",
        },
    }
    with pytest.raises(ValueError, match="route_analysis.failed_requests_query"):
        ObservabilityConfig.model_validate(config)
    config["route_analysis"]["failed_requests_query"] = (
        "sum by (route) (increase(failures[5m]))"
    )
    assert ObservabilityConfig.model_validate(config).strict_query_windows
