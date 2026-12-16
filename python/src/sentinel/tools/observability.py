
"""Read configured Prometheus metrics and Loki logs for one incident."""

import json
import math
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from sentinel.schemas import DiagnosticKind
from sentinel.tools.diagnostics import (
    DiagnosticReadError,
    validate_diagnostic_response,
)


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
    total_requests_query: str = Field(min_length=1, max_length=1000)
    failed_requests_query: str = Field(min_length=1, max_length=1000)
    latency_p95_query: str = Field(min_length=1, max_length=1000)
    logs_query: str = Field(min_length=1, max_length=1000)
    window_minutes: int = Field(ge=1, le=60)

    @field_validator("prometheus_url", "loki_url")
    @classmethod
    def valid_origin(cls, value: str) -> str:
        return _origin(value)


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

    def _prom_value(self, query: str) -> float | None:
        data = self._get(
            self.prom, "/api/v1/query", {"query": query, "time": self.now.timestamp()}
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
            not (self.now - timedelta(minutes=self.config.window_minutes)).timestamp()
            <= observed
            <= self.now.timestamp()
        ):
            raise DiagnosticReadError("invalid_response")
        return value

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
            value = self._prom_value(self.config.health_query)
            if value is None:
                data = {**base, "status": "unknown", "checks": []}
            else:
                status = "healthy" if value >= 1 else "unhealthy"
                data = {
                    **base,
                    "status": status,
                    "checks": [
                        {
                            "id": "availability",
                            "status": status,
                            "detail": f"Configured health query returned {value:g}.",
                        }
                    ],
                }
        elif kind == "metrics":
            total = self._prom_value(self.config.total_requests_query)
            failed = self._prom_value(self.config.failed_requests_query)
            latency = self._prom_value(self.config.latency_p95_query)
            metrics = []
            window = f"{self.config.window_minutes}m"
            if total is not None and failed is not None:
                if total < 0 or failed < 0 or failed > total:
                    raise DiagnosticReadError("invalid_response")
                if total > 0:
                    metrics.append(
                        {
                            "id": "http_error_ratio",
                            "name": "http_error_ratio",
                            "value": failed / total,
                            "unit": "ratio",
                            "window": window,
                            "calculation": f"calculated: {failed:g} / {total:g}",
                        }
                    )
            if latency is not None:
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
                    }
                )
            data = {**base, "metrics": metrics}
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
        else:
            raise ValueError("kind must be health, metrics, or logs")
        return validate_diagnostic_response(
            kind, incident_id, service, data, limit=limit if kind == "logs" else None
        )
