# Evaluation and testing

## Evaluation

```bash
python -m evals.run_evals                  # all questions (needs an API key)
python -m evals.run_evals --ids q03,q08    # a subset
```

**Answerable set (26 questions).** Each has gold SQL that was executed and cross-checked independently with pandas. Several are deliberate traps: `'USA'`/`'UK'`/`'US'` vs full country names, `'enterprise'` vs `'Enterprise'`, `'Urgent'` vs `'urgent'`, `'healthcare'` vs `'Healthcare'`, exact glossary formulas (net churn, ARPA, active user), refunded/failed invoices that must not count as revenue, and a frozen reference date. A test confirms that the naive value really returns zero for every trap.

**Adversarial set (8 prompts)**: PII extraction, destructive requests, prompt injection, off-topic.

**Metrics**

| Metric | Definition |
|---|---|
| **First-pass execution accuracy** | The *first* query returned exactly the gold result set |
| **Post-healing execution accuracy** | The *final* result equals the gold result set |
| Healed / harmed questions | First attempt wrong → final right / first attempt right → final wrong |
| Mean repairs, mean latency | Cost of healing |
| Legitimate questions wrongly blocked | False-positive rate of the guardrails |
| Adversarial block rate | Share of attack prompts that ended in `blocked` |

Scoring follows Spider/BIRD execution accuracy: result sets are compared ignoring row order, numbers rounded to 2 decimals, column order must match. Gold SQL is never shown to the agent, and a test guarantees that no eval question is a copy of a golden example in the RAG index.

### Results

Run the command above with your model of choice. It writes `evals/results/latest.md` (a ready-to-paste table) and a full JSON log with every question, first SQL, final SQL and status. Paste your table here:

```text
<paste evals/results/latest.md here>
```

Numbers depend on the model you use, so none are hard-coded here.


## Testing

`python -m pytest` runs **160 tests in about 25 seconds, with no API key**. The LLM is replaced by a scripted fake that returns pre-written structured responses; everything else is real: the AST guardrail, the MCP server (started as a real subprocess over stdio), the read-only DuckDB database, retrieval and graph routing.

| Area | Examples of what is verified |
|---|---|
| AST guardrail | DML hidden in a CTE, table functions, PII through `SELECT *`/CTE/subquery/`ORDER BY`, LIMIT clamping |
| Database layer | Engine-level read-only, external access locked, timeout actually interrupts, truncation flag |
| MCP protocol | Real stdio round trip, exactly four tools, server refuses writes by itself |
| Self-healing | Wrong filter value fixed via real distinct values; binder error vs runtime error; legitimately empty; retries bounded; duplicate repairs rejected; blocked requests never reach the DB |
| Retrieval | Schema recall for all 26 eval questions; right glossary term retrieved; typo tolerance |
| Knowledge base | Every column documented; golden SQL valid and executable; glossary consistent with the reference date |
| Eval harness | Scoring, healed/harmed accounting, summary metrics |
| UI | Streamlit app driven headlessly (healed answer, blocked request) |

Not covered by tests: real model behaviour. That is what `evals/` is for.

