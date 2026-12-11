"""High-level entry point that wires the MCP client, retriever, LLM and graph together."""

from __future__ import annotations

from typing import Any, Iterator

from langchain_core.language_models.chat_models import BaseChatModel

from .config import Settings
from .graph import build_graph
from .llm import get_llm
from .mcp_client import MCPDatabaseClient
from .nodes import AnalystNodes
from .rag import HybridRetriever, load_knowledge_chunks
from .state import AnalystState

# Worst case is about 6 node visits per repair round plus the straight-line path.
RECURSION_LIMIT = 80


class SQLAnalystAgent:
    """Usage:
        with SQLAnalystAgent() as agent:
            result = agent.ask("How many customers are in the USA?")
    """

    def __init__(self, settings: Settings | None = None, llm: BaseChatModel | None = None):
        self.settings = settings or Settings.from_env()
        if not self.settings.db_path.exists():
            raise FileNotFoundError(
                f"Warehouse file not found: {self.settings.db_path}. "
                "Create the demo database with: python -m sql_analyst.demo_data"
            )
        self.llm = llm or get_llm(self.settings)
        self.db = MCPDatabaseClient(
            self.settings.db_path, self.settings.max_rows, self.settings.query_timeout_s
        ).start()
        try:
            self.schema = self.db.get_schema()
            chunks = load_knowledge_chunks(self.settings.knowledge_dir, self.schema)
            self.retriever = HybridRetriever(chunks)
            # Recent Claude models do not support forced tool calling, so use native structured outputs.
            if self.settings.llm_provider == "anthropic":
                structured = {"method": self.settings.anthropic_structured_method}
            elif self.settings.llm_provider == "compat":
                # Tool calling is the most widely supported structured-output route on compatible endpoints.
                structured = {"method": "function_calling"}
            else:
                structured = {}
            nodes = AnalystNodes(self.llm, self.db, self.retriever, self.schema, self.settings, structured)
            self.graph = build_graph(nodes)
        except Exception:
            self.db.close()
            raise

    @staticmethod
    def initial_state(question: str) -> AnalystState:
        return {
            "question": question.strip(), "retry_count": 0, "sql_history": [], "attempts": [],
            "value_hints": [], "trace": [], "failure_kind": "none",
        }

    def ask(self, question: str) -> AnalystState:
        """Run the whole graph and return the final state."""
        return self.graph.invoke(self.initial_state(question), {"recursion_limit": RECURSION_LIMIT})

    def stream(self, question: str) -> Iterator[tuple[str, dict[str, Any]]]:
        """Yield (node_name, state_update) as each node finishes (used by the UI)."""
        for chunk in self.graph.stream(
            self.initial_state(question), {"recursion_limit": RECURSION_LIMIT}, stream_mode="updates"
        ):
            for node_name, update in chunk.items():
                yield node_name, update

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "SQLAnalystAgent":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()
