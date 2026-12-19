# Investigation benchmark and claim gate

The first paired benchmark summarizes the existing Phase 5 investigation artifacts. All three routes read the same fixed diagnostic snapshots for each case. The output labels and model source stay outside graph inputs. The summarizer validates case pairing and timing, recomputes outcome counts from per-case records, and records result and dataset digests. It does not make provider calls or rerun Sentinel.

From `python/`:

```powershell
python evaluation/summarize_investigation_benchmark.py evaluation/results_phase5_holdout_v1.json
```

Pass both development and held-out result files to inspect all six cases, but report held-out results separately when discussing quality. The development cases influenced implementation. `p50` and `p95` use nearest-rank percentiles; with three cases, `p95` is simply the slowest case. Total latency is one warm in-process graph run per case and includes any cloud provider wait. It excludes setup, installation, incident discovery, and human review. It is not a production latency distribution. The input artifact carries a dataset hash, but the summarizer does not verify it against the separate dataset file; preserve both files when publishing a run.

## Existing held-out synthetic result

Recorded in [Phase 5 review](../python/evaluation/PHASE5_REVIEW.md); summarized by the command above on 2026-12-19. These are **three project-authored cases with no independent label review**, one supported and two inconclusive.

| Route | Severity correct | Diagnosis status correct | Supported status hit | Correct abstention | Median total latency | p95 total latency | Diagnosis failures |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic | 3/3 | 2/3 | 0/1 | 2/2 | 10.261 ms | 23.303 ms | 0/3 |
| Model | 3/3 | 2/3 | 0/1 | 2/2 | 10,157.243 ms | 12,773.104 ms | 1/3 |
| Model + history | 3/3 | 2/3 | 0/1 | 2/2 | 9,830.262 ms | 12,611.108 ms | 1/3 |

The model route was slower on all three paired cases and did not improve diagnosis status. The median *per-case* model minus deterministic latency was 10,146.982 ms. This is a precise description of this small run, not a general speed ratio or expected customer experience. Citation validity was 3/3 per route, but citation validity does not prove that a cause is true. The missed supported case and model fallback remain visible.

## Next benchmark collection

1. Freeze a new case manifest before tuning prompts or policies. Record project, incident time, source type, data-window boundaries, outcome record, and a hash of every captured input. Use incidents from multiple services and mechanisms; keep healthy, ambiguous, missing-data, and provider-failure cases. Do not count repeated reads of the same state as independent incidents.
2. Have an independent operator verify each known outcome and grade candidate causes and next checks without seeing the route source. The existing [blinded review workflow](LIVE_EVALUATION.md#human-review-and-aggregate-counts) supports this. Keep disputed and uncertain cases in the report and outside accuracy denominators.
3. Replay each route on identical frozen evidence, with fresh checkpoint threads and unchanged budgets. Report counts with denominators, useful-cause rate, unsupported-claim rate, correct abstention, provider fallback, evidence-read failures, and end-to-end p50/p95 latency. Separate cold start from warm runs and local source time from provider wait. State hardware, runtime, model ID, region, and run date. Report token usage and cost only when actual usage and rates are recorded.
4. To claim operator time saved, run a separate timed human study on the same cases. Randomize case order and whether the operator sees Sentinel; measure time from case open to a reviewer-accepted next check, plus correctness. Pair or balance participants so case difficulty does not masquerade as a product effect. No such human baseline has been collected.
5. Keep one independently reviewed held-out set untouched until the implementation is frozen. A claim such as “X% faster” or “Y% more useful findings” needs that set, an explicit comparator, denominators, uncertainty, and disclosure of failures. Current synthetic and controlled pilot numbers do not meet this gate.

The seven-case CloudPix/Tcs-day controlled packet is a useful workflow pilot. It is small, includes repeated dependency fault types, and has incomplete independent grading; it cannot serve as the representative held-out set. The [local-source measurement](LOCAL_SOURCES_REVIEW.md) covers two health states and measures adapter reliability, not investigation accuracy. Published package performance and manual investigation time remain unmeasured.
