# Code guide: from command to report

This is the file map for Sentinel's implementation. **If this is your first read, start with the [guided walkthrough](READING_PATH.md).** It follows one user-visible demo line by line into the command, graph, adapter, fixture, and output code. The nearby guides below then explain each important runtime file, its main functions, its inputs and outputs, and the safety boundary it owns.

## What the project is

Sentinel is a local incident investigation and recovery simulator with read-only adapters for a user's own observations. It is a Python command-line package backed by a LangGraph state machine. Its Go service supplies fixed synthetic incidents and one approved simulated action. It is not an incident alert receiver, a general root-cause oracle, or an agent allowed to change production systems.

| User entry point | Where it goes | Result |
| --- | --- | --- |
| `sentinel doctor`, `scenarios`, `demo` | [`app.py`](../python/src/sentinel/README.md) and bundled Go service | Installation check, fixture list, or isolated synthetic investigation. `demo --remediate` alone offers the interactive mock action. |
| `sentinel analyze` | `app.py` → snapshot client → graph | Reads exported health, metrics, and logs JSON. No live network request or action. |
| `sentinel inspect` | `app.py` → local-source client → graph | Reads a configured loopback health API and optional local metrics/logs. |
| `sentinel observe` | `app.py` → observability client → graph | Queries configured Prometheus and Loki sources, with optional service/route policies and model suggestions. |
| `sentinel probe` | `app.py` → API probe | One HTTP GET and elapsed time. Does not enter the graph. |
| `sentinel investigate` | [`cli.py`](../python/src/sentinel/README.md) → graph | Local operator review with optional durable SQLite checkpoint; only the explicit simulated mode can execute the mock action after recorded approval. |
| `sentinel-mcp` | [`diagnostic_mcp.py`](../python/src/sentinel/tools/README.md) | Three read-only diagnostic tools over stdio. |

## Read the implementation in this order

1. [Python package and entry points](../python/src/sentinel/README.md): CLI, graph construction, state contracts, persistence, identity, and audit.
2. [Graph nodes](../python/src/sentinel/nodes/README.md): classification, bounded reads, diagnosis, proposal, approval, execution, verification, and reporting.
3. [Diagnostic and action adapters](../python/src/sentinel/tools/README.md): the boundary between graph state and files, HTTP, MCP, or Prometheus/Loki.
4. [Go server entry point](../services/mock-service/cmd/server/README.md), [HTTP routes](../services/mock-service/internal/api/README.md), and [fixture/ledger store](../services/mock-service/internal/incidents/README.md).
5. [Historical retrieval](../python/retrieval/README.md) and [evaluation code](../python/evaluation/CODE_GUIDE.md).
6. [Test map](../python/tests/README.md) to see which failure paths are exercised.

## A single investigation, traced

`app.py` validates command arguments and creates a diagnostic client. `build_graph()` injects that client and optional policies, then LangGraph checkpoints `InvestigationState`. `receive_incident()` validates the report and clears old run fields. Classification and severity policy run before any opted-in diagnostic reads. The planning node selects health, metrics, and logs; the client reads one at a time; the evaluation node turns validated observations into cited evidence and keeps failures separate. After a bounded number of reads, deterministic or explicitly requested model diagnosis produces a structured finding or an inconclusive result. The command prints text or JSON from the final state.

The graph's model suggestions are not action authority. A different, explicitly selected synthetic remediation route must produce an eligible proposal, pause for a human response, save an approval tied to that proposal and thread, and verify the persisted decision before dispatch. The Go store accepts only its allowlisted synthetic action and records a receipt. Verification performs a fresh health read. See [architecture](ARCHITECTURE.md) and [decision record](DECISIONS.md) for the complete safety rationale.

## Scope and limits

The deterministic cause rule recognizes a specific database login rejection in the fixture evidence. Live service and route analysis can show configured threshold crossings, plausible hypotheses, missing evidence, and next read-only checks; it does not prove arbitrary root causes. The benchmark and pilot code deliberately report denominators and uncertainty rather than a production accuracy claim. Current completed and open gates are in the [phase index](PHASE_INDEX.md).

| Built now | Still open |
| --- | --- |
| Installed command line interface, synthetic exercises, text/JSON reports, and a Windows/Linux/macOS package workflow | PyPI publication on an accepted release commit and a clean public install check |
| Exported snapshots, loopback local sources, configured Prometheus/Loki reads, and one-response API probe | Automatic application discovery, alert ingestion, and broad production connectors |
| Current evidence citations, bounded retries, quality notes, measured impact policy, and plausible live checks | Independently validated general diagnosis quality across varied real incidents |
| One checkpointed, human-approved synthetic action with a durable receipt and fresh verification | Arbitrary production remediation integrations and shared multi-operator authorization |

The `README.md` is the operator entry point; this guide follows the implementation. A wheel in `python/dist/` may predate the checked-out source. A successful packaging workflow can upload artifacts without publishing to PyPI. Inspect the exact release commit and package index before giving users a package-name install command.

The adjacent guides describe source code, not a replacement for operator setup. Use the [README](../README.md) and the adapter guides under `docs/` for configuration and commands. When changing behavior, update the relevant adjacent guide, operator guide, roadmap, decisions, and tests as applicable.
