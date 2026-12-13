# Design decisions, limitations and roadmap

## Design decisions

- **Deterministic guardrails beat prompt-only safety.** The LLM gate is useful for intent but fallible, so the AST policy and the database itself are the real enforcement.
- **Defence lives at the tool boundary too.** The MCP server re-validates, so a different client could not bypass the agent.
- **Empty is not just `0 rows`.** Aggregates return a row containing `0` or `NULL`.
- **Repair is evidence-driven.** The model is shown the *actual* column values instead of being asked to guess a better spelling.
- **Allowed to say "nothing matches".** Without that, a repair loop turns correct empty answers into wrong ones.
- **Row cap is flagged, not silent.** When the cap cuts a result, `truncated=True` is shown to the user and to the insight writer.
- **Local retrieval, no embedding service.** Reproducible, offline, and fast. Swapping in dense embeddings only touches `rag/retriever.py`.
- **Provider-aware structured output.** Recent Claude models do not support forced tool calling, so Anthropic uses native JSON-schema outputs (`json_schema`); OpenAI uses its default.

## Limitations (read before you rely on it)

- **A query can run, return rows, and still answer the wrong question.** Self-healing only reacts to errors and empty results. A second verification step (below) would address this.
- **Small-group aggregates can still identify people.** Aggregates over one-person groups can leak. Column-level PII blocking does not cover re-identification; add minimum group sizes for real data.
- **sqlglot is stricter than DuckDB in places** (e.g. a one-argument `strftime` is rejected at parse time). Such rejections are fed to the repair step like any other error, but a valid, exotic query may need rewording.
- **Retrieval uses character n-gram TF-IDF, not semantic embeddings.** It handles typos and plurals, not synonyms ("revenue" vs "income").
- **Prompt injection through data is mitigated, not eliminated.** Distinct values are sanitised and wrapped in delimiters, and all prompts label them as data.
- **Evals use a synthetic dataset I generated.** They test the healing mechanism, not general text-to-SQL ability; BIRD/Spider are not integrated.
- **Live LLM behaviour is the part the offline tests cannot check.** Run the evals with your model.

## Roadmap

- Result-sanity verification (second model or invariant checks) to catch silent wrong answers
- BIRD adapter for external benchmarking (SQLite → DuckDB)
- Dense embeddings (and a reranker) in the retriever
- Minimum group size / k-anonymity policy for aggregates
- LangSmith / OpenTelemetry tracing of the graph
- Human-approval checkpoint (`interrupt_before`) for expensive queries
- Postgres backend for the MCP server

