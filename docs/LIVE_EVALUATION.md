# Evaluate optional live suggestions on frozen reports

Use `python/evaluation/evaluate_live_hypotheses.py` to compare model suggestions on the same exported `sentinel observe --format json` evidence. This is an offline read of report files; it makes model calls only when you run the evaluator. Review and redact logs before sending a report to a provider.

Put one report per case in a private directory, named `<case_id>.json`. Add `labels.jsonl` beside them. Each line must have exactly these fields:

```json
{"case_id":"redis-fault","expected_components":["redis"],"label_reason":"A reviewed local fault injection stopped only the isolated Redis dependency."}
```

Use an empty `expected_components` list for a healthy or ambiguous case where the model should abstain. Keep labels independently reviewed when evaluating real incidents. The evaluator loads labels before model calls but sends only incident, current evidence, and quality notes to the model. It rejects malformed or failed reports, duplicate IDs, unsafe case paths, and files larger than 256 KB.

From `python/`, with your own `OPENAI_API_KEY` and `SENTINEL_OPENAI_MODEL` set in the process environment, run:

```powershell
python evaluation/evaluate_live_hypotheses.py C:\path\to\private-cases
```

Each JSON output line reports the expected components, which expected names appeared in new model suggestions, other known component names that appeared, abstention, model failure, and call latency. The deterministic suggestion count comes from the frozen report; the evaluator does not rerun diagnostic reads or the full graph. It uses bounded lexical name matching, so a mention is not proof that the proposed mechanism is correct. Unknown component hallucinations, semantic paraphrases, token usage, and cost need separate review. Do not treat a small or project-authored case set as a production accuracy estimate. The model remains opt-in and cannot authorize remediation.

## Human review and aggregate counts

The evaluator now includes bounded `candidates` with stable IDs, cited evidence IDs, cause text, and a proposed read-only check. Keep the raw results private because they contain labels and the baseline/model source. Generate a separate packet for a reviewer who has not seen those results:

```powershell
python evaluation/evaluate_live_hypotheses.py C:\path\to\private-cases > C:\path\to\private-cases\results.jsonl
python evaluation/review_live_hypotheses.py C:\path\to\private-cases C:\path\to\private-cases\results.jsonl --packet > C:\path\to\review-packet.jsonl
python evaluation/review_live_hypotheses.py C:\path\to\private-cases C:\path\to\private-cases\results.jsonl --template > C:\path\to\reviews.jsonl
```

The packet contains the incident, evidence, quality notes, and candidates ordered by opaque ID. It omits the expected label, label reason, and candidate source. The template contains matching candidate IDs and blank fields to fill; it intentionally fails scoring until the reviewer completes it. Give the reviewer the packet, template, and independent incident outcome records, but not `labels.jsonl` or `results.jsonl`. The reviewer should verify the label against the outcome record before judging each candidate. Incident summaries may themselves disclose a suspected cause, so this blinds the answer file and candidate source, not every clue. Reviewer independence is a process requirement; the tool records a reviewer ID but cannot verify identity or expertise.

Write one `reviews.jsonl` row per case, copying every `candidate_id` from the packet. For example:

```json
{"case_id":"redis-fault","reviewer_id":"engineer-2","label_verdict":"confirmed","reason":"The isolated Redis container was stopped and readiness failed.","judgments":[{"candidate_id":"copy-id-from-packet","cause_grade":"plausible","check_grade":"useful","reason":"The evidence shows Redis unavailable; checking recovery would distinguish a transient failure."}]}
```

`label_verdict` is `confirmed`, `disputed`, or `uncertain`. Grade the cause as `supported`, `plausible`, `unsupported`, or `uncertain`; grade the next check as `useful`, `not_useful`, or `uncertain` (`not_applicable` only when no check exists). A `supported` grade requires the evidence to establish the proposed mechanism, not just name a failed component. Every grade needs a reason. Cases with disputed or uncertain labels may leave `judgments` empty; they remain visible in the summary but are excluded from candidate quality counts. Missing cases, duplicate IDs, or incomplete confirmed judgments fail validation.

```powershell
python evaluation/review_live_hypotheses.py C:\path\to\private-cases C:\path\to\private-cases\results.jsonl --reviews C:\path\to\reviews.jsonl
```

The aggregate reports reviewed case count, label verdicts, model failures and abstentions, and cause/check grade counts by baseline versus model. It does not calculate causal accuracy from lexical matches. Freeze a separate held-out set before changing prompts or rules; use it once for a final comparison. Review and redact report logs before any optional provider call or sharing the packet.
