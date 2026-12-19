# Local-source adapter measurement

Measured 2026-12-19 on one Windows workstation, against Tcs-day's FastAPI app on loopback. The app was launched in separate processes with its OpenAI key empty and continuous training disabled. The loaded state used the existing local forecast artifact; the missing state used an empty temporary artifact directory. Each server was stopped after its run. No Tcs-day project file was edited.

The check used `sentinel inspect` once per state from the CLI, then ten in-process read-only investigations per state using the same adapter and graph. The repeated runs are reliability and local latency samples for **two states**, not 20 independent incidents.

| State | Expected health | Correct / runs | Diagnostic failures | Median diagnostic read time | Maximum diagnostic read time | Median full graph time |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Model loaded; `/health` = `ok` | healthy | 10/10 | 0 | 6.27 ms | 15.47 ms | 69.02 ms |
| Empty artifact directory; `/health` = `no_model` | unhealthy | 10/10 | 0 | 5.45 ms | 28.55 ms | 60.79 ms |

Both CLI smoke reports cited `local:health/availability`, had zero diagnostic failures, and stated that metrics and logs were not configured. Both kept formal diagnosis `inconclusive` and severity `unknown`. One separate, opt-in cloud-model run on the missing state returned one suggestion, no provider failure, and the same formal diagnosis and severity. That single suggestion is not a model quality measurement.

## What changed versus exported snapshots

The existing `sentinel analyze` path required `health.json`, `metrics.json`, and `logs.json` for each Tcs-day state. The new `sentinel inspect` path used one reusable config and a direct live GET to `/health`; it required no Prometheus, Loki, Docker, or Tcs-day source edits. The previously exported two Tcs-day snapshots both had five evidence items, including manually captured application logs and a plan-route check. The health-only live inspections had one evidence item each. The new path reduces manual export work and reads current health, but **does not improve diagnosis accuracy or evidence breadth** without additional metric and log sources. These different inputs make a latency comparison with `sentinel analyze` misleading.

The experiment shows that local health states map as configured and that failures remain visible in the graph. It does not estimate performance across other projects, changing workloads, or production incidents. The independent multi-project case review remains a separate quality gate. [Setup and source contract](LOCAL_SOURCES.md)
