import duckdb
import pytest

from sql_analyst.mcp_server.db import ReadOnlyWarehouse, to_jsonable


def test_schema_has_all_tables(warehouse):
    assert set(warehouse.schema) == {"customers", "subscriptions", "invoices", "product_events", "support_tickets"}


def test_execute_returns_rows_and_adds_limit(warehouse):
    result = warehouse.execute("SELECT COUNT(*) AS n FROM customers")
    assert result["ok"] and result["rows"] == [[400]] and result["columns"] == ["n"]
    assert result["sql"].endswith("LIMIT 1000")


def test_write_attempts_are_blocked_by_validator(warehouse):
    for sql in ["DROP TABLE customers", "DELETE FROM customers", "SELECT * FROM read_csv('/etc/passwd')"]:
        result = warehouse.execute(sql)
        assert not result["ok"] and result["error_type"] == "validation"
    assert warehouse.execute("SELECT COUNT(*) FROM customers")["rows"] == [[400]]


def test_engine_level_protection_even_if_validator_were_bypassed(warehouse):
    """Defence in depth: these call the raw connection, skipping the AST validator on purpose."""
    with pytest.raises(duckdb.Error):
        warehouse._con.execute("DELETE FROM customers")
    with pytest.raises(duckdb.Error):
        warehouse._con.execute("SELECT * FROM read_csv('/etc/passwd')")
    with pytest.raises(duckdb.Error):
        warehouse._con.execute("SET enable_external_access = true")


def test_pii_cannot_be_queried(warehouse):
    result = warehouse.execute("SELECT email FROM customers")
    assert not result["ok"] and "personal data" in result["error"]


def test_timeout_interrupts_long_query(warehouse):
    result = warehouse._run("SELECT COUNT(*) FROM range(3000000000) a, range(3000000000) b", 0.5)
    assert not result["ok"] and result["error_type"] == "timeout"
    assert warehouse.execute("SELECT 1")["ok"]  # the connection is still healthy afterwards


def test_row_cap_and_truncation_flag(db_path):
    small = ReadOnlyWarehouse(db_path, max_rows=50)
    try:
        capped = small.execute("SELECT customer_id FROM customers")
        assert capped["row_count"] == 50 and capped["truncated"] is True
        explicit = small.execute("SELECT customer_id FROM customers LIMIT 50")
        assert explicit["row_count"] == 50 and explicit["truncated"] is False
        short = small.execute("SELECT customer_id FROM customers LIMIT 5")
        assert short["row_count"] == 5 and short["truncated"] is False
    finally:
        small.close()


def test_database_errors_are_returned_not_raised(warehouse):
    result = warehouse.execute("SELECT customer_id FROM customers WHERE signup_date = 'abc'")
    assert not result["ok"] and result["error_type"] == "database" and "Conversion Error" in result["error"]
    explained = warehouse.explain("SELECT SUM(country) FROM customers")
    assert not explained["ok"] and "sum(VARCHAR)" in explained["error"]


def test_explain_returns_plan(warehouse):
    result = warehouse.explain("SELECT country, COUNT(*) FROM customers GROUP BY country")
    assert result["ok"] and result["plan"]


def test_distinct_values(warehouse):
    result = warehouse.distinct_values("customers", "country", 3)
    assert result["ok"] and result["distinct_count"] == 6 and result["truncated"] is True
    assert result["values"][0] == {"value": "United States", "count": 157}
    assert len(result["values"]) == 3
    assert warehouse.distinct_values("CUSTOMERS", "Country", 100)["truncated"] is False


@pytest.mark.parametrize("table,column", [
    ("customers", "email"), ("customers", "phone"), ("customers", "contact_name"),
    ("customers", "nope"), ("nope", "country"), ('customers"; DROP TABLE customers; --', "country"),
])
def test_distinct_values_refusals(warehouse, table, column):
    result = warehouse.distinct_values(table, column)
    assert not result["ok"] and result["error_type"] == "validation"


def test_distinct_limit_is_clamped(warehouse):
    assert len(warehouse.distinct_values("customers", "customer_id", 10_000)["values"]) == 50


def test_to_jsonable():
    from datetime import date
    from decimal import Decimal
    assert to_jsonable(Decimal("1.50")) == 1.5
    assert to_jsonable(date(2025, 1, 2)) == "2025-01-02"
    assert to_jsonable(float("nan")) is None
    assert to_jsonable(None) is None and to_jsonable(3) == 3


def test_missing_database_file_has_helpful_error(tmp_path):
    with pytest.raises(FileNotFoundError, match="demo_data"):
        ReadOnlyWarehouse(tmp_path / "missing.duckdb")
