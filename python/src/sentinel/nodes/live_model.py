"""Optional model suggestions for read-only live investigations."""

import json
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sentinel.schemas import InvestigationState


class ModelCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    component: Annotated[str, Field(min_length=1, max_length=64)]
    kind: str
    distinguishes: Annotated[str, Field(min_length=1, max_length=200)]


class ModelHypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    cause: Annotated[str, Field(min_length=1, max_length=240)]
    supporting_evidence_ids: Annotated[list[str], Field(min_length=1, max_length=6)]
    next_check: ModelCheck


class ModelLiveOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    hypotheses: Annotated[list[ModelHypothesis], Field(max_length=3)]


class LiveHypothesisModel(Protocol):
    def invoke(self, payload: str) -> object: ...


def suggest_live_hypotheses(
    state: InvestigationState, model: LiveHypothesisModel
) -> dict:
    """Retain only cited, bounded suggestions; never change diagnosis or actions."""
    incident = state["incident"]
    current = [
        item
        for item in state.get("evidence", [])
        if item["incident_id"] == incident["id"]
        and item["service"] == incident["service"]
    ]
    if not current:
        return {"hypothesis_model_failure": "no_current_evidence"}
    payload = json.dumps(
        {
            "incident": incident,
            "current_evidence": current,
            "quality_notes": state.get("quality_notes", []),
        },
        ensure_ascii=False,
    )
    try:
        result = ModelLiveOutput.model_validate(model.invoke(payload), strict=True)
        evidence = {item["id"]: item for item in current}
        assessments = list(state.get("hypothesis_assessments", []))
        checks = list(state.get("next_checks", []))
        for hypothesis in result.hypotheses:
            ids = hypothesis.supporting_evidence_ids
            if len(ids) != len(set(ids)) or any(key not in evidence for key in ids):
                raise ValueError("Invalid current evidence citation")
            if hypothesis.next_check.kind not in ("health", "metrics", "logs"):
                raise ValueError("Unsupported next check")
            kinds = {evidence[key]["kind"] for key in ids}
            assessments.append(
                {
                    "cause": hypothesis.cause,
                    "status": "plausible"
                    if len(kinds) >= 2
                    else "insufficient_evidence",
                    "supporting_evidence_ids": ids,
                    "contradicting_evidence_ids": [],
                    "source": "model",
                }
            )
            checks.append(
                {
                    "component": hypothesis.next_check.component,
                    "read": hypothesis.next_check.kind,
                    "distinguishes": hypothesis.next_check.distinguishes,
                }
            )
    except (ValidationError, ValueError, TypeError, KeyError):
        return {"hypothesis_model_failure": "invalid_output"}
    except Exception:
        return {"hypothesis_model_failure": "provider_error"}
    return {
        "hypothesis_assessments": assessments[:6],
        "next_checks": checks[:6],
        "hypothesis_model_failure": None,
    }
