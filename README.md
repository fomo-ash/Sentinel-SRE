# Sentinel

Sentinel helps SRE trainees and platform teams rehearse incident investigation and human-approved recovery on a local simulator. It gathers synthetic health, metrics, and logs, produces a diagnosis, and verifies an approved recovery through a fresh observation. It supports saved reviews, restart recovery, and read-only MCP tools.

The alpha includes six fixed incident fixtures and one allowlisted synthetic database-login restoration. Deterministic diagnosis supports a narrow database authentication failure. Optional model and retrieval integrations have small synthetic evaluations with documented misses. Broader scenarios and infrastructure connectors are future work.

## Alpha package

The `0.1.0a1` artifacts are being prepared for publication. Install a built wheel from `python/dist/` to try the installed commands. The wheel bundles the mock executable.

```powershell
python -m pip install 'path/to/sentinel_sre-0.1.0a1-py3-none-win_amd64.whl[sqlite]'
sentinel doctor
sentinel scenarios
sentinel demo
sentinel demo --format json
```

`sentinel demo --remediate` opens an interactive proposal review. Demo state is temporary. Use `sentinel init` and `sentinel investigate` for the durable workflows described below. The [alpha release guide](docs/ALPHA_RELEASE.md) covers installation, platform checks, and publication.

## Prerequisites

- Python 3.11+
- Go 1.23+

## Python setup

From `python/`:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
pytest
ruff check .
ruff format --check .
```

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`. The default graph needs no provider key.

For the optional OpenAI classifier, install `pip install -e '.[llm,dev]'` from `python/`, then set `OPENAI_API_KEY` and `SENTINEL_OPENAI_MODEL` in the process environment. Choose a model that supports structured output. The adapter is created only when you call `create_openai_classifier()`; the default graph still uses the deterministic baseline. `.env.example` shows placeholders, but Python does not load `.env` automatically. No real model call is made by the test suite.

To explicitly use the model path, build with `build_graph(create_openai_classifier())` and invoke it with `{"configurable": {"thread_id": "inc-1", "classification_mode": "llm"}}`. This invocation sends the incident summary to the configured provider. Without `classification_mode`, the graph uses the local deterministic path.

For optional historical context, install `python -m pip install -e '.[retrieval,dev]'` from `python/`. The first construction of `HistoricalIncidentRetriever()` loads the sentence-transformer model and may download it into the local model cache; later runs use the cached model. To check the real model without an API key:

```python
from retrieval.retriever import HistoricalIncidentRetriever

matches = HistoricalIncidentRetriever().retrieve(
    "scheduled report exports remain queued",
    top_k=3,
)
for match in matches:
    print(match["id"], match["score"], match["historical_incident"]["summary"])
```

Review whether the returned synthetic cases are relevant. This is a manual smoke check, not a ranking-quality measurement. The test suite uses fake embeddings and does not download model weights.

The [Phase 3 retrieval review](python/evaluation/PHASE3_REVIEW.md) records a 21-query local-model run, its one miss, and its limits.

To pass past cases to the optional model route, install both extras with `python -m pip install -e '.[llm,retrieval,dev]'` and inject both components:

```python
from retrieval.retriever import HistoricalIncidentRetriever
from sentinel.graph import build_graph
from sentinel.openai_classifier import create_openai_classifier

graph = build_graph(
    create_openai_classifier(),
    retriever=HistoricalIncidentRetriever(),
)
state = graph.invoke(
    {"incident": {"id": "inc-2", "service": "report-export",
                  "summary": "Scheduled report exports are delayed"}},
    {"configurable": {"thread_id": "inc-2", "classification_mode": "llm",
                      "retrieval_mode": "history"}},
)
```

`retrieval_mode` defaults to `off`. Retrieved records appear in `historical_matches`; a retrieval failure records `retrieval_failure_reason` and classification continues without history. Past cases are labeled as context in the model input and cannot set final severity or prove the current cause.

Try the graph:

```python
from sentinel.graph import build_graph

graph = build_graph()
state = graph.invoke(
    {"incident": {"id": "inc-1", "service": "api", "summary": "5xx spike"}},
    {"configurable": {"thread_id": "inc-1"}},
)
print(state)
```

An in-memory checkpoint lasts only while the graph process lives. Use a distinct `thread_id` per investigation.

## Go service

From `services/mock-service/`, run `make run` then `curl http://127.0.0.1:8080/health` for process health or `curl http://127.0.0.1:8080/incidents/diag-degraded/metrics` for a fixed synthetic incident snapshot. Run `make test` for Go contract tests. The service binds to loopback by default.

With the Go service running, the standalone Python client can read one fixed diagnostic route at a time:

```python
from sentinel.tools.diagnostics import HTTPDiagnosticClient

with HTTPDiagnosticClient() as client:
    health = client.read("health", "diag-degraded", "api")
    metrics = client.read("metrics", "diag-degraded", "api")
    logs = client.read("logs", "diag-degraded", "api", limit=20)
```

The client uses the local `SENTINEL_MOCK_SERVICE_URL` setting, rejects non-loopback origins, and validates each response. It reports fixed failure categories through `DiagnosticReadError.category`. The graph retries only timeouts and temporary unavailability, at most twice per read, within a three-round and six-call budget.

### Run a simulated investigation

In one terminal, start the local Go fixture service:

```powershell
cd services/mock-service
go run ./cmd/server
```

In a second terminal, install the Python package and run the read-only CLI:

```powershell
cd python
python -m pip install -e .
python -m sentinel.cli --id diag-degraded --service api --summary "API requests are slow for several users"
```

The default CLI prints final policy severity, current-incident evidence with stable source references, diagnostic failures, the number of actual HTTP attempts, total diagnostic latency, a stop reason, and a structured diagnosis. `diag-db-auth` for `api` demonstrates a `supported` database login rejection with health and log citations; the other original fixtures remain `inconclusive`. The rule identifies the observed failure mechanism, while why the login was rejected remains unresolved. `unknown` severity is possible even when diagnostics show degradation because severity policy uses the reported incident facts, not the diagnostic fixture. The available fixture IDs are `diag-healthy`, `diag-degraded`, `diag-db-auth`, and the separate Phase 5 challenge `diag-db-auth-alt` for `api`, and `diag-missing` and `diag-unhealthy` for `worker`. Each CLI run uses a fresh in-memory checkpoint thread. This default command changes no service state.

### Use read-only MCP diagnostics

With the mock service running, install the MCP extra and opt in to the local stdio adapter. It supports the same health, metrics, and logs reads and uses the same investigation limits as the HTTP adapter.

```powershell
python -m pip install -e '.[mcp]'
python -m sentinel.cli --diagnostics-mcp --id diag-db-auth --service api --summary 'Investigate synthetic login rejection'
```

An MCP host can start `python -m sentinel.tools.diagnostic_mcp --origin http://127.0.0.1:8080` over stdio. The server exposes `incident_health`, `incident_metrics`, and `incident_logs`. [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/v2/)

### Review a local synthetic action

Configure a local workflow credential before running an action review. With the Go service running, start the operator flow in an **interactive terminal**:

```powershell
cd python
python -m sentinel.cli --id diag-db-auth --service api --summary "Investigate synthetic API database login rejection" --simulated-remediation
```

The CLI shows the complete proposal, then collects a typed `approve` or `reject` from the current OS account. Only an approved local synthetic database-login restoration can change the mock service. Keep the process open through the decision for this in-memory mode. [Acceptance review](python/evaluation/PHASE6_REVIEW.md)

### Configure local workflow authorization

From an environment with Sentinel installed, provision an account-private directory. The command prints the credential file path. Use that path for `SENTINEL_WORKFLOW_TOKEN_FILE` in both the Go service and Python terminals. The service keeps diagnostics available on loopback when started without a credential.

```powershell
$sentinelState = Join-Path $env:LOCALAPPDATA 'Sentinel'
python -m sentinel.local_auth $sentinelState
$env:SENTINEL_WORKFLOW_TOKEN_FILE = Join-Path $sentinelState 'workflow.token'
```

For durable execution, set `SENTINEL_MOCK_LEDGER_PATH` in the Go terminal to a `.bolt` file in that directory before starting the service. In Python, combine `--checkpoint-db` with `--simulated-remediation` when **starting** the run. Use `--inspect-thread` or the interactive `--resume-thread` with the same database and thread ID. The saved mode determines whether approval can execute. After interruption of an approved action, resume against the original ledger to reconcile the same action ID.

### Resume an approval-only review with SQLite

Start the local mock service as above. From `python/`, install the `sqlite` extra and start a review in the account-private directory. The first command exits after printing the proposal and `thread_id`.

```powershell
python -m pip install -e '.[sqlite]'
$sentinelDb = Join-Path $sentinelState 'sentinel.sqlite3'
python -m sentinel.cli --checkpoint-db $sentinelDb --id diag-db-auth --service api --summary 'Investigate synthetic API database login rejection'
```

In a new terminal, use the same database path and the printed thread ID. The resume command displays the saved proposal and prompts the owning OS account for its decision. Both decisions are recorded in approval-only mode with zero mock actions.

```powershell
python -m sentinel.cli --checkpoint-db $sentinelDb --inspect-thread '<thread-id>'
python -m sentinel.cli --checkpoint-db $sentinelDb --resume-thread '<thread-id>'
```

Inspect the thread again to read the final report. Keep the checkpoint database and its SQLite sidecar files together in the private directory.

### Audit and retain local reviews

Set `SENTINEL_AUDIT_LOG` to a `.jsonl` file in the private state directory to collect workflow events. The Go service writes structured action and receipt events to stderr. Use the thread ID to follow a workflow and the action ID to match its Go events. The audit fields contain identifiers, outcomes, failure categories, elapsed times, and diagnostic call counts.

```powershell
$env:SENTINEL_AUDIT_LOG = Join-Path $sentinelState 'workflow.jsonl'
python -m sentinel.retention $sentinelDb
python -m sentinel.retention $sentinelDb --apply
```

The first retention command previews completed checkpoints older than 30 days. `--apply` deletes those checkpoints. Retire a pending proposal by opening the same thread and choosing `reject`. Leave unresolved executions and verification results available for review. Keep the active mock ledger and its deduplication records for the lifetime of the installation and any restorable checkpoint backups. Rotate audit files after their writers stop and remove inactive files after 30 days. Apply the same access protections and retention window to checkpoint and audit backups.

### Recover or roll back a local workflow

Use `--inspect-thread` first to see the pending proposal, saved decision or receipt, or terminal report. Reopen the original Go ledger and use the same account, credential, checkpoint database, and thread ID with `--resume-thread`. A pending proposal requires an interactive decision. An interrupted approved action reconciles its original action ID before dispatch or verification. A terminal `execution_unknown` or `verification_unknown` report needs review of the preserved receipt and health evidence before any new remediation is considered.

Preserve the SQLite database, its sidecars, and the current Go ledger when stopping a run or rolling back. Restart the mock service without `SENTINEL_WORKFLOW_TOKEN_FILE` to disable receipt and mutation routes and use the default CLI for read-only investigations. Keep backup files account-private. Restore mutation capability only with the current ledger and matching credential. An older ledger copy may be inspected offline alongside its checkpoint backup.

Python callers can also inject `HTTPDiagnosticClient()` into `build_graph(diagnostic_client=client)` and invoke with `{"configurable": {"thread_id": "unique-id", "investigation_mode": "simulated"}}`. Omitting `investigation_mode` keeps the classification-only route. The diagnostic client is the only network component in this route, and it accepts loopback HTTP origins only.

For explicit model diagnosis, inject `create_openai_diagnoser()` as `diagnosis_model=` and set `diagnosis_mode="llm"` alongside `investigation_mode="simulated"`. The model can receive synthetic current evidence and labeled past context; the workflow validates citations and accepts only a narrow policy-confirmed supported mechanism. A model failure yields an `inconclusive` fallback. This route sends synthetic incident data to the configured provider. See the [Phase 5 implementation guide](docs/PHASE5_IMPLEMENTATION.md) for the complete code example, safety rules, evaluation commands, and limits.

Copy `.env.example` to `.env` only when you need local overrides. Python reads `SENTINEL_MOCK_SERVICE_URL` from the process environment; this foundation does not load `.env` automatically.

See the [current status and file checklist](docs/STATUS.md), [LangGraph implementation phases](docs/ROADMAP.md), [architecture](docs/ARCHITECTURE.md), and [Phase 5 implementation guide](docs/PHASE5_IMPLEMENTATION.md). Evaluation reviews are under `python/evaluation/`.

