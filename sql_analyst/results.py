"""Small helpers for reading and presenting query results."""

from __future__ import annotations

from typing import Any, Sequence

MAX_PROMPT_ROWS = 25
MAX_CELL_CHARS = 80


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_effectively_empty(rows: Sequence[Sequence[Any]], has_literal_filters: bool) -> tuple[bool, str]:
    """Decide whether a result carries no information and may hide a wrong filter value.

    An empty result is not always `0 rows`: `SELECT COUNT(*) ... WHERE country = 'USA'` returns ONE
    row containing 0, and `SELECT SUM(...)` over no matches returns ONE row containing NULL.
    Both are "empty" in the sense that matters. A lone zero is only suspicious when the query
    filters on a text literal, because that is where a wrong spelling hides.
    """
    if not rows:
        return True, "the query returned no rows"
    if len(rows) == 1:
        values = [v for v in rows[0] if v is not None]
        if not values:
            return True, "the only row contains NULL values (an aggregate over zero matching rows)"
        if has_literal_filters and all(_is_number(v) and v == 0 for v in values):
            return True, "the aggregate result is 0 while the query filters on text values"
    return False, ""


def _cell(value: Any) -> str:
    return " ".join(str(value).split())[:MAX_CELL_CHARS] if value is not None else "NULL"


def rows_to_markdown(columns: Sequence[str], rows: Sequence[Sequence[Any]], max_rows: int = MAX_PROMPT_ROWS) -> str:
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(_cell(v) for v in row) + " |" for row in rows[:max_rows]]
    if len(rows) > max_rows:
        lines.append(f"(showing the first {max_rows} of {len(rows)} rows)")
    return "\n".join(lines)
