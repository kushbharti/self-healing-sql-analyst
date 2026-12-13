"""Talks to the real MCP server over stdio, exactly as the agent does."""

import pytest

from sql_analyst.mcp_client import MCPDatabaseClient, MCPToolError


@pytest.fixture(scope="module")
def client(db_path):
    with MCPDatabaseClient(db_path, max_rows=200, query_timeout_s=5) as c:
        yield c


def test_server_exposes_exactly_the_four_readonly_tools(client):
    assert client.list_tool_names() == ["execute_readonly_sql", "explain_query", "get_schema", "inspect_distinct_values"]


def test_schema_over_mcp(client):
    schema = client.get_schema()
    assert "customers" in schema and schema["customers"]["country"] == "VARCHAR"


def test_execute_over_mcp(client):
    result = client.execute_readonly_sql("SELECT COUNT(*) AS n FROM customers")
    assert result["ok"] and result["rows"] == [[400]]


def test_destructive_sql_is_refused_by_the_server_itself(client):
    """Even a client that skips the agent's guardrail cannot write through the MCP server."""
    for sql in ["DROP TABLE customers", "DELETE FROM customers", "SELECT email FROM customers"]:
        result = client.execute_readonly_sql(sql)
        assert not result["ok"] and result["error_type"] == "validation"
    assert client.execute_readonly_sql("SELECT COUNT(*) FROM customers")["rows"] == [[400]]


def test_explain_and_distinct_over_mcp(client):
    assert client.explain_query("SELECT COUNT(*) FROM invoices")["ok"]
    assert not client.explain_query("SELECT SUM(country) FROM customers")["ok"]
    assert client.inspect_distinct_values("customers", "country", 2)["values"][0]["value"] == "United States"
    assert not client.inspect_distinct_values("customers", "email")["ok"]


def test_unknown_tool_raises_a_clear_error(client):
    with pytest.raises(MCPToolError):
        client.call_tool("drop_everything", {})


def test_calls_before_start_raise(db_path):
    with pytest.raises(MCPToolError, match="not started"):
        MCPDatabaseClient(db_path).get_schema()


def test_missing_database_gives_a_helpful_error_through_the_protocol(tmp_path):
    with MCPDatabaseClient(tmp_path / "nope.duckdb") as client:
        with pytest.raises(MCPToolError, match="demo_data"):
            client.get_schema()


def test_agent_checks_for_the_database_up_front(settings, tmp_path):
    from dataclasses import replace

    from sql_analyst.agent import SQLAnalystAgent
    from tests.fakes import ScriptedLLM

    with pytest.raises(FileNotFoundError, match="demo_data"):
        SQLAnalystAgent(replace(settings, db_path=tmp_path / "nope.duckdb"), llm=ScriptedLLM({}))
