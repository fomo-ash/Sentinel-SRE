# Historical incident retrieval

This optional package ranks a separate synthetic history corpus for context. It does not change current evidence, prove a cause, set severity, or authorize an action. The graph runs it only when `retrieval_mode="history"` and a retriever is injected; a retrieval failure is recorded while classification continues.

| File | Main functions or classes | Responsibility |
| --- | --- | --- |
| `history.py` | `validate_history`, `load_history` | Loads JSONL records, rejects malformed fields, duplicate IDs, and missing synthetic provenance, and preserves stable source order. The package-data copy of `incidents_v1.jsonl` is used by installed wheels. |
| `embeddings.py` | `EmbeddingModel` | Wraps an optional local sentence-transformer behind document/query encoding methods. Loading weights is deferred until explicitly constructed. Output vectors are checked for numeric shape and consistent dimensions. |
| `retriever.py` | `HistoricalIncidentRetriever`, `HistoricalMatch`, `EmbeddingEncoder` | Builds in-memory normalized document vectors, embeds the current query, ranks cosine similarities, and returns top-k past records with score and provenance. Stable IDs break ties. Search text uses known service, summary, symptoms, and impact; past causes/resolutions are returned as labeled context rather than search evidence for the current incident. |
| `__init__.py` | Package marker | Keeps the optional retrieval import separate from the default CLI path. |
| `data/incidents_v1.jsonl` | Packaged history | Fictional resolved incidents bundled in a wheel for opt-in retrieval. The source copy is [`python/history/incidents_v1.jsonl`](../history/incidents_v1.jsonl). |

The [history README](../history/README.md) describes corpus provenance. The [evaluation guide](../evaluation/CODE_GUIDE.md) explains `evaluate_retrieval.py` and its frozen project-authored query labels. `test_history.py`, `test_embeddings.py`, and `test_retriever.py` cover bad input, vector shape, ranking, and failure behavior.
