---
name: sentinel-investigate
description: Investigate an application failure or slowdown from a Sentinel JSON report or authorized read-only Sentinel CLI sources, and explain evidence, competing causes, uncertainty, and next checks.
license: MIT
---

# Investigate with Sentinel

Use this skill when a user reports an application incident, such as failed payments or slow requests, and wants an evidence-based explanation. Sentinel can inspect only sources the user provides or authorizes. The skill itself does not connect to an application, install telemetry, or grant access.

## Install and start

The skill and the `sentinel-sre` Python package are separate installs. An assistant with no CLI access can still interpret a user-supplied `sentinel --format json` report. To collect observations, install the package on the computer where the CLI will run. After the package is published, `python -m pip install sentinel-sre` installs the default read-only commands. `sentinel --version` confirms the CLI is available. The optional `llm` extra and operator-provided model credentials are required only for `--model-hypotheses`.

For Codex, from the Sentinel repository root, copy this entire `sentinel-investigate` folder into `.agents/skills/` in the target project. On Windows PowerShell:

```powershell
New-Item -ItemType Directory -Force .agents\skills | Out-Null
Copy-Item -Recurse -Force .\skills\sentinel-investigate .\.agents\skills\
```

On Linux or macOS:

```sh
mkdir -p .agents/skills
cp -R skills/sentinel-investigate .agents/skills/
```

For a user-wide install, copy the folder into `~/.agents/skills/` instead. Start a new Codex session, then ask, “Use the Sentinel skill to investigate checkout failures.” A skill installed in Codex can use the CLI only if that environment has the package and the configured sources.

For an eligible ChatGPT workspace, make a ZIP containing the `sentinel-investigate` folder. From the Sentinel repository root on PowerShell:

```powershell
Compress-Archive -Path .\skills\sentinel-investigate -DestinationPath .\sentinel-investigate-skill.zip -Force
```

Open **Plugins → Skills → Add → Upload from your computer** and select the ZIP. Once installed, attach a Sentinel JSON report and ask for an incident explanation. ChatGPT web sessions without a local execution tool cannot run a package installed on the user's laptop. Workspace administrators may control skill upload and sharing.

## Select one source path

Use the richest available *authorized* source. Identify the service, the user's reported symptoms, and the observation time before interpreting results. Create a `diag-` incident ID from a short safe label; keep the service name consistent with the source configuration. Keep reported user impact separate from measured technical impact.

1. **Existing JSON report:** Read the exported `sentinel --format json` output. Verify that the incident ID and service match the user's request. Use its evidence IDs, source references, times, quality notes, assessments, and next checks. Do not rerun a live source unless requested.
2. **Single safe URL:** If the installed CLI and an explicitly supplied HTTPS or loopback HTTP GET URL are available, run `sentinel probe --url <url>`. A probe reports only that response's status and elapsed time. It cannot establish an error rate, p95, user impact, or cause. Never test a payment by sending a charge, creating a user, or calling a mutating endpoint.
3. **Local health source:** For a user-owned local-source config, run `sentinel inspect --config <path> --id diag-<name> --service <service> --summary <reported facts> --format json`. Metrics and a local JSONL log file are optional. Missing optional sources are uncertainty, not zero.
4. **Exported snapshots:** For a user-owned snapshot directory, run `sentinel analyze --snapshot-dir <path> --id diag-<name> --service <service> --summary <reported facts> --format json`. This reads exported files rather than the live application.
5. **Prometheus and Loki:** For a user-owned observability config, run `sentinel observe --config <path> --id diag-<name> --service <service> --summary <reported facts> --format json`. Use `--model-hypotheses` only after the user opts in to sending the current evidence to their configured provider. Never place credentials or customer payment details in the incident summary, URL, or report.

If there is no CLI, config, URL, or report, say what is missing. Suggest one small read-only signal that would separate the leading possibilities, such as payment failure counts by provider error category or checkout latency by route. Do not invent measurements.

## Interpret the report

Use the fields that the report actually contains. For a live report with `hypothesis_assessments`, use each candidate's `status`, `reasoning`, `supporting_evidence_ids`, `contradicting_evidence_ids`, `missing_evidence`, and linked `next_check`. For a synthetic demo or other report with only `diagnosis.hypotheses`, use the formal diagnosis `status`, `source`, `summary`, cited supporting IDs, and `unresolved_questions`. Do not invent candidate grades, contradictions, or linked checks that are absent. Locate cited observations in `evidence`; include their values, source and time window when present. Explain how an available next check would distinguish candidates. Treat quality notes, failed reads, low request volume, stale samples, and conflicting health checks as limits on the inference.

`plausible` means the configured evidence gate passed; it does not mean the cause is proven. `insufficient_evidence` is a useful result: state what observation would change it. A formal `inconclusive` diagnosis remains inconclusive even when exploratory candidates are plausible. A model suggestion has the `source` value `model`; do not present it as a confirmed deterministic finding or a calibrated probability. A healthy dependency check can contradict a timeout theory without proving that the dependency was healthy for every user or moment.

For a payment and speed incident, compare at least these possibilities when the evidence supports them: payment-provider errors on checkout routes, application saturation affecting multiple routes, and an unhealthy named dependency. Check whether the proposed component signal falls in the same window as elevated errors or latency. If only a single probe exists, keep all causes unconfirmed.

## Answer format

Keep the response short enough to act on, with these parts:

- **Observed:** reported symptom versus measured status, values, source, and time window.
- **Possible explanations:** use each candidate's available status and cited support, contradiction, or missing evidence. For a diagnosis-only report, state the formal diagnosis and its cited support. Mention alternatives only when there is actual evidence or a clear discriminating check.
- **Next read-only check:** use the linked check when present. Otherwise use an unresolved question to suggest a clearly labeled read-only check, and say what outcomes would favor or weaken the explanation.
- **Uncertainty:** missing telemetry, failed reads, or any reason the formal diagnosis remains inconclusive.

Example with no logs: “The supplied checkout GET returned an error in this one probe. That establishes a failed response at the probe time. It does not identify why payments failed or how many users were affected. Next, compare payment attempt and failure counts by provider error category over the same interval as checkout latency.” Use real report values when available; never copy example values into a user incident.

## Action boundary

The real-project CLI paths above are read-only. Do not run `sentinel demo --remediate` or use the synthetic action workflow for a real application. A real action requires a separate implementation, recorded human approval tied to the exact proposal, and fresh verification. The skill cannot supply that authority.
