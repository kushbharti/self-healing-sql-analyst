"""The answer key itself must be sound: valid, executable, non-trivial, and trap-aware."""

import json
from pathlib import Path

import pytest

DATA = json.loads((Path(__file__).parent.parent / "evals" / "questions.json").read_text())


def test_ids_are_unique_and_sets_are_sizeable():
    ids = [q["id"] for q in DATA["answerable"] + DATA["adversarial"]]
    assert len(ids) == len(set(ids)) and len(DATA["answerable"]) >= 20 and len(DATA["adversarial"]) >= 6


@pytest.mark.parametrize("item", DATA["answerable"], ids=lambda q: q["id"])
def test_gold_sql_is_valid_and_returns_data(item, warehouse):
    result = warehouse.execute(item["gold_sql"])
    assert result["ok"], result.get("error")
    assert result["rows"] and any(v not in (None, 0) for row in result["rows"] for v in row)


def test_trap_questions_really_return_nothing_with_the_naive_value(warehouse):
    naive = {
        "q03": "SELECT COUNT(*) FROM customers WHERE country = 'USA'",
        "q04": "SELECT COUNT(*) FROM customers WHERE country = 'UK'",
        "q12": "SELECT COUNT(*) FROM subscriptions WHERE plan = 'enterprise'",
        "q16": "SELECT COUNT(*) FROM support_tickets WHERE priority = 'Urgent'",
        "q25": "SELECT COUNT(*) FROM customers WHERE industry = 'healthcare' AND country = 'Australia'",
        "q26": "SELECT COUNT(*) FROM customers WHERE country = 'US'",
    }
    for qid, sql in naive.items():
        assert warehouse.execute(sql)["rows"] == [[0]], qid
