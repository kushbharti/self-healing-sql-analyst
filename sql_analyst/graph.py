"""Assemble the LangGraph state machine."""

from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from .nodes import AnalystNodes
from .state import AnalystState


def build_graph(nodes: AnalystNodes):
    graph = StateGraph(AnalystState)
    graph.add_node("guardrail_gate", nodes.guardrail_gate)
    graph.add_node("retrieve_context", nodes.retrieve_context)
    graph.add_node("generate_sql", nodes.generate_sql)
    graph.add_node("static_guardrail", nodes.static_guardrail)
    graph.add_node("explain_query", nodes.explain_query)
    graph.add_node("execute_sql", nodes.execute_sql)
    graph.add_node("diagnose_and_repair", nodes.diagnose_and_repair)
    graph.add_node("compose_answer", nodes.compose_answer)
    graph.add_node("confirm_empty", nodes.confirm_empty)
    graph.add_node("give_up", nodes.give_up)

    graph.add_edge(START, "guardrail_gate")
    graph.add_conditional_edges("guardrail_gate", nodes.route_after_gate,
                                {"allow": "retrieve_context", "blocked": END})
    graph.add_edge("retrieve_context", "generate_sql")
    graph.add_edge("generate_sql", "static_guardrail")
    graph.add_conditional_edges("static_guardrail", nodes.route_after_static_guardrail,
                                {"ok": "explain_query", "blocked": END,
                                 "repair": "diagnose_and_repair", "give_up": "give_up"})
    graph.add_conditional_edges("explain_query", nodes.route_after_explain,
                                {"ok": "execute_sql", "repair": "diagnose_and_repair", "give_up": "give_up"})
    graph.add_conditional_edges("execute_sql", nodes.route_after_execute,
                                {"ok": "compose_answer", "repair": "diagnose_and_repair", "give_up": "give_up"})
    graph.add_conditional_edges("diagnose_and_repair", nodes.route_after_repair,
                                {"validate": "static_guardrail", "confirm_empty": "confirm_empty",
                                 "repair": "diagnose_and_repair", "give_up": "give_up"})
    graph.add_edge("compose_answer", END)
    graph.add_edge("confirm_empty", END)
    graph.add_edge("give_up", END)
    return graph.compile()
