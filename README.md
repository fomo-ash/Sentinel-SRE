# Sentinel

Sentinel is a local incident investigation and recovery simulator for SRE trainees, platform engineers, and developers testing incident workflows. It gathers synthetic health, metrics, and logs, produces an evidence-backed diagnosis, pauses for a human decision, and verifies an approved synthetic recovery.

The MIT-licensed alpha is `0.1.0a1`. Native wheels bundle the Go mock service. The default demo runs locally with deterministic policies and needs no model credentials. Optional GenAI is available through the Python API and as read-only live hypothesis suggestions in `sentinel observe`; historical retrieval is available through the Python API.

For phase-by-phase implementation evidence and remaining gates, see the [phase index](docs/PHASE_INDEX.md). The [benchmark review](docs/BENCHMARK.md) separates measured pilot results from general performance claims.

To understand the implementation, start with the [guided reading path](docs/READING_PATH.md), then use the [file-by-file code guide](docs/CODE_GUIDE.md). They connect user-visible output to the Python runtime, graph nodes, adapters, Go service, evaluation scripts, and tests.

The [incident-tool comparison baseline](docs/COMPETITOR_BASELINE.md) tracks incident.io Investigations, Resolve AI, and PagerDuty AIOps and defines paired latency and quality measures. No matched competitor runs have been collected.

## Contents

- [Install and run](#install-and-run)
- [Features and scenarios](#features-and-scenarios)
- [Architecture](#architecture)
- [Why Go and Python](#why-go-and-python)
- [GenAI and historical retrieval](#genai-and-historical-retrieval)
- [Use Sentinel with another project](#use-sentinel-with-another-project)
- [Persistent reviews and recovery](#persistent-reviews-and-recovery)
- [MCP diagnostics](#mcp-diagnostics)
- [Configuration](#configuration)
- [Audit and retention](#audit-and-retention)
- [Development and tests](#development-and-tests)
- [Evaluation and release status](#evaluation-and-release-status)

## Install and run

Python 3.11 or newer is required. Installing a native wheel includes the mock executable. Building from source also requires Go 1.23 or newer.

The package is being prepared for PyPI publication. Use the built wheel or a successful package workflow artifact until publication is confirmed. Match the wheel to your operating system and CPU architecture.

### Windows PowerShell

**If your terminal is already in the repository's `python` directory**, use these paths. An isolated environment avoids system-directory write permissions and makes the installed command available on activation.

```powershell
python -m venv .venv-alpha
.\.venv-alpha\Scripts\python.exe -m pip install '.\dist\sentinel_sre-0.1.0a1-py3-none-win_amd64.whl[sqlite]'
.\.venv-alpha\Scripts\sentinel.exe doctor
.\.venv-alpha\Scripts\sentinel.exe scenarios
.\.venv-alpha\Scripts\sentinel.exe demo
```

If you use the existing workspace environment, substitute `.venv-win` for `.venv-alpha`. From the **repository root**, the wheel is under `.\python\dist\`. From **inside `python`**, it is under `.\dist\`.

After activating the chosen environment, the shorter commands work.

```powershell
.\.venv-alpha\Scripts\Activate.ps1
sentinel --version
sentinel doctor
sentinel scenarios
sentinel demo
sentinel demo --scenario diag-degraded --summary 'API requests are slow'
sentinel demo --format json > report.json
```

If PowerShell execution policy prevents activation, continue using the full `Scripts\sentinel.exe` path.

### Linux and macOS

Download the matching wheel from the package workflow artifacts, create a virtual environment, and install it by its downloaded filename.

```sh
python3 -m venv .venv-alpha
. .venv-alpha/bin/activate
python -m pip install '/path/to/downloaded-wheel.whl[sqlite]'
sentinel doctor
sentinel demo
```

The filename above is a placeholder for the platform wheel. Check the release guide for platform results tied to the exact commit you plan to install.

### Approve or reject a demo recovery

```sh
sentinel demo --remediate
```

Review the proposal in an interactive terminal, then type `approve` or `reject`. Sentinel records the local OS account as the operator. Approval applies the single allowed mock action and triggers a separate health read. Rejection ends the workflow without dispatching the action.

Each demo owns a temporary mock process, state directory, credential, and allocated loopback port. Its state is cleaned up when the demo exits. Use the persistent workflow below when a run must survive process restart.

The text report shows each current observation with its evidence ID, source, and timestamp, followed by the diagnosis method, supporting citations or policy limitation, and unresolved questions. `--format json` exports the structured report. An inconclusive result can reflect missing observations or evidence outside the alpha's supported diagnosis rule.

[Alpha release guide](docs/ALPHA_RELEASE.md)

## Features and scenarios

### What you can use today

| Your goal | Available today | Practical limit |
| --- | --- | --- |
| Try Sentinel on your laptop | Install the wheel and run `sentinel demo` | The observations come from one selected embedded fixture. |
| Classify an alert from your own project | Pass the incident summary into the Python graph | The baseline has fixed phrase coverage and can return `unknown`. |
| Analyze exported observations from your project | Export three local JSON snapshots and run `sentinel analyze` | Uses current narrow severity and diagnosis policies. |
| Check one live API response | Run `sentinel probe --url https://your-service.example.com/health` | Reports status and elapsed time; one response does not establish a cause or severity. |
| Read your Prometheus metrics and Loki logs | Configure fixed queries and run `sentinel observe` | Optional service and route analysis, service thresholds, and plausible-cause checks. |
| Diagnose an incident in your running application | Connect Prometheus and Loki through `sentinel observe`, or provide another diagnostic adapter | Live checks and optional model suggestions are exploratory; the supported-cause policy remains narrow. |
| Rehearse human approval and recovery | Run the database-login demo and approve or reject | The single permitted action changes the simulated health overlay. |
| Recover a saved exercise after a crash | Use the durable SQLite workflow and original Go ledger | Preserve both stores and the same account and credential. |
| Ask an LLM to interpret evidence | Install the provider extra and configure the Python API | Model output still passes citation and diagnosis policy. |
| Search similar past incidents | Install the retrieval extra and construct the retriever | The bundled history is synthetic. Similarity alone cannot establish a current cause. |
| Monitor a repository or cloud environment automatically | Future integration work | Application discovery, alert ingestion, and production connectors need implementation. |
| Remediate arbitrary services | Future action integrations | Each action needs approval, authorization, idempotency, and verification contracts. |

| Capability | Current behavior |
| --- | --- |
| Incident intake | Validated incident ID, service, and report summary |
| Classification | Deterministic symptom extraction and conservative severity policy |
| Diagnostics | Health, metrics, and logs through validated local HTTP or MCP reads |
| Investigation loop | Fixed read sequence, transient retry, and bounded rounds and attempts |
| Diagnosis | Supported database-login failure or an explicit inconclusive result |
| Human approval | Proposal-bound decision before an action node can execute |
| Recovery | Stable action IDs, durable receipts, lost-response reconciliation |
| Verification | Separate post-action observation checked against receipt and earlier health |
| Storage | In-memory runs or opt-in SQLite checkpoints and Go bbolt ledger |
| Audit | Correlated workflow events and structured Go service events |
| Optional GenAI | Structured model classification and diagnosis through injected providers, plus opt-in live suggestions in `sentinel observe` |
| Optional retrieval | Similarity search across a separate synthetic incident history |

`sentinel scenarios` lists the embedded observations.

| Scenario | Service | Exercise |
| --- | --- | --- |
| `diag-healthy` | `api` | Healthy diagnostic observations |
| `diag-degraded` | `api` | Degradation with insufficient evidence for the supported cause |
| `diag-missing` | `worker` | Missing observations and empty diagnostic data |
| `diag-unhealthy` | `worker` | Unhealthy worker symptoms |
| `diag-db-auth` | `api` | Supported database-login failure and eligible mock recovery |
| `diag-db-auth-alt` | `api` | Alternate authentication wording that exposes a diagnosis-policy limitation |

The fixture observations, phrase-based baseline, narrow diagnosis rule, and remediation allowlist are fixed behavior in this alpha. Runtime credentials, OS identity, action and thread IDs, and demo ports are generated or configured. The model's recommendation cannot grant approval.

## Architecture

```mermaid
flowchart LR
    User[Operator or Python caller] --> CLI[CLI and Python API]
    CLI --> Graph[LangGraph workflow]
    Graph <--> State[In-memory or SQLite checkpoints]
    Graph --> Policy[Validation and deterministic policy]
    Graph -. optional .-> LLM[Structured model adapter]
    Graph -. optional .-> History[Local embedding retrieval]
    Graph --> HTTP[Diagnostic HTTP client]
    Graph --> MCP[MCP client and stdio server]
    MCP --> HTTP
    HTTP --> Go[Loopback Go mock service]
    Graph --> Approval[Checkpointed human approval]
    Approval --> Action[Authenticated action client]
    Action --> Go
    Go <--> Ledger[bbolt receipts and simulated overlay]
    Go --> Verify[Fresh incident health]
    Verify --> Graph
    Graph --> Report[Terminal report and audit events]
```

### Investigation and approval flow

```mermaid
flowchart TD
    Intake[Receive and validate incident] --> Retrieval[Optional historical context]
    Retrieval --> Classify[Baseline and optional model classification]
    Classify --> Severity[Severity policy]
    Severity --> Route{Investigation enabled?}
    Route -->|No| End[Classification result]
    Route -->|Yes| Plan[Plan next diagnostic read]
    Plan --> Read[Health, metrics or logs]
    Read --> Evaluate[Validate and retain current evidence]
    Evaluate --> Continue{Checks or retry budget remain?}
    Continue -->|Yes| Plan
    Continue -->|No| Diagnose[Deterministic or validated model diagnosis]
    Diagnose --> Proposal{Eligible proposal and review mode?}
    Proposal -->|No| Finish[Result or terminal report]
    Proposal -->|Yes| Pause[Save proposal and pause]
    Pause --> Decision{Human decision}
    Decision -->|Reject| Finish
    Decision -->|Approve| Mode{Saved execution mode}
    Mode -->|Approval only| Finish
    Mode -->|Simulated execution| Intent[Save decision-bound execution intent]
    Intent --> Reconcile[Read original ledger receipt]
    Reconcile --> Execute[Reuse receipt or dispatch allowed action]
    Execute --> Verify[Fresh health verification]
    Verify --> Finish
```

The graph is a state machine with explicit conditional transitions. The diagnostic plan reads health, metrics, then logs. Defaults allow at most three rounds and six client attempts, with at most two attempts per read. Only transient read failures qualify for retry. Failures carry fixed categories, and empty observations stay separate from healthy observations.

Current evidence includes incident and service identity, stable evidence IDs, source references, and observation times. Historical matches and provider failures are stored separately. A supported diagnosis must cite valid current evidence and satisfy the diagnosis policy.

Severity comes from report-grounded policy. A supported mechanism can coexist with `unknown` severity when the reported impact is insufficient.

### Storage and consistency

SQLite checkpoints hold the graph state, workflow version, owner, saved mode, proposal, and decision. A separate SQLite transaction serializes CLI resumes and rechecks the current checkpoint before advancement.

Before a durable action, the workflow records a stable action ID, decision ID, and ledger identity. The Go service commits one bbolt record that can reconstruct its receipt, consumed approval, and simulated health overlay. Identical replay returns the original receipt. Conflicting action content or approval reuse is rejected.

A fresh or replaced ledger has a different identity. When continuity cannot be established, execution remains unknown. Verification checks a fresh health response against the original receipt and pre-action observation.

[Architecture reference](docs/ARCHITECTURE.md)

## Why Go and Python

| Component | Responsibility and reason |
| --- | --- |
| Go HTTP service | Provides a compiled, local simulator with explicit request validation, concurrent receipt handling, and transactional bbolt storage |
| Python workflow | Connects typed state, conditional graph transitions, model adapters, retrieval, and the CLI |
| Pydantic and typed schemas | Validate external observations, model output, decisions, and cross-record references |
| LangGraph | Makes pauses, checkpoints, resume, bounded loops, and terminal routes explicit |
| SQLite | Stores local workflow state across Python restarts |
| bbolt | Commits and recovers the Go service's synthetic action records |
| MCP | Exposes the same diagnostic reads through a local stdio tool interface |
| Native wheel build | Bundles a Go executable with Python code so end users can run the demo without compiling Go |

This project exercises SRE incident reasoning, distributed-systems failure handling, API contracts, authorization boundaries, retrieval evaluation, and GenAI output validation. The Python workflow and Go service can fail independently, which makes lost responses and restart recovery testable.

### Go service interface

| Method and route | Purpose | Access |
| --- | --- | --- |
| `GET /health` | Mock process availability | Loopback |
| `GET /incidents/{id}/health` | Incident observations used for investigation and verification | Loopback |
| `GET /incidents/{id}/metrics` | Fixed numeric observations | Loopback |
| `GET /incidents/{id}/logs` | Bounded log observations | Loopback |
| `POST /incidents/diag-db-auth/remediations` | Apply the one allowed synthetic action | Workflow credential and matching approval record |
| `GET /incidents/{id}/remediations/{action_id}` | Reconcile a receipt without repeating its action | Workflow credential |

Process availability and incident recovery are separate checks. Verification uses the incident health route and requires a matching restored check with an appropriate timestamp.

## GenAI and historical retrieval

### Model classification and diagnosis

The default demo uses deterministic classification and diagnosis. Optional model classification requests structured severity and symptom interpretation. Severity policy validates the result against the report. Optional model diagnosis receives current observations and separately labeled history, then returns structured hypotheses and citations.

The workflow owns output validation, bounded repair and retries, and fallback. Its narrow diagnosis policy still applies to model output. Unsupported output can result in an inconclusive diagnosis. Provider usage and failure fields are tracked separately from the final result.

From `python/`, install the provider extra into the environment you use for scripts.

```powershell
python -m pip install -e '.[llm]'
$env:OPENAI_API_KEY = '<your provider key>'
$env:SENTINEL_OPENAI_MODEL = '<a supported structured-output model>'
```

Create both adapters explicitly through the Python API.

```python
from uuid import uuid4
from sentinel.graph import build_graph
from sentinel.openai_classifier import create_openai_classifier
from sentinel.openai_diagnoser import create_openai_diagnoser
from sentinel.tools.diagnostics import HTTPDiagnosticClient

with HTTPDiagnosticClient() as diagnostics:
    graph = build_graph(
        create_openai_classifier(),
        diagnostic_client=diagnostics,
        diagnosis_model=create_openai_diagnoser(),
    )
    result = graph.invoke(
        {"incident": {"id": "diag-db-auth", "service": "api",
                      "summary": "Investigate synthetic API database login rejection"}},
        {"configurable": {"thread_id": str(uuid4()),
                          "classification_mode": "llm",
                          "investigation_mode": "simulated",
                          "diagnosis_mode": "llm"}},
    )
print(result["diagnosis"])
```

This example requires a running mock service. Model mode sends report and evidence content to the configured provider. Set process environment variables explicitly. The main application does not automatically load `.env`.

### Retrieval

The history corpus contains 101 fictional resolved incidents with synthetic provenance. The optional sentence-transformer adapter embeds history and queries, then an in-memory retriever ranks matches by cosine similarity. The default embedding model is `sentence-transformers/all-MiniLM-L6-v2`. Its first use can download model weights.

```powershell
python -m pip install -e '.[retrieval]'
```

```python
from retrieval.retriever import HistoricalIncidentRetriever

retriever = HistoricalIncidentRetriever()
matches = retriever.retrieve("Scheduled exports are delayed", top_k=3)
print(matches)
```

To add historical context to a graph, inject `retriever=retriever` into `build_graph` and set `retrieval_mode="history"` in the configurable run settings. History can guide questions. Current-evidence validation determines supported findings. Persistent vector storage is deferred until evaluation justifies it.

[Model classification review](python/evaluation/PHASE2_REVIEW.md) ? [Retrieval review](python/evaluation/PHASE3_REVIEW.md) ? [Diagnosis evaluation](python/evaluation/PHASE5_REVIEW.md)

## Use Sentinel with another project

You can import the library into another Python project and classify your own incident summaries now.

```python
from uuid import uuid4
from sentinel.graph import build_graph

result = build_graph().invoke(
    {"incident": {"id": "checkout-incident-1", "service": "checkout-api",
                  "summary": "Checkout requests are timing out for some users"}},
    {"configurable": {"thread_id": str(uuid4())}},
)
print(result["final_severity"])
```

The baseline has limited phrase coverage and may return `unknown`. This example classifies the supplied report. Live observation collection requires an integration.

| Desired use in your project | Work involved |
| --- | --- |
| Classify incident reports | Import the graph and supply report facts. Optional model mode needs a configured provider. |
| Rehearse an existing scenario | Run a demo fixture with a report summary relevant to your exercise. Observations remain the selected synthetic fixture. |
| Investigate exported application health, metrics, and logs | Export three JSON files and run `sentinel analyze`; see the [snapshot adapter guide](docs/PROJECT_SNAPSHOT_ADAPTER.md). |
| Investigate a local API without Prometheus/Loki | Configure a loopback health JSON URL and optional metrics or JSONL logs for `sentinel inspect`; see the [local-source guide](docs/LOCAL_SOURCES.md). |
| Investigate other live monitoring systems | Implement a `DiagnosticClient` adapter or a local HTTP facade that returns the required observation contracts. |
| Investigate Prometheus and Loki data | Configure the [observability adapter](docs/OBSERVABILITY_ADAPTER.md) and run `sentinel observe`. |
| Add custom simulation scenarios | Extend Go fixtures and validate their matching incident and service IDs. The alpha ships the six listed fixtures. |
| Recognize additional causes | Add evidence-grounding policy and evaluation cases for each supported mechanism. The existing diagnosis policy is narrow. |
| Execute actions against another service | Design an explicit action contract, approval binding, idempotency, credentials, and verification policy, with failure and recovery tests. |

The shipped snapshot adapter uses the same graph and validates the exported observations. From the `python` directory, run `sentinel analyze --snapshot-dir C:\path\to\snapshots --id diag-my-api --service my-api --summary "API requests are slow"`. See the [snapshot format and example](docs/PROJECT_SNAPSHOT_ADAPTER.md). This command performs only diagnostic reads.

For a local service with a JSON health route but no Prometheus or Loki, run `sentinel inspect --config C:\path\to\local-sources.json --id diag-my-api --service my-api --summary "Check readiness"`. Optional JSON metrics and JSONL logs add evidence; absent sources remain explicit. The [local-source guide](docs/LOCAL_SOURCES.md) includes a Tcs-day example and the read-only limits. Add `--model-hypotheses` only when you want to send the current evidence to your configured model.

The source tree also contains a [Sentinel investigation skill](skills/sentinel-investigate/SKILL.md) for assistants that can run the installed CLI or read an exported JSON report. It explains cited observations, contradictions, missing evidence, and read-only next checks. A skill does not connect to your application by itself and is not bundled in the PyPI wheel.

The skill's [installation section](skills/sentinel-investigate/SKILL.md#install-and-start) gives copy and ZIP commands for Codex and ChatGPT. `python plugin/build.py` produces a workspace skill ZIP and a separate public plugin submission ZIP. In an eligible ChatGPT workspace, upload the skill ZIP through **Plugins → Skills → Add → Upload from your computer**. A ChatGPT session without local command access can analyze an exported JSON report, but cannot run the CLI against your application. Public directory submission requires a separate review and publication. [Skill release guide](docs/SKILL_RELEASE.md) [OpenAI skill guidance](https://help.openai.com/en/articles/20001066-skills-in-chatgpt)

For a direct API check, run `sentinel probe --url https://your-service.example.com/health`. It makes one GET and reports status and elapsed time. The [probe guide](docs/PROJECT_SNAPSHOT_ADAPTER.md) explains why a single response cannot identify a root cause.

For live observability data, configure your service's PromQL and LogQL expressions in a local file, then run `sentinel observe --config C:\path\to\observability.json --id diag-my-api --service my-api --summary "API requests are slow"`. The [observability setup guide](docs/OBSERVABILITY_ADAPTER.md) lists the exact fields, calculation, freshness and request-volume checks, optional severity and plausible-cause policies, authentication support, and limits. The report shows source sample times, configured metric windows, quality notes, threshold triggers, and read-only next checks. Sentinel needs your service to already publish metrics and logs.

To request broader exploratory hypotheses, install `sentinel-sre[llm]`, set your own `OPENAI_API_KEY` and `SENTINEL_OPENAI_MODEL` in the environment, and add `--model-hypotheses` to `sentinel observe`. This requires the service's `impact_policy` and `diagnosis_policy` in the config. The model receives the incident report, current evidence, and quality notes; review or redact sensitive log content before opting in. Results are labeled as model suggestions, cite current evidence, and name a read-only next check. They never turn an inconclusive live diagnosis into a confirmed cause or authorize an action. A missing key or model fails before diagnostic reads; a provider error leaves the deterministic result available. The default command needs no model package or key.

If your metrics include stable route templates, add [route analysis](docs/ROUTE_ANALYSIS.md) to the configuration. Sentinel ranks affected routes and shows bounded, sampled trend points. Those route findings do not establish a cause or trigger an action.

A live diagnostic adapter implements this existing interface.

```python
class ProjectDiagnostics:
    def read(self, kind, incident_id, service, *, limit=None):
        # Read your project's local test environment here and return its
        # observations in Sentinel's health, metrics, or logs schema.
        raise NotImplementedError("Implement the project observation mapping")
```

Inject it with `build_graph(diagnostic_client=ProjectDiagnostics())` and enable `investigation_mode="simulated"`. That setting selects the existing investigation loop. Implementing the observation mapping is required before using this sketch. Current investigation validation expects synthetic `diag-...` incident IDs. A local facade must expose the same bounded fields and identity binding as the mock.

The built-in HTTP client accepts literal loopback IP origins with an explicit port. An arbitrary application URL, repository path, Prometheus endpoint, or cloud account is insufficient to connect a project. Application instrumentation, observability connectors, incident ingestion, and broader diagnosis policies are future work.

[Diagnostic interface and validators](python/src/sentinel/tools/diagnostics.py) ? [Go fixture contracts](services/mock-service/README.md)

## Persistent reviews and recovery

These steps use a source checkout and an environment with the `sqlite` extra installed. All terminal paths below start from the repository root.

<a id="configure-local-workflow-authorization"></a>

### Provision local state

```powershell
$sentinelState = Join-Path $env:LOCALAPPDATA 'Sentinel'
sentinel init --state-dir $sentinelState
$env:SENTINEL_WORKFLOW_TOKEN_FILE = Join-Path $sentinelState 'workflow.token'
$sentinelDb = Join-Path $sentinelState 'sentinel.sqlite3'
```

The directory is private to the local account. Credentials stay outside graph state and audit output. Each new terminal needs its environment variables set again.

### Start the durable Go service

In a dedicated terminal, set the same credential file and state directory before starting Go.

```powershell
$sentinelState = Join-Path $env:LOCALAPPDATA 'Sentinel'
$env:SENTINEL_WORKFLOW_TOKEN_FILE = Join-Path $sentinelState 'workflow.token'
$env:SENTINEL_MOCK_LEDGER_PATH = Join-Path $sentinelState 'actions.bolt'
$env:SENTINEL_MOCK_SERVICE_PORT = '8081'
Set-Location services/mock-service
go run ./cmd/server
```

In the Python terminal, select that service and start a saved review.

```powershell
$env:SENTINEL_MOCK_SERVICE_URL = 'http://127.0.0.1:8081'
sentinel investigate --checkpoint-db $sentinelDb --id diag-db-auth --service api --summary 'Investigate synthetic login rejection'
```

<a id="resume-an-approval-only-review-with-sqlite"></a>

The command prints a proposal and thread ID, then exits. This invocation saves an approval-only review. Start with the additional `--simulated-remediation` flag to permit the allowed mock action after a later human approval. The saved mode is restored on resume.

```powershell
sentinel investigate --checkpoint-db $sentinelDb --inspect-thread '<thread-id>'
sentinel investigate --checkpoint-db $sentinelDb --resume-thread '<thread-id>'
```

Inspection can display saved state. Resume requires an interactive terminal and the owning OS account. The earlier module invocation `python -m sentinel.cli` accepts the same investigation flags.

<a id="recover-or-roll-back-a-local-workflow"></a>

### Recovery and terminal outcomes

Reopen the original Go ledger and the same SQLite database when recovering an interrupted execution. Resume the same thread so the workflow reconciles the original action ID and receipt. Preserve both stores and their sidecars during recovery or rollback.

| Outcome | Meaning |
| --- | --- |
| `no_action` | No eligible action was selected or the review could not record a valid decision |
| `proposal_ready` | An inspection-only proposal is available |
| `rejected` | The operator rejected the proposal |
| `approved` | An approval-only review recorded approval without execution |
| `execution_failed` | The action was rejected or failed definitively |
| `execution_unknown` | The workflow could not establish the action outcome |
| `verification_failed` | A receipt exists and the fresh observation failed recovery checks |
| `verification_unknown` | A receipt exists and recovery could not be established |
| `verified` | An applied receipt and fresh healthy observation both passed validation |

For unknown outcomes, inspect the preserved ledger and evidence before considering further remediation. To return to local diagnostic exercises, use `sentinel demo` or start the Go service without a workflow credential. Go mutation and receipt routes require the credential. Diagnostic reads remain available on loopback.

[Phase 6 operator guide](docs/PHASE6_IMPLEMENTATION.md) ? [Phase 7 review](python/evaluation/PHASE7_REVIEW.md)

<a id="use-read-only-mcp-diagnostics"></a>

## MCP diagnostics

MCP exposes the diagnostic contract over a local stdio subprocess. Install the `mcp` extra in your environment and run a mock service before invoking the adapter.

```powershell
sentinel investigate --diagnostics-mcp --id diag-db-auth --service api --summary 'Investigate synthetic login rejection'
```

An MCP host can launch `sentinel-mcp --origin http://127.0.0.1:8081`, or `python -m sentinel.tools.diagnostic_mcp --origin http://127.0.0.1:8081`. The three exposed tools are `incident_health`, `incident_metrics`, and `incident_logs`. Logs accept a limit from 1 to 50, defaulting to 20. The graph retains its existing retry and call budgets when using this adapter.

## Configuration

| Setting | Purpose |
| --- | --- |
| `SENTINEL_MOCK_SERVICE_URL` | Python diagnostic and action origin, default `http://127.0.0.1:8080` |
| `SENTINEL_MOCK_SERVICE_PORT` | Go listener port, default `8080`. `0` requests an allocated port. |
| `SENTINEL_WORKFLOW_TOKEN_FILE` | Private local credential shared by Python and Go workflow routes |
| `SENTINEL_MOCK_LEDGER_PATH` | Opt-in Go `.bolt` ledger file |
| `SENTINEL_AUDIT_LOG` | Optional `.jsonl` workflow audit file in private state |
| `OPENAI_API_KEY` | Credential used only when constructing the optional provider adapters |
| `SENTINEL_OPENAI_MODEL` | Explicit provider model used for optional model modes |

| Python extra | Capability |
| --- | --- |
| `sqlite` | Durable local checkpoints |
| `mcp` | Local MCP diagnostic server and client |
| `llm` | Optional LangChain OpenAI adapters |
| `retrieval` | Local sentence-transformer embeddings |
| `dev` | Pytest and Ruff |

The wheel's default demo needs the base dependencies. Install additional extras when using their respective workflows.

<a id="audit-and-retain-local-reviews"></a>

## Audit and retention

```powershell
$env:SENTINEL_AUDIT_LOG = Join-Path $sentinelState 'workflow.jsonl'
python -m sentinel.retention $sentinelDb
python -m sentinel.retention $sentinelDb --apply
```

The first command previews completed checkpoints older than 30 days. `--apply` deletes eligible checkpoints. Pending approvals and unresolved executions or verification results are retained. Retire a pending proposal by opening its thread and choosing `reject`.

Workflow audit fields contain identifiers, outcomes, failure categories, elapsed times, and diagnostic call counts. Go service events go to stderr. Correlate workflow events by thread ID and action events across Python and Go by action ID.

Keep the current mock ledger and its deduplication records for the lifetime of the installation and its restorable checkpoint backups. Rotate audit files after writers stop, remove inactive files after 30 days, and protect backups with the same account permissions. Preserve current SQLite and bbolt records when rolling back code.

## Development and tests

From `python/`, create and activate a development environment, then install the extras needed for the relevant tests.

```sh
python -m pip install -e '.[dev,sqlite,mcp]'
python -m pytest -q tests --basetemp=.pytest_cache/local-tests
ruff check src tests retrieval evaluation hatch_build.py
ruff format --check src tests retrieval evaluation hatch_build.py
```

Create `.pytest_cache` first on a clean checkout if using the nested base-temp path. From `services/mock-service/`, run the Go contract and concurrency checks.

```sh
go test -count=1 ./...
go test -race -count=1 ./...
```

The race detector requires a supported C toolchain. Tests cover graph transitions, model repair and fallback, diagnostic budgets, stale approvals, conflicting resume, independent Python and Go restarts, lost responses, ledger replacement, verification failures, MCP subprocess behavior, installed-package demos, and retention boundaries. Automated approval paths use test fixtures. Human-operated acceptance traces are recorded separately.

Build the source archive and native wheel from `python/`.

```sh
python -m pip install build twine
python -m build
python -m twine check dist/*
```

The packaging workflow installs each built wheel outside the checkout and checks the bundled executable and data.

### Repository map

| Location | Responsibility |
| --- | --- |
| `python/src/sentinel/app.py` | Installed CLI, setup, scenarios, and isolated demo |
| `python/src/sentinel/cli.py` | Investigation, review, inspect, and resume commands |
| `python/src/sentinel/graph.py` | Workflow topology, routing, budgets, and saver injection |
| `python/src/sentinel/schemas.py` | Typed state and record validation |
| `python/src/sentinel/nodes/` | Classification, evidence, diagnosis, approval, execution, verification, reports |
| `python/src/sentinel/tools/` | Diagnostic HTTP and MCP adapters and action client |
| `python/src/sentinel/local_auth.py` | Local identity, private storage, and credentials |
| `python/retrieval/` and `python/history/` | Embeddings, retrieval, and synthetic history source data |
| `python/evaluation/` | Fixed datasets, evaluators, comparison results, and acceptance reviews |
| `services/mock-service/` | Go HTTP simulator, embedded observations, and action ledger |
| `.github/workflows/package.yml` | Native packaging, installation checks, and publication |

## Evaluation and release status

On 2027-01-01, the current Windows checkout passed 429 Python tests with 2 skips, Ruff lint and format checks, and Go contract and race tests. A native wheel built from the source distribution passed Twine validation. Clean wheel-install and cross-platform release status are tracked in the alpha guide.

The model comparisons use small synthetic datasets. All diagnosis comparison arms missed the alternate supported authentication challenge. Model diagnosis remains optional, and broader diagnosis quality needs further evaluation. Phases 6 and 7 passed their local synthetic approval and lost-response acceptance checks. The [Phase 7 trace](python/evaluation/PHASE7_REVIEW.md#fresh-2026-12-19-local-release-check) does not establish production remediation safety.

Production observability connectors, automatic application discovery, shared operators, scenario import tooling, and additional diagnosis and action coverage are future work. Each action integration needs its own approval, recovery, and verification contract.

[Release and installation guide](docs/ALPHA_RELEASE.md) ? [Current status](docs/STATUS.md) ? [Roadmap](docs/ROADMAP.md) ? [Engineering decisions](docs/DECISIONS.md) ? [Contributor guide](AGENTS.md)

## License

MIT. See [LICENSE](LICENSE).
