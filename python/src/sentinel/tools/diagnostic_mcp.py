"""Read-only synthetic diagnostics over a local MCP stdio subprocess."""

import argparse
import logging
import math
import sys
from contextlib import ExitStack
from typing import Annotated, Any, get_args

from pydantic import Field

from sentinel.config import load_settings, validate_mock_service_origin
from sentinel.schemas import DiagnosticFailureCategory, DiagnosticKind
from sentinel.tools.diagnostics import (
    DiagnosticClient,
    DiagnosticReadError,
    HTTPDiagnosticClient,
    validate_diagnostic_request,
    validate_diagnostic_response,
)

_TOOLS = {kind: f"incident_{kind}" for kind in ("health", "metrics", "logs")}
_FAILURES = frozenset(get_args(DiagnosticFailureCategory))
LogLimit = Annotated[int, Field(strict=True, ge=1, le=50)]


def build_server(diagnostics: DiagnosticClient):
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    server = MCPServer("Sentinel synthetic diagnostics")
    annotations = ToolAnnotations(readOnlyHint=True, destructiveHint=False)

    def observe(kind: DiagnosticKind, incident_id: str, service: str, limit=None):
        try:
            validate_diagnostic_request(incident_id, service)
            result = diagnostics.read(kind, incident_id, service, limit=limit)
            observation = validate_diagnostic_response(
                kind, incident_id, service, result, limit=limit
            )
            return {"observation": observation}
        except DiagnosticReadError as exc:
            return {"error": exc.category}
        except ValueError:
            return {"error": "invalid_response"}

    @server.tool(annotations=annotations)
    def incident_health(incident_id: str, service: str) -> dict[str, Any]:
        """Read current synthetic incident health."""
        return observe("health", incident_id, service)

    @server.tool(annotations=annotations)
    def incident_metrics(incident_id: str, service: str) -> dict[str, Any]:
        """Read current synthetic incident metrics."""
        return observe("metrics", incident_id, service)

    @server.tool(annotations=annotations)
    def incident_logs(
        incident_id: str, service: str, limit: LogLimit = 20
    ) -> dict[str, Any]:
        """Read up to 50 current synthetic incident logs."""
        return observe("logs", incident_id, service, limit)

    return server


class MCPDiagnosticClient:
    """Synchronous graph adapter for one short-lived MCP stdio session."""

    def __init__(self, origin: str | None = None, *, timeout: float = 3.0):
        self._origin = validate_mock_service_origin(
            origin if origin is not None else load_settings().mock_service_url
        )
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("timeout must be a positive finite number")
        self._timeout = timeout
        self._resources = ExitStack()
        self._call = None

    def __enter__(self):
        try:
            from anyio.from_thread import start_blocking_portal
            from mcp import Client, StdioServerParameters
        except ImportError as exc:
            raise ValueError("Install the project with the 'mcp' extra") from exc

        server = StdioServerParameters(
            command=sys.executable,
            args=["-m", "sentinel.tools.diagnostic_mcp", "--origin", self._origin],
        )
        try:
            portal = self._resources.enter_context(start_blocking_portal())
            client = self._resources.enter_context(
                portal.wrap_async_context_manager(
                    Client(server, read_timeout_seconds=8)
                )
            )

            async def call(name, arguments):
                from anyio import fail_after

                with fail_after(self._timeout):
                    return await client.call_tool(name, arguments)

            self._call = lambda name, arguments: portal.call(call, name, arguments)
        except Exception as exc:
            self._resources.close()
            raise DiagnosticReadError("unavailable") from exc
        return self

    def __exit__(self, *_: object) -> None:
        self._call = None
        self._resources.close()

    def read(
        self, kind: DiagnosticKind, incident_id: str, service: str, *, limit=None
    ) -> dict[str, Any]:
        validate_diagnostic_request(incident_id, service)
        if (
            not isinstance(kind, str)
            or kind not in _TOOLS
            or (kind != "logs" and limit is not None)
        ):
            raise ValueError("Unsupported diagnostic kind or limit")
        arguments: dict[str, Any] = {"incident_id": incident_id, "service": service}
        if limit is not None:
            if type(limit) is not int or not 1 <= limit <= 50:
                raise ValueError("log limit must be an integer from 1 to 50")
            arguments["limit"] = limit
        if self._call is None:
            raise DiagnosticReadError("unavailable")
        try:
            result = self._call(_TOOLS[kind], arguments)
        except TimeoutError as exc:
            raise DiagnosticReadError("timeout") from exc
        except Exception as exc:
            raise DiagnosticReadError("unavailable") from exc
        payload = result.structured_content
        if result.is_error or not isinstance(payload, dict):
            raise DiagnosticReadError("invalid_response")
        failure = payload.get("error")
        if (
            payload.keys() == {"error"}
            and isinstance(failure, str)
            and failure in _FAILURES
        ):
            raise DiagnosticReadError(failure)
        if payload.keys() != {"observation"}:
            raise DiagnosticReadError("invalid_response")
        return validate_diagnostic_response(
            kind, incident_id, service, payload["observation"], limit=limit
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve read-only Sentinel diagnostics")
    parser.add_argument("--origin", default=load_settings().mock_service_url)
    args = parser.parse_args()
    logging.getLogger("httpx").setLevel(logging.WARNING)
    with HTTPDiagnosticClient(args.origin) as diagnostics:
        build_server(diagnostics).run(transport="stdio")


if __name__ == "__main__":
    main()
