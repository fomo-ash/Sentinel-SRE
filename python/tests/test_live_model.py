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
            },
            {
                "id": "diag-one:log:timeout",
                "incident_id": "diag-one",
                "service": "api",
                "kind": "log",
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
    }


def _output(ids):
    return {
        "hypotheses": [
            {
                "cause": "A dependency could be timing out.",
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
    assert result["next_checks"][0]["read"] == "health"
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
