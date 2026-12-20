"""Configured live reads feed validated graph evidence without writes."""

import argparse
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from sentinel import app, cli
from sentinel.graph import build_graph
from sentinel.nodes.evaluate import _as_evidence
from sentinel.tools.diagnostics import DiagnosticReadError
from sentinel.tools.observability import (
    ObservabilityClient,
    ObservabilityConfig,
    load_observability_config,
)

NOW = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)


def _config(*, impact=False, diagnosis=False):
    options = {}
    if impact:
        options["impact_policy"] = {
            "scope": "service",
            "window_minutes": 5,
            "minimum_request_count": 30,
            "sev2_error_ratio": 0.05,
            "sev1_error_ratio": 0.2,
            "sev2_p95_seconds": 0.5,
            "sev1_p95_seconds": 2.0,
        }
    if diagnosis:
        options["diagnosis_policy"] = {
            "dependency_components": ["database"],
            "cpu_saturation_ratio": 0.9,
        }
        options["cpu_utilization_query"] = "cpu_query"
    return ObservabilityConfig(
        service="my-api",
        prometheus_url="https://metrics.example.test",
        loki_url="https://logs.example.test",
        health_query="up_query",
        total_requests_query="total_query",
        failed_requests_query="failed_query",
        latency_p95_query="latency_query",
        logs_query='{job="my-api"}',
        window_minutes=5,
        **options,
    )


def _transport(
    *,
    stale=False,
    unauthorized=False,
    total=100,
    failed=12,
    latency_skew=0,
    log_component="api",
    log_message="request timeout",
    cpu=0.95,
):
    calls = []

    def respond(request):
        calls.append((request.method, request.url.path))
        if unauthorized:
            return httpx.Response(401)
        if request.url.path == "/api/v1/query":
            values = {
                "up_query": 1,
                "total_query": total,
                "failed_query": failed,
                "latency_query": 1.9,
                "cpu_query": cpu,
                "redis_query": 0,
                "postgres_query": 1,
            }
            query = request.url.params["query"]
            timestamp = NOW.timestamp() - (
                600 if stale else latency_skew if query == "latency_query" else 0
            )
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "vector",
                        "result": [
                            {"metric": {}, "value": [timestamp, str(values[query])]}
                        ],
                    },
                },
            )
        if request.url.path == "/loki/api/v1/query_range":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "streams",
                        "result": [
                            {
                                "stream": {
                                    "component": log_component,
                                    "level": "error",
                                },
                                "values": [
                                    [
                                        str(int((NOW.timestamp() - 30) * 1e9)),
                                        log_message,
                                    ]
                                ],
                            }
                        ],
                    },
                },
            )
        raise AssertionError("Unexpected endpoint")

    return httpx.MockTransport(respond), calls


def test_observability_client_runs_read_only_graph_and_calculates_ratio():
    transport, calls = _transport()
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        graph = build_graph(diagnostic_client=client)
        result = graph.invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "observability-test",
                    "investigation_mode": "simulated",
                }
            },
        )
    assert result["tool_call_count"] == 3
    assert result["diagnosis"]["status"] == "inconclusive"
    assert any(
        item["observation"].startswith(
            "http_error_ratio=0.12 ratio over 5m (calculated: 12 / 100)"
        )
        and "total_requests=100" in item["observation"]
        for item in result["evidence"]
    )
    assert {item["source_ref"].split(":", 1)[0] for item in result["evidence"]} == {
        "prometheus",
        "loki",
    }
    assert len(calls) == 5
    assert all(method == "GET" for method, _ in calls)


@pytest.mark.parametrize("problem", ["stale", "unauthorized"])
def test_observability_client_rejects_bad_metric_read(problem):
    transport, _ = _transport(
        stale=problem == "stale", unauthorized=problem == "unauthorized"
    )
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as failure:
            client.read("health", "diag-my-api", "my-api")
    assert failure.value.category == ("stale" if problem == "stale" else "unavailable")


def test_named_dependency_health_is_cited_without_changing_overall_status():
    config = ObservabilityConfig.model_validate(
        {
            **_config().model_dump(),
            "dependency_health_queries": {
                "redis": "redis_query",
                "postgres": "postgres_query",
            },
        }
    )
    transport, calls = _transport()
    with ObservabilityClient(config, transport=transport, now=NOW) as client:
        result = client.read("health", "diag-my-api", "my-api")
    assert result["status"] == "healthy"
    assert [(item["id"], item["status"]) for item in result["checks"]] == [
        ("availability", "healthy"),
        ("postgres", "healthy"),
        ("redis", "unhealthy"),
    ]
    assert len(calls) == 3


@pytest.mark.parametrize("failure", ["unavailable", "missing"])
def test_dependency_query_failure_keeps_primary_health(failure):
    config = ObservabilityConfig.model_validate(
        {
            **_config().model_dump(),
            "dependency_health_queries": {"redis": "redis_query"},
        }
    )
    base, _ = _transport()

    def respond(request):
        if request.url.params["query"] == "redis_query":
            if failure == "unavailable":
                return httpx.Response(503)
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {"resultType": "vector", "result": []},
                },
            )
        return base.handle_request(request)

    with ObservabilityClient(
        config, transport=httpx.MockTransport(respond), now=NOW
    ) as client:
        result = client.read("health", "diag-my-api", "my-api")
    assert result["status"] == "healthy"
    assert result["checks"][1]["status"] == "unknown"
    if failure == "unavailable":
        assert "unavailable" in result["quality_notes"][0]
    else:
        assert "no sample" in result["quality_notes"][0]


def test_dependency_evidence_uses_its_own_sample_time():
    config = ObservabilityConfig.model_validate(
        {
            **_config().model_dump(),
            "dependency_health_queries": {"redis": "redis_query"},
        }
    )
    base, _ = _transport()

    def respond(request):
        if request.url.params["query"] == "redis_query":
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "vector",
                        "result": [
                            {
                                "metric": {},
                                "value": [
                                    (NOW - timedelta(seconds=5)).timestamp(),
                                    "0",
                                ],
                            }
                        ],
                    },
                },
            )
        return base.handle_request(request)

    with ObservabilityClient(
        config, transport=httpx.MockTransport(respond), now=NOW
    ) as client:
        result = client.read("health", "diag-my-api", "my-api")
    evidence = _as_evidence(
        {"pending_check": {"kind": "health"}, "diagnostic_result": result}
    )
    redis = next(item for item in evidence if item["id"].endswith(":health:redis"))
    assert redis["observed_at"] == "2026-12-16T09:59:55Z"


@pytest.mark.parametrize("name", ["availability", "../redis", "REDIS"])
def test_dependency_health_query_names_are_bounded(name):
    with pytest.raises(ValueError):
        ObservabilityConfig.model_validate(
            {**_config().model_dump(), "dependency_health_queries": {name: "up"}}
        )


@pytest.mark.parametrize(
    ("sample_offset", "expected_category"), [(0, None), (0.01, "stale")]
)
def test_prometheus_millisecond_query_time_stays_in_window(
    sample_offset, expected_category
):
    now = datetime(2026, 12, 16, 10, 0, 0, 600, tzinfo=UTC)

    def respond(request):
        assert request.url.path == "/api/v1/query"
        query_time = float(request.url.params["time"])
        assert query_time == now.timestamp() - 0.0006
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [
                        {
                            "metric": {},
                            "value": [query_time + sample_offset, "1"],
                        }
                    ],
                },
            },
        )

    with ObservabilityClient(
        _config(), transport=httpx.MockTransport(respond), now=now
    ) as client:
        if expected_category is None:
            assert client.read("health", "diag-my-api", "my-api")["status"] == "healthy"
        else:
            with pytest.raises(DiagnosticReadError) as failure:
                client.read("health", "diag-my-api", "my-api")
            assert failure.value.category == expected_category


def test_prometheus_millisecond_samples_validate_in_metric_window():
    now = datetime(2026, 12, 16, 10, 0, 0, 600, tzinfo=UTC)
    values = {"total_query": "100", "failed_query": "12", "latency_query": "1.9"}

    def respond(request):
        query = request.url.params["query"]
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [
                        {
                            "metric": {},
                            "value": [float(request.url.params["time"]), values[query]],
                        }
                    ],
                },
            },
        )

    with ObservabilityClient(
        _config(), transport=httpx.MockTransport(respond), now=now
    ) as client:
        snapshot = client.read("metrics", "diag-my-api", "my-api")
    assert len(snapshot["metrics"]) == 2
    assert all(
        datetime.fromisoformat(metric["sampled_at"].replace("Z", "+00:00"))
        <= datetime.fromisoformat(metric["window_end"].replace("Z", "+00:00"))
        for metric in snapshot["metrics"]
    )


def test_observability_config_requires_https_for_remote_origin():
    with pytest.raises(ValueError):
        ObservabilityConfig.model_validate(
            {**_config().model_dump(), "prometheus_url": "http://example.com"}
        )


def test_zero_request_count_does_not_become_zero_error_ratio():
    transport, _ = _transport(total=0, failed=0)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        snapshot = client.read("metrics", "diag-my-api", "my-api")
    assert snapshot["metrics"] == []
    assert "below the configured minimum" in snapshot["quality_notes"][0]


def test_low_volume_quality_note_reaches_graph_report():
    transport, _ = _transport(total=5, failed=1)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        graph = build_graph(diagnostic_client=client)
        result = graph.invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "low-volume-test",
                    "investigation_mode": "simulated",
                }
            },
        )
    assert not any(item["kind"] == "metric" for item in result["evidence"])
    assert "below the configured minimum" in result["quality_notes"][0]


def test_misaligned_metric_samples_are_rejected():
    transport, _ = _transport(latency_skew=45)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as failure:
            client.read("metrics", "diag-my-api", "my-api")
    assert failure.value.category == "incompatible_window"


def test_metric_evidence_uses_source_sample_time():
    transport, _ = _transport(latency_skew=10)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        graph = build_graph(diagnostic_client=client)
        result = graph.invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "sample-time-test",
                    "investigation_mode": "simulated",
                }
            },
        )
    latency = next(
        item
        for item in result["evidence"]
        if item["id"].endswith(":request_latency_p95_seconds")
    )
    assert latency["observed_at"] == "2026-12-16T09:59:50Z"


def test_failed_count_above_total_rejects_metric_read():
    transport, _ = _transport(total=10, failed=12)
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as failure:
            client.read("metrics", "diag-my-api", "my-api")
    assert failure.value.category == "invalid_response"


def test_configured_service_must_match_incident():
    transport, calls = _transport()
    with ObservabilityClient(_config(), transport=transport, now=NOW) as client:
        with pytest.raises(DiagnosticReadError) as failure:
            client.read("health", "diag-other", "other-service")
    assert failure.value.category == "invalid_response"
    assert calls == []


def test_opt_in_measured_severity_and_plausible_causes():
    config = _config(impact=True, diagnosis=True)
    transport, calls = _transport(
        log_component="database", log_message="Connection timed out"
    )
    with ObservabilityClient(config, transport=transport, now=NOW) as client:
        graph = build_graph(
            diagnostic_client=client,
            impact_policy=config.impact_policy,
            live_diagnosis_policy=config.diagnosis_policy,
        )
        result = graph.invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "measured-and-diagnosed",
                    "investigation_mode": "simulated",
                }
            },
        )
    assert result["final_severity"] == "sev2"
    assert result["severity_assessment"]["reason"] == "measured_threshold"
    assert len(result["severity_assessment"]["evidence_ids"]) == 2
    assert set(result["severity_assessment"]["trigger_evidence_ids"]) == set(
        result["severity_assessment"]["evidence_ids"]
    )
    assert result["diagnosis"]["status"] == "inconclusive"
    assert {item["status"] for item in result["hypothesis_assessments"]} == {
        "plausible"
    }
    assert all(item["reasoning"] for item in result["hypothesis_assessments"])
    assert all(
        not item["missing_evidence"] for item in result["hypothesis_assessments"]
    )
    assert all(
        item["next_check"] in result["next_checks"]
        for item in result["hypothesis_assessments"]
    )
    assert {item["component"] for item in result["next_checks"]} == {
        "database",
        "my-api",
    }
    assert len(calls) == 6
    assert all(method == "GET" for method, _ in calls)


def test_healthy_dependency_check_weakens_timeout_hypothesis():
    config = _config(impact=True, diagnosis=True).model_copy(
        update={"dependency_health_queries": {"database": "postgres_query"}}
    )
    transport, calls = _transport(
        log_component="database", log_message="Connection timed out"
    )
    with ObservabilityClient(config, transport=transport, now=NOW) as client:
        result = build_graph(
            diagnostic_client=client,
            impact_policy=config.impact_policy,
            live_diagnosis_policy=config.diagnosis_policy,
        ).invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "healthy-dependency-contradiction",
                    "investigation_mode": "simulated",
                }
            },
        )
    assert result["hypothesis_assessments"][0]["status"] == "insufficient_evidence"
    assert result["hypothesis_assessments"][0]["contradicting_evidence_ids"] == [
        "diag-my-api:health:database"
    ]
    assert all(method == "GET" for method, _ in calls)


def test_opt_in_live_model_adds_only_read_only_hypotheses():
    from test_live_model import FakeModel

    config = _config(impact=True, diagnosis=True)
    transport, calls = _transport()
    model = FakeModel({"hypotheses": []})
    with ObservabilityClient(config, transport=transport, now=NOW) as client:
        graph = build_graph(
            diagnostic_client=client,
            impact_policy=config.impact_policy,
            live_diagnosis_policy=config.diagnosis_policy,
            live_hypothesis_model=model,
        )
        result = graph.invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "live-model-read-only",
                    "investigation_mode": "simulated",
                    "live_model_mode": "hypotheses",
                }
            },
        )
    assert model.calls == 1
    assert result["diagnosis"]["status"] == "inconclusive"
    assert result["action_proposal"] is None
    assert all(method == "GET" for method, _ in calls)


def test_live_model_missing_adapter_fails_before_reads():
    config = _config(impact=True, diagnosis=True)
    transport, calls = _transport()
    with ObservabilityClient(config, transport=transport, now=NOW) as client:
        graph = build_graph(
            diagnostic_client=client,
            impact_policy=config.impact_policy,
            live_diagnosis_policy=config.diagnosis_policy,
        )
        with pytest.raises(ValueError, match="require an injected model"):
            graph.invoke(
                {
                    "incident": {
                        "id": "diag-my-api",
                        "service": "my-api",
                        "summary": "API requests are slow",
                    }
                },
                {
                    "configurable": {
                        "thread_id": "missing-live-model",
                        "investigation_mode": "simulated",
                        "live_model_mode": "hypotheses",
                    }
                },
            )
    assert calls == []


def test_measured_policy_abstains_on_low_volume_and_report_conflict():
    config = _config(impact=True)
    for total, summary, expected_reason in (
        (5, "API requests are slow", "insufficient_measured_evidence"),
        (100, "complete outage", "conflicting_reported_impact"),
    ):
        transport, _ = _transport(total=total, failed=1 if total == 5 else 12)
        with ObservabilityClient(config, transport=transport, now=NOW) as client:
            graph = build_graph(
                diagnostic_client=client, impact_policy=config.impact_policy
            )
            result = graph.invoke(
                {
                    "incident": {
                        "id": "diag-my-api",
                        "service": "my-api",
                        "summary": summary,
                    }
                },
                {
                    "configurable": {
                        "thread_id": f"impact-{total}",
                        "investigation_mode": "simulated",
                    }
                },
            )
        assert result["final_severity"] == "unknown"
        assert result["severity_policy_reason"] == expected_reason


def test_impact_policy_rejects_reversed_thresholds():
    raw = _config(impact=True).model_dump()
    raw["impact_policy"]["sev1_error_ratio"] = 0.01
    with pytest.raises(ValueError):
        ObservabilityConfig.model_validate(raw)


def test_threshold_equality_sets_sev1():
    raw = _config(impact=True).model_dump()
    raw["impact_policy"]["sev1_error_ratio"] = 0.12
    config = ObservabilityConfig.model_validate(raw)
    transport, _ = _transport()
    with ObservabilityClient(config, transport=transport, now=NOW) as client:
        result = cli._read_only(
            argparse.Namespace(
                id="diag-my-api", service="my-api", summary="API requests are slow"
            ),
            client,
            impact_policy=config.impact_policy,
        )
    assert result["final_severity"] == "sev1"
    assert "error ratio 0.12 >= sev1 0.12" in result["severity_assessment"]["triggers"]


def test_text_report_explains_measured_impact_and_next_check(capsys):
    config = _config(impact=True, diagnosis=True)
    transport, _ = _transport(
        log_component="database", log_message="Connection timed out"
    )
    with ObservabilityClient(config, transport=transport, now=NOW) as client:
        report = cli._read_only(
            argparse.Namespace(
                id="diag-my-api", service="my-api", summary="API requests are slow"
            ),
            client,
            impact_policy=config.impact_policy,
            live_diagnosis_policy=config.diagnosis_policy,
        )
    app._print_report(report, "text")
    output = capsys.readouterr().out
    assert "Severity sev2" in output
    assert "Severity trigger error ratio 0.12 >= sev2 0.05" in output
    assert "Possible cause (plausible)" in output
    assert (
        "Reasoning: A named dependency timeout overlaps elevated service errors."
        in output
    )
    assert "Next read-only check: database" in output
    assert "did not meet the supported database-login" not in output


def test_policy_config_loads_from_file(tmp_path):
    path = tmp_path / "observability.json"
    path.write_text(
        _config(impact=True, diagnosis=True).model_dump_json(), encoding="utf-8"
    )
    config = load_observability_config(path)
    assert config.impact_policy.sev2_error_ratio == 0.05
    assert config.diagnosis_policy.dependency_components == ["database"]


def test_live_hypotheses_do_not_propose_action():
    config = _config(impact=True, diagnosis=True)
    transport, _ = _transport(
        log_component="database", log_message="Connection timed out"
    )
    with ObservabilityClient(config, transport=transport, now=NOW) as client:
        graph = build_graph(
            diagnostic_client=client,
            impact_policy=config.impact_policy,
            live_diagnosis_policy=config.diagnosis_policy,
        )
        result = graph.invoke(
            {
                "incident": {
                    "id": "diag-my-api",
                    "service": "my-api",
                    "summary": "API requests are slow",
                }
            },
            {
                "configurable": {
                    "thread_id": "no-live-action",
                    "investigation_mode": "simulated",
                    "remediation_mode": "proposal",
                }
            },
        )
    assert result["diagnosis"]["status"] == "inconclusive"
    assert result["action_proposal"] is None
    assert result["remediation_report"]["outcome"] == "no_action"
