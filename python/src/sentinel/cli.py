"""Run read-only investigations or an interactive local remediation review."""

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable
from contextlib import ExitStack, closing
from uuid import uuid4

from langgraph.types import Command

from sentinel.audit import record_event
from sentinel.config import checkpoint_database
from sentinel.graph import build_graph
from sentinel.local_auth import operator_identity, workflow_token
from sentinel.nodes.impact_policy import ImpactPolicy
from sentinel.nodes.live_diagnosis import LiveDiagnosisPolicy
from sentinel.nodes.live_model import LiveHypothesisModel
from sentinel.state_ops import checkpoint_lock
from sentinel.tools.diagnostic_mcp import MCPDiagnosticClient
from sentinel.tools.diagnostics import (
    DiagnosticClient,
    DiagnosticReadError,
    HTTPDiagnosticClient,
)
from sentinel.tools.remediation import HTTPRemediationClient, RemediationClient

_CHECKPOINT_VERSION = 2


def _incident(args: argparse.Namespace) -> dict:
    return {
        "incident": {
            "id": args.id,
            "service": args.service,
            "summary": args.summary,
        }
    }


def _read_only(
    args: argparse.Namespace,
    client: DiagnosticClient,
    *,
    impact_policy: ImpactPolicy | None = None,
    live_diagnosis_policy: LiveDiagnosisPolicy | None = None,
    live_hypothesis_model: LiveHypothesisModel | None = None,
) -> dict:
    graph = build_graph(
        diagnostic_client=client,
        impact_policy=impact_policy,
        live_diagnosis_policy=live_diagnosis_policy,
        live_hypothesis_model=live_hypothesis_model,
    )
    result = graph.invoke(
        _incident(args),
        {
            "configurable": {
                "thread_id": str(uuid4()),
                "investigation_mode": "simulated",
                "live_model_mode": (
                    "hypotheses" if live_hypothesis_model is not None else "off"
                ),
            }
        },
    )
    return {
        "incident": result["incident"],
        "final_severity": result["final_severity"],
        "severity_assessment": result.get("severity_assessment"),
        "hypothesis_assessments": result.get("hypothesis_assessments", []),
        "next_checks": result.get("next_checks", []),
        "hypothesis_model_failure": result.get("hypothesis_model_failure"),
        "investigation_stop_reason": result["investigation_stop_reason"],
        "investigation_round": result["investigation_round"],
        "tool_call_count": result["tool_call_count"],
        "diagnostic_latency_ms": result["diagnostic_latency_ms"],
        "evidence": result["evidence"],
        "diagnostic_failures": result["diagnostic_failures"],
        "quality_notes": result.get("quality_notes", []),
        "route_findings": result.get("route_findings", []),
        "diagnosis": result["diagnosis"],
    }


def _decision_response(
    prompt: dict,
    read_input: Callable[[str], str],
    emit: Callable[[str], None],
    operator: str | None = None,
) -> dict | None:
    """Collect a human decision; empty, invalid, or closed input never approves."""
    for _ in range(3):
        try:
            decision = read_input("Decision (approve/reject): ").strip().lower()
            if decision not in ("approve", "reject"):
                emit("Enter exactly 'approve' or 'reject'.")
                continue
            operator_id = operator or read_input("Operator ID: ").strip()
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
    operator: str | None = None,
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
            "sentinel_operator": operator,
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
        response = _decision_response(prompt, read_input, emit, operator)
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


def _durable_graph(saver, resources: ExitStack, mode: str):
    actions = None
    if mode == "simulated":
        actions = resources.enter_context(
            HTTPRemediationClient("diag-db-auth", token=workflow_token())
        )
    diagnostics = resources.enter_context(HTTPDiagnosticClient())
    return build_graph(
        diagnostic_client=diagnostics, remediation_client=actions, checkpointer=saver
    )


def _saved_mode(checkpoint, owner: str) -> str:
    metadata = checkpoint.metadata or {}
    version = metadata.get("sentinel_checkpoint_version")
    saved_owner = metadata.get("sentinel_owner")
    if version == 1 and saved_owner is None:
        # Legacy reviews can only be opened from an account-private database.
        mode = "approval"
    elif version == _CHECKPOINT_VERSION:
        if saved_owner != owner:
            raise ValueError("Checkpoint is owned by another OS account")
        mode = metadata.get("sentinel_remediation_mode")
    else:
        raise ValueError("Unsupported checkpoint workflow version")
    if mode not in ("approval", "simulated") or checkpoint.values.get(
        "approval_mode"
    ) not in (None, mode):
        raise ValueError("Checkpoint remediation mode is inconsistent")
    return mode


def _print_saved(thread_id: str, key: str, value: dict) -> None:
    print(json.dumps({"thread_id": thread_id, key: value}, indent=2), flush=True)


def _durable_review(args: argparse.Namespace) -> int:
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError as exc:
        raise ValueError("Install the project with the 'sqlite' extra") from exc

    database = checkpoint_database(args.checkpoint_db)
    requested_thread = args.inspect_thread or args.resume_thread
    owner = operator_identity()
    review_mode = "simulated" if args.simulated_remediation else "approval"
    metadata = {
        "sentinel_checkpoint_version": _CHECKPOINT_VERSION,
        "sentinel_owner": owner,
        "sentinel_remediation_mode": review_mode,
    }
    config = {
        "configurable": {
            "thread_id": requested_thread or str(uuid4()),
            "investigation_mode": "simulated",
            "remediation_mode": review_mode,
            "sentinel_operator": owner,
        },
        "metadata": metadata,
    }
    thread_id = config["configurable"]["thread_id"]
    mode = "rw" if requested_thread is not None else "rwc"
    with ExitStack() as resources:
        connection = resources.enter_context(
            closing(
                sqlite3.connect(
                    f"{database.as_uri()}?mode={mode}",
                    uri=True,
                    check_same_thread=False,
                )
            )
        )
        saver = SqliteSaver(connection)
        graph = build_graph(checkpointer=saver)
        if requested_thread is None:
            graph = _durable_graph(saver, resources, review_mode)
            graph.invoke(_incident(args), config, durability="sync")

        checkpoint = graph.get_state(config)
        if not checkpoint.values:
            raise ValueError("Checkpoint thread not found")
        review_mode = _saved_mode(checkpoint, owner)
        config["configurable"]["remediation_mode"] = review_mode
        metadata["sentinel_remediation_mode"] = review_mode
        report = checkpoint.values.get("remediation_report")
        if not checkpoint.next:
            if report is not None and args.resume_thread is None:
                _print_saved(thread_id, "report", report)
                return 0
            raise ValueError(
                "Thread is not awaiting an approval-only decision or recovery"
            )

        invocation = None
        if checkpoint.next == ("approval",):
            invocation = _pending_decision(
                checkpoint,
                thread_id,
                owner,
                review_mode,
                resume=args.resume_thread is not None,
            )
            if invocation is None:
                return 0 if args.resume_thread is None else 2
        else:
            decision = checkpoint.values.get("approval_decision")
            if args.resume_thread is None:
                _print_saved(
                    thread_id,
                    "recovery",
                    {
                        "next": checkpoint.next,
                        "recorded_decision": decision,
                        "receipt": checkpoint.values.get("execution_receipt"),
                    },
                )
                return 0
            if not decision or decision.get("operator_id") != owner:
                raise ValueError(
                    "Recovery requires a decision recorded by this OS account"
                )

        # A separate SQLite transaction serializes decisions across CLI processes.
        # Hold it only while checking the latest snapshot and recording the decision.
        with checkpoint_lock(database):
            if graph.get_state(config).config != checkpoint.config:
                raise ValueError(
                    "The checkpoint changed during review. Inspect it again."
                )
            if review_mode == "simulated":
                graph = _durable_graph(saver, resources, review_mode)
            record_event("resumed", thread_id)
            result = graph.invoke(invocation, config, durability="sync")
        report = result.get("remediation_report")
        if report is None:
            raise ValueError(
                "Review did not finish with a report. Inspect the thread again."
            )
        _print_saved(thread_id, "report", report)
    return 0


def _pending_decision(checkpoint, thread_id, owner, mode, *, resume):
    if (
        checkpoint.values.get("remediation_outcome") != "awaiting_approval"
        or checkpoint.values.get("approval_decision") is not None
        or checkpoint.values.get("execution_receipt") is not None
        or len(checkpoint.interrupts) != 1
    ):
        raise ValueError("Thread is not awaiting a valid decision")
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
                "warning": prompt["warning"]
                if mode == "simulated"
                else "This approval-only review cannot execute an action.",
            },
            indent=2,
        ),
        flush=True,
    )
    if not resume:
        return None
    response = _decision_response(prompt, input, print, owner)
    if response is None:
        print("Review ended without a decision. The proposal remains pending.")
        return None
    return Command(resume=response)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Investigate a synthetic incident through the local mock service."
    )
    parser.add_argument("--id", help="Synthetic diag- incident ID")
    parser.add_argument("--service", help="Service in the fixture")
    parser.add_argument("--summary", help="Reported incident summary")
    parser.add_argument(
        "--diagnostics-mcp",
        action="store_true",
        help="Use local MCP for read-only diagnostics",
    )
    parser.add_argument(
        "--simulated-remediation",
        action="store_true",
        help="Interactively review one local synthetic action",
    )
    parser.add_argument(
        "--checkpoint-db", help="Local SQLite file in private account state"
    )
    saved_thread = parser.add_mutually_exclusive_group()
    saved_thread.add_argument(
        "--inspect-thread", help="Show a saved thread or its report"
    )
    saved_thread.add_argument("--resume-thread", help="Review a saved pending proposal")
    args = parser.parse_args(argv)

    incident_fields = (args.id, args.service, args.summary)
    if args.inspect_thread is not None or args.resume_thread is not None:
        if (
            not args.checkpoint_db
            or args.simulated_remediation
            or any(value is not None for value in incident_fields)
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
    if args.resume_thread is not None and not sys.stdin.isatty():
        parser.error("resuming a saved review requires an interactive terminal")
    if args.diagnostics_mcp and (args.checkpoint_db or args.simulated_remediation):
        parser.error("MCP diagnostics require a read-only investigation")
    if args.simulated_remediation and not args.checkpoint_db and not sys.stdin.isatty():
        parser.error("simulated remediation requires an interactive terminal")
    if args.checkpoint_db is not None:
        try:
            return _durable_review(args)
        except ValueError as exc:
            parser.error(str(exc))
        except (sqlite3.Error, OSError):
            parser.error("Checkpoint database is unavailable, invalid, or busy")
    try:
        diagnostic_factory = (
            MCPDiagnosticClient if args.diagnostics_mcp else HTTPDiagnosticClient
        )
        with diagnostic_factory() as diagnostic_client:
            if args.simulated_remediation:
                # This client is constructed only after explicit CLI opt-in.
                with HTTPRemediationClient(
                    "diag-db-auth", token=workflow_token()
                ) as action_client:
                    return run_operator_flow(
                        args,
                        diagnostic_client,
                        action_client,
                        read_input=input,
                        emit=print,
                        operator=operator_identity(),
                    )
            report = _read_only(args, diagnostic_client)
    except ValueError as exc:
        parser.error(str(exc))
    except DiagnosticReadError as exc:
        parser.error(f"Diagnostic adapter is {exc.category}")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
