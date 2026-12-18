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
