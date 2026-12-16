"""Read bounded diagnostic snapshots exported from a user's project."""

import json
from pathlib import Path
from typing import Any

from sentinel.schemas import DiagnosticKind
from sentinel.tools.diagnostics import (
    DiagnosticReadError,
    validate_diagnostic_response,
)

_MAX_FILE_BYTES = 256_000
_FILENAMES = {"health": "health.json", "metrics": "metrics.json", "logs": "logs.json"}


class SnapshotDirectoryClient:
    """Local, read-only DiagnosticClient over three named JSON files."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory.expanduser().resolve(strict=True)
        if not self.directory.is_dir():
            raise ValueError("snapshot path must be a directory")

    def read(
        self,
        kind: DiagnosticKind,
        incident_id: str,
        service: str,
        *,
        limit: int | None = None,
    ) -> dict[str, Any]:
        if kind not in _FILENAMES:
            raise ValueError("kind must be health, metrics, or logs")
        path = self.directory / _FILENAMES[kind]
        try:
            if not path.exists():
                raise DiagnosticReadError("not_found")
            if (
                path.is_symlink()
                or not path.is_file()
                or path.stat().st_size > _MAX_FILE_BYTES
            ):
                raise DiagnosticReadError("invalid_response")
            with path.open("rb") as source:
                raw = source.read(_MAX_FILE_BYTES + 1)
            if len(raw) > _MAX_FILE_BYTES:
                raise DiagnosticReadError("invalid_response")
            data = json.loads(raw)
        except FileNotFoundError as exc:
            raise DiagnosticReadError("not_found") from exc
        except (OSError, UnicodeError, ValueError) as exc:
            raise DiagnosticReadError("invalid_response") from exc
        if not isinstance(data, dict):
            raise DiagnosticReadError("invalid_response")
        data["source_type"] = "snapshot"
        return validate_diagnostic_response(
            kind, incident_id, service, data, limit=limit
        )
