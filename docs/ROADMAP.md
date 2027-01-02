# Sentinel implementation roadmap

Each phase is a separate reviewable change. Phases 0–7 passed their local or synthetic acceptance checks, including a recorded human-approved Phase 7 lost-response recovery trace. Later phases added read-only project adapters, evidence quality, optional live suggestions, review, benchmarking, and inspectable hypothesis reasoning; these do not establish general diagnosis accuracy. See the [phase index](PHASE_INDEX.md) for a current phase-by-phase map and open gates, [STATUS.md](STATUS.md) for the detailed checklist, and [BENCHMARK.md](BENCHMARK.md) for measured results and claim limits.

## Phase 21 — Incident-tool comparison baseline

- **Implemented:** a dated, linked capability baseline for incident.io Investigations, Resolve AI, and PagerDuty AIOps; a frozen-case packet format; and a scorer that validates evidence/output digests, paired run identity, timing, failures, and reviewer verdicts. [Protocol](COMPETITOR_BASELINE.md).
- **Measured:** no competitor runs or operator study yet. Existing Sentinel-only synthetic and pilot timings retain their original scopes. The live hypothesis evaluator now preserves frozen severity-assessment context when replaying model suggestions.
- **Next gate:** obtain equivalent evidence access, freeze a varied held-out set, collect product runs and blinded independent review, then report paired latency and quality with denominators. No cross-product improvement claim before that gate.
- **Private preparation:** the frozen CloudPix/Tcs-day pilot can be exported into a label-free seven-case development packet for ingestion checks. Its post-collection observations do not provide complete-report timing, so no latency comparison is inferred from the existing model-only pilot timings.

## Phase 0 — Foundation (complete)

- **Learn:** typed `StateGraph` state, partial node updates, `START`/`END`, and process-local checkpoints. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api), [persistence](https://docs.langchain.com/oss/python/langgraph/persistence).
- **Tasks:** validate `IncidentReport`; compile the graph with `InMemorySaver`; keep the Go `/health` service local.
- **Tests / done:** invalid inputs fail; graph output and checkpoint are inspectable; Go health handler responds.
- **Dependencies:** LangGraph for orchestration; Go standard library for HTTP. **Out of scope:** durable storage and incident investigation.

## Phase 1 — Deterministic classification baseline (complete)

- **Learn:** node ownership and state updates. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api).
- **Tasks:** `nodes/classify.py` extracts recognizable symptoms and assigns `sev1` only for explicit widespread outage, `sev2` for stated degradation, `sev3` for stated isolated impact, and `unknown` when impact is absent or ambiguous. Widespread impact takes priority over degraded or isolated impact. Ignore obvious negated phrases; treat unresolved conflicting statements conservatively. Return only `severity` and `symptoms`.
- **Tests / done:** fixed cases cover widespread, degraded, isolated, database, networking, unknown impact, negation, and conflicting statements. The graph preserves original incident facts.
- **Evaluation fixture:** `python/evaluation/incidents_v1.jsonl` provides 24 fixed, labeled synthetic reports. Keep labels hidden from classifier inputs and record baseline metrics before comparing models.
- **Recorded baseline:** `python/evaluation/BASELINE_REVIEW.md` freezes the v1 labels and documents 19/24 severity accuracy, 100% symptom precision, 75% symptom recall, and nine cases with any mismatch.
- **Dependencies:** Python standard library regex only. **Out of scope:** LLM inference and a production severity policy.
- **Limitations:** keyword matching misses paraphrases and unseen patterns; local negation handling cannot reliably resolve complex grammar, contradictory reports, or temporal changes. `unknown` is preferable to invented certainty. This classifier is not production grade.

## Phase 2 — LLM classification (implemented; opt-in)

- **Learn:** model injection and validated structured output. [LangChain structured output](https://docs.langchain.com/oss/python/langchain/structured-output).
- **Tasks:** create a classifier output schema distinct from `InvestigationState`: severity recommendation, symptoms, affected components, reported impact, uncertainty or missing information, and source references where available. Use a provider-neutral model interface. Apply severity policy in a separate deterministic step. Do not invent affected-user counts or metrics.
- **Implemented boundary:** `classifySchema` is separate from graph state; `interpret_incident` accepts an injected model, validates its output, and makes one repair attempt for invalid structured output. Graph state records classification source, failure reason, model interpretation, and final policy severity separately. The model node retries transient failures at most three times with backoff, then records a deterministic baseline fallback. `severity_policy.py` maps baseline impact or exact report spans to final severity. An optional OpenAI adapter supplies a grounded system prompt and structured response through LangChain. The graph uses explicit model routing, with the baseline as default. Live GPT-6 Luna comparisons on frozen v1 and a separate challenge set are recorded in [PHASE2_REVIEW.md](../python/evaluation/PHASE2_REVIEW.md); the challenge result does not support a generalization claim.
- **Implementation order:** (1) define a grounded model prompt and one provider adapter; (2) validate the structured response; (3) enforce impact-to-severity policy separately; (4) add bounded failure handling; (5) wire the optional model path into LangGraph; (6) evaluate it against the frozen dataset before enabling it by default.
- **Invalid structured output:** retry once with the original incident description, schema requirements, and validation error. Require impact claims to be traceable to the description. If the retry is invalid, use the deterministic baseline and record `classification_source = "baseline_fallback"` plus the failure reason.
- **Transient provider failure:** use a separate bounded retry with backoff for timeouts, rate limits, or temporary unavailability; then use the baseline. Never loop indefinitely. When fallback impact is ambiguous, retain `unknown` and require human review rather than inventing a severity.
- **Tests / done:** fake-model tests cover valid output, malformed output, unsupported impact claims, one repair retry, exhausted retry, timeout, unavailable provider, fallback source/reason, and `unknown` handling. Record output-validity rate, fallback rate, and latency. Classification never authorizes remediation.
- **Dependencies:** LangChain model integration and one chosen provider package only when implemented. **Out of scope:** mandatory API keys, autonomous remediation, or replacing policy with model judgment.

## Phase 3 — Historical incidents and semantic retrieval (complete on synthetic fixtures)

- **History corpus and opt-in retrieval:** `python/history/incidents_v1.jsonl` contains 101 fictional incidents with causes, resolutions, impact, and explicit synthetic provenance. `python/retrieval/history.py` validates and loads the corpus; `embeddings.py` encodes service, summary, symptoms, and impact with incoming queries; `retriever.py` ranks top-k matches by cosine score, returning full records with provenance. The graph uses an injected retriever only for `retrieval_mode = "history"`, checkpoints matches, and labels them as past context for optional model classification. Retrieval errors clear matches and allow classification to continue. The corpus is separate from frozen evaluation data. A local-model run on 21 fixed synthetic queries recorded 20/21 Recall@1 and MRR@1 of 0.9524, with one payment-versus-authentication miss; see [PHASE3_REVIEW.md](../python/evaluation/PHASE3_REVIEW.md).
- **Learn:** embeddings, similarity ranking, and provenance. [Sentence Transformers semantic search](https://sbert.net/examples/sentence_transformer/applications/semantic-search/README.html).
- **Tasks:** add a small synthetic history with descriptions, symptoms, confirmed causes, resolutions, and impact. Embed history and incoming descriptions with a local sentence-transformer model. Retrieve top-k matches with scores using an in-memory index; add FAISS only if justified. Pass relevant history to the LLM classifier or investigation planner, labeled as historical context rather than current evidence.
- **Tests / done:** fixed queries have expected relevant IDs; report Recall@k and ranking quality. Similarity never directly sets severity or proves a cause.
- **Dependencies:** `sentence-transformers` when implemented; in-memory search first. **Out of scope:** PostgreSQL, pgvector, and assumptions of causal proof.

## Phase 4 — Planning and diagnostic loop (complete on synthetic fixtures)

- **Diagnostic loop reviewed on local fixtures:** the loopback Go service exposes fixed synthetic health, metrics, and log reads. The opt-in Python graph uses an injected local client to plan health, metrics, then logs; it checkpoints current evidence, attempts, latency, failures, and a stop reason. It retries only transient read failures once, with at most three rounds and six actual client attempts. The default graph remains classification only. Fake-client transitions and local CLI runs across all five fixtures plus failure cases passed the [Phase 4 acceptance review](../python/evaluation/PHASE4_REVIEW.md). The recorded latencies are single smoke-run measurements, not performance estimates.
- **Detailed implementation plan:** [PHASE4_5_PLAN.md](PHASE4_5_PLAN.md) defines the local Go contracts, Python files, graph loop, budgets, failure rules, and verification gate.
- **Learn:** conditional edges, bounded cycles, tool isolation, retries, and failure routes. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api).
- **Tasks:** plan diagnostic reads, query simulated logs/metrics/health via fake clients first, evaluate evidence, and route to another round or diagnosis. Set a maximum round count and tool-call budget.
- **Tests / done:** test both routes, exhausted budget, missing data, tool timeout, and retry limit. Record calls, latency, and failures.
- **Dependencies:** Go mock endpoints and an HTTP client when integrated. **Out of scope:** multi-agent orchestration and production infrastructure access.

## Phase 5 — Diagnosis and evaluation (complete on synthetic fixtures; model opt-in)

- **Implemented boundary and result:** `schemas.py` validates a strict structured result and current-incident citations. Every opt-in simulated investigation ends at deterministic diagnosis by default; `diagnosis_mode = "llm"` selects the injected provider adapter. `nodes/diagnose.py` validates model claims against the same narrow database login rejection policy, makes at most one grounded repair, bounds transient retries, and safely returns `inconclusive` on failure. Diagnosis never changes severity. The default classification-only route leaves diagnosis empty. The three-arm live synthetic comparison on separate development and held-out sets is in [PHASE5_REVIEW.md](../python/evaluation/PHASE5_REVIEW.md): all arms missed the alternate supported authentication case, so model diagnosis remains opt-in and no improvement is claimed.
- **Detailed implementation plan:** [PHASE4_5_PLAN.md](PHASE4_5_PLAN.md) defines the diagnosis contract, grounded citation rules, three-arm comparison, datasets, and verification gate.
- **Learn:** evidence-grounded conclusions and comparative evaluation. [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api).
- **Tasks:** produce diagnosis with current-incident evidence references and unresolved questions. Extend the existing fixed synthetic evaluation set with separate held-out cases. Compare deterministic baseline, LLM without retrieval, and LLM with retrieval separately.
- **Tests / done:** graph and fake-model tests cover citation rules, abstention, repair, retries, fallback, and unchanged severity. The evaluator records severity accuracy, symptom precision/recall, diagnosis status and supported recall, abstention, citation validity, tool and model calls, reported tokens, latency, and failure rates. Fixed-query retrieval ranking is measured separately in Phase 3. History usefulness in the Phase 5 cases is unmeasured because no independent blinded reviewer was available.
- **Dependencies:** pytest and existing components. **Out of scope:** treating retrieved cases as current evidence.

## Phase 6 — Human approval and simulated remediation

- **Local synthetic acceptance complete.** All eight tasks are complete. The acceptance review records scripted loopback rejection, automated failure checks, and an interactive `diag-db-auth` approval with a matching receipt and fresh verification. [Phase 6 plan](PHASE6_PLAN.md) [Acceptance review](../python/evaluation/PHASE6_REVIEW.md)
- **Learn:** checkpoint-backed interrupts, `Command(resume=...)`, and idempotent effects. [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts).
- **Tasks:** complete the eight tasks in the detailed plan. Start with one evidence-bound synthetic action, interrupt before execution, validate an explicit decision tied to the exact proposal, record approval in the graph checkpoint, apply at most one local effect, read incident health again, and produce a truthful report for every terminal route.
- **Tests / done:** no action before approval or after rejection; resume uses the same thread; retries cannot duplicate an action; failed verification is reported.
- **Dependencies:** existing LangGraph checkpointer and Go mock endpoints. **Out of scope:** real infrastructure remediation.

## Phase 7 — Durability, MCP, and release controls

- **Implementation plan** [PHASE7_PLAN.md](PHASE7_PLAN.md) covers Phase 6 closeout, checkpoints, mock action recovery, access control, telemetry and retention, read-only MCP, and release verification.
- **Local SQLite checkpoint review** The opt-in CLI can start an approval-only investigation, inspect its checkpoint, and resume the same proposal after restart. Tests cover competing decisions and invalid storage or workflow versions.
- **Mock action restart recovery** The opt-in Go ledger and Python workflow recover the original receipt and confirm fresh health across independent and combined process restarts.
- **Local authorization** The durable CLI scopes state and decisions to the current OS account. The mock service requires a workflow credential for receipt and mutation routes. Start a durable execution review explicitly against a durable mock ledger. [Local setup](../README.md#configure-local-workflow-authorization)
- **Telemetry and retention** Local JSONL audit and Go events correlate the workflow with ledger results. Account-owned checkpoint cleanup previews eligible completed threads and preserves pending or unresolved work. [Operator guide](../README.md#audit-and-retain-local-reviews)
- **Read-only MCP** Local stdio exposes health, metrics, and logs. The opt-in adapter runs the same bounded investigation as direct HTTP. [MCP setup](../README.md#use-read-only-mcp-diagnostics)
- **Learn:** persistent checkpoints, recovery, and MCP tool boundaries. [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence), [MCP architecture](https://modelcontextprotocol.io/docs/learn/architecture).
- **Tasks:** replace process-local checkpoints after workflow behavior is stable; add correlation IDs, telemetry, access control, retention rules, and restart/resume tests. Expose diagnostics through an MCP server/client after direct tool contracts work.
- **Tests / done:** interrupted runs survive restart; authorization and recovery tests pass; MCP contract and end-to-end simulated incident tests pass.
- **Dependencies:** persistent checkpoint backend and MCP SDK only when required. Add PostgreSQL with pgvector only if retrieval evaluation justifies persistent vector storage. **Out of scope:** unreviewed production deployment.

## Public alpha packaging

An opt-in live model suggestion path now lets `sentinel observe` add cited, read-only hypotheses using an operator-supplied cloud key. The default install and command need no key. The model cannot set severity, confirm a cause, or authorize remediation. Broader causal support still needs independent labels and real-project evaluation.

The demo text report includes observations, source references, timestamps, and a decision explanation so users can inspect both evidence and diagnosis-policy coverage.

The first next-phase slice adds a read-only snapshot directory adapter and `sentinel analyze` for exported project data. The existing graph and narrow severity/diagnosis policies apply. Metric calculations, freshness checks, service objectives, broader diagnosis rules, and live adapters remain planned in [NEXT_DIAGNOSTICS_PLAN.md](NEXT_DIAGNOSTICS_PLAN.md). [Snapshot format](PROJECT_SNAPSHOT_ADAPTER.md)

A direct `sentinel probe` command now measures one explicitly supplied API GET response and reports status and elapsed time. It never infers a cause or severity from that one request. [Probe guide](PROJECT_SNAPSHOT_ADAPTER.md)

The next read-only integration adds `sentinel observe` with operator-configured Prometheus and Loki queries. It maps one health vector, request counts, p95 latency, and bounded logs into the existing diagnostic graph, calculating the error ratio from compatible counts and labeling the p95 as source-calculated. The adapter does not broaden the current severity or cause policies. [Setup and limits](OBSERVABILITY_ADAPTER.md)

The evidence-quality phase records source sample and configured window times for live metrics, rejects stale or misaligned samples, withholds ratio and p95 when traffic is below a configurable minimum, and reports explicit quality notes for missing measurements. The mock and snapshot contracts keep their previous optional fields. [Calculation and quality rules](OBSERVABILITY_ADAPTER.md)

The combined severity and live-diagnosis phase adds optional, service-specific impact thresholds and bounded plausible-cause rules to `sentinel observe`. Measured severity is checkpointed after diagnostics and records thresholds, triggers, and cited metrics. Missing or conflicting impact remains `unknown`. Dependency timeouts and CPU saturation remain plausible hypotheses with read-only next checks; they do not become supported root-cause or action claims. [Configuration and policy](OBSERVABILITY_ADAPTER.md)

The route analysis phase adds optional grouped Prometheus instant and range queries. It ranks bounded, allowlisted route templates by failed request count and records per-route error ratio, p95, and sampled threshold crossings. Low-volume and incomplete trends remain explicit; route query failures do not erase service metrics. The route result does not set severity or a causal diagnosis. [Route guide](ROUTE_ANALYSIS.md)

The evidence reliability phase adds opt-in strict range-selector checks for configured service and route PromQL. It rejects mismatched or unsupported range forms before a network read. Route quality notes now distinguish missing, stale, misaligned, low-volume, incomplete, and same-timestamp conflicting data; one bad route does not remove valid routes or service metrics. This is a conservative syntax check, not full PromQL equivalence proof. A non-demo integration review still requires an instrumented project and its operator-owned endpoint configuration. [Adapter guide](OBSERVABILITY_ADAPTER.md)

Ship an MIT-licensed `sentinel-sre` alpha with a bundled local mock service, installed command line tools, scenario discovery, environment checks, and an isolated demo. Verify the built wheel outside the checkout and validate platform builds before publication. Broader scenario authoring, production telemetry connectors, and shared operator workflows are future work. [Release steps](ALPHA_RELEASE.md)

Before the public package and skill links are shared, require the release commit to pass Ruff, Python and Go tests, native builds, and installed-wheel smoke checks on every supported CI platform. Validate the skill archive and one exported-report interpretation against the released CLI. Publish the package before advertising a package-name install command. [Release steps](ALPHA_RELEASE.md)

The Imagica/CloudPix Docker pilot exposed Prometheus millisecond timestamp rounding; the live adapter now floors query time to that precision and has regression coverage. The local pilot uses isolated containers and read-only Sentinel analysis.

The live adapter now accepts optional named dependency health queries and emits separate cited checks with source sample times. A failed dependency query does not erase primary health evidence. Model suggestions record matching healthy checks as contradictions and collapse repeated mentions of one configured dependency. Broader semantic deduplication, causal proof, and representative evaluation remain open.

A generic offline evaluator now compares optional model suggestions on frozen live reports with separate component labels, abstention, failure, and latency output. It does not measure semantic cause correctness or establish generalization. Independently reviewed, representative cases remain required. [Evaluation guide](LIVE_EVALUATION.md)

A blinded human review packet and strict review aggregator now record label agreement, cause support, and read-only check usefulness for baseline and model suggestions. Reviewer identity and independence remain an external process, and no representative held-out set has been reviewed yet. [Review workflow](LIVE_EVALUATION.md#human-review-and-aggregate-counts)

A local-source adapter now runs the read-only graph from a configured loopback health JSON endpoint, optional numeric JSON metrics, and optional bounded JSONL logs. It records missing optional sources as quality notes and isolates configured read failures. Opt-in model suggestions can follow deterministic diagnosis without requiring a measured-impact policy. This permits health-only local projects such as Tcs-day to be inspected without Prometheus or Loki; it does not broaden severity, causal proof, or action authority. [Local-source guide](LOCAL_SOURCES.md)

The Tcs-day local smoke and repeated-run measurements are recorded in [LOCAL_SOURCES_REVIEW.md](LOCAL_SOURCES_REVIEW.md). They establish correct configured health mapping in two controlled states, not improved diagnosis quality.

The benchmark phase adds a strict paired summary of the frozen Phase 5 results and a claim gate for representative, independently reviewed incidents. The existing held-out synthetic set shows no diagnosis gain from the model and materially longer latency. The next data collection needs reviewed real cases and a timed human comparison before claiming investigation-time savings. [Benchmark protocol and current numbers](BENCHMARK.md)

The live hypothesis reasoning increment records an explicit reason, contradicting evidence, and missing evidence for each candidate. A dependency timeout must overlap elevated errors in the metric window; high CPU must share the high-latency window. Optional model suggestions become plausible only when a cited named-component signal overlaps a metric that crossed the configured impact threshold and the cause names that component. Other candidates remain visible as insufficient evidence with a read-only next check. This is an evidence-quality gate, not causal validation or a calibrated confidence score. A source-distributed [Sentinel investigation skill](../skills/sentinel-investigate/SKILL.md) guides read-only CLI or report use; it does not supply application access.

The skill accepts both live hypothesis assessments and the diagnosis-only synthetic demo report. It must report only fields present in the exported JSON and label any next check it suggests when the report has no linked check.

Distribute the skill first as a workspace ZIP, then submit a separate skills-only plugin ZIP for public review. The portable plugin manifest supplies listing metadata and an icon; neither archive bundles the CLI or changes Sentinel's read-only/action boundary. PyPI publication remains a later package release step. [Skill release guide](SKILL_RELEASE.md)
