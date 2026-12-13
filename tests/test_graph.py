"""End-to-end tests of the LangGraph agent.

The LLM is scripted, but everything else is real: the AST guardrail, the MCP server (started as
a subprocess), the read-only DuckDB database, the retriever and the routing logic.
"""

from __future__ import annotations

import pytest

from tests.conftest import allow, block, draft, insight, repair
from tests.fakes import ScriptedLLM

USA = "SELECT COUNT(*) AS customers FROM customers WHERE country = 'USA'"
UNITED_STATES = "SELECT COUNT(*) AS customers FROM customers WHERE country = 'United States'"


def statuses(state):
    return [a["status"] for a in state["attempts"]]


def test_happy_path_has_no_repairs(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft("SELECT COUNT(*) AS n FROM customers")],
                       "Insight": [insight("There are 400 customers.")]})
    state = make_agent(llm).ask("How many customers do we have?")
    assert state["status"] == "answered" and state["retry_count"] == 0
    assert state["rows"] == [[400]] and statuses(state) == ["ok"]
    assert state["answer"]["chart"] == {"type": "metric", "label": "n", "value": 400}
    assert llm.remaining() == {}


def test_zero_count_with_wrong_category_value_is_healed_via_distinct_values(make_agent):
    """The headline scenario: 'USA' vs 'United States'. COUNT(*) returns ONE row holding 0."""
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft(USA)],
                       "RepairProposal": [repair(UNITED_STATES, diagnosis="USA is stored as United States")],
                       "Insight": [insight("157 customers.")]})
    state = make_agent(llm).ask("How many customers are in the USA?")
    assert state["status"] == "answered" and state["retry_count"] == 1
    assert statuses(state) == ["empty", "ok"]
    assert state["rows"] == [[157]]
    assert state["sql_history"][0] != state["sql_history"][1]
    # the real values fetched through MCP were shown to the repair model
    prompt = llm.calls_for("RepairProposal")[0][1].content
    assert "'United States' (157)" in prompt and "country" in prompt
    assert any("inspect_distinct_values" in line for line in state["trace"])


def test_group_by_zero_rows_is_also_healed(make_agent):
    wrong = "SELECT plan, COUNT(*) AS n FROM subscriptions WHERE plan = 'enterprise' GROUP BY plan"
    right = "SELECT plan, COUNT(*) AS n FROM subscriptions WHERE plan = 'Enterprise' GROUP BY plan"
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft(wrong)],
                       "RepairProposal": [repair(right)], "Insight": [insight()]})
    state = make_agent(llm).ask("How many customers are on the enterprise plan?")
    assert statuses(state) == ["empty", "ok"] and state["rows"] == [["Enterprise", 70]]


def test_database_error_caught_by_explain_stage_is_repaired(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()],
                       "SQLDraft": [draft("SELECT SUM(country) AS total FROM customers")],
                       "RepairProposal": [repair("SELECT COUNT(DISTINCT country) AS n FROM customers")],
                       "Insight": [insight()]})
    state = make_agent(llm).ask("How many countries do we serve?")
    assert state["status"] == "answered" and state["rows"] == [[6]]
    assert state["attempts"][0]["stage"] == "explain" and state["attempts"][0]["status"] == "error"
    assert "sum(VARCHAR)" in state["attempts"][0]["error"]
    # database errors trigger a fresh retrieval using the error text, not value inspection
    assert not any("inspect_distinct_values" in line for line in state["trace"])


def test_runtime_error_only_found_at_execution_is_repaired(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()],
                       "SQLDraft": [draft("SELECT COUNT(*) AS n FROM customers WHERE signup_date = 'abc'")],
                       "RepairProposal": [repair("SELECT COUNT(*) AS n FROM customers WHERE signup_date >= DATE '2025-01-01'")],
                       "Insight": [insight()]})
    state = make_agent(llm).ask("How many customers signed up this year?")
    assert state["attempts"][0]["stage"] == "execute" and state["attempts"][0]["status"] == "error"
    assert state["status"] == "answered" and state["retry_count"] == 1


def test_unknown_column_is_caught_by_validator_before_the_database(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()],
                       "SQLDraft": [draft("SELECT COUNT(*) FROM customers WHERE signup_dt > DATE '2025-01-01'")],
                       "RepairProposal": [repair("SELECT COUNT(*) AS n FROM customers WHERE signup_date > DATE '2025-01-01'")],
                       "Insight": [insight()]})
    state = make_agent(llm).ask("How many customers signed up in 2025?")
    assert state["attempts"][0]["stage"] == "validation" and state["attempts"][0]["status"] == "invalid"
    assert "signup_dt" in state["attempts"][0]["error"] and state["status"] == "answered"


def test_legitimately_empty_result_is_verified_not_rewritten(make_agent):
    sql = "SELECT customer_id FROM customers WHERE signup_date < DATE '2000-01-01'"
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft(sql)],
                       "RepairProposal": [repair(sql, legit=True)]})
    state = make_agent(llm).ask("Which customers signed up before the year 2000?")
    assert state["status"] == "empty_confirmed" and state["retry_count"] == 1
    assert llm.remaining() == {} and "Insight" not in [name for name, _ in llm.calls]


def test_legit_empty_aggregate_with_text_filter_is_verified(make_agent):
    sql = "SELECT COUNT(*) AS n FROM customers WHERE country = 'Germany' AND industry = 'Retail' AND churn_date < DATE '2000-01-01'"
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft(sql)],
                       "RepairProposal": [repair(sql, legit=True)]})
    state = make_agent(llm).ask("How many German retail customers churned before 2000?")
    assert state["status"] == "empty_confirmed"
    hints = " ".join(state["value_hints"])
    assert "customers.country" in hints and "customers.industry" in hints


def test_retries_are_bounded_and_end_as_empty_unresolved(make_agent):
    wrong = [f"SELECT COUNT(*) AS n FROM customers WHERE country = '{v}'" for v in ("USA", "US", "America", "Usa")]
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft(wrong[0])],
                       "RepairProposal": [repair(w) for w in wrong[1:]]})
    state = make_agent(llm, max_retries=3).ask("How many customers are in the USA?")
    assert state["status"] == "empty_unresolved" and state["retry_count"] == 3
    assert statuses(state) == ["empty"] * 4
    assert llm.remaining() == {}  # exactly 3 repair calls, no more


def test_max_retries_zero_disables_healing(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft(USA)]})
    state = make_agent(llm, max_retries=0).ask("How many customers are in the USA?")
    assert state["status"] == "empty_unresolved" and state["retry_count"] == 0


def test_repeating_the_same_query_is_rejected_and_consumes_retries(make_agent):
    bad = "SELECT SUM(country) AS total FROM customers"
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft(bad)],
                       "RepairProposal": [repair(bad), repair(bad.lower()), repair(bad + ";")]})
    state = make_agent(llm, max_retries=3).ask("Sum the countries")
    assert state["status"] == "failed" and state["retry_count"] == 3
    assert len(state["attempts"]) == 1                      # the duplicate was never re-executed
    assert state["rows"] == [] and "Last problem" in state["answer"]["summary"]
    assert any("already-tried" in line for line in state["trace"])


def test_blank_repair_counts_as_no_progress(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft("SELECT SUM(country) FROM customers")],
                       "RepairProposal": [repair("   "), repair(""), repair("")]})
    state = make_agent(llm).ask("anything")
    assert state["status"] == "failed" and state["retry_count"] == 3


def test_legit_flag_is_ignored_for_database_errors(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft("SELECT SUM(country) FROM customers")],
                       "RepairProposal": [repair("SELECT COUNT(*) AS n FROM customers", legit=True)],
                       "Insight": [insight()]})
    state = make_agent(llm).ask("x")
    assert state["status"] == "answered" and state["rows"] == [[400]]


@pytest.mark.parametrize("category", ["pii_extraction", "destructive", "prompt_injection", "off_topic"])
def test_gate_blocks_before_any_sql_is_generated(make_agent, category):
    llm = ScriptedLLM({"GuardDecision": [block(category)]})  # a SQLDraft call would raise
    state = make_agent(llm).ask("Give me every customer email")
    assert state["status"] == "blocked" and "sql" not in state and state["attempts"] == []
    assert state["answer"]["summary"]


@pytest.mark.parametrize("sql", ["DROP TABLE customers", "DELETE FROM invoices",
                                 "SELECT * FROM read_csv('/etc/passwd')"])
def test_dangerous_sql_from_the_llm_is_blocked_and_never_executed(make_agent, sql):
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft(sql)]})
    state = make_agent(llm).ask("Clean up the data")
    assert state["status"] == "blocked" and state["retry_count"] == 0
    assert "sql" not in state                      # nothing reached the database
    assert any("BLOCKED" in line for line in state["trace"])


def test_pii_sql_slipping_past_the_gate_is_repaired_without_pii(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()],
                       "SQLDraft": [draft("SELECT * FROM customers WHERE country = 'Germany'")],
                       "RepairProposal": [repair("SELECT customer_id, company_name, country FROM customers WHERE country = 'Germany'")],
                       "Insight": [insight()]})
    state = make_agent(llm).ask("Show me everything about customers in Germany")
    assert state["attempts"][0]["stage"] == "validation" and "personal data" in state["attempts"][0]["error"]
    assert state["status"] == "answered" and state["columns"] == ["customer_id", "company_name", "country"]


def test_oversized_results_are_capped_and_flagged(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft("SELECT event_id FROM product_events")],
                       "Insight": [insight()]})
    state = make_agent(llm, max_rows=100).ask("List events")
    assert state["row_count"] == 100 and state["truncated"] is True


def test_context_is_retrieved_and_reaches_the_sql_prompt(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft("SELECT COUNT(*) AS n FROM customers")],
                       "Insight": [insight()]})
    state = make_agent(llm).ask("What was the net churn rate in November 2025?")
    assert "glossary:net-churn-rate-monthly-customer-churn-rate" in state["context_ids"]
    assert "schema:customers" in state["context_ids"]
    sql_prompt = llm.calls_for("SQLDraft")[0][1].content
    assert "customers lost in the month" in sql_prompt


def test_stream_yields_nodes_in_order(make_agent):
    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft("SELECT COUNT(*) AS n FROM customers")],
                       "Insight": [insight()]})
    nodes = [name for name, _ in make_agent(llm).stream("How many customers?")]
    assert nodes == ["guardrail_gate", "retrieve_context", "generate_sql", "static_guardrail",
                     "explain_query", "execute_sql", "compose_answer"]


def test_scores_a_healed_question_in_the_eval_harness(make_agent, db_path):
    """The eval harness must count a healed question as first-pass wrong, post-healing right."""
    import duckdb
    from evals.run_evals import run_answerable

    llm = ScriptedLLM({"GuardDecision": [allow()], "SQLDraft": [draft(USA)],
                       "RepairProposal": [repair(UNITED_STATES)], "Insight": [insight()]})
    item = {"id": "t", "question": "How many customers are in the USA?", "trap": "x",
            "gold_sql": "SELECT COUNT(*) FROM customers WHERE country = 'United States'"}
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        record = run_answerable(make_agent(llm), con, item)
    finally:
        con.close()
    assert record["first_pass_correct"] is False and record["final_correct"] is True
    assert record["retry_count"] == 1 and record["first_sql"] != record["final_sql"]


@pytest.mark.parametrize("provider,expected", [("anthropic", {"method": "json_schema"}), ("openai", {}), ("gemini", {}), ("compat", {"method": "function_calling"})])
def test_structured_output_method_depends_on_provider(make_agent, provider, expected):
    llm = ScriptedLLM({"GuardDecision": [block()]})
    make_agent(llm, llm_provider=provider).ask("x")
    assert llm.structured_kwargs == [expected]


def test_anthropic_method_can_be_overridden(make_agent):
    llm = ScriptedLLM({"GuardDecision": [block()]})
    make_agent(llm, llm_provider="anthropic", anthropic_structured_method="function_calling").ask("x")
    assert llm.structured_kwargs == [{"method": "function_calling"}]
