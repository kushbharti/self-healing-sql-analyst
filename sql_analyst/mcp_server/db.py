"""Read-only DuckDB access layer used by the MCP server.

Defence in depth, from the outside in:
  1. every query goes through the same AST validator the agent uses (so a rogue MCP client
     cannot bypass the agent's guardrail)
  2. the database file is opened read_only=True, so writes fail at the engine level
  3. external access (files, network) is disabled and the configuration is then locked
  4. each query runs with a wall-clock timeout (cursor.interrupt) and a hard row cap

Every method returns a plain dict with an "ok" flag instead of raising, so a failed query is
data the agent can reason about rather than a crash.
"""

from __future__ import annotations

import math
import threading
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from ..guardrails.policy import is_pii
from ..guardrails.sql_policy import validate_sql

MAX_DISTINCT_LIMIT = 50
MAX_VALUE_CHARS = 80
MAX_PLAN_CHARS = 3000
MAX_ERROR_CHARS = 1000


def to_jsonable(value: Any) -> Any:
    """Convert DuckDB result values into JSON-safe Python values."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


class ReadOnlyWarehouse:
    def __init__(
        self,
        db_path: Path | str,
        max_rows: int = 1000,
        default_timeout_s: float = 10.0,
        max_timeout_s: float = 30.0,
        memory_limit: str = "1GB",
    ):
        path = Path(db_path)
        if not path.exists():
            raise FileNotFoundError(
                f"Warehouse file not found: {path}. Create it with: python -m sql_analyst.demo_data"
            )
        self.max_rows = max_rows
        self.default_timeout_s = default_timeout_s
        self.max_timeout_s = max_timeout_s
        self._con = duckdb.connect(str(path), read_only=True)
        self._harden(memory_limit)
        self.schema: dict[str, dict[str, str]] = self._load_schema()

    def _harden(self, memory_limit: str) -> None:
        """Disable file/network access, cap memory, then lock the configuration.

        DuckDB shares one database instance per file inside a process. If an earlier connection
        already hardened and locked it, DuckDB refuses the SETs with a "locked" error; the
        protection is then already active, so that specific error is safe to ignore.
        """
        for statement in (
            f"SET memory_limit='{memory_limit}'",
            "SET enable_external_access=false",
            "SET lock_configuration=true",
        ):
            try:
                self._con.execute(statement)
            except duckdb.InvalidInputException as err:
                if "locked" not in str(err).lower():
                    raise

    # ------------------------------------------------------------------ schema
    def _load_schema(self) -> dict[str, dict[str, str]]:
        rows = self._con.execute(
            "SELECT table_name, column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position"
        ).fetchall()
        schema: dict[str, dict[str, str]] = {}
        for table, column, data_type in rows:
            schema.setdefault(table, {})[column] = data_type
        return schema

    def get_schema(self) -> dict[str, Any]:
        return {"ok": True, "tables": self.schema}

    # ----------------------------------------------------------------- queries
    def _clamp_timeout(self, timeout_s: float | None) -> float:
        value = self.default_timeout_s if timeout_s is None else float(timeout_s)
        return max(0.1, min(value, self.max_timeout_s))

    def _validate(self, sql: str):
        result = validate_sql(sql, self.schema, self.max_rows)
        if result.ok:
            return result, None
        return None, {"ok": False, "error_type": "validation", "error": result.error}

    def explain(self, sql: str) -> dict[str, Any]:
        """Bind and plan the query without running it. Catches unknown columns and type errors."""
        result, failure = self._validate(sql)
        if failure:
            return failure
        cursor = self._con.cursor()
        try:
            rows = cursor.execute(f"EXPLAIN {result.sql}").fetchall()
        except duckdb.Error as err:
            return {"ok": False, "error_type": "database", "error": str(err)[:MAX_ERROR_CHARS]}
        finally:
            cursor.close()
        plan = "\n".join(str(row[1]) for row in rows)
        return {"ok": True, "sql": result.sql, "plan": plan[:MAX_PLAN_CHARS]}

    def execute(self, sql: str, timeout_s: float | None = None) -> dict[str, Any]:
        result, failure = self._validate(sql)
        if failure:
            return failure
        return self._run(result.sql, self._clamp_timeout(timeout_s), capped=result.limit_applied)

    def _run(self, sql: str, timeout_s: float, capped: bool = False) -> dict[str, Any]:
        """Execute already-validated SQL with a timeout. Internal; tests call it directly.

        `capped` says the validator added the row-cap LIMIT; if the result then has exactly
        max_rows rows, more rows probably existed, so the result is flagged as truncated.
        """
        cursor = self._con.cursor()
        timer = threading.Timer(timeout_s, cursor.interrupt)
        started = time.perf_counter()
        timer.start()
        try:
            cursor.execute(sql)
            columns = [d[0] for d in cursor.description]
            fetched = cursor.fetchmany(self.max_rows + 1)
        except duckdb.InterruptException:
            return {
                "ok": False, "error_type": "timeout",
                "error": f"Query exceeded the {timeout_s:g}s time limit. Simplify it or add filters.",
            }
        except duckdb.Error as err:
            return {"ok": False, "error_type": "database", "error": str(err)[:MAX_ERROR_CHARS]}
        finally:
            timer.cancel()
            cursor.close()
        truncated = capped and len(fetched) >= self.max_rows
        rows = [[to_jsonable(v) for v in row] for row in fetched[: self.max_rows]]
        return {
            "ok": True, "sql": sql, "columns": columns, "rows": rows, "row_count": len(rows),
            "truncated": truncated, "elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
        }

    # --------------------------------------------------------- value inspection
    def distinct_values(self, table: str, column: str, limit: int = 25) -> dict[str, Any]:
        """Most frequent distinct values of one column; the repair step uses this to find the
        real spelling of a categorical filter value ('USA' vs 'United States')."""
        real_table = next((t for t in self.schema if t.lower() == table.lower()), None)
        if real_table is None:
            return {"ok": False, "error_type": "validation",
                    "error": f"Unknown table '{table}'. Available tables: {', '.join(sorted(self.schema))}."}
        real_column = next((c for c in self.schema[real_table] if c.lower() == column.lower()), None)
        if real_column is None:
            return {"ok": False, "error_type": "validation",
                    "error": f"Unknown column '{column}' in '{real_table}'. "
                             f"Columns: {', '.join(self.schema[real_table])}."}
        if is_pii(real_table, real_column):
            return {"ok": False, "error_type": "validation",
                    "error": f"'{real_table}.{real_column}' contains personal data and cannot be inspected."}

        limit = max(1, min(int(limit), MAX_DISTINCT_LIMIT))
        col, tbl = _quote(real_column), _quote(real_table)
        cursor = self._con.cursor()
        try:
            total = cursor.execute(f"SELECT COUNT(DISTINCT {col}) FROM {tbl}").fetchone()[0]
            rows = cursor.execute(
                f"SELECT {col}, COUNT(*) AS n FROM {tbl} WHERE {col} IS NOT NULL "
                f"GROUP BY {col} ORDER BY n DESC, {col} LIMIT {limit}"
            ).fetchall()
        except duckdb.Error as err:
            return {"ok": False, "error_type": "database", "error": str(err)[:MAX_ERROR_CHARS]}
        finally:
            cursor.close()
        values = [
            {"value": " ".join(str(to_jsonable(v)).split())[:MAX_VALUE_CHARS], "count": int(n)}
            for v, n in rows
        ]
        return {
            "ok": True, "table": real_table, "column": real_column,
            "distinct_count": int(total), "values": values, "truncated": int(total) > limit,
        }

    def close(self) -> None:
        self._con.close()
