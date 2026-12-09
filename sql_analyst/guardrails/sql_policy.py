"""Deterministic SQL guardrail built on the sqlglot AST.

`validate_sql` is the single entry point. It never asks an LLM anything: it parses the query,
checks it against a strict allow-list, and returns either a normalised read-only query with a
row cap applied, or a precise error message the repair step can act on.

Checks, in order:
  1. exactly one statement, and it must be a SELECT (or a set operation of SELECTs)
  2. no write / DDL / admin node anywhere in the tree (catches `WITH x AS (DELETE ...)`)
  3. no file-reading or system functions, no table functions, no schema-qualified tables
  4. every table exists; every column resolves (sqlglot `qualify` against the live schema)
  5. no personal-data (PII) column is referenced anywhere, including through `SELECT *`
  6. the outermost query has a LIMIT no larger than `max_rows`
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterator, Mapping

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from .policy import (
    FORBIDDEN_FUNCTION_PREFIXES,
    FORBIDDEN_FUNCTIONS,
    FORBIDDEN_NODES,
    PII_COLUMNS,
)

DIALECT = "duckdb"
Schema = Mapping[str, Mapping[str, str]]  # {table: {column: type}}

# Error kinds. "forbidden" is fatal (never retried); the others can be repaired.
KIND_SYNTAX = "syntax"
KIND_CATALOG = "catalog"
KIND_PII = "pii"
KIND_FORBIDDEN = "forbidden"


@dataclass
class ValidationResult:
    ok: bool
    sql: str = ""
    error: str = ""
    kind: str = ""
    limit_applied: bool = False
    tables: list[str] = field(default_factory=list)


def strip_code_fences(sql: str) -> str:
    """Remove ```sql fences and surrounding whitespace that LLMs sometimes add."""
    text = sql.strip()
    match = re.match(r"^```[a-zA-Z]*\s*\n?(.*?)\n?```$", text, flags=re.DOTALL)
    return (match.group(1) if match else text).strip()


def canonical_sql(sql: str) -> str:
    """Whitespace/case-insensitive form of a query, used to detect repeated repair attempts."""
    try:
        return sqlglot.parse_one(strip_code_fences(sql), read=DIALECT).sql(dialect=DIALECT)
    except SqlglotError:
        return re.sub(r"\s+", " ", strip_code_fences(sql)).strip().lower().rstrip(";")


def _lower_schema(schema: Schema) -> dict[str, dict[str, str]]:
    return {t.lower(): {c.lower(): ty for c, ty in cols.items()} for t, cols in schema.items()}


def _function_name(node: exp.Expression) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.name).lower()
    return node.sql_name().lower()


def _fail(kind: str, error: str) -> ValidationResult:
    return ValidationResult(ok=False, error=error, kind=kind)


def validate_sql(
    sql: str,
    schema: Schema,
    max_rows: int = 1000,
    pii_columns: Mapping[str, frozenset[str]] = PII_COLUMNS,
) -> ValidationResult:
    sql = strip_code_fences(sql or "")
    if not sql.strip(";").strip():
        return _fail(KIND_SYNTAX, "The query is empty.")
    schema_l = _lower_schema(schema)

    # 1. parse -----------------------------------------------------------------------------
    try:
        statements = [s for s in sqlglot.parse(sql, read=DIALECT) if s is not None]
    except SqlglotError as err:
        return _fail(KIND_SYNTAX, f"SQL syntax error: {str(err).splitlines()[0]}")
    if not statements:
        return _fail(KIND_SYNTAX, "The query is empty.")

    allowed_top = (exp.Select, exp.SetOperation)
    for statement in statements:
        if not isinstance(statement, allowed_top):
            return _fail(
                KIND_FORBIDDEN,
                f"Only read-only SELECT queries are allowed (got {type(statement).__name__.upper()}).",
            )
    if len(statements) > 1:
        return _fail(KIND_SYNTAX, "Only a single SQL statement is allowed; remove the extra statements.")
    tree = statements[0]

    # 2. forbidden nodes anywhere ----------------------------------------------------------
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            return _fail(
                KIND_FORBIDDEN,
                f"Write, DDL or administrative operation detected ({type(node).__name__.upper()}); "
                "only read-only SELECT queries are allowed.",
            )

    # 3. functions, table functions, qualified names ---------------------------------------
    for node in tree.find_all(exp.Func):
        name = _function_name(node)
        if name in FORBIDDEN_FUNCTIONS or name.startswith(FORBIDDEN_FUNCTION_PREFIXES):
            return _fail(KIND_FORBIDDEN, f"Function '{name}' is not allowed (file, system or settings access).")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    used_tables: list[str] = []
    for table in tree.find_all(exp.Table):
        if not isinstance(table.this, exp.Identifier):
            return _fail(KIND_FORBIDDEN, "Table functions (e.g. read_csv, range) are not allowed in FROM.")
        if table.db or table.catalog:
            return _fail(
                KIND_FORBIDDEN,
                f"Schema-qualified table '{table.sql(dialect=DIALECT)}' is not allowed; use the bare table name.",
            )
        name = table.name.lower()
        if name in cte_names:
            continue
        if name not in schema_l:
            return _fail(
                KIND_CATALOG,
                f"Table '{table.name}' does not exist. Available tables: {', '.join(sorted(schema_l))}.",
            )
        if name not in used_tables:
            used_tables.append(name)

    # 4. resolve every column against the live schema --------------------------------------
    try:
        qualified = qualify(
            tree.copy(), schema=schema_l, dialect=DIALECT, validate_qualify_columns=True
        )
        scopes = traverse_scope(qualified)
    except SqlglotError as err:
        return _fail(KIND_CATALOG, f"{str(err).splitlines()[0]} (check column names against the schema).")

    # 5. PII --------------------------------------------------------------------------------
    for column, table_name in iter_column_tables(scopes):
        if column.name.lower() in pii_columns.get(table_name, frozenset()):
            return _fail(
                KIND_PII,
                f"Column '{table_name}.{column.name}' contains personal data and may not be used "
                "(not even through SELECT * or in filters). Rewrite the query without it.",
            )

    # 6. row cap ----------------------------------------------------------------------------
    limit_applied = False
    existing = tree.args.get("limit")
    existing_value = existing.expression if existing is not None else None
    within_cap = (
        isinstance(existing_value, exp.Literal)
        and not existing_value.is_string
        and existing_value.name.isdigit()
        and int(existing_value.name) <= max_rows
    )
    if not within_cap:
        tree = tree.limit(max_rows, copy=False)
        limit_applied = True

    return ValidationResult(
        ok=True, sql=tree.sql(dialect=DIALECT), limit_applied=limit_applied, tables=used_tables
    )


def iter_column_tables(scopes) -> Iterator[tuple[exp.Column, str]]:
    """Yield (column, real_table_name) for every column that resolves to a base table.

    Columns that come from a CTE or subquery are skipped on purpose: the same column is already
    visited inside the scope where it is read from the real table.
    """
    for scope in scopes:
        for column in scope.columns:
            source = scope.sources.get(column.table)
            if isinstance(source, exp.Table):
                yield column, source.name.lower()


def extract_filter_literals(sql: str, schema: Schema) -> list[tuple[str, str]]:
    """Return unique (table, column) pairs that are compared against string literals.

    Example: `WHERE c.country = 'USA'` -> [("customers", "country")]. These are the columns whose
    real distinct values the repair step inspects when a query comes back empty.
    """
    schema_l = _lower_schema(schema)
    try:
        qualified = qualify(
            sqlglot.parse_one(strip_code_fences(sql), read=DIALECT),
            schema=schema_l, dialect=DIALECT, validate_qualify_columns=True,
        )
        scopes = traverse_scope(qualified)
    except SqlglotError:
        return []

    table_of = {id(col): tbl for col, tbl in iter_column_tables(scopes)}

    def is_string_literal(node: exp.Expression | None) -> bool:
        return isinstance(node, exp.Literal) and node.is_string

    pairs: list[tuple[str, str]] = []

    def add(column: exp.Expression | None) -> None:
        if isinstance(column, exp.Column) and id(column) in table_of:
            pair = (table_of[id(column)], column.name.lower())
            if pair[1] in schema_l.get(pair[0], {}) and pair not in pairs:
                pairs.append(pair)

    for node in qualified.find_all(exp.EQ, exp.NEQ, exp.Like, exp.ILike):
        if is_string_literal(node.expression):
            add(node.this)
        elif is_string_literal(node.this):
            add(node.expression)
    for node in qualified.find_all(exp.In):
        if any(is_string_literal(item) for item in node.expressions):
            add(node.this)
    return pairs
