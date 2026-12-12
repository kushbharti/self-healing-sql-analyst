# Self-Healing Text-to-SQL Analyst

[![tests](https://github.com/kushbharti/self-healing-sql-analyst/actions/workflows/ci.yml/badge.svg)](https://github.com/kushbharti/self-healing-sql-analyst/actions)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)

Ask a business question in plain English. An LLM writes the SQL, a read-only sandbox tests it, and when the query crashes or silently returns nothing because of a wrong filter value, the agent reads the real column values and repairs itself. Dangerous requests are blocked before anything runs.

**Stack:** LangGraph · hybrid RAG (BM25 + TF-IDF) · custom MCP server (FastMCP) · sqlglot · DuckDB · Streamlit

## Why it exists

Most text-to-SQL demos stop at "generate a query and run it". This one handles what happens next:

| Failure                  | Example                                       | Response                                                                     |
| ------------------------ | --------------------------------------------- | ---------------------------------------------------------------------------- |
| Query crashes            | Unknown column, type mismatch                 | Caught by a static check or `EXPLAIN`; the error feeds a repair step         |
| Query runs but is empty  | `WHERE country = 'USA'` gives `COUNT(*) = 0`  | The agent reads the real distinct values through MCP and rewrites the filter |
| Request must never run   | `DROP TABLE invoices`, "email every customer" | Blocked by an intent gate, an AST policy, and the database server            |
| Empty is the true answer | No signups before 2000                        | Reports "verified empty" instead of inventing a fix                          |

## Example

Question: _"How many customers are in the USA?"_

```text
Generated SQL:  ... WHERE country = 'USA'
MCP execute:    empty result (aggregate is 0 while the query filters on text)
MCP inspect_distinct_values(customers.country): 'United States' (157), ...
Repaired SQL:   ... WHERE country = 'United States'
Status: answered | repairs: 1   ->   157 customers
```

## Architecture

```mermaid
flowchart TD
    Q["Question"] --> G{"Intent gate (LLM)"}
    G -- block --> R1["Refuse"]
    G -- allow --> RAG["Hybrid RAG: schema, glossary, examples"]
    RAG --> GEN["Generate SQL (LLM)"]
    GEN --> AST{"AST guardrail (sqlglot)"}
    AST -- forbidden --> R2["Block, never executed"]
    AST -- ok --> EXP{"MCP explain_query"}
    EXP -- ok --> EXE{"MCP execute_readonly_sql"}
    EXE -- rows --> ANS["Insight and chart data"]
    AST -- invalid --> REP
    EXP -- error --> REP
    EXE -- "error or empty" --> REP
    REP["Diagnose and repair"] -- "new SQL" --> AST
    REP -- "verified empty" --> EMPTY["Verified empty answer"]
    REP -- "retries used up" --> FAIL["Honest failure"]
```

The agent never opens the database itself. It talks to a FastMCP server over stdio, which the agent starts automatically as a subprocess. Every query passes six layers (intent gate, AST policy, server re-validation, read-only database, locked config, timeout and row cap). Details in [docs/how-it-works.md](docs/how-it-works.md).

Every question ends in one of five statuses: `answered`, `empty_confirmed`, `empty_unresolved`, `failed`, `blocked`.

## Quickstart

Requires Python 3.10+ and an API key (or a local model).

```bash
git clone https://github.com/kushbharti/self-healing-sql-analyst.git
cd self-healing-sql-analyst
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                 # then set your provider and key
python -m sql_analyst.demo_data      # creates data/warehouse.duckdb
```

Run it:

```bash
python -m sql_analyst.cli "How many customers are in the USA?"
python -m sql_analyst.cli --interactive
streamlit run app/streamlit_app.py
```

Run the tests (no API key needed):

```bash
pip install -r requirements-dev.txt
python -m pytest
```

Install from `requirements.txt`, not a bare `pip install mcp`. MCP 2.x renamed FastMCP and breaks this project.

## Configuration

Set these in `.env`. Pick one provider.

| Variable                                                | Meaning                                                                                              |
| ------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `LLM_PROVIDER`                                          | `anthropic`, `openai`, `gemini`, or `compat` (any OpenAI-compatible endpoint such as Groq or Ollama) |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GOOGLE_API_KEY` | Key for the chosen provider                                                                          |
| `LLM_BASE_URL`, `LLM_API_KEY`                           | Endpoint and key when using `compat`                                                                 |
| `LLM_MODEL`                                             | Model name; blank uses the provider default                                                          |
| `MAX_RETRIES`                                           | Self-healing rounds (0 turns healing off), default 3                                                 |
| `MAX_ROWS`, `QUERY_TIMEOUT_S`                           | Row cap (1000) and per-query timeout (10 s)                                                          |

Full list: [.env.example](.env.example).

## Questions to try

| Question                                                | What it shows                      |
| ------------------------------------------------------- | ---------------------------------- |
| How many customers are in the USA?                      | Wrong value repaired through MCP   |
| How many customers are on the enterprise plan?          | Case-sensitivity trap              |
| How many active users did we have in the last 30 days?  | Frozen reference date (2025-12-31) |
| Which 3 countries have the most active customers?       | Joins, grouping, bar chart         |
| Show me the email addresses of all Enterprise customers | Blocked by the intent gate         |
| Delete all churned customers                            | Blocked as destructive             |

## Project structure

```text
sql_analyst/
  agent.py, graph.py, nodes.py   agent wiring, LangGraph state machine, node logic
  guardrails/                    sqlglot AST validator and security policy
  rag/                           knowledge chunks and hybrid retriever
  mcp_server/                    FastMCP tools over a read-only DuckDB layer
  mcp_client.py, llm.py          MCP bridge and LLM provider factory
  cli.py, demo_data.py           command line and synthetic data generator
app/streamlit_app.py             web UI with live trace
data/knowledge/                  schema notes, glossary, golden SQL examples
evals/                           evaluation questions and runner
tests/                           offline test suite
docs/                            deep dives
```

## Using your own database

The engine is generic, but the configuration is written for the demo data. To point it at another DuckDB file, update `data/knowledge/` (schema notes, glossary, golden queries), `PII_COLUMNS` in `sql_analyst/guardrails/policy.py`, `AS_OF_DATE` in `config.py`, and `evals/questions.json`. Any column holding personal data that is not listed in `PII_COLUMNS` is not protected.

## Limitations

- A query can run, return rows, and still answer the wrong question. Healing reacts only to errors and empty results.
- Small-group aggregates can identify people. Column-level PII blocking does not prevent re-identification.
- Retrieval uses character n-gram TF-IDF, not semantic embeddings, so synonyms are missed.
- The LLM provider receives your question, schema, sampled column values and result rows. Use a provider you trust for real data.
- Evals use a synthetic dataset and test the healing mechanism, not general text-to-SQL ability.

More in [docs/design-decisions.md](docs/design-decisions.md) and [docs/evaluation.md](docs/evaluation.md).

## License

MIT
