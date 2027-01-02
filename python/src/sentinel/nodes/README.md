# Graph nodes: one state transition at a time

Each file here implements a LangGraph node or the policy it calls. Nodes receive `InvestigationState` and return only the fields they update. [`graph.py`](../graph.py) decides the order and conditional routes; [`schemas.py`](../schemas.py) defines and validates the state. The ordinary path never calls an action client.

## Intake, classification, and diagnosis

| File | Main functions or classes | What the block does |
| --- | --- | --- |
| `classify.py` | `_matches`, `classify` | Matches a fixed symptom and impact vocabulary against the incident summary, including supported negation patterns. Returns baseline symptoms and severity. Unrecognized or conflicting language can remain `unknown`; this is a deterministic starting point, not a production language model. |
| `llm_classify.py` | `ClassificationModel`, `invoke_with_retry`, `interpret_incident`, `build_llm_classify_node` | Defines an injected model boundary. `invoke_with_retry` bounds transient retries; `interpret_incident` validates structured output and permits one repair for malformed output. The node records model interpretation, call/failure metadata, and a baseline fallback. It cannot approve an action or directly set final severity. |
| `severity_policy.py` | `_negated_scope`, `_supported_scope`, `severity_policy` | Applies fixed impact rules to the report text and any exact model-cited report span. It keeps the model's suggested severity separate from the final policy result and returns `unknown` for missing, conflicting, or unsupported scope. Diagnostic evidence is handled later by the optional measured-impact node. |
| `impact_policy.py` | `ImpactPolicy`, `assess_measured_impact` | Validates service-specific thresholds and evaluates current, compatible Prometheus metric windows and minimum request volume. Records the measured severity reason and triggers. Missing, stale, mismatched, or insufficient measurements do not become a confident severity. This node does not establish a cause. |
| `diagnose.py` | `_database_auth_evidence`, `diagnose_baseline`, `_model_input`, `_validated_model_diagnosis`, `build_llm_diagnose_node` | The baseline recognizes only the supported API database-login rejection pattern in current health and log evidence, and abstains on contradictory or insufficient observations. The optional model route gets a bounded evidence description; output must cite current evidence and pass the same narrow supported-mechanism policy. Provider/validation failures produce a recorded inconclusive fallback. |
| `live_diagnosis.py` | `LiveDiagnosisPolicy`, `diagnose_live` | Builds plausible live dependency or CPU hypotheses from configured policy and current metric evidence. It records status, contradictions, missing evidence, and next read-only checks while keeping formal causal diagnosis inconclusive. It does not route directly to remediation. |
| `hypothesis_evidence.py` | `overlaps_metric_window`, `same_metric_window` | Checks whether candidate symptom and component observations cover compatible time windows. Live hypotheses cannot claim support merely because unrelated samples exist. |
| `live_model.py` | `ModelCheck`, `ModelHypothesis`, `ModelLiveOutput`, `suggest_live_hypotheses` | Validates optional model suggestions, current evidence citations, named components, and bounded check types. It combines suggestions with deterministic assessments and exposes contradictions or missing inputs; failure leaves deterministic output available. Suggestions remain read-only. |

## Diagnostic loop

| File | Main functions | What the block does |
| --- | --- | --- |
| `investigate.py` | `plan_diagnostics`, `run_diagnostic` | Selects the fixed health → metrics → logs plan, counts rounds and actual calls, retries only transient failures within the configured budget, and stores one result or fixed error category at a time. The graph stops after bounded attempts or an incident-not-found result. |
| `evaluate.py` | `_as_evidence`, `evaluate_evidence` | Converts validated health, metric, and log observations into stable evidence IDs with incident, service, source reference, and time. Empty data adds no evidence. Errors remain diagnostic failures; quality notes and route findings remain distinct from a cause. |

## Proposal, human decision, execution, and verification

| File | Main functions | What the block does |
| --- | --- | --- |
| `propose_remediation.py` | `_no_action`, `propose_remediation` | Builds the single allowlisted synthetic database-login restoration proposal only from eligible current diagnosis/evidence. Otherwise returns a specific no-action reason. A proposal itself has no execution authority. |
| `approval.py` | `mark_awaiting_approval`, `approval` | Marks the graph's human interrupt and validates a response tied to the pending proposal, fingerprint, thread, operator, and mode. A rejection or invalid response cannot be recast as approval. The decision is checkpointed before action dispatch. |
| `remediate.py` | `_action_id`, `_approved_action`, `build_prepare_execution_node`, `build_remediate_node` | Derives a stable action ID, rechecks proposal and recorded approval, and saves an intent with ledger identity before a durable dispatch. On replay it first reads the existing receipt, preventing a second POST after a lost response. Unknown outcomes fail closed. The action client only targets the local mock service. |
| `verify.py` | `build_verify_node` | Reads fresh incident health after an applied receipt and checks the expected restored check, receipt binding, and observation time. Missing, stale, unhealthy, or malformed results become failed or unknown verification rather than success. |
| `report.py` | `mark_proposal_ready`, `report_remediation` | Produces the checkpointed terminal report for proposal, rejection, execution failure/unknown, or verified recovery, preserving the investigation and diagnosis context. |
| `__init__.py` | Package marker | Allows node imports without executing a workflow. |

## Safe extension pattern

For a new cause, define the evidence needed, contradictions, and an explicit inconclusive path before adding a rule. Test the node and the graph route using fake clients and malformed evidence. For a new action, design a separate allowlist, proposal binding, operator authorization, stable ID, ledger/replay behavior, and fresh verification; a model suggestion must never supply approval. The [test map](../../../tests/README.md) points to graph and failure-path tests.

## Three boundaries to inspect closely

**Evidence to diagnosis.** `evaluate_evidence` accepts only validated current snapshots and produces stable IDs and source references. `diagnose_baseline` requires matching health and log observations for the supported database authentication mechanism; a healthy-login contradiction cancels it. `build_llm_diagnose_node` can ask a provider for interpretation, but `_validated_model_diagnosis` checks citations and the narrow supported mechanism before a result enters graph state. Missing data produces an inconclusive result with a follow-up question, not a fabricated negative finding.

**Live suggestion to next check.** `assess_measured_impact` needs configured thresholds, compatible source times, and enough request volume. `diagnose_live` uses those measurements and optional named dependency/CPU signals to grade plausible candidates. `hypothesis_evidence` checks that observations overlap in time; `suggest_live_hypotheses` checks model citations and check kinds. The report can show supporting and contradicting evidence and say what is missing. A plausible suggestion still leaves the formal root cause unconfirmed.

**Approval to one effect.** `propose_remediation` computes a proposal fingerprint from eligible synthetic evidence. `approval` binds the human decision to that proposal and operator. `_approved_action` checks the saved decision and recomputes the proposal before execution. `_action_id` is deterministic for thread and proposal, so replay uses the same ID. `build_prepare_execution_node` saves ledger-bound intent; `build_remediate_node` verifies that intent was durably stored, checks for an earlier receipt, and sends at most one new action request. `build_verify_node` then checks a fresh health observation against the receipt. Any uncertainty stays unknown for human investigation.

The fixed read plan is small enough to see directly in `investigate.py`:

```python
DIAGNOSTIC_PLAN = [
    {"kind": "health", "reason": "Read current simulated service health."},
    {"kind": "metrics", "reason": "Read current simulated metrics."},
    {"kind": "logs", "reason": "Read current simulated log entries."},
]
```

`plan_diagnostics` selects the first unfinished check or records why it stopped. `run_diagnostic` increments the call count even when a request fails. `evaluate_evidence` appends only new evidence IDs, clears the one-read result, and records the check as completed. This is why a successful demo displays three reads and an `Observed evidence` section, while a timeout is displayed as a read failure rather than a fabricated observation.

The proposal gate starts with a target and completeness check in `propose_remediation.py`:

```python
if (incident["id"], incident["service"]) != ("diag-db-auth", "api"):
    return _no_action("ineligible_incident")
if state.get("investigation_stop_reason") != "checks_complete":
    return _no_action("incomplete_diagnostics")
```

The full function additionally rejects diagnostic failures, missing checks, unsupported or contradictory diagnosis, and mismatched evidence before fingerprinting a proposal. The user sees a proposal only after these conditions pass; the proposal still requires an interactive recorded approval.
