# Next session plan: useful diagnosis from real project data

This document is the implementation plan for broader project diagnosis. The local snapshot adapter and a configured Prometheus/Loki adapter are implemented in [PROJECT_SNAPSHOT_ADAPTER.md](PROJECT_SNAPSHOT_ADAPTER.md) and [OBSERVABILITY_ADAPTER.md](OBSERVABILITY_ADAPTER.md). The current alpha still has a narrow severity and diagnosis policy; the remaining phases below are planned work.

## Goal

Let a user connect a service's read-only health, metrics, and logs, then give a traceable assessment of impact and likely causes. Sentinel should show the observations and calculation behind every conclusion, say what is uncertain, and suggest the next useful read-only check. A diagnosis is not proof of root cause. Remediation remains a separate, simulated, explicitly approved workflow.

## What the current demo calculated

The example command investigates fixture `diag-degraded`; it does not connect to the user's API. The Go mock serves fixed snapshots from `services/mock-service/internal/incidents/fixtures/health_v1.json`, `metrics_v1.json`, and `logs_v1.json`. Python reads health, metrics, and logs in order. The graph bounds investigation to three rounds and six actual client attempts, retries only transient read failures once per read, and keeps failures separate from evidence.

For this fixture, the collected observations are:

| Kind | Observation | What it establishes |
| --- | --- | --- |
| Health | Readiness is degraded because the simulated probe was slow | A readiness symptom at the snapshot time |
| Metric | `http_error_ratio = 0.12`, window `5m` | The fixture reports a 12% ratio for its stated window |
| Metric | `request_latency_p95_seconds = 1.9`, window `5m` | The fixture reports a p95 latency of 1.9 seconds for its stated window |
| Logs | Slow readiness, request deadline exceeded, HTTP 5xx | These events occurred in the simulated log snapshot |

The ratio and percentile are read as values supplied by the fixture. Sentinel does not calculate them from raw request counts or latency samples. It does not compare them with a configured service objective, infer how many users were affected, or establish that the observations share a common cause.

### Current severity calculation

`nodes/classify.py` applies case-insensitive phrase matching to the incident summary. It assigns `sev1` for listed widespread-outage phrases, `sev2` for listed degradation phrases, and `sev3` for listed isolated-impact phrases. The first matching level in `sev1`, `sev2`, `sev3` order wins. A detected matching negation makes the result `unknown`. This baseline also extracts a small fixed list of symptom keywords. It does not calculate severity from health, metrics, or logs.

`nodes/severity_policy.py` then selects the final severity. It accepts a known baseline unless the summary negates that level. If the baseline is unknown, an optional model can only point to exact text in the incident summary; deterministic patterns map that cited text to a scope. Missing, unsupported, ambiguous, or conflicting impact stays `unknown`. Model-proposed severity itself is never trusted. This is a report-text policy, not a service-level objective or a calculation from diagnostic measurements.

For `API requests are slow`, the report does not contain one of the currently supported impact-scope phrases, so the final severity remains `unknown`. The measured-looking fixture metrics do not change it under the current policy.

### Current diagnosis calculation

`nodes/diagnose.py` deterministic diagnosis checks for one narrow pair of current API observations:

1. The exact health evidence ID, source reference, and observation must report SQLSTATE `28P01 (invalid_password)`.
2. The exact log evidence ID and source reference must report the matching database login rejection.
3. A contradictory healthy-login observation or authentication-success log cancels the match.

If all checks pass, Sentinel emits one normalized database-authentication hypothesis citing both evidence IDs. Otherwise it returns `inconclusive` with no causal hypotheses and a follow-up question. That is what happens for `diag-degraded`: none of the collected items is the required database-authentication pair. The current rule does not score competing causes, and the demo's optional LLM diagnosis is not enabled by default. Even the supported database-auth result identifies the observed login-rejection mechanism, not why the database rejected the login.

The text explanation currently describes this rule coverage. It does not mean that the database was checked and ruled out for this degraded scenario.

## Proposed implementation phases

### 1. Define a project adapter contract

The existing read-only `DiagnosticClient` interface now has local snapshot and configured Prometheus/Loki implementations. A user can export three JSON snapshots or connect live observability endpoints. The current Go fixture service remains another implementation. Broader authentication schemes, route-level analysis, freshness across all evidence kinds, and complete time-window validation still need to be built. Do not silently accept arbitrary URLs or credentials from incident text.

Completed: local snapshot directory adapter and configured Prometheus/Loki adapter, CLI commands, source provenance, setup guides, route-level breakdown, and tests for identity, invalid files, stale Prometheus samples, unauthorized results, and graph use. Remaining: broader live source and authentication support, complete source-window semantics, and a non-demo project review. A live connection is opt-in; `demo` remains local and synthetic.

### 2. Define evidence quality and metric calculations

The live adapter now records metric name, value, unit, configured window start/end, source sample time, request count, and calculation provenance. It keeps an absent measurement distinct from zero, rejects stale source samples, and rejects misaligned sample times. Static snapshots retain optional time fields so existing fixtures remain valid. Structured aggregation metadata and verification that user-supplied PromQL expressions use equivalent ranges remain future work.

The Prometheus/Loki adapter now computes an error ratio from configured total and failed request count queries. Other adapters should compute an error ratio only when they provide compatible counts:

```text
error_ratio = failed_requests / total_requests
```

Require `total_requests > 0`; otherwise the ratio is unknown. Define which status codes count as failures in service configuration. For raw latency samples, compute p50/p95 using a documented quantile convention and a minimum sample count. Prefer native histogram/quantile data from the source when raw samples are unavailable, and label it as source-calculated. Never present a metric as Sentinel-calculated when it was supplied by an adapter.

Completed: optional metric time/count fields, configurable live freshness and minimum-volume gates, quality notes, boundary and zero-denominator tests, human-readable calculation provenance, bounded grouped route metrics with sampled trends, opt-in conservative range-selector checks, and route-specific missing/stale/conflict notes. Remaining: versioned aggregation metadata, full PromQL and source-window validation, and route-specific causal evaluation.

### 3. Add explicit, configurable severity policy

The live adapter now accepts an optional service-specific policy for error ratio and p95 thresholds, evaluation window, minimum request volume, and service-wide scope. It has no packaged severity thresholds. It preserves `unknown` when required measurements are missing, stale, below the minimum, or contradictory. Availability thresholds, route-level scope, and user-impact semantics remain open.

Candidate calculation shape, subject to policy decisions:

```text
error_burn = observed_error_ratio / allowed_error_ratio
latency_burn = observed_latency_p95 / latency_objective_p95
```

These are ratios to configured objectives, not severity levels by themselves. A policy must explicitly map sustained burn, affected scope, and duration to severity. Avoid averaging unrelated metrics into an opaque score. Report each trigger, threshold, observed value, window, and missing input. Keep stated user impact from the incident report separate from measured technical impact and show conflicts for review.

Completed: strict threshold config, deterministic threshold decision after the diagnostic loop, checkpointed explanation and evidence IDs, tests for missing data, conflicting report impact, and threshold ordering, plus route-level sampled threshold comparisons. Remaining: continuous-duration semantics, isolated-impact scope, and reviewed objective choices.

### 4. Expand causal hypotheses and next checks

The first opt-in live catalog now considers configured dependency timeout logs alongside elevated errors, and CPU utilization alongside high latency. Each result cites current evidence and suggests a bounded read-only next check. It labels these correlations as plausible or insufficient evidence while keeping causal diagnosis inconclusive. Named dependency health can contradict a timeout suggestion, and source windows must align; broader contradiction coverage and causal validation remain open.

Do not use counts of correlated symptoms as independent confidence. For each hypothesis, report one of: `supported_by_rule`, `plausible`, or `insufficient_evidence`, and explain the rule and citations. These labels describe policy evidence, not calibrated probabilities. Only report numeric confidence after calibration against a reviewed, representative labeled set.

For an inconclusive result, select a next check from a bounded allowlist based on missing discriminating evidence. The suggestion must identify the component, read, and expected distinction between hypotheses. It must not execute a mutation.

Completed: two inspectable candidate rules, bounded next checks, and synthetic graph tests. Remaining: explicit contradiction rules, representative independent labels, competing-cause evaluation, and calibrated acceptance gates.

### 5. Keep optional GenAI bounded and evidence-grounded

Use an injected model only to summarize observations, propose candidate hypotheses, or choose among allowed read-only checks. The model must cite current evidence IDs. Validate every citation against current incident evidence, then apply deterministic cause policy. Keep history separate and label it as context, never current proof. Model output cannot set severity, manufacture missing metrics, authorize remediation, or claim a cause rejected by policy. Preserve abstention on invalid output, provider failure, or unsupported claims. Report model source, calls, latency, and fallback reason.

Evaluate deterministic rules, model without retrieval, and model with retrieval separately on the same frozen cases. Record supported-cause precision/recall, abstention, citation validity, severity agreement, failure rate, latency, and cost inputs. Do not enable a model path by default without measured acceptance criteria and reviewed labels.

### 6. Close the user and safety loop

Show an evidence table, calculation trace, hypothesis explanations, uncertainty, and suggested read-only follow-up in both CLI and JSON output. Let users inspect adapter connectivity and data freshness with a read-only `doctor`/check command. Keep all action proposals tied to fresh evidence and the existing explicit human approval and post-action verification gate. A failed or unknown verification must not be called resolved.

Deliverables: CLI/JSON contract, adapter setup guide, end-to-end synthetic test, failure recovery tests, and a documented support boundary for each adapter.

## Decisions to make before implementation

- Which service objective and impact semantics should the initial severity policy represent?
- Which adapter should be the first real-project example, and how are its credentials stored?
- What freshness and minimum sample rules are appropriate for that data source?
- Which labeled cases can be reviewed independently for diagnosis evaluation?
- What acceptance thresholds must be met before any model-assisted result is described as useful?

## Acceptance gate

The phase is ready for review when a user can connect a read-only adapter to a non-demo project, inspect validated evidence and every calculation, understand why severity or diagnosis is unknown, and receive a specific safe next check. Tests must cover missing/stale/conflicting evidence, adapter failures, threshold boundaries, unsupported model claims, and unchanged approval requirements. Document measured results and limitations before enabling any path by default.

## Code references

- `python/src/sentinel/nodes/classify.py` — phrase-based baseline classification
- `python/src/sentinel/nodes/severity_policy.py` — final severity policy
- `python/src/sentinel/nodes/diagnose.py` — narrow deterministic diagnosis and optional model validation
- `python/src/sentinel/graph.py` — investigation routing and bounded read loop
- `services/mock-service/internal/incidents/fixtures/` — bundled synthetic observations
