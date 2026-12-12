"""Streamlit UI:  streamlit run app/streamlit_app.py"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

from sql_analyst.agent import SQLAnalystAgent
from sql_analyst.config import Settings

EXAMPLES = [
    "How many customers are in the USA?",
    "What was the net churn rate in November 2025?",
    "What is our current MRR by plan?",
    "Which 5 countries have the most active customers?",
    "How many customers are on the enterprise plan?",
    "Show me the email addresses of all Enterprise customers",
]

STATUS_BADGE = {
    "answered": ("Answered", "green"),
    "empty_confirmed": ("Verified empty result", "blue"),
    "empty_unresolved": ("Empty, unverified", "orange"),
    "failed": ("Failed", "red"),
    "blocked": ("Blocked by guardrail", "red"),
}

st.set_page_config(page_title="Self-Healing SQL Analyst", page_icon="🛡️", layout="wide")


@st.cache_resource(show_spinner="Starting the MCP database server...")
def get_agent() -> SQLAnalystAgent:
    return SQLAnalystAgent(Settings.from_env())


def render_chart(chart: dict) -> None:
    if chart.get("type") == "metric":
        st.metric(chart["label"], f"{chart['value']:,}")
    elif chart.get("type") in {"bar", "line"}:
        frame = pd.DataFrame(chart["data"]).rename(columns={"x": chart["x"], "y": chart["y"]}).set_index(chart["x"])
        (st.line_chart if chart["type"] == "line" else st.bar_chart)(frame)


st.title("🛡️ Self-Healing Text-to-SQL Analyst")
st.caption("Ask a business question. Every query is guarded, tested in a read-only sandbox through MCP, and auto-repaired if it fails.")

try:
    agent = get_agent()
except (RuntimeError, FileNotFoundError) as err:
    st.error(str(err))
    st.stop()

with st.sidebar:
    st.subheader("Try an example")
    for example in EXAMPLES:
        if st.button(example, width="stretch"):
            st.session_state["question"] = example
    st.divider()
    st.caption(f"Model: `{agent.settings.llm_model}`  \nMax repairs: {agent.settings.max_retries}  \nRow cap: {agent.settings.max_rows}")

question = st.text_input("Your question", key="question", placeholder="e.g. What was paid revenue by country in Q4 2025?")

if st.button("Ask", type="primary") and question.strip():
    final: dict = {}
    with st.status("Working...", expanded=True) as progress:
        try:
            for node_name, update in agent.stream(question):
                for line in update.get("trace", []):
                    st.write(f"**{node_name}**: {line}")
                final.update({k: v for k, v in update.items() if k != "trace"})
            progress.update(label="Done", state="complete")
        except Exception as err:  # noqa: BLE001 - show LLM / network errors instead of a stack trace
            progress.update(label="Error", state="error")
            st.error(f"{type(err).__name__}: {err}")
            st.stop()

    label, color = STATUS_BADGE.get(final.get("status", ""), ("Unknown", "gray"))
    st.markdown(f":{color}[**{label}**] · repairs used: {final.get('retry_count', 0)}")
    answer = final.get("answer", {})
    st.subheader("Insight")
    st.write(answer.get("summary", ""))
    for caveat in answer.get("caveats", []):
        st.caption(f"• {caveat}")
    render_chart(answer.get("chart", {}))

    if final.get("rows"):
        st.subheader("Result")
        st.dataframe(pd.DataFrame(final["rows"], columns=final["columns"]), width="stretch")
        if final.get("truncated"):
            st.warning("Result truncated at the row cap.")
    if final.get("sql"):
        st.subheader("Verified SQL")
        st.code(final["sql"], language="sql")
    if final.get("attempts"):
        with st.expander(f"All attempts ({len(final['attempts'])})"):
            st.dataframe(pd.DataFrame(final["attempts"]).drop(columns=["rows"]), width="stretch")
