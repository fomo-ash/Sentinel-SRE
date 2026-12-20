"""Model suggestions stay read-only and tied to current evidence."""

import pytest

from sentinel.nodes.live_model import suggest_live_hypotheses
from sentinel.openai_live_model import create_openai_live_model


class FakeModel:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    def invoke(self, payload):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def _state():
    return {
        "incident": {"id": "diag-one", "service": "api", "summary": "slow"},
        "evidence": [
            {
                "id": "diag-one:metric:error",
                "incident_id": "diag-one",
                "service": "api",
                "kind": "metric",
                "observed_at": "2026-12-19T00:04:00Z",
                "measurement": {
                    "name": "http_error_ratio",
                    "value": 0.2,
                    "window_start": "2026-12-19T00:00:00Z",
                    "window_end": "2026-12-19T00:05:00Z",
                },
            },
            {
                "id": "diag-one:log:timeout",
                "incident_id": "diag-one",
                "service": "api",
                "kind": "log",
                "observed_at": "2026-12-19T00:03:00Z",
                "log_detail": {
                    "component": "database",
                    "message": "connection timed out",
                },
            },
            {
                "id": "diag-other:log:timeout",
                "incident_id": "diag-other",
                "service": "api",
                "kind": "log",
            },
        ],
        "hypothesis_assessments": [],
        "next_checks": [],
        "diagnosis": {"status": "inconclusive"},
        "final_severity": "unknown",
        "severity_assessment": {
            "reason": "measured_threshold",
            "evidence_ids": ["diag-one:metric:error"],
            "trigger_evidence_ids": ["diag-one:metric:error"],
            "triggers": ["error ratio 0.2 >= sev2 0.05"],
        },
    }


def _output(ids):
    return {
        "hypotheses": [
            {
                "cause": "Database connections could be timing out.",
                "supporting_evidence_ids": ids,
                "next_check": {
                    "component": "database",
                    "kind": "health",
                    "distinguishes": "Whether failures align with errors.",
                },
            }
        ]
    }


def test_model_suggestions_cite_current_evidence_without_changing_diagnosis():
    state = _state()
    model = FakeModel(_output(["diag-one:metric:error", "diag-one:log:timeout"]))
    result = suggest_live_hypotheses(state, model)
    assert result["hypothesis_assessments"][0]["status"] == "plausible"
    assert result["hypothesis_assessments"][0]["source"] == "model"
    assert result["hypothesis_assessments"][0]["reasoning"]
    assert result["hypothesis_assessments"][0]["missing_evidence"] == []
    assert result["next_checks"][0]["read"] == "health"
    assert result["hypothesis_assessments"][0]["next_check"] == result["next_checks"][0]
    assert "diagnosis" not in result
    assert "final_severity" not in result
    assert "action_proposal" not in result
    assert model.calls == 1


def test_cross_incident_or_unknown_citations_are_rejected():
    for ids in (["diag-other:log:timeout"], ["invented"]):
        result = suggest_live_hypotheses(_state(), FakeModel(_output(ids)))
        assert result == {"hypothesis_model_failure": "invalid_output"}


def test_healthy_named_dependency_is_recorded_as_contradicting_evidence():
    state = _state()
    state["evidence"].append(
        {
            "id": "diag-one:health:database",
            "incident_id": "diag-one",
            "service": "api",
            "kind": "health",
            "observation": "healthy: Dependency database health query returned 1.",
        }
    )
    result = suggest_live_hypotheses(
        state, FakeModel(_output(["diag-one:metric:error", "diag-one:log:timeout"]))
    )
    finding = result["hypothesis_assessments"][0]
    assert finding["status"] == "insufficient_evidence"
    assert finding["contradicting_evidence_ids"] == ["diag-one:health:database"]


def test_unrelated_or_unaligned_citations_cannot_be_plausible():
    unrelated = _state()
    unrelated["evidence"][1]["log_detail"]["component"] = "email"
    result = suggest_live_hypotheses(
        unrelated, FakeModel(_output(["diag-one:metric:error", "diag-one:log:timeout"]))
    )
    finding = result["hypothesis_assessments"][0]
    assert finding["status"] == "insufficient_evidence"
    assert any("named component" in item for item in finding["missing_evidence"])

    unaligned = _state()
    unaligned["evidence"][1]["observed_at"] = "2026-12-19T00:09:00Z"
    result = suggest_live_hypotheses(
        unaligned, FakeModel(_output(["diag-one:metric:error", "diag-one:log:timeout"]))
    )
    finding = result["hypothesis_assessments"][0]
    assert finding["status"] == "insufficient_evidence"
    assert any("inside" in item for item in finding["missing_evidence"])


def test_metric_without_measured_threshold_cannot_make_model_cause_plausible():
    state = _state()
    state["severity_assessment"]["reason"] = "insufficient_measured_evidence"
    result = suggest_live_hypotheses(
        state, FakeModel(_output(["diag-one:metric:error", "diag-one:log:timeout"]))
    )
    finding = result["hypothesis_assessments"][0]
    assert finding["status"] == "insufficient_evidence"
    assert any("threshold" in item for item in finding["missing_evidence"])


def test_cited_metric_must_be_the_one_that_crossed_threshold():
    state = _state()
    state["severity_assessment"]["trigger_evidence_ids"] = ["diag-one:metric:latency"]
    result = suggest_live_hypotheses(
        state, FakeModel(_output(["diag-one:metric:error", "diag-one:log:timeout"]))
    )
    finding = result["hypothesis_assessments"][0]
    assert finding["status"] == "insufficient_evidence"
    assert any("threshold" in item for item in finding["missing_evidence"])


def test_generic_cause_cannot_become_plausible_from_named_evidence():
    candidate = _output(["diag-one:metric:error", "diag-one:log:timeout"])
    candidate["hypotheses"][0]["cause"] = "Something may be wrong."
    result = suggest_live_hypotheses(_state(), FakeModel(candidate))
    finding = result["hypothesis_assessments"][0]
    assert finding["status"] == "insufficient_evidence"
    assert any(
        "name its checked component" in item for item in finding["missing_evidence"]
    )


def test_model_deduplicates_repeated_component_suggestions():
    state = _state()
    duplicate = _output(["diag-one:metric:error", "diag-one:log:timeout"])
    duplicate["hypotheses"].append(
        {**duplicate["hypotheses"][0], "cause": "Database connection may be slow."}
    )
    result = suggest_live_hypotheses(state, FakeModel(duplicate))
    assert len(result["hypothesis_assessments"]) == 1
    assert len(result["next_checks"]) == 1


def test_named_dependency_collapses_different_wordings_and_checks():
    state = _state()
    state["evidence"].append(
        {
            "id": "diag-one:health:postgres",
            "incident_id": "diag-one",
            "service": "api",
            "kind": "health",
            "observation": "unhealthy: Dependency postgres health query returned 0.",
        }
    )
    first = _output(["diag-one:health:postgres", "diag-one:log:timeout"])["hypotheses"][
        0
    ]
    first["cause"] = "Postgres may be unavailable."
    second = {
        **first,
        "cause": "Connections to Postgres may be failing.",
        "next_check": {
            "component": "database connections",
            "kind": "logs",
            "distinguishes": "Whether connection errors persist.",
        },
    }
    result = suggest_live_hypotheses(state, FakeModel({"hypotheses": [first, second]}))
    assert len(result["hypothesis_assessments"]) == 1


def test_provider_failure_preserves_deterministic_suggestions():
    state = _state()
    state["hypothesis_assessments"] = [{"cause": "existing"}]
    result = suggest_live_hypotheses(state, FakeModel(RuntimeError("offline")))
    assert result == {"hypothesis_model_failure": "provider_error"}
    assert state["hypothesis_assessments"] == [{"cause": "existing"}]


def test_missing_evidence_does_not_call_provider():
    state = _state()
    state["evidence"] = []
    model = FakeModel(_output(["invented"]))
    assert suggest_live_hypotheses(state, model) == {
        "hypothesis_model_failure": "no_current_evidence"
    }
    assert model.calls == 0


def test_key_and_model_are_required_only_when_provider_is_requested(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("SENTINEL_OPENAI_MODEL", raising=False)
    with pytest.raises(ValueError, match="SENTINEL_OPENAI_MODEL"):
        create_openai_live_model()
    monkeypatch.setenv("SENTINEL_OPENAI_MODEL", "configured-model")
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        create_openai_live_model()
