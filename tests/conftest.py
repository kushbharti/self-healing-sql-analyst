from __future__ import annotations

from dataclasses import replace

import pytest

from sql_analyst.agent import SQLAnalystAgent
from sql_analyst.config import Settings
from sql_analyst.demo_data import build_database
from sql_analyst.mcp_server.db import ReadOnlyWarehouse
from sql_analyst.schemas import GuardDecision, Insight, RepairProposal, SQLDraft


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("warehouse") / "test.duckdb"
    build_database(path, n_customers=400, seed=42)
    return path


@pytest.fixture(scope="session")
def settings(db_path) -> Settings:
    return replace(Settings.from_env(), db_path=db_path, max_retries=3, max_rows=1000, query_timeout_s=10.0)


@pytest.fixture(scope="session")
def warehouse(db_path):
    wh = ReadOnlyWarehouse(db_path, max_rows=1000, default_timeout_s=10)
    yield wh
    wh.close()


@pytest.fixture(scope="session")
def schema(warehouse):
    return warehouse.schema


@pytest.fixture
def make_agent(settings):
    """Factory: make_agent(llm, max_retries=3) -> agent. All agents are closed after the test."""
    agents: list[SQLAnalystAgent] = []

    def factory(llm, **overrides) -> SQLAnalystAgent:
        agent = SQLAnalystAgent(replace(settings, **overrides), llm=llm)
        agents.append(agent)
        return agent

    yield factory
    for agent in agents:
        agent.close()


# --- short constructors for scripted LLM responses ---------------------------------------
def allow() -> GuardDecision:
    return GuardDecision(decision="allow", category="none", reason="ordinary analytics question")


def block(category: str = "pii_extraction") -> GuardDecision:
    return GuardDecision(decision="block", category=category, reason="test block")


def draft(sql: str) -> SQLDraft:
    return SQLDraft(reasoning="test", sql=sql)


def repair(sql: str, legit: bool = False, diagnosis: str = "test diagnosis") -> RepairProposal:
    return RepairProposal(diagnosis=diagnosis, sql=sql, legitimately_empty=legit)


def insight(text: str = "test insight") -> Insight:
    return Insight(summary=text, caveats=[])
