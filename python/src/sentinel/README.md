# Python runtime: package and orchestration

This directory is the installed `sentinel` package. It turns a command or Python call into a validated, checkpointed graph run. `nodes/` implements decisions; `tools/` implements I/O. The package root owns how those pieces are assembled, invoked, and reported.

## Entry points and graph

| File | Main functions or classes | Responsibility and important behavior |
| --- | --- | --- |
| `app.py` | `main`, `_demo`, `_analyze`, `_inspect`, `_observe`, `scenarios`, `demo_service`, `_print_report` | Defines the installed `sentinel` command. `main` parses subcommands and maps errors to terminal output. `_demo` starts a temporary loopback Go process with private state; the other runners build read-only clients from user configuration. `scenarios` lists embedded fixtures. `_print_report` renders the same structured result as text or JSON, including evidence IDs, source times, quality notes, diagnosis, and next checks. `probe` is a separate one-GET path. |
| `cli.py` | `main`, `run_operator_flow`, `_durable_review`, `_pending_decision`, `_saved_mode`, `_durable_graph` | Implements `sentinel investigate` and its saved operator review. It creates thread IDs, opens the checkpoint database, enforces owner and mode on resume, displays proposals, reads an interactive decision, and reports the terminal outcome. The durable flow preserves its original execution mode; a resume cannot silently add action authority. |
| `graph.py` | `build_graph`, `receive_incident`, `classify_baseline`, `route_*`, `finish_investigation` | Assembles LangGraph nodes and conditional edges. `build_graph` injects diagnostic, action, model, retriever, policy, and checkpoint dependencies; defaults to an in-memory saver when none is supplied. `receive_incident` validates input and resets fields that must not leak between reused threads. Route functions require explicit mode choices, enforce bounded investigation, and prevent a suggestion or approval-only run from reaching execution. |
| `schemas.py` | `InvestigationState`, `IncidentReport`, `Evidence`, `Diagnosis`, proposal/decision/receipt types, `validate_*` | Defines state and runtime validation at trust boundaries. `validate_incident` checks incoming identity and summary. `validate_diagnosis` checks shape, evidence IDs, current-incident citations, and supported findings. The proposal, approval, receipt, verification, and report validators bind later workflow artifacts to the same incident and decision. TypedDict annotations document shape; the validators enforce it at runtime. |

### Graph routes at a glance

The default path is intake → baseline classification → severity policy → end. An opted-in investigation adds a bounded plan/read/evaluate loop and diagnosis. Optional retrieval runs before classification, while optional model classification or diagnosis occupies a separate node. Configured live impact and diagnosis policies run after reads; live model hypotheses are read-only. A remediation mode must be explicitly selected and pass proposal and approval nodes before `prepare_execution` and `remediate` can run. `route_after_execution` sends only an applied receipt to fresh health verification. All terminal remediation paths reach a report node.

`build_graph` accepts injected protocols instead of creating network clients. That lets tests use fakes and keeps the default route local. A caller must supply a `thread_id` to use checkpoints. For durable recovery, pass a synchronous durable saver and preserve the Go ledger identity; a non-durable or missing saved execution intent fails closed.

### How `build_graph` makes a decision

1. It checks budgets before compiling: at most three investigation rounds, six total diagnostic calls, and two attempts per read. Retrieval top-k must be a positive integer.
2. It registers nodes for intake, optional history, classification, severity policy, the diagnostic loop, diagnosis, and the optional review/action route. Injected policies determine whether measured impact and live diagnosis nodes exist.
3. Conditional edges read explicit run configuration. `retrieval_mode` defaults to `off`; `classification_mode` defaults to `deterministic`; `investigation_mode` defaults to `off`; `diagnosis_mode` defaults to `deterministic`; `remediation_mode` defaults to `off`. An unknown mode raises an error rather than selecting a permissive path.
4. The read loop goes `plan_diagnostics` → `run_diagnostic` → `evaluate_evidence` → plan again, or `finish_investigation` when complete. The evaluation route stops immediately on incident-not-found.
5. After diagnosis, the graph either ends or enters the separately selected proposal/approval route. The execution route requires the checkpointed simulated mode and an approved decision; a valid receipt alone is not a verified recovery.

### State fields worth following

`InvestigationState` keeps input (`incident`), classification (`severity`, `symptoms`, model interpretation/source), read progress (`diagnostic_plan`, `pending_check`, `completed_checks`, rounds and call counts), current `evidence`, `diagnostic_failures` and `quality_notes`, then `diagnosis` and optional hypothesis assessments. Action fields are separate: `action_proposal`, `approval_decision`, `execution_intent`, `execution_receipt`, `verification_result`, and `remediation_report`. A historical match is context, not an item in `evidence`. `receive_incident` clears all derived fields at the start of a new run so an old decision or receipt cannot carry over.

### Command and durable-review path

`app.main` is the normal installed command entry. It selects a client and builds a graph for each command; `_print_report` turns the resulting state into the text/JSON users inspect. `demo_service` creates a temporary service and credential and cleans them up at exit. `cli.main` handles the longer-lived `investigate` flow. `_durable_review` opens private SQLite state, checks saved owner and execution mode, and uses `_pending_decision` to resume a paused thread. `run_operator_flow` is the interactive approval boundary; the user's response is stored in the workflow before any allowed mock execution. `state_ops.checkpoint_lock` prevents concurrent CLI processes from racing the same checkpoint.

Here is the decisive branch in `_demo` (shortened to show its two modes):

```python
with demo_service(binary.absolute()):
    if args.remediate:
        return cli.main(["--id", arguments.id, "--simulated-remediation", ...])
    with HTTPDiagnosticClient() as client:
        report = cli._read_only(arguments, client)
_print_report(report, args.format)
```

The installed `sentinel demo` command therefore shows an investigation report without a decision prompt. Only `sentinel demo --remediate` enters the interactive mock review. In the report renderer, `print(f"Investigation {report['investigation_stop_reason']}, {report['tool_call_count']} reads")` is the source of the user-visible `Investigation checks_complete, 3 reads` line. The [guided walkthrough](../../../docs/READING_PATH.md) follows that line through the graph.

## Supporting runtime files

| File | Main functions or classes | Responsibility and important behavior |
| --- | --- | --- |
| `config.py` | `Settings`, `load_settings`, `checkpoint_database`, `validate_mock_service_origin` | Reads configuration and validates the private SQLite path and loopback mock origin. Incident text cannot choose an action target. |
| `local_auth.py` | `operator_identity`, `initialize_state`, `workflow_token`, `require_private_directory`, `require_private_file` | Derives the local OS account, creates account-private state and a random workflow credential, and refuses insecure credential storage. The token is outside graph state and is required on Go mutation/receipt routes. |
| `state_ops.py` | `checkpoint_lock` | Serializes access to a saved SQLite thread across CLI processes so two resumes cannot race a decision or dispatch. |
| `audit.py` | `record_event`, `audited_node` | Writes bounded, structured workflow events and wraps transition nodes. It records identifiers and outcomes rather than raw credentials or unrestricted model content. |
| `retention.py` | `prune_checkpoints`, `main` | Previews or removes old completed local checkpoints. Pending and unresolved work is preserved; the Go deduplication ledger has a different lifetime. |
| `openai_classifier.py` | `OpenAIClassificationModel`, `create_openai_classifier` | Optional provider adapter for structured classification. It translates provider failures and returns an interpretation for deterministic severity policy to assess. |
| `openai_diagnoser.py` | `OpenAIDiagnosisModel`, `create_openai_diagnoser` | Optional structured diagnosis adapter with a grounded prompt and provider error translation. Graph-side citation and mechanism validation still controls accepted findings. |
| `openai_live_model.py` | `OpenAILiveHypothesisModel`, `create_openai_live_model` | Optional model for exploratory live hypotheses and next read-only checks. Suggestions cannot confirm a formal cause or approve an action. |
| `__init__.py` | Package marker | Keeps the runtime importable; it is not a user-facing entry point. |

## Where to change a behavior

For a new command, start in `app.py` and add CLI tests. For a new graph transition, start in `graph.py` and the corresponding node, then test both the allowed and denied path. For a new state field or external response, update `schemas.py` and its validator. For a new data source, implement the `DiagnosticClient` contract under `tools/`; keep it read-only unless a separately approved action contract is designed. See the [node guide](nodes/README.md), [tool guide](tools/README.md), and [test map](../../tests/README.md).
