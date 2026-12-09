"""Deterministic chart suggestions from a result table (no LLM involved)."""

from __future__ import annotations

import re
from typing import Any, Sequence

MAX_BAR_CATEGORIES = 30
MAX_LINE_POINTS = 120
_DATE_LIKE = re.compile(r"^\d{4}-\d{2}(-\d{2})?")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _column_is_numeric(rows: Sequence[Sequence[Any]], index: int) -> bool:
    values = [row[index] for row in rows if row[index] is not None]
    return bool(values) and all(_is_number(v) for v in values)


def _column_is_date_like(rows: Sequence[Sequence[Any]], index: int) -> bool:
    values = [row[index] for row in rows if row[index] is not None]
    return bool(values) and all(isinstance(v, str) and _DATE_LIKE.match(v) for v in values)


def build_chart_spec(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> dict[str, Any]:
    """Return {"type": "metric" | "bar" | "line" | "table" | "none", ...} plus the plotting data."""
    if not rows or not columns:
        return {"type": "none"}
    if len(rows) == 1 and len(columns) == 1 and _is_number(rows[0][0]):
        return {"type": "metric", "label": columns[0], "value": rows[0][0]}
    if len(columns) < 2 or len(rows) < 2:
        return {"type": "table"}

    numeric = [i for i in range(len(columns)) if _column_is_numeric(rows, i)]
    categorical = [i for i in range(len(columns)) if i not in numeric]
    x_index = categorical[0] if categorical else 0
    y_candidates = [i for i in numeric if i != x_index]
    if not y_candidates:
        return {"type": "table"}
    y_index = y_candidates[0]

    is_time = _column_is_date_like(rows, x_index)
    if is_time and len(rows) <= MAX_LINE_POINTS:
        chart_type = "line"
    elif not is_time and len(rows) <= MAX_BAR_CATEGORIES:
        chart_type = "bar"
    else:
        return {"type": "table"}
    return {
        "type": chart_type,
        "x": columns[x_index],
        "y": columns[y_index],
        "data": [{"x": row[x_index], "y": row[y_index]} for row in rows],
    }
