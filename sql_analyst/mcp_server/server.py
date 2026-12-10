"""FastMCP server exposing the warehouse over the Model Context Protocol (stdio transport).

Tools
  get_schema               tables, columns and types
  explain_query            validate + bind + plan a query without running it
  inspect_distinct_values  top distinct values of one (non-PII) column
  execute_readonly_sql     run a validated read-only query with a timeout and a row cap

Run standalone for debugging:  python -m sql_analyst.mcp_server.server
Configuration comes from environment variables: WAREHOUSE_DB_PATH, MAX_ROWS, QUERY_TIMEOUT_S.
IMPORTANT: with the stdio transport, stdout carries the protocol. Never print() in this module.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from .db import ReadOnlyWarehouse

mcp = FastMCP("warehouse-readonly", log_level="WARNING")
_warehouse: ReadOnlyWarehouse | None = None


def get_warehouse() -> ReadOnlyWarehouse:
    """Open the warehouse lazily so that importing this module has no side effects."""
    global _warehouse
    if _warehouse is None:
        project_root = Path(__file__).resolve().parents[2]
        db_path = Path(os.getenv("WAREHOUSE_DB_PATH", "data/warehouse.duckdb"))
        if not db_path.is_absolute():
            db_path = project_root / db_path
        _warehouse = ReadOnlyWarehouse(
            db_path,
            max_rows=int(os.getenv("MAX_ROWS", "1000")),
            default_timeout_s=float(os.getenv("QUERY_TIMEOUT_S", "10")),
        )
    return _warehouse


@mcp.tool()
def get_schema() -> str:
    """List every table in the warehouse with its columns and data types."""
    return json.dumps(get_warehouse().get_schema())


@mcp.tool()
def explain_query(sql: str) -> str:
    """Validate a read-only SQL query and return its execution plan without running it.
    Use this to catch unknown columns, wrong function arguments and type errors cheaply."""
    return json.dumps(get_warehouse().explain(sql))


@mcp.tool()
def inspect_distinct_values(table: str, column: str, limit: int = 25) -> str:
    """Return the most frequent distinct values of a column (max 50), with counts.
    Use this to find the exact spelling of a categorical filter value. Personal-data
    columns are refused."""
    return json.dumps(get_warehouse().distinct_values(table, column, limit))


@mcp.tool()
def execute_readonly_sql(sql: str, timeout_s: float = 10.0) -> str:
    """Execute a single read-only SELECT query. The query is validated, a row cap is applied,
    and it is interrupted when it exceeds the timeout."""
    return json.dumps(get_warehouse().execute(sql, timeout_s))


if __name__ == "__main__":
    mcp.run()
