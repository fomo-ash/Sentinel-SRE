"""Bounded grouped Prometheus route measurements and sampled trends."""

import math
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, model_validator

from sentinel.nodes.impact_policy import ImpactPolicy
from sentinel.tools.diagnostics import DiagnosticReadError


class RouteAnalysisConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    route_label: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$", max_length=64)
    allowed_routes: list[str] = Field(min_length=1, max_length=50)
    total_requests_query: str = Field(min_length=1, max_length=1000)
    failed_requests_query: str = Field(min_length=1, max_length=1000)
    latency_p95_query: str = Field(min_length=1, max_length=1000)
    max_routes: int = Field(default=10, ge=1, le=20)
    trend_points: int = Field(default=5, ge=3, le=8)

    @model_validator(mode="after")
    def valid_routes(self) -> "RouteAnalysisConfig":
        if len(set(self.allowed_routes)) != len(self.allowed_routes):
            raise ValueError("allowed_routes must be unique")
        if any(
            len(route) > 128 or not re.fullmatch(r"/[A-Za-z0-9_./{}:-]*", route)
            for route in self.allowed_routes
        ):
            raise ValueError("allowed_routes must be bounded route templates")
        return self


def _series(data: dict, kind: str, label: str, allowed: set[str]) -> dict:
    payload = data.get("data")
    if not isinstance(payload, dict) or payload.get("resultType") != kind:
        raise DiagnosticReadError("invalid_response")
    rows = payload.get("result")
    if not isinstance(rows, list) or len(rows) > 100:
        raise DiagnosticReadError("invalid_response")
    found = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("metric"), dict):
            raise DiagnosticReadError("invalid_response")
        route = row["metric"].get(label)
        if not isinstance(route, str):
            raise DiagnosticReadError("invalid_response")
        if route not in allowed:
            continue
        if route in found:
            raise DiagnosticReadError("invalid_response")
        found[route] = row
    return found


def _point(raw: object, lower: float, upper: float) -> tuple[float, float]:
    try:
        timestamp = float(raw[0])
        value = float(raw[1])
    except (TypeError, IndexError, KeyError, ValueError) as exc:
        raise DiagnosticReadError("invalid_response") from exc
    if (
        not math.isfinite(timestamp)
        or not math.isfinite(value)
        or not lower <= timestamp <= upper
    ):
        raise DiagnosticReadError("invalid_response")
    return timestamp, value


def analyze_routes(
    config: RouteAnalysisConfig,
    *,
    now: datetime,
    window_minutes: int,
    minimum_request_count: int,
    max_sample_age_seconds: int,
    max_metric_skew_seconds: int,
    impact_policy: ImpactPolicy | None,
    fetch: Callable[[str, dict], dict],
) -> list[dict]:
    """Use six grouped GETs, regardless of the configured route count."""
    allowed = set(config.allowed_routes)
    lower = (now - timedelta(seconds=max_sample_age_seconds)).timestamp()
    upper = now.timestamp()
    queries = {
        "total": config.total_requests_query,
        "failed": config.failed_requests_query,
        "p95": config.latency_p95_query,
    }
    instant = {
        name: _series(
            fetch("/api/v1/query", {"query": query, "time": upper}),
            "vector",
            config.route_label,
            allowed,
        )
        for name, query in queries.items()
    }
    candidates = []
    for route in config.allowed_routes:
        rows = [instant[name].get(route) for name in ("total", "failed", "p95")]
        if any(row is None for row in rows):
            continue
        points = [_point(row.get("value"), lower, upper) for row in rows]
        if (
            max(point[0] for point in points) - min(point[0] for point in points)
            > max_metric_skew_seconds
        ):
            continue
        total, failed, p95 = (point[1] for point in points)
        if total < 0 or failed < 0 or failed > total or p95 < 0:
            raise DiagnosticReadError("invalid_response")
        if total < minimum_request_count:
            continue
        candidates.append(
            {
                "route": route,
                "source_ref": "prometheus:configured_route_queries",
                "total_requests": total,
                "failed_requests": failed,
                "error_ratio": failed / total,
                "p95_seconds": p95,
                "sampled_at": datetime.fromtimestamp(
                    max(point[0] for point in points), UTC
                )
                .isoformat()
                .replace("+00:00", "Z"),
            }
        )
    candidates.sort(
        key=lambda item: (-item["failed_requests"], -item["error_ratio"], item["route"])
    )
    selected = candidates[: config.max_routes]
    if not selected:
        return []

    start = now - timedelta(minutes=window_minutes)
    step = window_minutes * 60 / (config.trend_points - 1)
    params = {"start": start.timestamp(), "end": upper, "step": step}
    ranged = {
        name: _series(
            fetch("/api/v1/query_range", {**params, "query": query}),
            "matrix",
            config.route_label,
            allowed,
        )
        for name, query in queries.items()
    }
    for item in selected:
        route = item["route"]
        sequences = []
        for name in ("total", "failed", "p95"):
            row = ranged[name].get(route)
            raw = row.get("values") if row else []
            if not isinstance(raw, list) or len(raw) > config.trend_points:
                raise DiagnosticReadError("invalid_response")
            points = [_point(value, start.timestamp(), upper) for value in raw]
            if len({stamp for stamp, _ in points}) != len(points):
                raise DiagnosticReadError("invalid_response")
            sequences.append({stamp: value for stamp, value in points})
        common = sorted(set.intersection(*(set(series) for series in sequences)))
        samples = []
        for stamp in common:
            total, failed, p95 = (series[stamp] for series in sequences)
            if total < 0 or failed < 0 or failed > total or p95 < 0:
                raise DiagnosticReadError("invalid_response")
            if total < minimum_request_count:
                continue
            breached = bool(
                impact_policy
                and (
                    failed / total >= impact_policy.sev2_error_ratio
                    or p95 >= impact_policy.sev2_p95_seconds
                )
            )
            samples.append(
                {
                    "at": datetime.fromtimestamp(stamp, UTC)
                    .isoformat()
                    .replace("+00:00", "Z"),
                    "total_requests": total,
                    "failed_requests": failed,
                    "error_ratio": failed / total,
                    "p95_seconds": p95,
                    "breached_sev2": breached,
                }
            )
        item["trend_samples"] = samples
        item["trend_status"] = (
            "not_configured"
            if impact_policy is None
            else "insufficient_data"
            if len(samples) < config.trend_points
            else "breached_all_sampled_points"
            if all(sample["breached_sev2"] for sample in samples)
            else "breached_some_sampled_points"
            if any(sample["breached_sev2"] for sample in samples)
            else "no_sampled_breach"
        )
    return selected
