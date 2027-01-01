# Read Sentinel from the user's screen into the code

This is the recommended order if you want to understand the entire project without reading every file at once. Follow one command end to end first. Each stop says what the user sees, which source file creates it, and what to read next. The [code guide](CODE_GUIDE.md) is the full file map; the guides beside the source explain every important runtime file and function.

## First pass: run one synthetic incident

From an installed Windows wheel, run `sentinel doctor`, `sentinel scenarios`, then:

```powershell
sentinel demo --scenario diag-db-auth
```

This is an excerpt of the actual local text output. The IDs and fixture timestamps are fixed; measured latency and temporary ports vary.

```text
Incident diag-db-auth (api)
Severity unknown
Investigation checks_complete, 3 reads
Diagnosis supported
API database connections fail because database login is rejected.
Observed evidence
- [diag-db-auth:health:database_auth] unhealthy: API database login failed with SQLSTATE 28P01 (invalid_password).
  Source GET /incidents/diag-db-auth/health#checks/database_auth at 2026-01-01T00:20:00Z
Diagnosis method deterministic
Finding Database authentication rejection prevents the API from opening database connections.
Supporting evidence diag-db-auth:health:database_auth, diag-db-auth:log:db-auth-rejected
Follow-up: Why is the database rejecting the API login?
```

The report is deliberately specific: the observed mechanism is login rejection, while the reason the database rejected the login is still unknown. `Severity unknown` refers to the incident report's unsupported impact wording; it is not a claim that the API is healthy.

## Follow that output through the files

1. **Command entry:** read [`python/src/sentinel/app.py`](../python/src/sentinel/app.py), starting at `main`, `_demo`, and `_print_report`. `_demo` chooses the fixture and starts an isolated Go process. In read-only mode it passes an `HTTPDiagnosticClient` into `cli._read_only`. `_print_report` turns final graph fields into the lines above. The [runtime guide](../python/src/sentinel/README.md) explains every root module.
2. **Graph invocation:** read [`python/src/sentinel/cli.py`](../python/src/sentinel/cli.py), `_read_only`, then [`graph.py`](../python/src/sentinel/graph.py), `build_graph`. The call creates a new thread and explicitly selects investigation. No remediation mode is set:

   ```python
   graph = build_graph(diagnostic_client=client)
   result = graph.invoke(
       _incident(args),
       {"configurable": {"thread_id": str(uuid4()), "investigation_mode": "simulated"}},
   )
   ```

   This is a shortened excerpt of `_read_only`; its actual call also passes optional policies and live-model mode. The graph's default remediation mode is `off`.
3. **State and decisions:** read [`schemas.py`](../python/src/sentinel/schemas.py), `InvestigationState`, `Evidence`, and `Diagnosis`, then the [node guide](../python/src/sentinel/nodes/README.md). Intake validates the incident and clears derived fields. Classification and severity policy run before the optional reads. The `Severity unknown` line comes from this policy path.
4. **Three reads:** read [`nodes/investigate.py`](../python/src/sentinel/nodes/investigate.py), `DIAGNOSTIC_PLAN`, `plan_diagnostics`, and `run_diagnostic`. The plan is exactly health → metrics → logs. Every attempt counts, including timeouts. The demo's `3 reads` means each succeeded on its first attempt. Then read [`tools/diagnostics.py`](../python/src/sentinel/tools/diagnostics.py), `HTTPDiagnosticClient.read` and `validate_diagnostic_response`. This is where HTTP data is checked before entering graph state.
5. **Fixture origin:** read Go [`cmd/server/main.go`](../services/mock-service/cmd/server/main.go), [`internal/api/health.go`](../services/mock-service/internal/api/health.go), and [`internal/incidents/store.go`](../services/mock-service/internal/incidents/store.go). The service binds to loopback, registers read-only routes, and loads the embedded JSON under `internal/incidents/fixtures/`. The `Source GET ...` line points to the fixture route and check ID. The [Go guides](CODE_GUIDE.md#read-the-implementation-in-this-order) explain route and store ownership.
6. **Evidence and cause:** read [`nodes/evaluate.py`](../python/src/sentinel/nodes/evaluate.py), `_as_evidence` and `evaluate_evidence`, then [`nodes/diagnose.py`](../python/src/sentinel/nodes/diagnose.py), `_database_auth_evidence` and `diagnose_baseline`. Evidence receives stable IDs and source times. Diagnosis requires matching current health and log observations and checks contradictions. The `Supporting evidence` line is the accepted IDs, while `Follow-up` is an unresolved question.
7. **User output:** return to `app.py` `_print_report`. This is where severity, read count, evidence, diagnosis method, findings, and follow-up questions become text. Run `sentinel demo --format json` to see the same fields as machine-readable state; compare JSON `evidence`, `diagnostic_failures`, `diagnosis`, and `final_severity` with the text report.

   An abbreviated JSON result shows the mapping:

   ```json
   {
     "final_severity": "unknown",
     "investigation_stop_reason": "checks_complete",
     "tool_call_count": 3,
     "evidence": [
       {"id": "diag-db-auth:health:database_auth", "kind": "health", "source_ref": "GET /incidents/diag-db-auth/health#checks/database_auth"}
     ],
     "diagnosis": {"status": "supported", "source": "deterministic"}
   }
   ```

   The installed command includes more evidence, timestamps, summary, and unresolved questions. The text renderer selects the fields people need to scan; JSON retains the structured fields for a script or saved report.

## Second pass: follow your own data

| User command | Read next | What changes on screen |
| --- | --- | --- |
| `sentinel analyze --snapshot-dir ...` | [`tools/snapshot_files.py`](../python/src/sentinel/tools/snapshot_files.py) and [snapshot setup](PROJECT_SNAPSHOT_ADAPTER.md) | The same report uses your three exported JSON files; source references identify snapshots. No live request is made. |
| `sentinel inspect --config ...` | [`tools/local_sources.py`](../python/src/sentinel/tools/local_sources.py) and [local source setup](LOCAL_SOURCES.md) | Health from your loopback API, optional metrics/logs, explicit failures and quality notes if fields or sources are missing. |
| `sentinel observe --config ...` | [`tools/observability.py`](../python/src/sentinel/tools/observability.py), [`route_analysis.py`](../python/src/sentinel/tools/route_analysis.py), and [observability setup](OBSERVABILITY_ADAPTER.md) | Current source sample times, calculated error ratio, p95, configured threshold triggers, route findings, possible causes, and next read-only checks. |
| `sentinel probe --url ...` | [`tools/api_probe.py`](../python/src/sentinel/tools/api_probe.py) | One status and elapsed time only; this command does not use the graph or diagnose. |

`analyze`, `inspect`, and `observe` use the graph's read-only investigation; `probe` is the one-request exception. `inspect` and `observe` can optionally display **model** suggestions when configured; they remain labeled suggestions, with citations and checks, not confirmed causes or action authorization.

## Third pass: understand the approval boundary

Read this only after the read-only path is clear. The local `sentinel demo --remediate` flow prompts in an interactive terminal. A user may approve or reject the single proposed **mock** restoration. The relevant sequence is [`propose_remediation.py`](../python/src/sentinel/nodes/propose_remediation.py) → [`approval.py`](../python/src/sentinel/nodes/approval.py) → [`remediate.py`](../python/src/sentinel/nodes/remediate.py) → [`verify.py`](../python/src/sentinel/nodes/verify.py) → [`report.py`](../python/src/sentinel/nodes/report.py). Read [`cli.py`](../python/src/sentinel/cli.py) for the operator interaction and durable resume, then [`tools/remediation.py`](../python/src/sentinel/tools/remediation.py) and Go [`internal/incidents/remediation.go`](../services/mock-service/internal/incidents/remediation.go) for the authenticated action and idempotent receipt.

The key transition in `graph.py` is:

```python
def route_after_approval(state, config):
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
```

This is the actual routing condition with type annotations removed for readability. The execution node performs further checks against the persisted decision and ledger before a POST. An applied receipt leads to a separate health read; only that verified observation can produce a verified recovery report. Do not treat the synthetic action as a production remediation integration.

## Final pass: why the scope is limited

Read the [evaluation code](../python/evaluation/CODE_GUIDE.md), [benchmark](BENCHMARK.md), and [phase index](PHASE_INDEX.md). The repository has synthetic cases, a small live pilot, review and comparison tooling, and recorded misses. It has not established general production diagnosis accuracy or measured time savings. The [package guide](../python/CODE_GUIDE.md) and [release guide](ALPHA_RELEASE.md) distinguish a build artifact from a published PyPI package.
