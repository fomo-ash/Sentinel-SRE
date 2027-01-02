# Sentinel phase index

Updated 2026-12-20. This index separates implemented code, measured acceptance, and remaining gates. A completed local or synthetic phase does not establish production diagnosis quality. [Roadmap](ROADMAP.md) records design and scope; [decisions](DECISIONS.md) records architecture and safety boundaries; [status](STATUS.md) retains the detailed historical checklist.

| Phase | Deliverable | Evidence and current state |
| --- | --- | --- |
| 0–1 | Validated graph and deterministic classifier | [Roadmap](ROADMAP.md#phase-0--foundation-complete), [baseline review](../python/evaluation/BASELINE_REVIEW.md); complete on synthetic fixtures |
| 2 | Optional model classification | [Review](../python/evaluation/PHASE2_REVIEW.md); implemented, model opt-in; challenge accuracy limited |
| 3 | Local history retrieval | [Review](../python/evaluation/PHASE3_REVIEW.md); implemented on synthetic cases |
| 4 | Bounded diagnostic loop | [Review](../python/evaluation/PHASE4_REVIEW.md); local fixture gate complete |
| 5 | Cited diagnosis and three-route comparison | [Review](../python/evaluation/PHASE5_REVIEW.md); synthetic gate complete, held-out cause miss retained |
| 6 | Human-approved synthetic remediation | [Plan](PHASE6_PLAN.md), [acceptance](../python/evaluation/PHASE6_REVIEW.md); local gate complete |
| 7 | Durable checkpoints, recovery, access control, audit, MCP | [Plan](PHASE7_PLAN.md), [review](../python/evaluation/PHASE7_REVIEW.md#fresh-2026-12-19-local-release-check); local synthetic acceptance complete after recorded approval and lost-response recovery |
| 8 | Exported project snapshots and API probe | [Snapshot guide](PROJECT_SNAPSHOT_ADAPTER.md); implemented read-only |
| 9 | Prometheus and Loki adapter | [Observability guide](OBSERVABILITY_ADAPTER.md); implemented read-only |
| 10 | Evidence freshness and metric quality | [Observability guide](OBSERVABILITY_ADAPTER.md); implemented |
| 11–12 | Measured severity and plausible live diagnosis | [Observability policy](OBSERVABILITY_ADAPTER.md); implemented as optional service policies |
| 13 | Route metrics and sampled trends | [Route guide](ROUTE_ANALYSIS.md); implemented |
| 14 | Query-window checks and route quality isolation | [Observability guide](OBSERVABILITY_ADAPTER.md); implemented |
| 15 | Optional model hypotheses and offline evaluator | [Evaluation guide](LIVE_EVALUATION.md); implemented, read-only and opt-in |
| 16 | Blinded review packet and scorer | [Review workflow](LIVE_EVALUATION.md#human-review-and-aggregate-counts); implemented; reviewer independence remains external |
| 17 | Local health, JSON metrics, and JSONL sources | [Setup](LOCAL_SOURCES.md), [measurement](LOCAL_SOURCES_REVIEW.md); implemented, two-state pilot only |
| 18 | Paired investigation benchmark summary | [Protocol and synthetic results](BENCHMARK.md); implemented; no general improvement claim |
| 19 | Reviewed local pilot and release evidence | [Pilot summary](BENCHMARK.md#controlled-cloudpixtcs-day-pilot), [release trace](../python/evaluation/PHASE7_REVIEW.md#fresh-2026-12-19-local-release-check); local pilot and synthetic release gate complete |
| 20 | Inspectable live hypothesis reasoning and reusable skill | [Live adapter](OBSERVABILITY_ADAPTER.md), [skill](../skills/sentinel-investigate/SKILL.md); local checks implemented, real cause quality remains unverified |
| 21 | Fixed competitor baseline and paired comparison scorer | [Comparison protocol](COMPETITOR_BASELINE.md); incident.io, Resolve AI, and PagerDuty AIOps documented; no matched competitor runs yet |

## Remaining gates

1. Collect a varied, independently reviewed real incident set. The seven-case CloudPix/Tcs-day pilot is useful but has one uncertain outcome and lacks an independently verified reviewer. Do not treat its repeated dependency states as a representative sample.
2. Run paired end-to-end comparisons and a timed operator study if claiming investigation time saved. Report latency, useful causes, abstention, unsupported claims, failures, and cost with denominators and input hashes.
3. Recheck current platform package builds, finish publication prerequisites, publish only after release acceptance, and verify a clean installed package. [Release guide](ALPHA_RELEASE.md).
