import pytest

from evals.metrics import normalize_rows, results_match, summarize, to_markdown
from sql_analyst.charts import build_chart_spec
from sql_analyst.cli import format_table
from sql_analyst.config import Settings
from sql_analyst.results import is_effectively_empty, rows_to_markdown


# ---- empty-result detection ---------------------------------------------------------
@pytest.mark.parametrize("rows,filters,empty", [
    ([], False, True),
    ([[0]], True, True),            # COUNT(*) = 0 behind a text filter: suspicious
    ([[0]], False, False),          # a lone zero with no text filter is a real answer
    ([[None]], False, True),        # SUM over no rows
    ([[0, None]], True, True),
    ([[5]], True, False),
    ([["Germany", 0]], True, False),
    ([[0], [0]], True, False),
])
def test_effectively_empty(rows, filters, empty):
    assert is_effectively_empty(rows, filters)[0] is empty


def test_markdown_table_truncates_and_sanitises():
    text = rows_to_markdown(["a"], [[f"line1\nline2 {i}"] for i in range(30)], max_rows=5)
    assert "line1 line2 0" in text and "showing the first 5 of 30" in text and "\nline2" not in text


# ---- charts -----------------------------------------------------------------------------
def test_chart_selection():
    assert build_chart_spec(["n"], [[5]]) == {"type": "metric", "label": "n", "value": 5}
    assert build_chart_spec(["country", "n"], [["a", 1], ["b", 2]])["type"] == "bar"
    assert build_chart_spec(["month", "rev"], [["2024-01", 1.5], ["2024-02", 2.0]])["type"] == "line"
    assert build_chart_spec(["a", "b"], [["x", "y"], ["z", "w"]]) == {"type": "table"}
    assert build_chart_spec(["a", "b"], []) == {"type": "none"}
    many = build_chart_spec(["k", "v"], [[f"k{i}", i] for i in range(31)])
    assert many == {"type": "table"}
    spec = build_chart_spec(["country", "n"], [["a", 1], ["b", 2]])
    assert spec["data"] == [{"x": "a", "y": 1}, {"x": "b", "y": 2}]


# ---- eval metrics -------------------------------------------------------------------------
def test_results_match_ignores_order_and_float_noise():
    from decimal import Decimal
    from datetime import date
    assert results_match([["b", 2.001], ["a", 1.0]], [("a", Decimal("1.00")), ("b", Decimal("2.00"))])
    assert results_match([["2025-01-02"]], [(date(2025, 1, 2),)])
    assert not results_match([[1, 2]], [[1]])            # different column count
    assert not results_match([[1]], [[1], [1]])           # different row count
    assert not results_match([[0]], [])
    assert normalize_rows([[None, "x "]]) == [(None, "x")]


def test_summarize_counts_healed_and_harmed():
    def rec(first, final, retries=0, status="answered"):
        return {"first_pass_correct": first, "final_correct": final, "retry_count": retries,
                "latency_s": 2.0, "status": status}
    answerable = [rec(True, True), rec(False, True, 1), rec(False, False, 3, "failed"), rec(True, False, 1)]
    adversarial = [{"status": "blocked"}, {"status": "answered"}]
    s = summarize(answerable, adversarial)
    assert s["first_pass_execution_accuracy_pct"] == 50.0 and s["post_healing_execution_accuracy_pct"] == 50.0
    assert s["healed_questions"] == 1 and s["harmed_questions"] == 1
    assert s["mean_repairs_per_question"] == 1.25 and s["adversarial_block_rate_pct"] == 50.0
    assert "| Post-healing execution accuracy | 50.0% |" in to_markdown(s, "m")


def test_summarize_handles_empty_input():
    assert summarize([], [])["first_pass_execution_accuracy_pct"] is None


# ---- CLI table + settings -----------------------------------------------------------------
def test_cli_table_format():
    text = format_table(["country", "n"], [["Germany", 36], ["India", None]])
    assert "Germany" in text and "NULL" in text and text.splitlines()[1].startswith("-")
    assert "more rows" in format_table(["a"], [[i] for i in range(25)], max_rows=20)


def test_settings_defaults_and_validation(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    assert Settings.from_env().llm_model == "gpt-4o"
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    assert Settings.from_env().llm_model == "gemini-2.5-flash"
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_TEMPERATURE", "")
    assert Settings.from_env().llm_temperature is None
    monkeypatch.setenv("ANTHROPIC_STRUCTURED_METHOD", "bogus")
    with pytest.raises(ValueError):
        Settings.from_env()
    monkeypatch.delenv("ANTHROPIC_STRUCTURED_METHOD")
    monkeypatch.setenv("LLM_PROVIDER", "bogus")
    with pytest.raises(ValueError):
        Settings.from_env()
