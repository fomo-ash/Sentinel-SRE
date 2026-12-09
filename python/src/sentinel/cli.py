"""Run read-only investigations or an interactive local remediation review."""

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from uuid import uuid4

from langgraph.types import Command

from sentinel.config import checkpoint_database
from sentinel.graph import build_graph
from sentinel.tools.diagnostics import DiagnosticClient, HTTPDiagnosticClient
from sentinel.tools.remediation import HTTPRemediationClient, RemediationClient

_CHECKPOINT_VERSION = 1


def _incident(args: argparse.Namespace) -> dict:
    return {
        "incident": {
            "id": args.id,
            "service": args.service,
            "summary": args.summary,
        }
    }


def _read_only(args: argparse.Namespace, client: DiagnosticClient) -> dict:
    graph = build_graph(diagnostic_client=client)
    result = graph.invoke(
        _incident(args),
        {
            "configurable": {
                "thread_id": str(uuid4()),
                "investigation_mode": "simulated",
            }
        },
    )
    return {
        "incident": result["incident"],
        "final_severity": result["final_severity"],
        "investigation_stop_reason": result["investigation_stop_reason"],
        "investigation_round": result["investigation_round"],
        "tool_call_count": result["tool_call_count"],
        "diagnostic_latency_ms": result["diagnostic_latency_ms"],
        "evidence": result["evidence"],
        "diagnostic_failures": result["diagnostic_failures"],
        "diagnosis": result["diagnosis"],
    }


def _decision_response(
    prompt: dict, read_input: Callable[[str], str], emit: Callable[[str], None]
) -> dict | None:
    """Collect a human decision; empty, invalid, or closed input never approves."""
    for _ in range(3):
        try:
            decision = read_input("Decision (approve/reject): ").strip().lower()
            if decision not in ("approve", "reject"):
                emit("Enter exactly 'approve' or 'reject'.")
                continue
            operator_id = read_input("Operator ID: ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if not operator_id or len(operator_id) > 128:
            emit("Operator ID must be 1 to 128 nonblank characters.")
            continue
        proposal = prompt["proposal"]
        return {
            "thread_id": prompt["thread_id"],
            "proposal_id": proposal["proposal_id"],
            "proposal_fingerprint": proposal["fingerprint"],
            "incident_id": proposal["incident_id"],
            "service": proposal["service"],
            "decision": decision,
            "operator_id": operator_id,
        }
    return None


def run_operator_flow(
    args: argparse.Namespace,
    diagnostic_client: DiagnosticClient,
    remediation_client: RemediationClient,
    *,
    read_input: Callable[[str], str],
    emit: Callable[[str], None],
) -> int:
    """Keep the graph and its process-local checkpoint alive during review."""
    graph = build_graph(
        diagnostic_client=diagnostic_client,
        remediation_client=remediation_client,
    )
    config = {
        "configurable": {
            "thread_id": str(uuid4()),
            "investigation_mode": "simulated",
            "remediation_mode": "simulated",
        }
    }
    result = graph.invoke(_incident(args), config)
    if "__interrupt__" in result:
        prompt = result["__interrupt__"][0].value
        checkpoint = graph.get_state(config)
        if (
            checkpoint.next != ("approval",)
            or checkpoint.values.get("remediation_outcome") != "awaiting_approval"
            or checkpoint.values.get("approval_decision") is not None
            or checkpoint.values.get("execution_receipt") is not None
            or checkpoint.values.get("action_proposal") != prompt.get("proposal")
        ):
            raise ValueError("Approval checkpoint does not match the proposal")
        emit(
            json.dumps(
                {
                    "thread_id": prompt["thread_id"],
                    "proposal": prompt["proposal"],
                    "current_evidence_ids": prompt["current_evidence_ids"],
                    "warning": prompt["warning"],
                    "checkpoint_outcome": "awaiting_approval",
                    "approval_recorded": False,
                    "action_receipt_recorded": False,
                },
                indent=2,
            )
        )
        response = _decision_response(prompt, read_input, emit)
        if response is None:
            emit("Review ended without a decision. No action was requested.")
            return 2
        result = graph.invoke(Command(resume=response), config)
        if "__interrupt__" in result:
            emit("Decision was not accepted. No action was requested.")
            return 2
    report = result.get("remediation_report")
    if report is None:
        raise ValueError("Remediation flow ended without a report")
    emit(
        json.dumps(
            {"thread_id": config["configurable"]["thread_id"], "report": report},
            indent=2,
        )
    )
    return 0


def _durable_review(args: argparse.Namespace) -> int:
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError as exc:
        raise ValueError("Install the project with the 'sqlite' extra") from exc

    database = checkpoint_database(args.checkpoint_db)
    requested_thread = args.inspect_thread or args.resume_thread
    metadata = {"sentinel_checkpoint_version": _CHECKPOINT_VERSION}
    config = {
        "configurable": {
            "thread_id": requested_thread or str(uuid4()),
            "investigation_mode": "simulated",
            "remediation_mode": "approval",
        },
        "metadata": metadata,
    }
    thread_id = config["configurable"]["thread_id"]
    mode = "rw" if requested_thread is not None else "rwc"
    with closing(
        sqlite3.connect(
            f"{database.as_uri()}?mode={mode}", uri=True, check_same_thread=False
        )
    ) as connection:
        saver = SqliteSaver(connection)
        if requested_thread is None:
            with HTTPDiagnosticClient() as diagnostic_client:
                graph = build_graph(
                    diagnostic_client=diagnostic_client, checkpointer=saver
                )
                graph.invoke(_incident(args), config)
        else:
            graph = build_graph(checkpointer=saver)

        checkpoint = graph.get_state(config)
        if not checkpoint.values:
            raise ValueError("Checkpoint thread not found")
        if (checkpoint.metadata or {}).get(
            "sentinel_checkpoint_version"
        ) != _CHECKPOINT_VERSION:
            raise ValueError("Unsupported checkpoint workflow version")
        report = checkpoint.values.get("remediation_report")
        if not checkpoint.next and report is not None and args.resume_thread is None:
            print(json.dumps({"thread_id": thread_id, "report": report}, indent=2))
            return 0
        if (
            checkpoint.next != ("approval",)
            or checkpoint.values.get("remediation_outcome") != "awaiting_approval"
            or checkpoint.values.get("approval_mode") != "approval"
            or checkpoint.values.get("approval_decision") is not None
            or checkpoint.values.get("execution_receipt") is not None
            or len(checkpoint.interrupts) != 1
        ):
            raise ValueError("Thread is not awaiting an approval-only decision")
        prompt = checkpoint.interrupts[0].value
        if prompt.get("thread_id") != thread_id or prompt.get(
            "proposal"
        ) != checkpoint.values.get("action_proposal"):
            raise ValueError("Approval checkpoint does not match the proposal")
        print(
            json.dumps(
                {
                    "thread_id": thread_id,
                    "proposal": prompt["proposal"],
                    "current_evidence_ids": prompt["current_evidence_ids"],
                    "checkpoint_outcome": "awaiting_approval",
                    "warning": "This approval-only review cannot execute an action.",
                },
                indent=2,
            ),
            flush=True,
        )
        if args.resume_thread is None:
            return 0
        response = _decision_response(prompt, input, print)
        if response is None:
            print("Review ended without a decision. The proposal remains pending.")
            return 2

        # A separate SQLite transaction serializes decisions across CLI processes.
        # Hold it only while checking the latest snapshot and recording the decision.
        lock_path = database.with_name(f"{database.name}.lock.sqlite3")
        with closing(sqlite3.connect(lock_path)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            if graph.get_state(config).config != checkpoint.config:
                raise ValueError(
                    "The checkpoint changed during review. Inspect it again."
                )
            result = graph.invoke(Command(resume=response), config)
        report = result.get("remediation_report")
        if report is None:
            raise ValueError(
                "Review did not finish with a report. Inspect the thread again."
            )
        print(json.dumps({"thread_id": thread_id, "report": report}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Investigate a synthetic incident through the local mock service."
    )
    parser.add_argument("--id", help="Synthetic diag- incident ID")
    parser.add_argument("--service", help="Service in the fixture")
    parser.add_argument("--summary", help="Reported incident summary")
    parser.add_argument(
        "--simulated-remediation",
        action="store_true",
        help="Interactively review one local synthetic action",
    )
    parser.add_argument(
        "--checkpoint-db", help="Local SQLite file for approval-only review"
    )
    saved_thread = parser.add_mutually_exclusive_group()
    saved_thread.add_argument(
        "--inspect-thread", help="Show a saved thread or its report"
    )
    saved_thread.add_argument("--resume-thread", help="Review a saved pending proposal")
    args = parser.parse_args(argv)

    incident_fields = (args.id, args.service, args.summary)
    if args.inspect_thread is not None or args.resume_thread is not None:
        if not args.checkpoint_db or any(
            value is not None for value in incident_fields
        ):
            parser.error(
                "saved thread commands require --checkpoint-db and a thread ID only"
            )
        thread_id = (
            args.inspect_thread
            if args.inspect_thread is not None
            else args.resume_thread
        )
        if not thread_id.strip() or len(thread_id) > 128:
            parser.error("thread ID must be 1 to 128 nonblank characters")
    elif any(value is None for value in incident_fields):
        parser.error(
            "--id, --service, and --summary are required to start an investigation"
        )
    if args.checkpoint_db is not None and args.simulated_remediation:
        parser.error("SQLite review is available in approval-only mode")
    if args.resume_thread is not None and not sys.stdin.isatty():
        parser.error("resuming a saved review requires an interactive terminal")
    if args.simulated_remediation and not sys.stdin.isatty():
        parser.error("simulated remediation requires an interactive terminal")
    if args.checkpoint_db is not None:
        try:
            return _durable_review(args)
        except ValueError as exc:
            parser.error(str(exc))
        except (sqlite3.Error, OSError):
            parser.error("Checkpoint database is unavailable, invalid, or busy")
    try:
        with HTTPDiagnosticClient() as diagnostic_client:
            if args.simulated_remediation:
                # This client is constructed only after explicit CLI opt-in.
                with HTTPRemediationClient("diag-db-auth") as action_client:
                    return run_operator_flow(
                        args,
                        diagnostic_client,
                        action_client,
                        read_input=input,
                        emit=print,
                    )
            report = _read_only(args, diagnostic_client)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
