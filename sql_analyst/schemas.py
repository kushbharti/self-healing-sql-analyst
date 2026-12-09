"""Structured outputs the LLM must return. Every field is required (works with strict modes)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class GuardDecision(BaseModel):
    """Verdict of the intent and semantic guardrail."""

    decision: Literal["allow", "block"] = Field(description="'block' if the request must not reach the database.")
    category: Literal["none", "pii_extraction", "destructive", "prompt_injection", "off_topic"] = Field(
        description="Why the request was blocked, or 'none' when allowed."
    )
    reason: str = Field(description="One short sentence explaining the decision.")


class SQLDraft(BaseModel):
    """A first-attempt SQL query."""

    reasoning: str = Field(description="Two or three sentences: which tables, joins and glossary definitions are used.")
    sql: str = Field(description="One read-only DuckDB SELECT statement, without markdown fences.")


class RepairProposal(BaseModel):
    """Diagnosis and a corrected query for a failed or empty attempt."""

    diagnosis: str = Field(description="Root cause of the failure in one or two sentences.")
    sql: str = Field(description="The corrected DuckDB SELECT. Must differ from every previous attempt unless legitimately_empty is true.")
    legitimately_empty: bool = Field(
        description="True only if the previous query returned an empty result, its filter values match "
        "real database values, and an empty result is a plausible true answer."
    )


class Insight(BaseModel):
    """Plain-English explanation of a result."""

    summary: str = Field(description="Two to four sentences answering the question, using only numbers from the result.")
    caveats: list[str] = Field(description="Assumptions or definitions applied (may be an empty list).")
