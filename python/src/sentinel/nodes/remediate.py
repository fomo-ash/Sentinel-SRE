"""Execute one approved local action after its decision has been checkpointed."""

import hashlib
from datetime import UTC, datetime

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import ValidationError

from sentinel.audit import record_event
from sentinel.nodes.propose_remediation import propose_remediation
from sentinel.schemas import (
    ActionProposal,
    ApprovalDecision,
    ExecutionFailure,
    ExecutionReceipt,
    InvestigationState,
    validate_action_proposal,
    validate_approval_decision,
    validate_execution_receipt,
)
from sentinel.tools.remediation import (
    DurableRemediationClient,
    RemediationClient,
    RemediationClientError,
)


def _action_id(thread_id: str, proposal: ActionProposal) -> str:
    """Reuse the same synthetic ID on every replay of this thread and proposal."""
    encoded = (
        f"{thread_id}\0{proposal['proposal_id']}\0{proposal['fingerprint']}".encode()
    )
    return f"action-{hashlib.sha256(encoded).hexdigest()[:32]}"


def _check_receipt(
    value: object,
    action_id: str,
    proposal: ActionProposal,
    approval: ApprovalDecision,
) -> ExecutionReceipt:
    """Bind even a standalone ledger lookup to the checkpointed decision."""
    receipt = validate_execution_receipt(value, proposal, approval)
    if receipt["action_id"] != action_id:
        raise ValueError("Receipt action ID does not match this workflow")
    applied = datetime.fromisoformat(receipt["applied_at"].replace("Z", "+00:00"))
    decided = datetime.fromisoformat(approval["decided_at"].replace("Z", "+00:00"))
    if applied < decided:
        raise ValueError("Receipt predates approval")
    return receipt


def _unknown(reason: ExecutionFailure | None = None) -> dict:
    # A read or POST may have reached the local service. Never send another POST.
    return {
        "execution_receipt": None,
        "execution_failure_reason": reason,
        "remediation_outcome": "execution_unknown",
    }


def _approved_action(
    state: InvestigationState, config: RunnableConfig
) -> tuple[ActionProposal, ApprovalDecision, str]:
    configurable = config.get("configurable", {})
    if (
        configurable.get("remediation_mode") != "simulated"
        or state.get("approval_mode") != "simulated"
    ):
        raise ValueError("Simulated remediation requires the checkpointed mode")
    # Recompute the proposal so changing the evidence cannot redirect approval.
    proposal = validate_action_proposal(state["action_proposal"], state)
    if propose_remediation(state)["action_proposal"] != proposal:
        raise ValueError("Proposal no longer matches current evidence")
    approval = validate_approval_decision(state["approval_decision"], proposal, state)
    trusted_operator = configurable.get("sentinel_operator")
    if (
        state.get("remediation_outcome") != "approved"
        or approval["decision"] != "approve"
        or (trusted_operator and approval["operator_id"] != trusted_operator)
        or datetime.fromisoformat(approval["decided_at"].replace("Z", "+00:00"))
        > datetime.now(UTC)
    ):
        raise ValueError("No valid recorded approval")
    thread_id = configurable.get("thread_id")
    if not isinstance(thread_id, str) or not thread_id.strip() or len(thread_id) > 128:
        raise ValueError("Missing workflow thread")
    return proposal, approval, _action_id(thread_id, proposal)


def build_prepare_execution_node(client: RemediationClient | None):
    def prepare_execution(state: InvestigationState, config: RunnableConfig) -> dict:
        if not isinstance(client, DurableRemediationClient):
            return _unknown("unavailable")
        try:
            _, approval, action_id = _approved_action(state, config)
            ledger_id = client.get_ledger_id(action_id)
        except RemediationClientError:
            return _unknown("unavailable")
        except Exception:
            return _unknown("invalid_response")
        return {
            "execution_intent": {
                "action_id": action_id,
                "decision_id": approval["decision_id"],
                "ledger_id": ledger_id,
            },
        }

    return prepare_execution


def build_remediate_node(
    client: RemediationClient | None, durable_saver: BaseCheckpointSaver | None = None
):
    """Bind the injected client without constructing one for default graph runs."""

    def remediate(state: InvestigationState, config: RunnableConfig) -> dict:
        if client is None:
            raise ValueError("Simulated remediation requires an injected action client")

        try:
            proposal, approval, action_id = _approved_action(state, config)
        except (KeyError, TypeError, ValueError, ValidationError):
            return {
                "execution_receipt": None,
                "execution_failure_reason": "rejected",
                "remediation_outcome": "execution_failed",
            }

        ledger_options = {}
        intent = state.get("execution_intent")
        if durable_saver is not None or intent is not None:
            if (
                durable_saver is None
                or not isinstance(client, DurableRemediationClient)
                or not isinstance(intent, dict)
                or intent.get("action_id") != action_id
                or intent.get("decision_id") != approval["decision_id"]
                or not isinstance(intent.get("ledger_id"), str)
                or not intent["ledger_id"]
            ):
                return _unknown("unavailable")
            try:
                # Check the actual persisted head, even if invoked with async writes.
                saved = durable_saver.get_tuple(
                    {"configurable": {"thread_id": config["configurable"]["thread_id"]}}
                )
                values = saved.checkpoint["channel_values"] if saved else {}
            except Exception:
                return _unknown("unavailable")
            if (
                values.get("execution_intent") != intent
                or values.get("approval_decision") != approval
            ):
                return _unknown("unavailable")
            ledger_options = {"ledger_id": intent["ledger_id"]}
        checkpoint_receipt = state.get("execution_receipt")
        if checkpoint_receipt is not None:
            try:
                receipt = _check_receipt(
                    checkpoint_receipt, action_id, proposal, approval
                )
            except (KeyError, TypeError, ValueError, ValidationError):
                pass
            else:
                return {
                    "execution_receipt": receipt,
                    "execution_failure_reason": None,
                    "remediation_outcome": "approved",
                }

        # This read is essential on replay: the POST may have applied its
        # effect before the graph checkpointed the returned receipt.
        try:
            prior = client.get_receipt(action_id, **ledger_options)
            if prior is not None:
                receipt = _check_receipt(prior, action_id, proposal, approval)
                record_event(
                    "receipt_reconciled",
                    config["configurable"]["thread_id"],
                    action_id=action_id,
                )
                return {
                    "execution_receipt": receipt,
                    "execution_failure_reason": None,
                    "remediation_outcome": "approved",
                }
        except RemediationClientError as exc:
            reason = exc.category if exc.category != "execution_unknown" else None
            return _unknown(reason)
        except Exception:
            return _unknown("invalid_response")
        if checkpoint_receipt is not None:
            return _unknown("invalid_response")

        try:
            record_event(
                "action_dispatched",
                config["configurable"]["thread_id"],
                action_id=action_id,
            )
            receipt = client.execute(proposal, approval, action_id, **ledger_options)
            receipt = _check_receipt(receipt, action_id, proposal, approval)
        except RemediationClientError as exc:
            if exc.category in ("rejected", "conflict"):
                return {
                    "execution_receipt": None,
                    "execution_failure_reason": exc.category,
                    "remediation_outcome": "execution_failed",
                }
            reason = exc.category if exc.category != "execution_unknown" else None
            return _unknown(reason)
        except Exception:
            return _unknown("invalid_response")
        return {
            "execution_receipt": receipt,
            "execution_failure_reason": None,
            "remediation_outcome": "approved",
        }

    return remediate
