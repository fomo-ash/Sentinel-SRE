"""Optional model suggestions for read-only live investigations."""

import json
import re
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sentinel.nodes.hypothesis_evidence import overlaps_metric_window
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
            "measured_impact": state.get("severity_assessment"),
        },
        ensure_ascii=False,
    )
    try:
        result = ModelLiveOutput.model_validate(model.invoke(payload), strict=True)
        evidence = {item["id"]: item for item in current}
        assessments = list(state.get("hypothesis_assessments", []))
        checks = list(state.get("next_checks", []))
        named_health = {
            item["id"].rsplit(":", 1)[-1].casefold(): item
            for item in current
            if item["kind"] == "health"
            and item["id"].rsplit(":", 1)[-1] != "availability"
        }
        measured = state.get("severity_assessment") or {}
        elevated_ids = (
            set(measured.get("trigger_evidence_ids", []))
            if measured.get("reason") == "measured_threshold"
            else set()
        )
        seen_components: set[str] = set()
        for hypothesis in result.hypotheses:
            ids = hypothesis.supporting_evidence_ids
            if len(ids) != len(set(ids)) or any(key not in evidence for key in ids):
                raise ValueError("Invalid current evidence citation")
            if hypothesis.next_check.kind not in ("health", "metrics", "logs"):
                raise ValueError("Unsupported next check")
            component = hypothesis.next_check.component.strip().casefold()
            targets = {
                name
                for name in named_health
                if name == component
                or re.search(rf"(?<!\w){re.escape(name)}(?!\w)", hypothesis.cause, re.I)
            }
            dedup_key = next(iter(targets)) if len(targets) == 1 else component
            if dedup_key in seen_components:
                continue
            seen_components.add(dedup_key)
            cause_names_component = any(
                re.search(rf"(?<!\w){re.escape(name)}(?!\w)", hypothesis.cause, re.I)
                for name in (targets | {component})
            )
            contradicting = [
                named_health[name]["id"]
                for name in sorted(targets)
                if named_health[name].get("observation", "").startswith("healthy:")
            ]
            component_signals = [
                evidence[key]
                for key in ids
                if (
                    evidence[key]["kind"] == "log"
                    and isinstance(evidence[key].get("log_detail"), dict)
                    and evidence[key]["log_detail"]["component"].casefold()
                    in (targets | {component})
                )
                or (
                    evidence[key]["kind"] == "health"
                    and evidence[key]["id"].rsplit(":", 1)[-1].casefold()
                    in (targets | {component})
                    and evidence[key].get("observation", "").startswith("unhealthy:")
                )
            ]
            symptom_metrics = [
                evidence[key]
                for key in ids
                if key in elevated_ids and evidence[key]["kind"] == "metric"
            ]
            aligned = any(
                overlaps_metric_window(signal, metric)
                for signal in component_signals
                for metric in symptom_metrics
            )
            missing = []
            if not component_signals:
                missing.append(
                    "A cited unhealthy check or log for the named component."
                )
            if not cause_names_component:
                missing.append("The proposed cause must name its checked component.")
            if not symptom_metrics:
                missing.append(
                    "A cited metric that crossed the configured impact threshold."
                )
            elif not aligned:
                missing.append("Component evidence inside the elevated metric window.")
            if contradicting:
                missing.append(
                    "Resolve the healthy named-component check against the "
                    "proposed cause."
                )
            assessments.append(
                {
                    "cause": hypothesis.cause,
                    "status": (
                        "plausible"
                        if aligned and cause_names_component and not contradicting
                        else "insufficient_evidence"
                    ),
                    "supporting_evidence_ids": ids,
                    "contradicting_evidence_ids": contradicting,
                    "reasoning": (
                        "A cited component signal overlaps a configured impact "
                        "threshold."
                        if aligned
                        else (
                            "The cited evidence does not establish an aligned "
                            "component signal and elevated impact."
                        )
                    ),
                    "missing_evidence": missing,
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
            assessments[-1]["next_check"] = checks[-1]
    except (ValidationError, ValueError, TypeError, KeyError):
        return {"hypothesis_model_failure": "invalid_output"}
    except Exception:
        return {"hypothesis_model_failure": "provider_error"}
    return {
        "hypothesis_assessments": assessments[:6],
        "next_checks": checks[:6],
        "hypothesis_model_failure": None,
    }
