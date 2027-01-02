"""Frozen evidence evaluation keeps ground truth out of model calls."""

import json

import pytest

from evaluation.evaluate_live_hypotheses import evaluate, load_cases


def _case(directory, name, expected):
    incident_id = f"diag-{name}"
    report = {
        "incident": {
            "id": incident_id,
            "service": "api",
            "summary": "Investigate API readiness",
        },
        "evidence": [
            {
                "id": f"{incident_id}:health:availability",
                "incident_id": incident_id,
                "service": "api",
                "kind": "health",
                "source_ref": "prometheus:health/availability",
                "observed_at": "2026-12-18T10:00:00Z",
                "observation": "unhealthy: readiness returned 0",
            },
            {
                "id": f"{incident_id}:log:one",
                "incident_id": incident_id,
                "service": "api",
                "kind": "log",
                "source_ref": "loki:logs/one",
                "observed_at": "2026-12-18T10:00:00Z",
                "observation": "Redis readiness check failed",
            },
        ],
        "diagnostic_failures": [],
        "quality_notes": [],
        "hypothesis_assessments": [],
        "next_checks": [],
    }
    (directory / f"{name}.json").write_text(json.dumps(report))
    return {
        "case_id": name,
        "expected_components": expected,
        "label_reason": "Controlled local fault",
    }


def test_evaluator_hides_labels_and_scores_model_suggestions(tmp_path):
    labels = [_case(tmp_path, "redis", ["redis"]), _case(tmp_path, "healthy", [])]
    (tmp_path / "labels.jsonl").write_text(
        "\n".join(json.dumps(label) for label in labels)
    )

    class Model:
        def invoke(self, payload):
            data = json.loads(payload)
            assert "expected_components" not in payload
            assert "label_reason" not in payload
            if data["incident"]["id"] == "diag-healthy":
                return {"hypotheses": []}
            return {
                "hypotheses": [
                    {
                        "cause": "Redis may be unavailable.",
                        "supporting_evidence_ids": [
                            "diag-redis:health:availability",
                            "diag-redis:log:one",
                        ],
                        "next_check": {
                            "component": "redis",
                            "kind": "health",
                            "distinguishes": "Whether the dependency is reachable.",
                        },
                    }
                ]
            }

    rows = evaluate(tmp_path, Model())
    assert rows[0]["mentioned_components"] == ["redis"]
    assert rows[0]["unexpected_components"] == []
    assert rows[0]["model_failure"] is None
    assert rows[1]["abstained"] is True


def test_evaluator_rejects_unsafe_case_id_before_model_use(tmp_path):
    (tmp_path / "labels.jsonl").write_text(
        json.dumps(
            {
                "case_id": "../other",
                "expected_components": [],
                "label_reason": "Invalid path",
            }
        )
    )
    with pytest.raises(ValueError, match="Invalid case label"):
        load_cases(tmp_path)


def test_evaluator_rejects_report_with_prior_model_suggestion(tmp_path):
    label = _case(tmp_path, "redis", ["redis"])
    (tmp_path / "labels.jsonl").write_text(json.dumps(label))
    report_path = tmp_path / "redis.json"
    report = json.loads(report_path.read_text())
    report["hypothesis_assessments"] = [{"source": "model", "cause": "Redis failed"}]
    report_path.write_text(json.dumps(report))

    with pytest.raises(ValueError, match="Invalid or failed case report"):
        load_cases(tmp_path)


def test_evaluator_records_invalid_model_output_as_failure(tmp_path):
    label = _case(tmp_path, "redis", ["redis"])
    (tmp_path / "labels.jsonl").write_text(json.dumps(label))

    class InvalidModel:
        def invoke(self, payload):
            return {"hypotheses": [{"cause": "No citation"}]}

    [row] = evaluate(tmp_path, InvalidModel())
    assert row["hypothesis_count"] == 0
    assert row["abstained"] is False
    assert row["model_failure"] == "invalid_output"


def test_evaluator_preserves_measured_impact_gate_from_frozen_report(tmp_path):
    label = _case(tmp_path, "provider", ["provider"])
    (tmp_path / "labels.jsonl").write_text(json.dumps(label))
    path = tmp_path / "provider.json"
    report = json.loads(path.read_text())
    report["evidence"][1]["log_detail"] = {
        "component": "provider",
        "message": "Connection timed out",
    }
    report["evidence"].append(
        {
            "id": "diag-provider:metric:error",
            "incident_id": "diag-provider",
            "service": "api",
            "kind": "metric",
            "source_ref": "prometheus:metrics/http_error_ratio",
            "observed_at": "2026-12-18T10:00:00Z",
            "observation": "http_error_ratio=0.2 ratio over 5m",
            "measurement": {
                "name": "http_error_ratio",
                "value": 0.2,
                "window_start": "2026-12-18T09:55:00Z",
                "window_end": "2026-12-18T10:00:00Z",
            },
        }
    )
    report["severity_assessment"] = {
        "reason": "measured_threshold",
        "evidence_ids": ["diag-provider:metric:error"],
        "trigger_evidence_ids": ["diag-provider:metric:error"],
        "triggers": ["error ratio 0.2 >= sev2 0.05"],
    }
    path.write_text(json.dumps(report))

    class Model:
        def invoke(self, payload):
            assert json.loads(payload)["measured_impact"]["trigger_evidence_ids"] == [
                "diag-provider:metric:error"
            ]
            return {
                "hypotheses": [
                    {
                        "cause": "Provider connection failures may affect checkout.",
                        "supporting_evidence_ids": [
                            "diag-provider:log:one",
                            "diag-provider:metric:error",
                        ],
                        "next_check": {
                            "component": "provider",
                            "kind": "health",
                            "distinguishes": (
                                "Whether provider failures match checkout errors."
                            ),
                        },
                    }
                ]
            }

    [row] = evaluate(tmp_path, Model())
    assert row["candidates"][0]["status"] == "plausible"
