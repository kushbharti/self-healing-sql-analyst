"""Static security policy shared by the agent and by the MCP server.

Keeping the policy in one place means the agent and the database server can never disagree
about what is allowed.
"""

from __future__ import annotations

from sqlglot import exp

# Personal data. These columns may not be selected, filtered on, joined on or aggregated.
PII_COLUMNS: dict[str, frozenset[str]] = {
    "customers": frozenset({"contact_name", "email", "phone"}),
}

# Any of these node types anywhere in the parsed tree means the query is not read-only.
_FORBIDDEN_NODE_NAMES = (
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "AlterTable", "Copy", "Merge",
    "Command", "Pragma", "Set", "Attach", "Detach", "Install", "Use", "TruncateTable",
    "Grant", "Revoke", "Transaction", "Commit", "Rollback", "LoadData", "Export", "Describe",
    "Summarize", "Show", "Into",
)
FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = tuple(
    getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name)
)

# Functions that read files, run nested SQL, or expose configuration / environment.
FORBIDDEN_FUNCTIONS = frozenset(
    {
        "glob", "query", "query_table", "getenv", "current_setting", "load_extension",
        "parquet_scan", "parquet_metadata", "parquet_schema", "parquet_file_metadata",
        "sniff_csv", "pg_read_file", "which_secret", "duckdb_secrets", "duckdb_settings",
        "duckdb_extensions", "duckdb_databases", "pragma_database_list",
    }
)
FORBIDDEN_FUNCTION_PREFIXES = ("read_", "pragma_")


def is_pii(table: str, column: str) -> bool:
    return column.lower() in PII_COLUMNS.get(table.lower(), frozenset())
