"""Read bounded local HTTP JSON and optional JSONL logs as diagnostic evidence."""

import ipaddress
import json
import math
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sentinel.schemas import DiagnosticKind
from sentinel.tools.diagnostics import DiagnosticReadError, validate_diagnostic_response

_PATH = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*\Z")
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
_MAX_JSON = 64_000
_MAX_LOG = 256_000


def _local_url(value: str) -> str:
    parsed = urlsplit(value)
    try:
        loopback = (
            parsed.hostname == "localhost"
            or ipaddress.ip_address(parsed.hostname or "").is_loopback
        )
        port = parsed.port
    except ValueError:
        raise ValueError("local source URL has an invalid host or port") from None
    if (
        parsed.scheme != "http"
        or not loopback
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/")
        or port == 0
        or len(value) > 500
    ):
        raise ValueError("local source URL must be loopback HTTP without credentials")
    return value


def _field(data: dict, path: str) -> object:
    current: object = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            raise KeyError(path)
        current = current[part]
    return current


class MetricField(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(min_length=1, max_length=64)
    field: str = Field(min_length=1, max_length=128)
    unit: str = Field(min_length=1, max_length=32)
    window: str = Field(min_length=1, max_length=32)

    @field_validator("id")
    @classmethod
    def valid_id(cls, value: str) -> str:
        if not _ID.fullmatch(value):
            raise ValueError("invalid metric ID")
        return value

    @field_validator("field")
    @classmethod
    def valid_field(cls, value: str) -> str:
        if not _PATH.fullmatch(value):
            raise ValueError("metric field must be a dotted object path")
        return value


class LocalSourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    service: str = Field(min_length=1, max_length=64)
    health_url: str
    health_status_field: str | None = "status"
    healthy_values: list[str] = Field(
        default_factory=lambda: ["ok", "healthy"], max_length=10
    )
    unhealthy_values: list[str] = Field(
        default_factory=lambda: ["unhealthy", "no_model", "error"], max_length=10
    )
    metrics_url: str | None = None
    metrics: list[MetricField] = Field(default_factory=list, max_length=10)
    logs_file: str | None = None
    log_window_minutes: int = Field(default=5, ge=1, le=60)
    timeout_seconds: float = Field(default=5.0, gt=0, le=30, allow_inf_nan=False)

    @field_validator("health_url", "metrics_url")
    @classmethod
    def valid_url(cls, value: str | None) -> str | None:
        return _local_url(value) if value is not None else None

    @field_validator("health_status_field")
    @classmethod
    def valid_status_field(cls, value: str | None) -> str | None:
        if value is not None and not _PATH.fullmatch(value):
            raise ValueError("health status field must be a dotted object path")
        return value

    @model_validator(mode="after")
    def valid_mapping(self) -> "LocalSourceConfig":
        if self.metrics and self.metrics_url is None:
            raise ValueError("metrics require a metrics_url")
        if self.metrics_url is not None and not self.metrics:
            raise ValueError("metrics_url requires metric field mappings")
        if len({item.id for item in self.metrics}) != len(self.metrics):
            raise ValueError("duplicate metric ID")
        for values in (self.healthy_values, self.unhealthy_values):
            if any(not value or value != value.strip().casefold() for value in values):
                raise ValueError("health values must be lowercase and nonempty")
        if set(self.healthy_values) & set(self.unhealthy_values):
            raise ValueError("healthy and unhealthy values overlap")
        if self.health_status_field is not None and not (
            self.healthy_values or self.unhealthy_values
        ):
            raise ValueError("health status field requires mapped values")
        if self.logs_file is not None and not self.logs_file.strip():
            raise ValueError("logs_file must be nonempty")
        return self


def load_local_source_config(path: Path) -> tuple[LocalSourceConfig, Path]:
    path = path.expanduser()
    if path.is_symlink():
        raise ValueError("Local source config cannot be a symlink")
    path = path.resolve(strict=True)
    if not path.is_file() or path.stat().st_size > 16_384:
        raise ValueError("Invalid local source config")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid local source config")
    return LocalSourceConfig.model_validate(data), path.parent


class LocalSourceClient:
    """No credentials or redirects; configured reads are bounded and read-only."""

    def __init__(
        self,
        config: LocalSourceConfig,
        config_dir: Path,
        *,
        transport: httpx.BaseTransport | None = None,
        now: datetime | None = None,
    ) -> None:
        self.config = config
        self.config_dir = config_dir
        self.now = now
        self.http = httpx.Client(
            timeout=config.timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def __enter__(self) -> "LocalSourceClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.http.close()

    def _time(self) -> datetime:
        return self.now or datetime.now(UTC)

    def _get(self, url: str) -> tuple[int, dict | None]:
        try:
            with self.http.stream("GET", url) as response:
                status = response.status_code
                if status == 404:
                    raise DiagnosticReadError("not_found")
                if 300 <= status < 500:
                    raise DiagnosticReadError("invalid_response")
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > _MAX_JSON:
                        raise DiagnosticReadError("invalid_response")
        except httpx.TimeoutException as exc:
            raise DiagnosticReadError("timeout") from exc
        except httpx.RequestError as exc:
            raise DiagnosticReadError("unavailable") from exc
        try:
            data = json.loads(raw)
        except (UnicodeError, ValueError):
            data = None
        return status, data if isinstance(data, dict) else None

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
        now = self._time()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone aware")
        base = {
            "incident_id": incident_id,
            "service": service,
            "observed_at": now.isoformat().replace("+00:00", "Z"),
            "source_type": "local",
        }
        if kind == "health":
            result = self._health(base)
        elif kind == "metrics":
            result = self._metrics(base)
        elif kind == "logs":
            result = self._logs(base, now)
        else:
            raise ValueError("kind must be health, metrics, or logs")
        return validate_diagnostic_response(
            kind, incident_id, service, result, limit=limit
        )

    def _health(self, base: dict) -> dict:
        status_code, data = self._get(self.config.health_url)
        notes = []
        if status_code >= 500:
            status = "unhealthy"
            detail = f"Health endpoint returned HTTP {status_code}."
        elif self.config.health_status_field is None:
            status = "healthy"
            detail = f"Health endpoint returned HTTP {status_code}."
        elif data is None:
            raise DiagnosticReadError("invalid_response")
        else:
            try:
                value = _field(data, self.config.health_status_field)
            except KeyError:
                value = None
            if not isinstance(value, str) or not value.strip():
                status = "unknown"
                detail = "Configured health status field is missing or invalid."
                notes.append(detail)
            else:
                normalized = value.strip().casefold()
                status = (
                    "healthy"
                    if normalized in self.config.healthy_values
                    else "unhealthy"
                    if normalized in self.config.unhealthy_values
                    else "unknown"
                )
                detail = (
                    f"Health status field returned {value[:80]!r}; HTTP {status_code}."
                )
                if status == "unknown":
                    notes.append("Health status value is not mapped by the config.")
        return {
            **base,
            "status": status,
            "checks": [{"id": "availability", "status": status, "detail": detail}],
            "quality_notes": notes,
        }

    def _metrics(self, base: dict) -> dict:
        if self.config.metrics_url is None:
            return {
                **base,
                "metrics": [],
                "quality_notes": ["No local metrics endpoint is configured."],
            }
        status, data = self._get(self.config.metrics_url)
        if status >= 500:
            raise DiagnosticReadError("unavailable")
        if data is None:
            raise DiagnosticReadError("invalid_response")
        items = []
        notes = []
        for mapping in self.config.metrics:
            try:
                value = _field(data, mapping.field)
            except KeyError:
                value = None
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                notes.append(f"Metric {mapping.id} is missing or nonnumeric.")
                continue
            items.append(
                {
                    "id": mapping.id,
                    "name": mapping.id,
                    "value": float(value),
                    "unit": mapping.unit,
                    "window": mapping.window,
                    "calculation": "source-supplied JSON field",
                }
            )
        if items:
            notes.append(
                "Metric source sample time is unavailable; freshness is unverified."
            )
        return {**base, "metrics": items, "quality_notes": notes}

    def _logs(self, base: dict, now: datetime) -> dict:
        if self.config.logs_file is None:
            return {
                **base,
                "entries": [],
                "quality_notes": ["No local log file is configured."],
            }
        path = Path(self.config.logs_file).expanduser()
        if not path.is_absolute():
            path = self.config_dir / path
        try:
            if (
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > _MAX_LOG
            ):
                raise DiagnosticReadError("invalid_response")
            raw = path.read_bytes()
            if len(raw) > _MAX_LOG:
                raise DiagnosticReadError("invalid_response")
            lines = raw.decode("utf-8").splitlines()
        except FileNotFoundError as exc:
            raise DiagnosticReadError("not_found") from exc
        except (OSError, UnicodeError) as exc:
            raise DiagnosticReadError("invalid_response") from exc
        cutoff = now - timedelta(minutes=self.config.log_window_minutes)
        entries = []
        for index, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
                if not isinstance(item, dict):
                    raise ValueError("log line must be an object")
                timestamp = datetime.fromisoformat(
                    item["timestamp"].replace("Z", "+00:00")
                )
                if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                    raise ValueError("naive timestamp")
                if timestamp > now:
                    raise ValueError("future timestamp")
            except (KeyError, TypeError, AttributeError, ValueError) as exc:
                raise DiagnosticReadError("invalid_response") from exc
            if timestamp < cutoff:
                continue
            level = item.get("level")
            if level == "warning":
                level = "warn"
            entries.append(
                {
                    "id": f"line-{index}",
                    "timestamp": item["timestamp"],
                    "component": item.get("component", self.config.service),
                    "level": level,
                    "message": item.get("message"),
                }
            )
        bounded = entries[-20:]
        return {
            **base,
            "entries": bounded,
            "quality_notes": ["No recent local log entries matched the window."]
            if not bounded
            else [],
        }
