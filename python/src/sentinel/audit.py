"""Structured local audit events with a fixed field set."""

import json
import logging
import os
import time
from datetime import UTC, datetime
from pathlib import Path

from langchain_core.runnables import RunnableConfig

from sentinel.local_auth import require_private_directory, require_private_file
from sentinel.schemas import InvestigationState


def record_event(
    event: str,
    thread_id: str,
    *,
    action_id: str | None = None,
    outcome: str | None = None,
    failure: str | None = None,
    tool_calls: int | None = None,
    elapsed_ms: float | None = None,
) -> None:
    filename = os.getenv("SENTINEL_AUDIT_LOG")
    if not filename:
        return
    fields = {
        "time": datetime.now(UTC).isoformat(),
        "event": event,
        "thread_id": thread_id,
        "action_id": action_id,
        "outcome": outcome,
        "failure": failure,
        "tool_calls": tool_calls,
        "elapsed_ms": elapsed_ms,
    }
    line = json.dumps({k: v for k, v in fields.items() if v is not None}) + "\n"
    path = Path(filename).expanduser().absolute()
    try:
        if path.suffix != ".jsonl":
            raise ValueError("Audit log requires a .jsonl path")
        require_private_directory(path.parent)
        if path.exists() or path.is_symlink():
            require_private_file(path)
        descriptor = os.open(
            path,
            os.O_CREAT | os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            os.write(descriptor, line.encode("utf-8"))
        finally:
            os.close(descriptor)
    except (OSError, ValueError):
        logging.getLogger(__name__).warning("Sentinel audit file is unavailable")


def audited_node(event, handler):
    """Record a node outcome and bounded counters without serializing its state."""

    def observed(state: InvestigationState, config: RunnableConfig) -> dict:
        started = time.perf_counter()
        update = handler(state, config)
        fields = {**state, **update}
        execution = (
            fields.get("execution_receipt") or fields.get("execution_intent") or {}
        )
        verification = update.get("verification_result") or {}
        decision = update.get("approval_decision") or {}
        record_event(
            event,
            config.get("configurable", {}).get("thread_id", ""),
            action_id=execution.get("action_id"),
            outcome=decision.get("decision") or fields.get("remediation_outcome"),
            failure=verification.get("failure_reason")
            or update.get("execution_failure_reason"),
            tool_calls=fields.get("tool_call_count"),
            elapsed_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        return update

    return observed
