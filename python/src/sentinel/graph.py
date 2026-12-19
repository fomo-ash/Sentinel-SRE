"""Classify incidents and optionally run bounded simulated diagnostics."""

import math
from typing import Protocol

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from sentinel.audit import audited_node
from sentinel.nodes.approval import approval, mark_awaiting_approval
from sentinel.nodes.classify import classify
from sentinel.nodes.diagnose import (
    DiagnosisModel,
    build_llm_diagnose_node,
    diagnose_baseline,
)
from sentinel.nodes.evaluate import evaluate_evidence
from sentinel.nodes.impact_policy import ImpactPolicy, assess_measured_impact
from sentinel.nodes.investigate import DIAGNOSTIC_PLAN, plan_diagnostics, run_diagnostic
from sentinel.nodes.live_diagnosis import LiveDiagnosisPolicy, diagnose_live
from sentinel.nodes.live_model import LiveHypothesisModel, suggest_live_hypotheses
from sentinel.nodes.llm_classify import ClassificationModel, build_llm_classify_node
from sentinel.nodes.propose_remediation import propose_remediation
from sentinel.nodes.remediate import build_prepare_execution_node, build_remediate_node
from sentinel.nodes.report import mark_proposal_ready, report_remediation
from sentinel.nodes.severity_policy import severity_policy
from sentinel.nodes.verify import build_verify_node
from sentinel.schemas import InvestigationState, validate_incident
from sentinel.tools.diagnostics import DiagnosticClient, validate_diagnostic_request
from sentinel.tools.remediation import RemediationClient


class HistoricalRetriever(Protocol):
    """Small boundary for scored, provenance-bearing past incidents."""

    def retrieve(self, query: str, top_k: int = 3) -> list[dict]: ...


def receive_incident(state: InvestigationState) -> dict:
    """Receive and validate an incident."""
    incident = state.get("incident")
    if incident is None:
        raise ValueError("Incident report required; resume the pending thread")
    validate_incident(incident)
    return {
        "severity": "unknown",
        "severity_assessment": None,
        "hypothesis_assessments": [],
        "next_checks": [],
        "hypothesis_model_failure": None,
        "symptoms": [],
        "hypotheses": [],
        "evidence": [],
        "diagnostic_plan": [dict(check) for check in DIAGNOSTIC_PLAN],
        "completed_checks": [],
        "pending_check": None,
        "diagnostic_result": None,
        "diagnostic_error": None,
        "diagnostic_failures": [],
        "quality_notes": [],
        "route_findings": [],
        "investigation_round": 0,
        "tool_call_count": 0,
        "diagnostic_latency_ms": 0.0,
        "last_attempts": 0,
        "last_latency_ms": 0.0,
        "investigation_stop_reason": None,
        "diagnosis": None,
        "diagnosis_source": None,
        "diagnosis_failure_reason": None,
        "diagnosis_model_calls": 0,
        "diagnosis_repair_attempted": False,
        "diagnosis_latency_ms": 0.0,
        "historical_matches": [],
        "retrieval_failure_reason": None,
        "action_proposal": None,
        "no_action_reason": None,
        "approval_decision": None,
        "approval_mode": None,
        "execution_intent": None,
        "execution_receipt": None,
        "execution_failure_reason": None,
        "verification_result": None,
        "remediation_outcome": None,
        "remediation_report": None,
    }


def classify_baseline(state: InvestigationState) -> dict:
    """Record the source of the default deterministic classification."""
    return {
        **classify(state),
        "classification_source": "baseline",
        "failure_reason": None,
        "model_interpretation": None,
    }


def route_classification(
    state: InvestigationState,
    config: RunnableConfig,
) -> str:
    """Choose the caller's explicit mode; the baseline is the default."""
    mode = config.get("configurable", {}).get(
        "classification_mode",
        "deterministic",
    )

    if mode == "llm":
        return "llm"

    if mode == "deterministic":
        return "policy"

    raise ValueError(f"Unsupported classification mode: {mode}")


def route_history(state: InvestigationState, config: RunnableConfig) -> str:
    """Run retrieval only when explicitly requested by the caller."""
    mode = config.get("configurable", {}).get("retrieval_mode", "off")
    if mode == "off":
        return "classify"
    if mode == "history":
        return "retrieve"
    raise ValueError(f"Unsupported retrieval mode: {mode}")


def severity_policy_node(state: InvestigationState) -> dict:
    """Keep model interpretation separate from the final severity decision."""
    return severity_policy(
        state["incident"],
        {"severity": state.get("severity", "unknown")},
        state.get("model_interpretation"),
    )


def route_investigation(
    state: InvestigationState,
    config: RunnableConfig,
    *,
    client: DiagnosticClient | None,
    diagnosis_model: DiagnosisModel | None = None,
    remediation_client: RemediationClient | None = None,
) -> str:
    """Require an explicit opt-in and a synthetic incident before any read."""
    mode = config.get("configurable", {}).get("investigation_mode", "off")
    remediation_mode = route_remediation_mode(config)
    if mode == "off":
        if remediation_mode != "off":
            raise ValueError("Remediation proposal requires simulated investigation")
        return "off"
    if mode != "simulated":
        raise ValueError(f"Unsupported investigation mode: {mode}")
    if client is None:
        raise ValueError("Simulated investigation requires an injected client")
    if remediation_mode == "simulated" and remediation_client is None:
        raise ValueError("Simulated remediation requires an injected action client")
    diagnosis_mode = route_diagnosis(state, config)
    if diagnosis_mode == "llm" and diagnosis_model is None:
        raise ValueError("LLM diagnosis mode requires an injected diagnosis model")
    incident = state["incident"]
    validate_diagnostic_request(incident["id"], incident["service"])
    return "simulated"


def route_plan(state: InvestigationState) -> str:
    return "read" if state.get("pending_check") is not None else "stop"


def route_evaluation(state: InvestigationState) -> str:
    return (
        "stop"
        if state.get("investigation_stop_reason") == "incident_not_found"
        else "continue"
    )


def finish_investigation(state: InvestigationState) -> dict:
    """End Phase 4 with observations and an explicit stop reason, never a cause."""
    return {"pending_check": None, "diagnostic_result": None}


def route_diagnosis(state: InvestigationState, config: RunnableConfig) -> str:
    """The deterministic diagnosis is the default after investigation."""
    mode = config.get("configurable", {}).get("diagnosis_mode", "deterministic")
    if mode in ("deterministic", "llm"):
        return mode
    raise ValueError(f"Unsupported diagnosis mode: {mode}")


def route_remediation_mode(config: RunnableConfig) -> str:
    """Choose the explicit Phase 6 boundary."""
    mode = config.get("configurable", {}).get("remediation_mode", "off")
    if mode in ("off", "proposal", "approval", "simulated"):
        return mode
    raise ValueError(f"Unsupported remediation mode: {mode}")


def route_live_model(state: InvestigationState, config: RunnableConfig) -> str:
    mode = config.get("configurable", {}).get("live_model_mode", "off")
    if mode in ("off", "hypotheses"):
        return mode
    raise ValueError(f"Unsupported live model mode: {mode}")


def route_after_live(state: InvestigationState, config: RunnableConfig) -> str:
    if route_live_model(state, config) == "hypotheses":
        return "hypotheses"
    return route_remediation_mode(config)


def route_remediation_proposal(
    state: InvestigationState, config: RunnableConfig
) -> str:
    return route_remediation_mode(config)


def route_after_proposal(state: InvestigationState, config: RunnableConfig) -> str:
    """Only an eligible approval or simulated proposal reaches the interrupt."""
    mode = route_remediation_mode(config)
    if state.get("action_proposal") is None:
        return "report"
    if mode == "proposal":
        return "proposal_report"
    return "approval" if mode in ("approval", "simulated") else "end"


def route_after_approval(state: InvestigationState, config: RunnableConfig) -> str:
    """Only the opted-in route with a recorded approve decision may execute."""
    decision = state.get("approval_decision")
    if (
        route_remediation_mode(config) == "simulated"
        and state.get("remediation_outcome") == "approved"
        and isinstance(decision, dict)
        and decision.get("decision") == "approve"
        and state.get("approval_mode") == "simulated"
    ):
        return "execute"
    return "report"


def route_after_execution(state: InvestigationState) -> str:
    """Only an applied receipt needs a fresh health observation."""
    if (
        state.get("remediation_outcome") == "approved"
        and state.get("execution_receipt") is not None
    ):
        return "verify"
    return "report"


def build_graph(
    model: ClassificationModel | None = None,
    *,
    retriever: HistoricalRetriever | None = None,
    retrieval_top_k: int = 3,
    diagnostic_client: DiagnosticClient | None = None,
    remediation_client: RemediationClient | None = None,
    diagnosis_model: DiagnosisModel | None = None,
    impact_policy: ImpactPolicy | None = None,
    live_diagnosis_policy: LiveDiagnosisPolicy | None = None,
    live_hypothesis_model: LiveHypothesisModel | None = None,
    max_investigation_rounds: int = 3,
    max_tool_calls: int = 6,
    max_attempts_per_read: int = 2,
    checkpointer: BaseCheckpointSaver | None = None,
):
    """Create a fresh graph with the supplied saver or a new in-memory saver."""
    durable_saver = None if isinstance(checkpointer, InMemorySaver) else checkpointer
    if isinstance(retrieval_top_k, bool) or not isinstance(retrieval_top_k, int):
        raise ValueError("retrieval_top_k must be a positive integer")
    if retrieval_top_k < 1:
        raise ValueError("retrieval_top_k must be a positive integer")
    for name, value, maximum in (
        ("max_investigation_rounds", max_investigation_rounds, 3),
        ("max_tool_calls", max_tool_calls, 6),
        ("max_attempts_per_read", max_attempts_per_read, 2),
    ):
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or not 1 <= value <= maximum
        ):
            raise ValueError(f"{name} must be an integer from 1 to {maximum}")

    def retrieve_history(state: InvestigationState) -> dict:
        if retriever is None:
            raise ValueError("History mode requires an injected retriever")
        try:
            matches = retriever.retrieve(
                state["incident"]["summary"], top_k=retrieval_top_k
            )
            if not isinstance(matches, list) or len(matches) > retrieval_top_k:
                raise ValueError("Invalid retrieval result")
            for match in matches:
                if not isinstance(match, dict):
                    raise ValueError("Invalid retrieval match")
                incident = match.get("historical_incident")
                score = match.get("score")
                if (
                    not isinstance(match.get("id"), str)
                    or not isinstance(incident, dict)
                    or incident.get("id") != match["id"]
                    or any(
                        not isinstance(incident.get(field), str)
                        or not incident[field].strip()
                        for field in ("summary", "confirmed_cause", "resolution")
                    )
                    or not isinstance(incident.get("provenance"), dict)
                    or incident["provenance"].get("type") != "synthetic"
                    or isinstance(score, bool)
                    or not isinstance(score, (int, float))
                    or not math.isfinite(score)
                    or not -1 <= score <= 1
                ):
                    raise ValueError("Invalid retrieval match")
        except Exception:
            # Retrieval is optional context, so classification can still run.
            return {
                "historical_matches": [],
                "retrieval_failure_reason": "retriever_error",
            }
        return {"historical_matches": matches, "retrieval_failure_reason": None}

    if model is None:

        def llm_classify_node(state: InvestigationState) -> dict:
            raise ValueError("LLM mode requires an injected classification model")

    else:
        llm_classify_node = build_llm_classify_node(model)

    if diagnosis_model is None:

        def llm_diagnose_node(state: InvestigationState) -> dict:
            raise ValueError("LLM diagnosis mode requires an injected diagnosis model")

    else:
        llm_diagnose_node = build_llm_diagnose_node(diagnosis_model)

    def plan_node(state: InvestigationState) -> dict:
        return plan_diagnostics(
            state,
            max_rounds=max_investigation_rounds,
            max_tool_calls=max_tool_calls,
        )

    def run_node(state: InvestigationState) -> dict:
        if diagnostic_client is None:
            raise ValueError("Simulated investigation requires an injected client")
        return run_diagnostic(
            state,
            client=diagnostic_client,
            max_tool_calls=max_tool_calls,
            max_attempts_per_read=max_attempts_per_read,
        )

    def investigation_route(state: InvestigationState, config: RunnableConfig) -> str:
        if route_live_model(state, config) == "hypotheses":
            if live_hypothesis_model is None:
                raise ValueError("Model hypotheses require an injected model")
            if route_remediation_mode(config) != "off":
                raise ValueError("Model hypotheses are read-only")
            if route_diagnosis(state, config) != "deterministic":
                raise ValueError(
                    "Model hypotheses require deterministic live diagnosis"
                )
        return route_investigation(
            state,
            config,
            client=diagnostic_client,
            diagnosis_model=diagnosis_model,
            remediation_client=remediation_client,
        )

    workflow = StateGraph(InvestigationState)
    workflow.add_node("receive_incident", receive_incident)
    workflow.add_node("classify", classify_baseline)
    workflow.add_node("retrieve_history", retrieve_history)
    workflow.add_node("llm_classify", llm_classify_node)
    workflow.add_node("severity_policy", severity_policy_node)
    workflow.add_node("plan_diagnostics", plan_node)
    workflow.add_node("run_diagnostic", run_node)
    workflow.add_node("evaluate_evidence", evaluate_evidence)
    workflow.add_node("finish_investigation", finish_investigation)
    if impact_policy is not None:
        workflow.add_node(
            "assess_measured_impact",
            lambda state: assess_measured_impact(state, impact_policy),
        )
    if live_diagnosis_policy is None:
        workflow.add_node("diagnose_baseline", diagnose_baseline)
    if live_diagnosis_policy is not None:
        if impact_policy is None:
            raise ValueError("Live diagnosis requires an impact policy")
        workflow.add_node(
            "diagnose_live",
            lambda state: diagnose_live(state, impact_policy, live_diagnosis_policy),
        )
    if live_diagnosis_policy is not None or live_hypothesis_model is not None:
        workflow.add_node(
            "model_live_hypotheses",
            lambda state: suggest_live_hypotheses(state, live_hypothesis_model),
        )
    workflow.add_node("llm_diagnose", llm_diagnose_node)
    workflow.add_node("propose_remediation", propose_remediation)
    workflow.add_node(
        "mark_awaiting_approval", audited_node("paused", mark_awaiting_approval)
    )
    workflow.add_node("approval", audited_node("decision", approval))
    workflow.add_node(
        "prepare_execution",
        audited_node(
            "execution_intent", build_prepare_execution_node(remediation_client)
        ),
    )
    workflow.add_node(
        "remediate",
        audited_node(
            "execution", build_remediate_node(remediation_client, durable_saver)
        ),
    )
    verify = build_verify_node(diagnostic_client)
    workflow.add_node(
        "verify_remediation",
        audited_node("verification", lambda state, _: verify(state)),
    )
    workflow.add_node(
        "report_remediation",
        audited_node("report", lambda state, _: report_remediation(state)),
    )
    workflow.add_node("mark_proposal_ready", mark_proposal_ready)
    workflow.add_edge(START, "receive_incident")
    workflow.add_conditional_edges(
        "receive_incident",
        route_history,
        {"retrieve": "retrieve_history", "classify": "classify"},
    )
    workflow.add_edge("retrieve_history", "classify")
    workflow.add_conditional_edges(
        "classify",
        route_classification,
        {
            "llm": "llm_classify",
            "policy": "severity_policy",
        },
    )
    workflow.add_edge("llm_classify", "severity_policy")
    workflow.add_conditional_edges(
        "severity_policy",
        investigation_route,
        {"off": END, "simulated": "plan_diagnostics"},
    )
    workflow.add_conditional_edges(
        "plan_diagnostics",
        route_plan,
        {"read": "run_diagnostic", "stop": "finish_investigation"},
    )
    workflow.add_edge("run_diagnostic", "evaluate_evidence")
    workflow.add_conditional_edges(
        "evaluate_evidence",
        route_evaluation,
        {"continue": "plan_diagnostics", "stop": "finish_investigation"},
    )
    if impact_policy is not None:
        workflow.add_edge("finish_investigation", "assess_measured_impact")
    workflow.add_conditional_edges(
        "assess_measured_impact"
        if impact_policy is not None
        else "finish_investigation",
        route_diagnosis,
        {
            "deterministic": (
                "diagnose_live"
                if live_diagnosis_policy is not None
                else "diagnose_baseline"
            ),
            "llm": "llm_diagnose",
        },
    )
    if live_diagnosis_policy is not None:
        workflow.add_conditional_edges(
            "diagnose_live",
            route_after_live,
            {
                "off": END,
                "hypotheses": "model_live_hypotheses",
                "proposal": "propose_remediation",
                "approval": "propose_remediation",
                "simulated": "propose_remediation",
            },
        )
    if live_diagnosis_policy is None and live_hypothesis_model is not None:
        workflow.add_conditional_edges(
            "diagnose_baseline",
            route_after_live,
            {
                "off": END,
                "hypotheses": "model_live_hypotheses",
                "proposal": "propose_remediation",
                "approval": "propose_remediation",
                "simulated": "propose_remediation",
            },
        )
    for diagnosis_node in (
        *(
            ["model_live_hypotheses"]
            if live_diagnosis_policy is not None or live_hypothesis_model is not None
            else []
        ),
        *(
            ["diagnose_baseline"]
            if live_diagnosis_policy is None and live_hypothesis_model is None
            else []
        ),
        "llm_diagnose",
    ):
        workflow.add_conditional_edges(
            diagnosis_node,
            route_remediation_proposal,
            {
                "off": END,
                "proposal": "propose_remediation",
                "approval": "propose_remediation",
                "simulated": "propose_remediation",
            },
        )
    workflow.add_conditional_edges(
        "propose_remediation",
        route_after_proposal,
        {
            "end": END,
            "approval": "mark_awaiting_approval",
            "report": "report_remediation",
            "proposal_report": "mark_proposal_ready",
        },
    )
    workflow.add_edge("mark_proposal_ready", "report_remediation")
    workflow.add_edge("mark_awaiting_approval", "approval")
    workflow.add_conditional_edges(
        "approval",
        route_after_approval,
        {
            "execute": (
                "prepare_execution" if durable_saver is not None else "remediate"
            ),
            "report": "report_remediation",
        },
    )
    workflow.add_conditional_edges(
        "prepare_execution",
        route_after_approval,
        {"execute": "remediate", "report": "report_remediation"},
    )
    workflow.add_conditional_edges(
        "remediate",
        route_after_execution,
        {"verify": "verify_remediation", "report": "report_remediation"},
    )
    workflow.add_edge("verify_remediation", "report_remediation")
    workflow.add_edge("report_remediation", END)
    if checkpointer is None:
        checkpointer = InMemorySaver()
    return workflow.compile(checkpointer=checkpointer)
