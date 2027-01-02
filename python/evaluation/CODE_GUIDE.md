# Evaluation code and datasets

This folder holds offline measurement scripts, frozen synthetic datasets, review workflows, and recorded results. These scripts do not run as part of `sentinel demo`. They help distinguish a measured result from a product claim. The [evaluation README](README.md) has commands and the phase reviews have historic numbers and caveats.

## Classification, retrieval, and synthetic investigation

| File | Main functions or classes | What it measures |
| --- | --- | --- |
| `evaluate_baseline.py` | `load_incidents`, `evaluate_dataset` | Scores deterministic severity and symptom extraction against the frozen synthetic incident labels. |
| `evaluate_classification.py` | `load_incidents`, `_score`, `evaluate_dataset` | Runs baseline, optional model, and optional model-with-history classification arms; records final policy results, provider calls/fallbacks, latency, and usage. It separates model interpretation from final severity. |
| `evaluate_retrieval.py` | `load_queries`, `evaluate_retrieval` | Validates project-authored relevant-history labels, then reports Recall@k, MRR@k, failures, latency, and data hashes for the optional retriever. A matching synthetic ID is not evidence of current causal correctness. |
| `evaluate_investigation.py` | `FixtureDiagnosticClient`, `load_cases`, `_score`, `evaluate_dataset` | Feeds identical embedded Go observations to deterministic, model, and model-with-history graph runs on separate threads. Compares status, citations, supported mechanism, calls, latency, and failures. The fixture client prevents a live infrastructure dependency. |
| `incidents_v1.jsonl`, `retrieval_queries_v1.jsonl` | Frozen labels | Classification and retrieval cases; keep versioned and separate from history used for retrieval. |
| `investigation_dev_v1.jsonl`, `investigation_holdout_v1.jsonl` | Synthetic investigation labels | Development and held-out cases for the three-route comparison. A held-out miss must remain visible rather than be tuned away in place. |
| `results_phase*.json` and `PHASE*_REVIEW.md` | Saved measurements and reviews | Reproducible outputs and phase interpretation, including limits of small synthetic sets. |

## Live hypotheses and human review

| File | Main functions | What it does |
| --- | --- | --- |
| `evaluate_live_hypotheses.py` | `load_cases`, `_candidates`, `evaluate` | Loads bounded exported read-only reports and separate labels, runs optional model suggestions, and records citations, lexical matches, abstention, failure, and latency. It does not claim a model-suggested cause is true merely because words match. |
| `review_live_hypotheses.py` | `load_results`, `make_packet`, `make_review_template`, `score_reviews` | Produces an opaque blinded packet and template, then validates per-case and per-candidate human grades. Disputed or uncertain labels are excluded from cause-quality counts while their number remains visible. |
| `summarize_reviewed_pilot.py` | `summarize` | Aggregates a reviewed pilot with explicit denominators and keeps optional-model latency distinct from total investigation time. Reviewer independence remains a property of the external process, not this script. |

## Benchmarks and release traces

| File | Main functions or classes | What it does |
| --- | --- | --- |
| `summarize_investigation_benchmark.py` | `load_result`, `_percentile`, `summarize` | Combines saved per-case results only when route/input identifiers match. Reports denominators, nearest-rank latency percentiles, hashes, and development versus held-out roles. |
| `prepare_competitor_pilot.py` | `prepare` | Verifies frozen input hashes and exports only incident facts and observations for a private comparison packet. Labels and prior Sentinel conclusions stay out of that packet and the repository. |
| `compare_incident_tools.py` | `_rows`, `_digest`, `_percentile`, `summarize` | Scores saved matched tool outputs with hash checks. Missing competitor runs stay missing; latency differences use paired successful cases only. The scorer cannot replace independent review or a timed operator study. |
| `phase7_drop_response.py` | `DropCommittedResponse` | Test transport for the local lost-response trace: it lets the mock action commit and drops the HTTP response so recovery must find the original receipt. It is not a production adapter. |
| `BASELINE_REVIEW.md`, `PHASE*_REVIEW.md`, `BENCHMARK.md` links in `docs/` | Review narrative | Explain the case set, misses, latency, cost, reviewer limits, and what a result does or does not establish. |

## Reading results safely

The synthetic sets are small, and some labels are project-authored. A correct citation or status match does not prove a semantic cause. The seven-case live pilot includes one uncertain outcome and has no independently verified reviewer. No matched competitor runs have been collected. For release decisions, use the [phase index](../../docs/PHASE_INDEX.md), [benchmark](../../docs/BENCHMARK.md), [live evaluation protocol](../../docs/LIVE_EVALUATION.md), and [competitor protocol](../../docs/COMPETITOR_BASELINE.md).
