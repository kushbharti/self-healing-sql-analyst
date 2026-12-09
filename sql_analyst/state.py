"""The LangGraph state: everything the agent knows while it works on one question."""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


class Attempt(TypedDict):
    """One candidate query and what happened to it."""

    n: int
    sql: str
    stage: str          # "validation" | "explain" | "execute"
    status: str         # "invalid" | "error" | "empty" | "ok"
    error: str
    row_count: int | None
    rows: list[list[Any]]   # result rows (capped) for attempts that executed; [] otherwise


class AnalystState(TypedDict, total=False):
    # input
    question: str
    # guardrail gate
    guard: dict[str, Any]
    # retrieval
    context: str
    context_ids: list[str]
    # SQL under work
    candidate_sql: str            # freshly generated or repaired, not yet validated
    sql: str                      # validated query that was sent to the database
    sql_history: list[str]        # canonical form of every candidate tried (stops loops)
    attempts: list[Attempt]       # one entry per candidate: where it stopped and why
    plan: str
    cap_injected: bool            # True when the guardrail (not the user's SQL) added the LIMIT
    # the self-healing loop
    failure_kind: str             # "none" | "validation" | "db_error" | "empty"
    db_error: str
    retry_count: int
    value_hints: list[str]        # real distinct values fetched through MCP
    diagnosis: str
    legit_empty: bool
    no_progress: bool
    # result
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    # output
    status: str                   # answered | empty_confirmed | empty_unresolved | failed | blocked
    answer: dict[str, Any]
    trace: Annotated[list[str], operator.add]   # human-readable log, appended by every node
