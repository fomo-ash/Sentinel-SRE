# Phase 6 acceptance review

Phase 6 passed acceptance on 2026-12-15 for the local synthetic workflow. The operator's final CLI report matched the pending checkpoint and independent receipt and health reads from the same run.

## Fixture and environment record

- Service: the Go mock service used a process-local ledger and health overlay. The November observations used `127.0.0.1:8080`. The acceptance run used a fresh instance on `127.0.0.1:8081`.
- Eligible fixture: `diag-db-auth` / `api`; original health check `database_auth`, log entry `db-auth-rejected`; action `restore_simulated_db_login`.
- Fixture versions: `health_v1.json`, `metrics_v1.json`, `logs_v1.json`.
- SHA-256: health `B1D5C420E418D65D7CAD8C0E7193E8C81AA6A490EA7A51D04BAD5A40942850C7`; metrics `3043417D2BDEC99838A6B875BAAB8CDAB5979DF3F7BF4AEF78F7112CCA8F5668`; logs `286C6F35CC4A2CB7D7BF1BEB9EF67CB61E1FDF09E20E675FE39AFC55291DC836`.
- The service uses no real infrastructure endpoint or credential. A restart erases the mock effect and receipt ledger. The Python checkpoint is also process-local.

## Automated checks

| Command | Observed result |
| --- | --- |
| `cd python; .venv-win\Scripts\python.exe -m pytest -q tests --basetemp=.pytest_phase6_task8_tmp` | **295 passed**. |
| `cd python; .venv-win\Scripts\ruff.exe check src tests evaluation retrieval` | All checks passed. |
| `cd python; .venv-win\Scripts\ruff.exe format --check src tests evaluation retrieval` | 60 files formatted. |
| `cd services/mock-service; go test -count=1 ./...` | API and incident packages passed; server package has no test files. The first sandboxed run was denied access to the external Go build cache, so it was rerun with approved escalation. |

The new CLI tests use a fake diagnostic client and fake action ledger. The fake approve path shows a pending checkpoint with no decision or receipt before input, then one ledger read, one synthetic POST, a second incident health read, and a `verified` report. The fake reject path has zero action calls and one pre-action health read. Invalid or closed input ends without resuming the graph. Fake execution uncertainty reports `execution_unknown` without a post-action health claim. Verification tests cover stale, unhealthy, missing, malformed, unavailable, and timeout results; they never turn an applied receipt alone into `verified`. These are deterministic contract tests, not evidence of a human approving a live action.

## Loopback operator observations

The operator started the workflow in an interactive terminal with `--simulated-remediation`.

```powershell
cd python
.venv-win\Scripts\python.exe -m sentinel.cli --id diag-db-auth --service api --summary "Investigate synthetic API database login rejection" --simulated-remediation
```

The eligible run paused at `Decision (approve/reject)` with thread `30f182f5-f1ff-41cb-9f6e-c759abdcb07e`. Its proposal ID is `proposal-6ec3919fbc50c8a40f601c38`, fingerprint `6ec3919fbc50c8a40f601c387a3b2d803b88580f7eaa7b61661ba33f5265ff9d`, and evidence IDs `diag-db-auth:health:database_auth` and `diag-db-auth:log:db-auth-rejected`. The printed checkpoint had `awaiting_approval`, `approval_recorded: false`, and `action_receipt_recorded: false`. A loopback `GET /incidents/diag-db-auth/health` still returned `unhealthy` with the original `database_auth` check at `2026-01-01T00:20:00Z`. A read-only lookup for this thread's stable action ID `action-4c9f9f08d3d35457bed262a84c4dc216` returned HTTP 404. This establishes the pre-decision boundary for this process. That run was later canceled without a decision so the operator could start their own session.

A separate scripted **reject** smoke run used thread `6b2bbf08-1527-495d-99ba-11de79da49f6`. It reported `rejected`, with `execution_receipt: null` and `verification_result: null`. The incident health stayed `unhealthy`, and lookup for that thread's action ID `action-5e3407b1725c864a5d7050f0339e6ab8` returned HTTP 404. This was a scripted rejection check, not a human approval trace.

## Earlier receipt and health observation

On 2026-11-26, the operator supplied a `GET /incidents/diag-db-auth/health` response, and a separate read-only loopback request returned the same snapshot: overall `healthy`, `db_login_restored` check `healthy`, observed at `2026-11-26T05:21:42.0516992Z`.

The operator then supplied action ID `action-48c342bd572cb612be47a873e68179ff`. A separate read-only receipt lookup returned `applied` for `diag-db-auth` / `api`, action `restore_simulated_db_login`, proposal fingerprint `6ec3919fbc50c8a40f601c387a3b2d803b88580f7eaa7b61661ba33f5265ff9d`, approval reference `decision-f02244eb51c20a8e3f91729a`, and application time `2026-11-26T05:21:42.0516992Z`. The health snapshot had the same observation time and the restored healthy check. Acceptance used the fresh run below, which included a final CLI report.

## Human-operated acceptance run

On 2026-12-15 local time, the operator ran `python -m sentinel.cli --id diag-db-auth --service api --summary "Investigate synthetic API database login rejection" --simulated-remediation` with `SENTINEL_MOCK_SERVICE_URL=http://127.0.0.1:8081`. The following timestamps are UTC.

| Check | Evidence |
| --- | --- |
| Pending checkpoint | Thread `9d389700-e7a0-43aa-88ea-708ffa082455` displayed proposal `proposal-6ec3919fbc50c8a40f601c38`, with the fingerprint and evidence IDs recorded above. The outcome was `awaiting_approval` and both `approval_recorded` and `action_receipt_recorded` were `false`. |
| Before approval | The incident health GET returned HTTP 200 with `unhealthy` and the original `database_auth` check, observed at `2026-01-01T00:20:00Z`. A receipt GET for `action-fe4a96bf10541bc927abe0abf96b1eac` returned HTTP 404 `action_not_found`. |
| Operator decision | The operator typed `approve` and supplied the self-reported ID `test`. The same thread and proposal recorded `decision-36efe66d62a679b7f163119c` at `2026-12-14T20:09:40Z`. Recomputing the decision and stable action IDs from the reported fields matched both identifiers. |
| Applied receipt | The final report and independent HTTP 200 receipt lookup both returned `applied` for `action-fe4a96bf10541bc927abe0abf96b1eac` and `restore_simulated_db_login`. The incident, service, and proposal fingerprint matched. The approval reference matched the decision ID, and `applied_at` was `2026-12-14T20:09:40.239561Z`. |
| Fresh verification | The final report returned `outcome: verified`, `verification_status: verified`, and observation `diag-db-auth:health:db_login_restored`. The independent health GET returned HTTP 200 with overall status and restored check both `healthy`. Both observations were timestamped `2026-12-14T20:09:40.239561Z`, matching the receipt and following the pre-action snapshot. |

The acceptance record covers one human-approved synthetic effect. The scripted rejection recorded zero effects, and automated contract tests cover replay and failed or unknown verification. Operator authentication is tracked in Phase 7. [Phase 7 plan](../../docs/PHASE7_PLAN.md)
