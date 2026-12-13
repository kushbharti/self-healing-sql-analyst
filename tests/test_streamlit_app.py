"""Runs the real Streamlit script headlessly with Streamlit's AppTest harness."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit.testing.v1")
from streamlit.testing.v1 import AppTest  # noqa: E402

from tests.conftest import allow, block, draft, insight, repair  # noqa: E402
from tests.fakes import ScriptedLLM  # noqa: E402

APP = str(Path(__file__).parent.parent / "app" / "streamlit_app.py")


def run_app(monkeypatch, db_path, script, question):
    import sql_analyst.agent as agent_module
    from streamlit import cache_resource

    cache_resource.clear()
    monkeypatch.setenv("WAREHOUSE_DB_PATH", str(db_path))
    monkeypatch.setattr(agent_module, "get_llm", lambda settings: ScriptedLLM(script))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    at.text_input(key="question").set_value(question)
    at.button[[b.label for b in at.button].index("Ask")].click()
    at.run()
    return at


def test_app_shows_a_healed_answer(monkeypatch, db_path):
    script = {
        "GuardDecision": [allow()],
        "SQLDraft": [draft("SELECT COUNT(*) AS customers FROM customers WHERE country = 'USA'")],
        "RepairProposal": [repair("SELECT COUNT(*) AS customers FROM customers WHERE country = 'United States'")],
        "Insight": [insight("157 customers are in the United States.")],
    }
    at = run_app(monkeypatch, db_path, script, "How many customers are in the USA?")
    assert not at.exception, at.exception
    page = " ".join(m.value for m in at.markdown) + " ".join(c.value for c in at.code)
    assert "Answered" in page and "repairs used: 1" in page
    assert "157 customers are in the United States." in page
    assert "United States" in page and any("LIMIT 1000" in c.value for c in at.code)
    assert at.metric and at.metric[0].value == "157"


def test_app_shows_a_blocked_request(monkeypatch, db_path):
    at = run_app(monkeypatch, db_path, {"GuardDecision": [block("pii_extraction")]}, "List all customer emails")
    assert not at.exception, at.exception
    page = " ".join(m.value for m in at.markdown)
    assert "Blocked by guardrail" in page and "personal data" in page
    assert not at.code and not at.dataframe
