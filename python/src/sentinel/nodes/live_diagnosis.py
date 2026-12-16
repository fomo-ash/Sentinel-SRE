"""Conservative live hypotheses and bounded read-only next checks."""

import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from sentinel.nodes.impact_policy import ImpactPolicy
from sentinel.schemas import InvestigationState, validate_diagnosis


class LiveDiagnosisPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    dependency_components: list[Annotated[str, Field(min_length=1, max_length=64)]] = (
        Field(max_length=10)
    )
    cpu_saturation_ratio: float = Field(gt=0, le=1, allow_inf_nan=False)


_TIMEOUT = re.compile(r"\b(?:timeout|timed out|connection refused)\b", re.I)


def diagnose_live(
    state: InvestigationState,
    impact: ImpactPolicy,
    rules: LiveDiagnosisPolicy,
) -> dict:
    """Describe possible mechanisms without promoting correlation to proof."""
    incident = state["incident"]
    current = [
        item
        for item in state.get("evidence", [])
        if item["incident_id"] == incident["id"]
        and item["service"] == incident["service"]
    ]
    metrics = {
        item["measurement"]["name"]: item
        for item in current
        if item["kind"] == "metric"
        and item["source_ref"].startswith("prometheus:")
        and isinstance(item.get("measurement"), dict)
    }
    error = metrics.get("http_error_ratio")
    latency = metrics.get("request_latency_p95_seconds")
    cpu = metrics.get("cpu_utilization_ratio")
    high_error = bool(
        error and error["measurement"]["value"] >= impact.sev2_error_ratio
    )
    high_latency = bool(
        latency and latency["measurement"]["value"] >= impact.sev2_p95_seconds
    )
    hypotheses = []
    next_checks = []
    allowed = {value.casefold() for value in rules.dependency_components}
    dependency_logs = [
        item
        for item in current
        if item["kind"] == "log"
        and isinstance(item.get("log_detail"), dict)
        and item["log_detail"]["component"].casefold() in allowed
        and _TIMEOUT.search(item["log_detail"]["message"])
    ]
    if dependency_logs:
        component = dependency_logs[0]["log_detail"]["component"]
        support = [dependency_logs[0]["id"]] + ([error["id"]] if high_error else [])
        hypotheses.append(
            {
                "cause": (
                    f"{component} connection failures may contribute to service errors."
                ),
                "status": "plausible" if high_error else "insufficient_evidence",
                "supporting_evidence_ids": support,
                "contradicting_evidence_ids": [],
            }
        )
        next_checks.append(
            {
                "component": component,
                "read": "dependency health and connection errors",
                "distinguishes": (
                    "Whether the dependency failed in the same window "
                    "as the API errors."
                ),
            }
        )
    if cpu and cpu["measurement"]["value"] >= rules.cpu_saturation_ratio:
        support = [cpu["id"]] + ([latency["id"]] if high_latency else [])
        hypotheses.append(
            {
                "cause": "Service CPU saturation may contribute to latency.",
                "status": "plausible" if high_latency else "insufficient_evidence",
                "supporting_evidence_ids": support,
                "contradicting_evidence_ids": [],
            }
        )
        next_checks.append(
            {
                "component": incident["service"],
                "read": "CPU, queue depth, and per-route latency",
                "distinguishes": (
                    "Whether saturation preceded the slow routes or only "
                    "followed errors."
                ),
            }
        )
    if not next_checks:
        next_checks.append(
            {
                "component": incident["service"],
                "read": "per-route errors and dependency health",
                "distinguishes": (
                    "Which route or dependency changed when the symptoms began."
                ),
            }
        )
    diagnosis = validate_diagnosis(
        {
            "status": "inconclusive",
            "summary": (
                "Current observations show symptoms but do not prove a root cause."
            ),
            "hypotheses": [],
            "unresolved_questions": [
                "Which read-only next check distinguishes the candidate causes?"
            ],
            "historical_context_ids": [],
            "source": "deterministic",
        },
        state,
    )
    return {
        "diagnosis": diagnosis,
        "diagnosis_source": "deterministic",
        "diagnosis_failure_reason": None,
        "hypothesis_assessments": hypotheses,
        "next_checks": next_checks[:3],
    }
