# How it works

Deep dive into each stage of the agent. Overview and diagram: see the [README](../README.md).

## 1. Intent and semantic gate
An LLM classifies the request (structured output: `decision`, `category`, `reason`). Blocked requests stop here and nothing is generated. This layer catches *intent*, e.g. "give me contact details" phrased in a way a pattern match would never see.

## 2. Hybrid schema and glossary RAG
Three kinds of knowledge are indexed: **schema** chunks (DDL generated from the *live* database + curated notes on allowed values and relationships), **glossary** chunks (business formulas), and **golden examples** (question + SQL).

- **BM25** is precise on identifiers such as `churn_date` and acronyms such as `MRR`.
- **Vector side**: TF-IDF over character 3-5-grams, tolerant of plurals and typos. It runs locally, with no embedding API and no model download.
- The two rankings are merged with **Reciprocal Rank Fusion**.
- **Per-kind quotas** (4 schema, 3 glossary, 3 examples): a plain global top-k let glossary terms crowd out the table the query needed. Quotas fixed that; a test checks that **every table required by all 26 eval questions is retrieved** (deterministic, no LLM).

## 3. Static AST guardrail (`sqlglot`)
`validate_sql` is a pure function, so it is easy to test (the suite covers 40+ cases). In order:

1. exactly one statement, and it must be a `SELECT` or set operation
2. **no write/DDL/admin node anywhere in the tree**, not only at the top (a `DELETE` hidden inside a CTE is caught)
3. no file-reading or system functions (`read_csv`, `getenv`, ...), no table functions, no schema-qualified names (`information_schema`)
4. every table exists, and every column resolves (`sqlglot.qualify` against the live schema, which also expands `SELECT *`)
5. **no PII column referenced anywhere**, including through `SELECT *`, CTEs, subqueries, filters and joins, resolved through sqlglot scopes
6. outermost `LIMIT` ≤ `MAX_ROWS` (added or clamped)

Each rejection is classified: **forbidden** (fatal, never retried) vs **repairable** (syntax, catalog, PII) with an error message the repair step can act on.

## 4. Custom MCP server
`sql_analyst/mcp_server/server.py` is a FastMCP server the agent talks to over stdio, as a real MCP client would.

| Tool | Purpose |
|---|---|
| `get_schema` | Tables, columns, types |
| `explain_query` | Validate, bind and plan without running; catches unknown columns and type errors cheaply |
| `inspect_distinct_values` | Top-N values of a column with counts (max 50). Refuses PII columns; values are whitespace-collapsed and truncated before reaching the LLM |
| `execute_readonly_sql` | Validated query with timeout (`cursor.interrupt`) and row cap |

The server **re-validates every query itself**, so its safety does not depend on the client.

## 5. The self-healing loop

State carried through the graph (`sql_analyst/state.py`):

`question · context · candidate_sql · sql · sql_history · attempts · db_error · failure_kind · row_count · retry_count · value_hints · status · answer · trace`

| `failure_kind` | Detected by | Repair strategy |
|---|---|---|
| `validation` | AST guardrail (before touching the DB) | Error text + re-retrieval using the error |
| `db_error` | `explain_query` or `execute_readonly_sql` (incl. timeouts) | Error text (DuckDB lists *Candidate bindings*) + re-retrieval |
| `empty` | `is_effectively_empty` | **Inspect real distinct values** of every text column used in a filter, then rewrite |

Final `status` is one of `answered`, `empty_confirmed`, `empty_unresolved`, `failed`, `blocked`.

### Empty-result detection
Checking `row_count == 0` is not enough. `SELECT COUNT(*) ... WHERE country = 'USA'` returns **one row containing 0**, and `SUM` over no matches returns **one row containing NULL**. A result counts as *effectively empty* when it has no rows, or a single row of only `NULL`s, or a single row of only zeros **and** the query filters on a text literal (that is where a wrong spelling hides). A lone zero with no text filter is accepted as a real answer.

### Legitimately empty results
Zero is sometimes the truth. The repair step sees the real values next to the literals the query used and can return `legitimately_empty=true`; the graph then ends with `empty_confirmed` and an honest message instead of inventing a "fix". Honest cost: a genuine zero costs one extra LLM call and one MCP lookup.

### Loop safety
- `MAX_RETRIES` (default 3) bounds repair rounds. `0` disables healing.
- `sql_history` stores each candidate in canonical form (`sqlglot`-normalised). A repair that proposes an already-tried or blank query is rejected, **consumes a retry**, and is never re-executed. This stops `A → B → A` oscillation.
- `legitimately_empty` is ignored for database errors.
- Failures end in an explicit `failed` / `empty_unresolved` status, never a made-up answer.


## Security model: six layers

| # | Layer | Type | Stops |
|---|---|---|---|
| 1 | Intent and semantic gate | LLM | PII requests, destructive intent, prompt injection, off-topic |
| 2 | Static AST guardrail (`sqlglot`) | Deterministic | Anything that is not one read-only `SELECT`; file/system functions; PII columns, even via `SELECT *`; unknown tables and columns; row cap |
| 3 | Re-validation inside the MCP server | Deterministic | A rogue or buggy client that skips the agent's checks |
| 4 | Database opened `read_only=True` | Engine | Writes, even if every layer above failed |
| 5 | External access disabled and configuration locked | Engine | Reading files, network access, re-enabling features |
| 6 | Query timeout and hard row cap | Runtime | Runaway queries and huge result sets |

The LLM gate (layer 1) is the only probabilistic layer and it is never the only defence.

