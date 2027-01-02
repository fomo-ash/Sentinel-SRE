# Incident-tool comparison baseline

This baseline was recorded on 2026-12-20. It separates vendor-described capabilities from measurements made with Sentinel. Vendor pages may change; recheck the linked page and date before publishing a feature claim. No matched run of incident.io, Resolve AI, or PagerDuty AIOps has been recorded. Consequently, Sentinel has **no measured speed, quality, or cost advantage** over these products.

| Tool | Vendor-described investigation capability | Scope to preserve in a comparison |
| --- | --- | --- |
| [incident.io Investigations](https://incident.io/investigations) | Investigations use incident context and connected telemetry to surface evidence-backed hypotheses and next steps. [AI SRE overview](https://incident.io/solution/ai-sre). | Record connector access, investigation trigger, and time to a complete usable output. |
| [Resolve AI](https://resolve.ai/product/incidents) | AI SRE explores incident hypotheses using connected telemetry and code context. [Product overview](https://resolve.ai/product/ai-sre). | Record which data sources and actions are enabled. Keep read-only investigation separate from remediation. |
| [PagerDuty AIOps](https://docs.pagerduty.com/ai-automation/aiops/pagerduty-aiops-quickstart-guide) | Alert grouping and related incident context support triage. [AIOps features](https://docs.pagerduty.com/feature-tutorials/aiops). | Measure its alert-triage workflow as configured; do not assume it emits the same kind of causal report. |
| Sentinel | Local simulated graph and optional read-only live observation with cited plausible hypotheses, reasoning, missing evidence, and next checks. [Adapter guide](OBSERVABILITY_ADAPTER.md). | Record the exact mode and whether the timer includes evidence collection and model calls. |

These are capability descriptions, **not rankings**. Vendor-published time savings use different cases, clocks, environments, and review rules and cannot be placed beside Sentinel numbers as a head-to-head result.

## Numeric measures

| Measure | Definition | Current cross-tool result |
| --- | --- | --- |
| Complete-report latency | Wall time from the same frozen incident handoff to a usable output, including connector retrieval and provider wait. Report p50 and nearest-rank p95 over successful runs, plus failures. | Unmeasured: no competitor runs. |
| Paired latency difference | For cases where both Sentinel and a comparator succeed, comparator milliseconds minus Sentinel milliseconds; report median difference and paired case count. | Unmeasured: zero pairs. |
| Useful next check | Blinded reviewer marks a concrete read-only check useful on a confirmed-outcome case. Report count and confirmed-review denominator. | Unmeasured across tools. |
| Unsupported cause | Blinded reviewer finds a proposed cause unsupported by current evidence on a confirmed-outcome case. Report count and confirmed-review denominator. | Unmeasured across tools. |
| Reliability | Successful, failed, and missing runs out of all frozen cases. Missing access or a product that cannot ingest the evidence remains missing; never score it as a competitor failure or Sentinel win. | Unmeasured across tools. |
| Operator time to useful check | Human time from opening a case to a reviewer-accepted check in a randomized, balanced study. | No study conducted. |
| Application latency or payment success | Production request p95, checkout success, and revenue recovery require observed application telemetry and a separate intervention study. | Sentinel's read-only investigation has no measured effect. |

The existing [Phase 5 synthetic benchmark](BENCHMARK.md#existing-held-out-synthetic-result) measured a Sentinel deterministic median total latency of **10.261 ms** over three held-out cases; its model route was **10,157.243 ms** and missed the one supported cause. The [controlled pilot](BENCHMARK.md#controlled-cloudpixtcs-day-pilot) measured **3,533.83 ms** median model-suggestion latency over seven calls, excluding diagnostic reads and graph time. These clocks and case sets differ and neither supplies a competitor baseline. The private CloudPix/Tcs-day packet remains outside the repository.

## Reproducible collection protocol

1. Freeze case evidence and outcomes before product configuration or tuning. Include several applications and mechanisms, healthy and ambiguous cases, missing telemetry, and source failures. Assign development or heldout role. Hash each evidence file. Keep private app data outside the repository.
2. Give every product equivalent permitted evidence and the same incident handoff. Record product version, plan, connected sources, prompts, model, region, hardware, start and stop events, run date, and operator interventions. If exact input parity is impossible, disclose the difference and withhold a speed ranking for that case.
3. Save raw output for each run. Stop the complete-report timer only when output is usable. Record a failure if the run terminates without one. Preserve missing runs as missing.
4. Ask a reviewer who did not see tool names to confirm the outcome and grade cause support and next-check usefulness from the raw outputs. Mark disputed or uncertain outcomes; exclude them from cause/check quality counts while retaining their coverage and latency.
5. Report development and held-out results separately. Claim improvement only on a frozen, independently reviewed held-out set with paired cases, denominators, failures, uncertainty, and disclosed setup. Run a separate human study before claiming operator time saved.

`python/evaluation/compare_incident_tools.py` validates a local packet and emits JSON counts, p50/p95 latency, paired differences, and input digests. From `python/`:

```powershell
python evaluation/compare_incident_tools.py C:\path\to\private-case-packet
```

For a **development-only ingestion trial**, the existing private CloudPix/Tcs-day frozen reports can be converted locally with `python evaluation/prepare_competitor_pilot.py <frozen-report-directory> <new-packet-directory>`. The exporter verifies the report hashes and includes only `incident` and `evidence`; it excludes labels, Sentinel's prior hypotheses, severity assessment, and diagnosis. On 2026-12-21, the local seven-case packet was created at `%TEMP%\sentinel-competitor-pilot-v1-2026-12-21`; its `cases.jsonl` SHA-256 is `07691a6f82c81bec9bb35e122c4a0f92614ef847089dbef7fcbb56f2e8841bb5`. All seven are development cases, with **zero runs for every tool**. These post-collection snapshots cannot reproduce the original connector retrieval time. Any replay from them must report analysis-only timing separately and must not populate complete-report latency as though sources were recollected.

Packet layout:

```text
private-case-packet/
  cases.jsonl
  runs.jsonl                 # optional until runs exist
  reviews.jsonl              # optional until review exists
  cases/<case_id>.json
  outputs/<tool>/<case_id>.json
```

Each `cases.jsonl` row has exactly `case_id`, `app`, `role` (`development` or `heldout`), and `evidence_sha256`. IDs are lowercase letters/digits with optional internal hyphens. `app` is the application being investigated. Every case needs a matching `cases/<case_id>.json` whose byte SHA-256 equals the manifest value.

Each `runs.jsonl` row has exactly `case_id`, `tool` (`sentinel`, `incident_io`, `resolve_ai`, or `pagerduty_aiops`), `evidence_sha256`, `output_sha256`, `elapsed_ms`, `status` (`success` or `failure`), `cause_present`, and `next_check_present`. The tool output file must match its hash. One case/tool pair has one run. A failed run sets both presence flags to false. The elapsed clock is still recorded for failures, but success percentiles use successful runs only; failure counts remain visible.

Each `reviews.jsonl` row has exactly `case_id`, `tool`, `reviewer_id`, `label_verdict` (`confirmed`, `disputed`, `uncertain`), `cause_grade` (`supported`, `plausible`, `unsupported`, `uncertain`, `not_applicable`), `check_grade` (`useful`, `not_useful`, `uncertain`, `not_applicable`), and a nonempty `reason`. `not_applicable` must match an absent cause or check. A case's outcome verdict must agree across its reviewed tools. The scorer counts quality only for confirmed verdicts. Preserve the output files and reviewer packet for audit; hashes alone do not prove that products received equivalent evidence or that grading was independent.
