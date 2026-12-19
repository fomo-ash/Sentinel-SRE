# Phase 7 local release review

Phase 7 implements private SQLite reviews, a durable synthetic action ledger, operator and service authorization, local audit and retention, and read-only MCP diagnostics. The local synthetic release gate passed after the fresh 2026-12-19 user-approved lost-response recovery trace below.

## Environment and fixtures

- Windows amd64, Python 3.13.5, Go 1.27.1, LangGraph 1.2.24, SQLite checkpoint saver 3.1.3, MCP SDK 2.3.0, and bbolt 1.3.12.
- The tests use disposable account-owned state and loopback mock instances. The eligible action is `restore_simulated_db_login` for `diag-db-auth` and `api`.

| Fixture | SHA-256 |
| --- | --- |
| `health_v1.json` | `B1D5C420E418D65D7CAD8C0E7193E8C81AA6A490EA7A51D04BAD5A40942850C7` |
| `metrics_v1.json` | `3043417D2BDEC99838A6B875BAAB8CDAB5979DF3F7BF4AEF78F7112CCA8F5668` |
| `logs_v1.json` | `286C6F35CC4A2CB7D7BF1BEB9EF67CB61E1FDF09E20E675FE39AFC55291DC836` |

## Validation commands

In `python/`, install `.[dev,sqlite,mcp]`, then run `python -m pytest -q --basetemp=.pytest_cache/phase7-release-final`, `ruff check src tests evaluation retrieval`, and `ruff format --check src tests evaluation retrieval`. In `services/mock-service/`, run `go test -count=1 ./...` and `go test -race -count=1 ./...`.

On 2026-12-16, the final run passed all **325 Python tests**, Ruff lint and formatting, and both Go runs. Two subprocess tests timed out in the first run on Windows. The final run gave the test subprocesses more time to start and exit.

## Acceptance checks

| Scenario | Evidence |
| --- | --- |
| Pause, restart and reject | The saved proposal appears after restarting the CLI. The loopback rejection case sends zero POSTs and leaves original unhealthy health in place. The competing decision test rejects a stale checkpoint. |
| Authorization | Local tests deny another account's inspection and resume. Go contract tests reject missing and invalid credentials on both protected routes. The authorized fixture goes through a checkpointed decision before dispatch. |
| Lost response and replay | The real Python and Go process tests cover exit before dispatch, commit before receipt capture, and exit before verification. Same-ledger recovery preserves the receipt, and terminal replay issues no additional POST. Conflicting approval reuse returns an error. |
| Failed and unknown outcomes | A stale verification observation gives `verification_failed`. A missing or replaced ledger produces `execution_unknown` before receipt capture. An offline health endpoint after receipt capture produces `verification_unknown`. |
| Retention | Cleanup considers only closed account-owned threads past the retention cutoff. Tests retain pending and unresolved threads, preserve a replay at the cutoff, and confirm the original receipt survives checkpoint cleanup. |
| MCP | A real stdio client discovers health, metrics, and logs only. Contract tests cover malformed results, timeouts within the graph retry budget, subprocess exit, and unavailable tools. Fixture evidence and diagnosis match direct HTTP. A CLI smoke run used three calls and returned `checks_complete` with `supported` diagnosis. |

## Earlier prepared durable walkthrough (historical)

The operator test is prepared on a dedicated loopback service. Thread `91f64fcc-2bd2-483d-a032-9d8fb6f60659` is awaiting the `diag-db-auth` decision. Before the decision, the mock service reported `unhealthy` with the original `database_auth` check. The authorized receipt lookup returned HTTP 404 `action_not_found` for `action-a3eb136447fc8f87efa4148c5cf6895e`. The same route returned HTTP 401 without the workflow credential.

Resume the thread in an interactive terminal using [`phase7_drop_response.py`](phase7_drop_response.py) in place of `python -m sentinel.cli`. After the operator approves the displayed proposal, the harness exits after the mock returned HTTP 201 and before the workflow captured the receipt. Resume using the ordinary CLI and the original ledger. The expected result is the same receipt and a fresh verification read. The [Phase 6 review](PHASE6_REVIEW.md) records an earlier human approval in the process-local workflow.

See the operator guide for [account-private setup](../../README.md#configure-local-workflow-authorization), [retention](../../README.md#audit-and-retain-local-reviews), and [recovery and rollback](../../README.md#recover-or-roll-back-a-local-workflow).

## Fresh 2026-12-19 local release check

After the earlier prepared walkthrough remained uncompleted, a fresh disposable account-private state and loopback mock were created for the release gate. Thread `83ad588e-c699-431c-a6f0-bf61accbf79a` paused at proposal `proposal-6ec3919fbc50c8a40f601c38` for `restore_simulated_db_login` on `diag-db-auth` / `api`. The proposal cited current health and log observations. A separate read showed incident health `unhealthy` with check `database_auth` unhealthy. An unauthenticated receipt read returned HTTP 401. Read-only inspection still showed `awaiting_approval`; no approval or effect had been recorded.

The user explicitly approved this exact synthetic proposal in conversation. The agent entered `approve` at the interactive CLI prompt. The workflow checkpoint and audit recorded decision `decision-0d8165ccfd193f4e9f3e323b` before dispatching action `action-3e2c4ecb14a534565f05c4697577e65d`. The fault harness received HTTP 201 from the local mock, then exited before receipt capture. A read-only checkpoint inspection showed the recorded approval, next node `remediate`, and `receipt: null`; an independent incident-health read showed `healthy` and `db_login_restored` at `2026-12-19T11:01:25.4310122Z`.

The Go mock was stopped and restarted against the same private ledger. Resuming the same SQLite thread found the original receipt, recorded `receipt_reconciled`, made a fresh health read, and reported `verified` with the same action ID and approval reference. A separate read of the restarted mock showed the same healthy check and observation time. The original mock logged exactly one `mock_action_receipt` with `replayed: false`; the restarted mock logged a receipt lookup and no action receipt or new dispatch. Attempting a second terminal resume failed with `Thread is not awaiting an approval-only decision or recovery`. The mock was stopped after the check; private state and audit were preserved for review. This completes the local synthetic Phase 7 lost-response acceptance gate. It does not authorize or validate real infrastructure remediation.
