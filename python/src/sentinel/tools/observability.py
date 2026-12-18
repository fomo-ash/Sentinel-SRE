"""Read configured Prometheus metrics and Loki logs for one incident."""

import json
import math
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sentinel.nodes.impact_policy import ImpactPolicy
from sentinel.nodes.live_diagnosis import LiveDiagnosisPolicy
from sentinel.schemas import DiagnosticKind
from sentinel.tools.diagnostics import (
    DiagnosticReadError,
    validate_diagnostic_response,
)
from sentinel.tools.promql_window import validate_query_window
from sentinel.tools.route_analysis import RouteAnalysisConfig, analyze_routes


def _origin(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("observability URL must be an HTTP origin")
    if parsed.scheme == "http" and parsed.hostname not in (
        "localhost",
        "127.0.0.1",
        "::1",
    ):
        raise ValueError("remote observability URLs require HTTPS")
    return value.rstrip("/")


class ObservabilityConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    service: str = Field(min_length=1, max_length=64)
    prometheus_url: str
    loki_url: str
    health_query: str = Field(min_length=1, max_length=1000)
    dependency_health_queries: dict[str, str] = Field(
        default_factory=dict, max_length=10
    )
    total_requests_query: str = Field(min_length=1, max_length=1000)
    failed_requests_query: str = Field(min_length=1, max_length=1000)
    latency_p95_query: str = Field(min_length=1, max_length=1000)
    cpu_utilization_query: str | None = Field(
        default=None, min_length=1, max_length=1000
    )
    logs_query: str = Field(min_length=1, max_length=1000)
    window_minutes: int = Field(ge=1, le=60)
    max_sample_age_seconds: int = Field(default=60, ge=1, le=3600)
    max_metric_skew_seconds: int = Field(default=30, ge=0, le=300)
    minimum_request_count: int = Field(default=30, ge=1, le=1_000_000)
    impact_policy: ImpactPolicy | None = None
    diagnosis_policy: LiveDiagnosisPolicy | None = None
    route_analysis: RouteAnalysisConfig | None = None
    strict_query_windows: bool = False

    @field_validator("prometheus_url", "loki_url")
    @classmethod
    def valid_origin(cls, value: str) -> str:
        return _origin(value)

    @field_validator("dependency_health_queries")
    @classmethod
    def valid_dependency_queries(cls, value: dict[str, str]) -> dict[str, str]:
        for name, query in value.items():
            if (
                not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name)
                or name == "availability"
                or not query.strip()
                or len(query) > 1000
            ):
                raise ValueError("invalid dependency health query")
        return value

    @model_validator(mode="after")
    def matching_policy_window(self) -> "ObservabilityConfig":
        if self.impact_policy and (
            self.impact_policy.window_minutes != self.window_minutes
            or self.impact_policy.minimum_request_count != self.minimum_request_count
        ):
            raise ValueError(
                "impact policy window and minimum count must match queries"
            )
        if self.diagnosis_policy and not self.impact_policy:
            raise ValueError("live diagnosis requires an impact policy")
        if self.strict_query_windows:
            queries = {
                "total_requests_query": self.total_requests_query,
                "failed_requests_query": self.failed_requests_query,
                "latency_p95_query": self.latency_p95_query,
            }
            if self.route_analysis:
                route = self.route_analysis
                queries["route_analysis.total_requests_query"] = (
                    route.total_requests_query
                )
                queries["route_analysis.failed_requests_query"] = (
                    route.failed_requests_query
                )
                queries["route_analysis.latency_p95_query"] = route.latency_p95_query
            for name, query in queries.items():
                try:
                    validate_query_window(query, self.window_minutes)
                except ValueError as exc:
                    raise ValueError(f"{name}: {exc}") from exc
        return self


def load_observability_config(path: Path) -> ObservabilityConfig:
    if path.stat().st_size > 16_384:
        raise ValueError("observability config is too large")
    return ObservabilityConfig.model_validate_json(path.read_text(encoding="utf-8"))


def _token(path: Path | None) -> str | None:
    if path is None:
        return None
    if path.stat().st_size > 4096:
        raise ValueError("credential file is too large")
    token = path.read_text(encoding="utf-8").strip()
    if not token or "\n" in token or "\r" in token:
        raise ValueError("credential file must contain one token")
    return token


class ObservabilityClient:
    """Read only configured query endpoints, with bounded responses."""

    def __init__(
        self,
        config: ObservabilityConfig,
        *,
        prometheus_token_file: Path | None = None,
        loki_token_file: Path | None = None,
        transport: httpx.BaseTransport | None = None,
        now: datetime | None = None,
    ) -> None:
        self.config = config
        self.now = now or datetime.now(UTC)
        if self.now.tzinfo is None:
            raise ValueError("now must be timezone aware")
        self.prom = httpx.Client(
            base_url=config.prometheus_url,
            headers={"Authorization": f"Bearer {token}"}
            if (token := _token(prometheus_token_file))
            else {},
            timeout=5,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )
        self.loki = httpx.Client(
            base_url=config.loki_url,
            headers={"Authorization": f"Bearer {token}"}
            if (token := _token(loki_token_file))
            else {},
            timeout=5,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def __enter__(self) -> "ObservabilityClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.prom.close()
        self.loki.close()

    def _get(self, client: httpx.Client, path: str, params: dict) -> dict:
        try:
            with client.stream("GET", path, params=params) as response:
                if response.status_code in (401, 403):
                    raise DiagnosticReadError("unavailable")
                if response.status_code != 200:
                    raise DiagnosticReadError("unavailable")
                try:
                    declared = int(response.headers.get("content-length", "0"))
                except ValueError as exc:
                    raise DiagnosticReadError("invalid_response") from exc
                if declared < 0 or declared > 256_000:
                    raise DiagnosticReadError("invalid_response")
                parts = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > 256_000:
                        raise DiagnosticReadError("invalid_response")
                    parts.append(chunk)
                body = b"".join(parts)
        except httpx.TimeoutException as exc:
            raise DiagnosticReadError("timeout") from exc
        except httpx.RequestError as exc:
            raise DiagnosticReadError("unavailable") from exc
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise DiagnosticReadError("invalid_response") from exc
        if not isinstance(data, dict) or data.get("status") != "success":
            raise DiagnosticReadError("invalid_response")
        return data

    def _prom_value(self, query: str) -> tuple[float, datetime] | None:
        # Prometheus returns instant-query timestamps at millisecond precision.
        # Floor the requested time so its echoed sample stays inside the
        # evidence window, whose end is the original microsecond timestamp.
        query_time = math.floor(self.now.timestamp() * 1000) / 1000
        data = self._get(
            self.prom, "/api/v1/query", {"query": query, "time": query_time}
        )
        result = data.get("data")
        if not isinstance(result, dict) or result.get("resultType") != "vector":
            raise DiagnosticReadError("invalid_response")
        rows = result.get("result")
        if not isinstance(rows, list) or len(rows) > 1:
            raise DiagnosticReadError("invalid_response")
        if not rows:
            return None
        row = rows[0]
        try:
            raw = row["value"]
            value = float(raw[1])
            observed = float(raw[0])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise DiagnosticReadError("invalid_response") from exc
        if not math.isfinite(value) or not math.isfinite(observed):
            raise DiagnosticReadError("invalid_response")
        if (
            not self.now.timestamp() - self.config.max_sample_age_seconds
            <= observed
            <= self.now.timestamp()
        ):
            raise DiagnosticReadError("stale")
        return value, datetime.fromtimestamp(observed, UTC)

    def read(
        self,
        kind: DiagnosticKind,
        incident_id: str,
        service: str,
        *,
        limit: int | None = None,
    ) -> dict[str, Any]:
        if service != self.config.service:
            raise DiagnosticReadError("invalid_response")
        observed_at = self.now.isoformat().replace("+00:00", "Z")
        base = {
            "incident_id": incident_id,
            "service": service,
            "observed_at": observed_at,
            "source_type": "observability",
        }
        if kind == "health":
            measurement = self._prom_value(self.config.health_query)
            if measurement is None:
                data = {
                    **base,
                    "status": "unknown",
                    "checks": [],
                    "quality_notes": ["Health query returned no sample."],
                }
            else:
                value, sample_time = measurement
                base["observed_at"] = sample_time.isoformat().replace("+00:00", "Z")
                status = "healthy" if value >= 1 else "unhealthy"
                checks = [
                    {
                        "id": "availability",
                        "status": status,
                        "detail": f"Configured health query returned {value:g}.",
                        "sampled_at": base["observed_at"],
                    }
                ]
                quality_notes = []
                for name, query in sorted(
                    self.config.dependency_health_queries.items()
                ):
                    failed = False
                    try:
                        dependency = self._prom_value(query)
                    except DiagnosticReadError as exc:
                        dependency = None
                        failed = True
                        quality_notes.append(
                            f"Dependency {name} health query failed: {exc.category}."
                        )
                    if dependency is None:
                        check_status = "unknown"
                        detail = f"Dependency {name} health measurement unavailable."
                        if not failed:
                            quality_notes.append(
                                f"Dependency {name} health query returned no sample."
                            )
                    else:
                        check_status = "healthy" if dependency[0] >= 1 else "unhealthy"
                        detail = (
                            f"Dependency {name} health query returned "
                            f"{dependency[0]:g}."
                        )
                    check = {"id": name, "status": check_status, "detail": detail}
                    if dependency is not None:
                        check["sampled_at"] = (
                            dependency[1].isoformat().replace("+00:00", "Z")
                        )
                    checks.append(check)
                data = {
                    **base,
                    "status": status,
                    "checks": checks,
                    "quality_notes": quality_notes,
                }
        elif kind == "metrics":
            total_measurement = self._prom_value(self.config.total_requests_query)
            failed_measurement = self._prom_value(self.config.failed_requests_query)
            latency_measurement = self._prom_value(self.config.latency_p95_query)
            cpu_measurement = (
                self._prom_value(self.config.cpu_utilization_query)
                if self.config.cpu_utilization_query
                else None
            )
            metrics = []
            quality_notes = []
            window = f"{self.config.window_minutes}m"
            start = (
                (self.now - timedelta(minutes=self.config.window_minutes))
                .isoformat()
                .replace("+00:00", "Z")
            )
            end = observed_at
            samples = [
                item[1]
                for item in (
                    total_measurement,
                    failed_measurement,
                    latency_measurement,
                    cpu_measurement,
                )
                if item is not None
            ]
            if (
                samples
                and (max(samples) - min(samples)).total_seconds()
                > self.config.max_metric_skew_seconds
            ):
                raise DiagnosticReadError("incompatible_window")
            total = total_measurement[0] if total_measurement else None
            failed = failed_measurement[0] if failed_measurement else None
            latency = latency_measurement[0] if latency_measurement else None
            if total is not None and failed is not None:
                if total < 0 or failed < 0 or failed > total:
                    raise DiagnosticReadError("invalid_response")
                if total >= self.config.minimum_request_count:
                    metrics.append(
                        {
                            "id": "http_error_ratio",
                            "name": "http_error_ratio",
                            "value": failed / total,
                            "unit": "ratio",
                            "window": window,
                            "calculation": f"calculated: {failed:g} / {total:g}",
                            "sampled_at": total_measurement[1]
                            .isoformat()
                            .replace("+00:00", "Z"),
                            "window_start": start,
                            "window_end": end,
                            "request_count": total,
                        }
                    )
                else:
                    quality_notes.append(
                        f"Request count {total:g} is below the configured minimum "
                        f"{self.config.minimum_request_count}; error ratio and p95 "
                        "were withheld."
                    )
            elif total is None:
                quality_notes.append(
                    "Total request count is unavailable; error ratio and p95 "
                    "were withheld."
                )
            else:
                quality_notes.append(
                    "Failed request count is unavailable; error ratio was withheld."
                )
            if (
                latency is not None
                and total is not None
                and total >= self.config.minimum_request_count
            ):
                if latency < 0:
                    raise DiagnosticReadError("invalid_response")
                metrics.append(
                    {
                        "id": "request_latency_p95_seconds",
                        "name": "request_latency_p95_seconds",
                        "value": latency,
                        "unit": "seconds",
                        "window": window,
                        "calculation": "source-calculated p95",
                        "sampled_at": latency_measurement[1]
                        .isoformat()
                        .replace("+00:00", "Z"),
                        "window_start": start,
                        "window_end": end,
                        "request_count": total,
                    }
                )
            elif latency is None:
                quality_notes.append("p95 latency query returned no sample.")
            if cpu_measurement is not None:
                cpu, cpu_time = cpu_measurement
                if not 0 <= cpu <= 1:
                    raise DiagnosticReadError("invalid_response")
                metrics.append(
                    {
                        "id": "cpu_utilization_ratio",
                        "name": "cpu_utilization_ratio",
                        "value": cpu,
                        "unit": "ratio",
                        "window": window,
                        "calculation": "source-calculated CPU utilization",
                        "sampled_at": cpu_time.isoformat().replace("+00:00", "Z"),
                        "window_start": start,
                        "window_end": end,
                    }
                )
            data = {**base, "metrics": metrics, "quality_notes": quality_notes}
            if self.config.route_analysis is not None:
                try:
                    findings, route_notes = analyze_routes(
                        self.config.route_analysis,
                        now=self.now,
                        window_minutes=self.config.window_minutes,
                        minimum_request_count=self.config.minimum_request_count,
                        max_sample_age_seconds=self.config.max_sample_age_seconds,
                        max_metric_skew_seconds=self.config.max_metric_skew_seconds,
                        impact_policy=self.config.impact_policy,
                        fetch=lambda path, params: self._get(self.prom, path, params),
                    )
                except DiagnosticReadError as exc:
                    findings = []
                    route_notes = [
                        f"Route analysis unavailable ({exc.category}); "
                        "service metrics remain available."
                    ]
                data["route_findings"] = findings
                data["quality_notes"].extend(route_notes)
        elif kind == "logs":
            limit = 20 if limit is None else limit
            if not 1 <= limit <= 50:
                raise ValueError("log limit must be between 1 and 50")
            start = self.now - timedelta(minutes=self.config.window_minutes)
            response = self._get(
                self.loki,
                "/loki/api/v1/query_range",
                {
                    "query": self.config.logs_query,
                    "start": int(start.timestamp() * 1_000_000_000),
                    "end": int(self.now.timestamp() * 1_000_000_000),
                    "limit": limit,
                    "direction": "backward",
                },
            )
            result = response.get("data")
            if (
                not isinstance(result, dict)
                or result.get("resultType") != "streams"
                or not isinstance(result.get("result"), list)
            ):
                raise DiagnosticReadError("invalid_response")
            entries = []
            for stream in result["result"]:
                if not isinstance(stream, dict) or not isinstance(
                    stream.get("values"), list
                ):
                    raise DiagnosticReadError("invalid_response")
                labels = stream.get("stream", {})
                if not isinstance(labels, dict):
                    raise DiagnosticReadError("invalid_response")
                for raw in stream["values"]:
                    if len(entries) >= limit:
                        break
                    try:
                        stamp = int(raw[0])
                        if (
                            not int(start.timestamp() * 1_000_000_000)
                            <= stamp
                            <= int(self.now.timestamp() * 1_000_000_000)
                        ):
                            raise DiagnosticReadError("stale")
                        message = str(raw[1])[:256]
                        timestamp = (
                            datetime.fromtimestamp(stamp / 1_000_000_000, UTC)
                            .isoformat()
                            .replace("+00:00", "Z")
                        )
                    except (IndexError, TypeError, ValueError, OverflowError) as exc:
                        raise DiagnosticReadError("invalid_response") from exc
                    level = str(labels.get("level", "info")).lower()
                    if level == "warning":
                        level = "warn"
                    if level not in ("debug", "info", "warn", "error"):
                        level = "info"
                    entries.append(
                        {
                            "id": f"loki-{len(entries) + 1}",
                            "timestamp": timestamp,
                            "component": str(labels.get("component", service))[:64],
                            "level": level,
                            "message": message,
                        }
                    )
            data = {**base, "entries": entries}
            if not entries:
                data["quality_notes"] = ["No logs matched the configured query window."]
        else:
            raise ValueError("kind must be health, metrics, or logs")
        return validate_diagnostic_response(
            kind, incident_id, service, data, limit=limit if kind == "logs" else None
        )
