# Phase 7 implementation plan

Phase 7 passed its local synthetic release gate on 2026-12-19. SQLite supplies approval-only and durable execution modes with OS-account ownership. The Go mock service supports durable receipts, and MCP exposes read-only diagnostics. [Release review](../python/evaluation/PHASE7_REVIEW.md#fresh-2026-12-19-local-release-check)

## Close Phase 6 acceptance

- [x] Verify the operator's final `diag-db-auth` report. The fresh trace captured the pending checkpoint, recorded human approval, matching receipt, and restored health on the same thread. [Phase 6 review](../python/evaluation/PHASE6_REVIEW.md)

## Implementation order

### 1. Persist investigation checkpoints

The opt-in SQLite CLI supports start, inspect, and same-thread approval-only resume. See the [CLI walkthrough](../README.md#resume-an-approval-only-review-with-sqlite).

**Files** `python/src/sentinel/graph.py`, `config.py`, `cli.py`, and `python/pyproject.toml`.

- Let `build_graph` accept an injected LangGraph checkpointer. Keep the in-memory path for existing callers and tests. Start with an opt-in SQLite file for the local durable CLI and verify the saver package against the repository's supported LangGraph version before pinning it. Restrict the state directory to the local account and keep generated databases out of Git. [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)
- Save the thread ID, workflow version, run modes, incident identity, and pending proposal. Add CLI commands to inspect and resume the saved thread. Load configuration from the saved run, display the pending proposal again, and require a fresh typed decision if it is still awaiting approval. Keep the approval decision checkpointed before the execution node. [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)
- **Done when** one CLI process pauses and exits, a second opens the same database and resumes the same proposal, and rejection completes with zero action calls. Unknown threads, incompatible state, and unavailable or corrupt storage fail visibly. Serialize resumes for the same thread across CLI processes and test that concurrent or conflicting decisions cannot both advance it.

### 2. Recover the mock action across restarts

The Go service supports an opt-in durable ledger. The CLI and programmatic recovery use a persistent graph saver with `durability="sync"` for invoke and resume. [Mock ledger configuration](../services/mock-service/README.md#opt-in-durable-mock-ledger)

**Files** `python/src/sentinel/nodes/remediate.py`, `tools/remediation.py`, and `services/mock-service/internal/incidents/` with server wiring in `cmd/server/main.go`.

- Add an opt-in durable store for the Go mock service. Commit the action receipt, consumed approval reference, and applied health overlay in one transaction. Preserve existing replay behavior so the same action ID and request return the original receipt and conflicting reuse is rejected. Keep the service loopback-only.
- Record the stable action ID and a decision-bound execution intent in a checkpoint before sending the request. On restart, reconcile against the same durable mock ledger and reuse the same action ID. Require a fresh incident health read before reporting `verified`. If ledger continuity or the receipt cannot be established, report `execution_unknown` for review. An empty replacement ledger must never be treated as evidence that the action was never applied.
- **Done when** controlled failures before the request, after the Go commit but before the response, and after receipt capture but before verification produce zero effects or one effect as appropriate. Restart Python and Go independently and together. Confirm the original receipt and health overlay survive, and that unavailable or replaced storage, repeated resume, and conflicting requests cannot cause a duplicate effect.

### 3. Enforce access control at both boundaries

**Files** the CLI and its authorization code, `nodes/approval.py`, `tools/remediation.py`, and the Go remediation handlers.

- Bind the local operator identity to a trusted login context. For the first local release, use an OS-account-scoped state directory and derive identity from the OS account. Check thread ownership and distinguish permission to inspect from permission to decide. Derive the recorded operator ID from that context. Require a supported identity provider before expanding to shared accounts or remote operators.
- Require a local workflow service credential for the Go mutation and receipt routes. Obtain it from protected local configuration, and keep it out of graph state and logs. The workflow may call the mutation route only after it has checkpointed the explicit decision and validated it against the exact proposal. Finish this authorization gate before enabling durable mutation for operators.
- **Done when** unauthorized inspection, cross-thread access, stale proposal approval, forged operator IDs, and direct mutation calls without workflow credentials are denied. Rejection and approval-only mode each produce zero effects. An authorized human approval for the exact proposal produces one synthetic effect.

### 4. Add telemetry and retention

**Files** workflow and CLI event hooks, mock-service logging, and the operator guide.

- Use the thread ID to correlate workflow events and the action ID for execution and reconciliation. Emit structured events for pause, resume, decision, execution, verification, and failures. Record elapsed time, fixed failure codes, and call counts. Keep credentials and raw incident text out of logs and keep high-cardinality IDs out of metric labels.
- Document what is stored in checkpoints, receipts, and audit logs. Define retention windows and safe cleanup, including any backups. Preserve pending approvals and unresolved executions during cleanup. Keep deduplication records for at least as long as any checkpoint can replay the corresponding action. Document how to retire a pending thread before deleting its data.
- **Done when** a local operator can trace an investigation through its terminal result using identifiers, and cleanup tests cover completed, pending, and unresolved threads plus replay near the retention cutoff.

### 5. Expose read-only diagnostics over MCP

**Files** a small MCP server and client adapter under `python/src/sentinel/tools/`, `python/pyproject.toml`, and contract tests.

- Start with local stdio and three tools for synthetic incident health, metrics, and logs. Reuse the existing diagnostic client and its validated input and output contracts. Configure the loopback origin at startup. Validate incident IDs and log limits at the boundary, preserve bounded error categories, and expose only the three reads. [MCP Python SDK tool contracts](https://py.sdk.modelcontextprotocol.io/servers/tools/)
- Provide an opt-in MCP client adapter behind `DiagnosticClient`. Reuse the graph's existing attempt budget and citation handling. Close the client subprocess when the run ends and keep stdout available for the MCP protocol.
- **Done when** a real stdio client discovers exactly three tools, each tool matches the direct fixture response, and a full investigation produces equivalent evidence and diagnosis through both clients. Cover missing incidents, malformed responses, timeout, subprocess exit, bounded retries, and attempts to invoke tools outside the read-only list.

### 6. Run the release gate and document recovery

**Files** `README.md`, `docs/ARCHITECTURE.md`, `docs/ROADMAP.md`, `docs/DECISIONS.md`, `docs/STATUS.md`, and a Phase 7 evaluation review.

- Run the full Python suite and Ruff checks, uncached Go tests and the race detector, plus subprocess restart and MCP integration tests. Record versions, fixture hashes, commands, and observed outcomes in the review.
- Walk through pause and restart, rejection, human approval followed by lost-response reconciliation, failed verification, and a read-only MCP investigation. Document how to inspect and resume a thread, recover from store failures, and return to the in-memory read-only workflow. Preserve durable records during rollback and disable mutations if their ledger is unavailable.
- **Done when** the review shows zero effects before approval and after rejection, one effect across replay of an approved action, and a distinct failure or unknown result whenever execution or verification cannot be proved. The release target is the local synthetic system.

## Release checklist (updated 2026-12-19)

- [x] **Phase 6 acceptance.** The operator's fresh `diag-db-auth` report matched the independent receipt and restored health reads. [Phase 6 review](../python/evaluation/PHASE6_REVIEW.md)
- [x] **1. SQLite checkpoints.** Tests cover pause, inspect, same-thread rejection, an unknown thread, a competing decision, unavailable or corrupt storage, and incompatible workflow versions. Account-scoped storage is part of Task 3. [CLI tests](../python/tests/test_cli.py)
- [x] **2. Mock action recovery.** The integration tests exercise real Python and Go process restarts with a disposable loopback service and a fixture decision recorded by the graph. They cover exit before dispatch, a committed action with a lost response, exit before verification, an unavailable or replaced ledger, terminal replay, and conflicting approval reuse. [Recovery integration tests](../python/tests/test_recovery_integration.py)
- [x] **3. Access control.** Account-private state, thread ownership, OS-bound decisions, and service credentials are implemented. The 2026-12-19 user-approved durable walkthrough recorded the decision before the synthetic action. [Release review](../python/evaluation/PHASE7_REVIEW.md#fresh-2026-12-19-local-release-check)
- [x] **4. Telemetry and retention.** Workflow and mock service events correlate by action ID. Checkpoint cleanup previews completed threads older than 30 days, preserves pending or unresolved threads, and keeps ledger deduplication data available for replay. [Operator guide](../README.md#audit-and-retain-local-reviews)
- [x] **5. Read-only MCP.** The local stdio server and client pass discovery, direct fixture and investigation parity, malformed results, timeout and retry budget, and subprocess exit tests. [MCP setup](../README.md#use-read-only-mcp-diagnostics)
- [x] **6. Release acceptance.** The review records automated coverage, the user-approved synthetic action, the dropped response, same-ledger recovery after a Go restart, fresh health verification, and terminal replay rejection. [Release review](../python/evaluation/PHASE7_REVIEW.md#fresh-2026-12-19-local-release-check)
