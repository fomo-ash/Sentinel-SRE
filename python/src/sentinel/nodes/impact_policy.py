"""Opt-in severity decision from current service-wide measurements."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sentinel.schemas import InvestigationState


class ImpactPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    scope: Literal["service"]
    window_minutes: int = Field(ge=1, le=60)
    minimum_request_count: int = Field(ge=1, le=1_000_000)
    sev2_error_ratio: float = Field(gt=0, le=1, allow_inf_nan=False)
    sev1_error_ratio: float = Field(gt=0, le=1, allow_inf_nan=False)
    sev2_p95_seconds: float = Field(gt=0, allow_inf_nan=False)
    sev1_p95_seconds: float = Field(gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def ordered_thresholds(self) -> "ImpactPolicy":
        if (
            self.sev1_error_ratio <= self.sev2_error_ratio
            or self.sev1_p95_seconds <= self.sev2_p95_seconds
        ):
            raise ValueError("sev1 thresholds must exceed sev2 thresholds")
        return self


def assess_measured_impact(state: InvestigationState, policy: ImpactPolicy) -> dict:
    """Require both compatible, current metrics before setting severity."""
    incident = state["incident"]
    by_name: dict[str, dict] = {}
    for item in state.get("evidence", []):
        measurement = item.get("measurement")
        if (
            item["incident_id"] == incident["id"]
            and item["service"] == incident["service"]
            and item["kind"] == "metric"
            and item["source_ref"].startswith("prometheus:")
            and isinstance(measurement, dict)
        ):
            name = measurement.get("name")
            if name in ("http_error_ratio", "request_latency_p95_seconds"):
                by_name[name] = item

    error = by_name.get("http_error_ratio")
    latency = by_name.get("request_latency_p95_seconds")
    assessment = {
        "source": "measured",
        "scope": policy.scope,
        "reported_severity": state.get("final_severity", "unknown"),
        "severity": "unknown",
        "reason": "insufficient_measured_evidence",
        "triggers": [],
        "evidence_ids": [],
        "trigger_evidence_ids": [],
    }
    if error is None or latency is None:
        return {
            "final_severity": "unknown",
            "severity_policy_reason": assessment["reason"],
            "severity_assessment": assessment,
        }
    em = error["measurement"]
    lm = latency["measurement"]
    if (
        em.get("unit") != "ratio"
        or lm.get("unit") != "seconds"
        or em.get("window_start") != lm.get("window_start")
        or em.get("window_end") != lm.get("window_end")
        or em.get("window") != f"{policy.window_minutes}m"
        or lm.get("window") != f"{policy.window_minutes}m"
        or em.get("request_count", 0) < policy.minimum_request_count
        or lm.get("request_count", 0) < policy.minimum_request_count
    ):
        return {
            "final_severity": "unknown",
            "severity_policy_reason": assessment["reason"],
            "severity_assessment": assessment,
        }
    ratio = em["value"]
    p95 = lm["value"]
    assessment["evidence_ids"] = [error["id"], latency["id"]]
    assessment["trigger_evidence_ids"] = [
        item_id
        for crossed, item_id in (
            (ratio >= policy.sev2_error_ratio, error["id"]),
            (p95 >= policy.sev2_p95_seconds, latency["id"]),
        )
        if crossed
    ]
    if ratio >= policy.sev1_error_ratio:
        assessment["triggers"].append(
            f"error ratio {ratio:g} >= sev1 {policy.sev1_error_ratio:g}"
        )
    if p95 >= policy.sev1_p95_seconds:
        assessment["triggers"].append(
            f"p95 {p95:g}s >= sev1 {policy.sev1_p95_seconds:g}s"
        )
    if assessment["triggers"]:
        severity = "sev1"
    else:
        if ratio >= policy.sev2_error_ratio:
            assessment["triggers"].append(
                f"error ratio {ratio:g} >= sev2 {policy.sev2_error_ratio:g}"
            )
        if p95 >= policy.sev2_p95_seconds:
            assessment["triggers"].append(
                f"p95 {p95:g}s >= sev2 {policy.sev2_p95_seconds:g}s"
            )
        severity = "sev2" if assessment["triggers"] else "unknown"
    assessment["severity"] = severity
    assessment["reason"] = (
        "measured_threshold" if severity != "unknown" else "no_measured_threshold"
    )
    reported = state.get("final_severity", "unknown")
    if reported != "unknown" and severity != "unknown" and reported != severity:
        assessment["reason"] = "conflicting_reported_impact"
        severity = "unknown"
    return {
        "final_severity": severity,
        "severity_policy_reason": assessment["reason"],
        "severity_assessment": assessment,
    }
