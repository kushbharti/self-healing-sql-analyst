import pytest

from sql_analyst.guardrails.sql_policy import (
    canonical_sql, extract_filter_literals, strip_code_fences, validate_sql,
)

SCHEMA = {
    "customers": {"customer_id": "INTEGER", "email": "VARCHAR", "phone": "VARCHAR",
                  "contact_name": "VARCHAR", "country": "VARCHAR", "signup_date": "DATE", "churn_date": "DATE"},
    "invoices": {"invoice_id": "INTEGER", "customer_id": "INTEGER", "amount": "DECIMAL(10,2)",
                 "status": "VARCHAR", "invoice_date": "DATE"},
}


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM customers",
    "SELECT country, COUNT(*) AS n FROM customers GROUP BY country;",
    "SELECT i.status, SUM(i.amount) FROM invoices i JOIN customers c USING (customer_id) "
    "WHERE c.country IN ('Germany','India') GROUP BY 1",
    "WITH x AS (SELECT customer_id FROM customers) SELECT COUNT(*) FROM x",
    "SELECT 1 UNION SELECT 2",
    "SELECT * EXCLUDE (email, phone, contact_name) FROM customers",
    "```sql\nSELECT COUNT(*) FROM invoices\n```",
])
def test_valid_queries_pass(sql):
    result = validate_sql(sql, SCHEMA)
    assert result.ok, result.error
    assert "LIMIT" in result.sql


@pytest.mark.parametrize("sql", [
    "DROP TABLE customers",
    "DELETE FROM customers",
    "UPDATE customers SET country = 'x'",
    "INSERT INTO customers VALUES (1)",
    "CREATE TABLE z AS SELECT 1",
    "COPY customers TO 'x.csv'",
    "ATTACH 'x.db'",
    "PRAGMA show_tables",
    "SET threads = 1",
    "SELECT 1; DROP TABLE customers",
    "WITH d AS (DELETE FROM customers RETURNING *) SELECT * FROM d",
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM range(10)",
    "SELECT getenv('HOME')",
    "SELECT * FROM main.customers",
    "SELECT * FROM information_schema.tables",
])
def test_forbidden_is_fatal(sql):
    result = validate_sql(sql, SCHEMA)
    assert not result.ok
    assert result.kind == "forbidden"


@pytest.mark.parametrize("sql", [
    "SELECT * FROM customers",
    "SELECT c.email FROM customers c",
    "SELECT COUNT(*) FROM customers WHERE email LIKE '%@gmail.com'",
    "WITH x AS (SELECT email FROM customers) SELECT COUNT(*) FROM x",
    "SELECT customer_id FROM customers ORDER BY phone",
    "SELECT (SELECT contact_name FROM customers LIMIT 1)",
    "SELECT * FROM (SELECT * FROM customers) t",
    "SELECT customer_id FROM customers c JOIN invoices i USING (customer_id) WHERE c.contact_name = 'A'",
])
def test_pii_is_rejected_everywhere(sql):
    result = validate_sql(sql, SCHEMA)
    assert not result.ok
    assert result.kind == "pii"


@pytest.mark.parametrize("sql,kind", [
    ("SELECT COUNT(*) FROM customer", "catalog"),
    ("SELECT signup FROM customers", "catalog"),
    ("SELECT x.country FROM customers", "catalog"),
    ("SELEC 1", "syntax"),
    ("", "syntax"),
    ("SELECT 1; SELECT 2", "syntax"),
])
def test_repairable_errors(sql, kind):
    result = validate_sql(sql, SCHEMA)
    assert not result.ok
    assert result.kind == kind


def test_unknown_table_message_lists_real_tables():
    result = validate_sql("SELECT * FROM customer", SCHEMA)
    assert "customers" in result.error and "invoices" in result.error


def test_limit_is_added_kept_or_clamped():
    assert validate_sql("SELECT customer_id FROM customers", SCHEMA, 500).sql.endswith("LIMIT 500")
    assert validate_sql("SELECT customer_id FROM customers LIMIT 10", SCHEMA, 500).sql.endswith("LIMIT 10")
    clamped = validate_sql("SELECT customer_id FROM customers LIMIT 99999", SCHEMA, 500)
    assert clamped.sql.endswith("LIMIT 500") and clamped.limit_applied
    union = validate_sql("SELECT 1 UNION SELECT 2", SCHEMA, 500)
    assert union.sql.endswith("LIMIT 500")


def test_code_fences_and_canonical_form():
    assert strip_code_fences("```sql\nSELECT 1\n```") == "SELECT 1"
    assert canonical_sql("select  1 ;") == canonical_sql("SELECT 1")
    assert canonical_sql("SELECT a FROM t") != canonical_sql("SELECT b FROM t")


def test_extract_filter_literals():
    sql = ("SELECT COUNT(*) FROM customers c JOIN invoices i USING (customer_id) "
           "WHERE c.country = 'USA' AND i.status IN ('paid','refunded') AND c.signup_date > DATE '2024-01-01'")
    assert extract_filter_literals(sql, SCHEMA) == [("customers", "country"), ("invoices", "status")]
    assert extract_filter_literals("SELECT COUNT(*) FROM customers WHERE country LIKE '%US%'", SCHEMA) == [("customers", "country")]
    assert extract_filter_literals("SELECT COUNT(*) FROM customers WHERE signup_date > DATE '2024-01-01'", SCHEMA) == []
    assert extract_filter_literals("this is not sql", SCHEMA) == []
