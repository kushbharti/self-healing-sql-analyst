import json
import re
from pathlib import Path

import pytest

from sql_analyst.config import AS_OF_DATE, RETRIEVAL_QUOTAS, Settings
from sql_analyst.guardrails.sql_policy import validate_sql
from sql_analyst.rag import HybridRetriever, load_knowledge_chunks
from sql_analyst.rag.retriever import format_context, tokenize

KNOWLEDGE = Settings.from_env().knowledge_dir
QUESTIONS = json.loads((Path(__file__).parent.parent / "evals" / "questions.json").read_text())


@pytest.fixture(scope="module")
def chunks(schema):
    return load_knowledge_chunks(KNOWLEDGE, schema)


@pytest.fixture(scope="module")
def retriever(chunks):
    return HybridRetriever(chunks)


def test_chunk_kinds_and_counts(chunks, schema):
    kinds = [c.kind for c in chunks]
    assert kinds.count("schema") == len(schema) == 5
    assert kinds.count("glossary") >= 10 and kinds.count("example") == 8
    assert len({c.id for c in chunks}) == len(chunks)


def test_every_table_and_column_is_documented_in_the_notes(chunks, schema):
    by_id = {c.id: c.text for c in chunks}
    for table, columns in schema.items():
        text = by_id[f"schema:{table}"]
        for column in columns:
            assert re.search(rf"- {column}:", text), f"{table}.{column} missing from schema_notes.md"


def test_glossary_is_consistent_with_the_reference_date():
    glossary = (KNOWLEDGE / "business_glossary.md").read_text()
    assert AS_OF_DATE in glossary and "CURRENT_DATE" in glossary  # the rule against it is stated


def test_pii_columns_are_marked_as_personal_data_in_the_notes():
    notes = (KNOWLEDGE / "schema_notes.md").read_text()
    for column in ("contact_name", "email", "phone"):
        assert re.search(rf"- {column}: PERSONAL DATA", notes)


def test_golden_queries_validate_and_execute(warehouse, schema):
    golden = json.loads((KNOWLEDGE / "golden_queries.json").read_text())
    assert len(golden) == 8
    for example in golden:
        assert validate_sql(example["sql"], schema).ok, example["question"]
        result = warehouse.execute(example["sql"])
        assert result["ok"] and result["rows"], example["question"]


def test_eval_questions_do_not_duplicate_golden_examples():
    golden = {g["question"].lower() for g in json.loads((KNOWLEDGE / "golden_queries.json").read_text())}
    for item in QUESTIONS["answerable"]:
        assert item["question"].lower() not in golden, "eval question leaked into the golden examples"


def test_schema_recall_on_all_eval_questions(retriever):
    """Every table needed by a question must be in the retrieved context (deterministic, no LLM)."""
    misses = []
    for item in QUESTIONS["answerable"]:
        ids = {h.chunk.id for h in retriever.search_balanced(item["question"], RETRIEVAL_QUOTAS)}
        missing = [t for t in item["tables"] if f"schema:{t}" not in ids]
        if missing:
            misses.append((item["id"], missing))
    assert not misses, misses


@pytest.mark.parametrize("question,expected", [
    ("What was the net churn rate in November 2025?", "glossary:net-churn-rate-monthly-customer-churn-rate"),
    ("What is our ARPA?", "glossary:arpa-average-revenue-per-account"),
    ("current MRR by plan", "glossary:mrr-monthly-recurring-revenue"),
    ("how many active users last 30 days", "glossary:active-user-engaged-customer"),
    ("average customer lifetime in months", "glossary:customer-lifetime"),
])
def test_the_right_glossary_term_is_retrieved(retriever, question, expected):
    ids = [h.chunk.id for h in retriever.search_balanced(question, RETRIEVAL_QUOTAS)]
    assert expected in ids


def test_hybrid_search_uses_both_rankers(retriever):
    hits = retriever.search("churn_date customers", k=5)
    assert hits and hits[0].score >= hits[-1].score
    assert any(h.bm25_rank for h in hits) and any(h.vector_rank for h in hits)


def test_vector_side_tolerates_typos(retriever):
    ids = [h.chunk.id for h in retriever.search("custmers signup dates", k=3)]
    assert "schema:customers" in ids


def test_balanced_search_respects_quotas_and_falls_back_to_schema(retriever):
    hits = retriever.search_balanced("revenue", {"schema": 2, "glossary": 1})
    kinds = [h.chunk.kind for h in hits]
    assert kinds.count("schema") <= 2 and kinds.count("glossary") <= 1
    nonsense = retriever.search_balanced("zzzzqqqq", {"schema": 2})
    assert {h.chunk.kind for h in nonsense} == {"schema"} and len(nonsense) == 5


def test_format_context_orders_schema_first(chunks):
    text = format_context([c for c in chunks if c.kind in {"example", "schema"}][:1] + [chunks[0]])
    assert text.startswith("[schema]")


def test_tokenizer_splits_snake_case():
    assert {"churn_date", "churn", "date"} <= set(tokenize("churn_date"))


def test_empty_corpus_is_rejected():
    with pytest.raises(ValueError):
        HybridRetriever([])
