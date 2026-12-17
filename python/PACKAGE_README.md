# Sentinel SRE

Sentinel is a local simulator for incident investigation and human-approved recovery. SRE trainees and platform teams can inspect synthetic health, metrics, and logs, review a grounded diagnosis, and rehearse approval and recovery across process restarts.

## Quickstart

```sh
pip install 'sentinel-sre[sqlite]'
sentinel doctor
sentinel scenarios
sentinel demo
```

Published native wheels bundle the Go mock service. Building from source requires Go 1.23 or newer. Python 3.11 or newer is required.

`sentinel demo` starts an isolated loopback mock service, investigates the database-login fixture, and prints the result. Use `--format json` to export structured output. The default demo performs diagnostic reads.

For a human-approved synthetic action, run `sentinel demo --remediate` in an interactive terminal. Review the proposal before typing `approve` or `reject`. The action changes the mock service's simulated health, and a separate read verifies recovery.

Use `sentinel init` to provision account-private state for saved workflows. Existing investigation flags remain available through `sentinel investigate --help` and `python -m sentinel.cli --help`.

## Alpha scope

- Six embedded synthetic fixtures with fixed observations.
- Deterministic diagnosis supports a narrow API database authentication rejection. Other evidence can produce an inconclusive result.
- One allowlisted synthetic remediation for the original database-login fixture.
- Optional model and retrieval integrations require separate extras and configuration. They have small synthetic evaluations with documented misses.
- `sentinel observe` reads configured Prometheus and Loki data. Install `sentinel-sre[llm]`, set your own `OPENAI_API_KEY` and `SENTINEL_OPENAI_MODEL`, and add `--model-hypotheses` for optional cited suggestions and read-only next checks. The default needs no key. Model suggestions do not confirm a root cause or authorize remediation.
- Local OS-account ownership, explicit approval, durable receipts, and read-only MCP diagnostics.

The alpha is intended for local exercises and workflow development. Broader diagnosis validation, shared operators, and production remediation coverage are future work.

[Source and operator guide](https://github.com/fomo-ash/Sentinel-SRE)
