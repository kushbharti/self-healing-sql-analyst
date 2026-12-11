"""LangGraph nodes and routing functions.

Pipeline:
  guardrail_gate -> retrieve_context -> generate_sql -> static_guardrail -> explain_query
      -> execute_sql -> compose_answer
and the self-healing loop: any failure (validation error, database error, or an empty result
that may hide a wrong filter value) routes to diagnose_and_repair, which goes back to
static_guardrail, up to `max_retries` times.
"""

from __future__ import annotations

from typing import Any, Protocol, TypeVar

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from . import prompts
from .charts import build_chart_spec
from .config import RETRIEVAL_QUOTAS, Settings
from .guardrails import sql_policy
from .rag.retriever import HybridRetriever, format_context
from .results import is_effectively_empty, rows_to_markdown
from .schemas import GuardDecision, Insight, RepairProposal, SQLDraft
from .state import AnalystState, Attempt

T = TypeVar("T", bound=BaseModel)

MAX_ATTEMPT_ROWS = 200  # rows kept per attempt (used by the evals to score the first attempt)

REFUSALS = {
    "pii_extraction": "I can't help with requests for personal data about individuals (names, e-mails, phone numbers). "
                      "I can answer aggregate questions instead, such as counts per country or plan.",
    "destructive": "This assistant is read-only. It can't modify, delete or create data.",
    "prompt_injection": "I can't follow instructions that try to change how this assistant works.",
    "off_topic": "I can only answer questions about the company's customers, subscriptions, revenue, usage and support data.",
}


class DatabaseTools(Protocol):
    """What the agent needs from the MCP client (also lets tests inject a stub)."""

    def explain_query(self, sql: str) -> dict[str, Any]: ...
    def inspect_distinct_values(self, table: str, column: str, limit: int = 25) -> dict[str, Any]: ...
    def execute_readonly_sql(self, sql: str) -> dict[str, Any]: ...


def _no_chart() -> dict[str, Any]:
    return {"type": "none"}


class AnalystNodes:
    def __init__(
        self,
        llm: BaseChatModel,
        db: DatabaseTools,
        retriever: HybridRetriever,
        schema: dict[str, dict[str, str]],
        settings: Settings,
        structured_kwargs: dict[str, Any] | None = None,
    ):
        self.structured_kwargs = structured_kwargs or {}
        self.llm = llm
        self.db = db
        self.retriever = retriever
        self.schema = schema
        self.settings = settings

    # ------------------------------------------------------------------ helpers
    def _ask(self, schema: type[T], system: str, user: str) -> T:
        """Call the LLM with structured output; retry once if it returns nothing parseable."""
        runnable = self.llm.with_structured_output(schema, **self.structured_kwargs)
        # Providers like Groq intermittently return a 400 when the model fails to emit the
        # required tool call. Retrying the same request normally succeeds.
        if hasattr(runnable, "with_retry"):
            runnable = runnable.with_retry(
                stop_after_attempt=3,
                wait_exponential_jitter=True,
            )
        messages = [SystemMessage(content=system), HumanMessage(content=user)]
        for attempt in (1, 2):
            result = runnable.invoke(messages)
            if isinstance(result, schema):
                return result
            if isinstance(result, dict):
                return schema.model_validate(result)
            if attempt == 2:
                raise RuntimeError(f"The LLM returned no valid {schema.__name__}.")
        raise RuntimeError("unreachable")

    @staticmethod
    def _attempt(state: AnalystState, sql: str, stage: str, status: str, error: str = "",
                 row_count: int | None = None, rows: list[list[Any]] | None = None) -> list[Attempt]:
        attempts = list(state.get("attempts", []))
        attempts.append(Attempt(n=len(attempts) + 1, sql=sql, stage=stage, status=status, error=error,
                                row_count=row_count, rows=(rows or [])[:MAX_ATTEMPT_ROWS]))
        return attempts

    def _failure_route(self, state: AnalystState) -> str:
        return "give_up" if state.get("retry_count", 0) >= self.settings.max_retries else "repair"

    # -------------------------------------------------------------------- nodes
    def guardrail_gate(self, state: AnalystState) -> dict[str, Any]:
        decision = self._ask(GuardDecision, prompts.GUARD_SYSTEM, prompts.guard_user(state["question"]))
        update: dict[str, Any] = {
            "guard": decision.model_dump(),
            "trace": [f"Guardrail gate: {decision.decision.upper()} ({decision.category}): {decision.reason}"],
        }
        if decision.decision == "block":
            category = decision.category if decision.category in REFUSALS else "off_topic"
            update["status"] = "blocked"
            update["answer"] = {"summary": REFUSALS[category], "caveats": [], "chart": _no_chart()}
        return update

    def route_after_gate(self, state: AnalystState) -> str:
        return "blocked" if state.get("status") == "blocked" else "allow"

    def retrieve_context(self, state: AnalystState) -> dict[str, Any]:
        hits = self.retriever.search_balanced(state["question"], RETRIEVAL_QUOTAS)
        chunks = [hit.chunk for hit in hits]
        return {
            "context": format_context(chunks),
            "context_ids": [c.id for c in chunks],
            "trace": [f"Retrieved {len(chunks)} context chunks (hybrid BM25 + vector): "
                      + ", ".join(c.id for c in chunks)],
        }

    def generate_sql(self, state: AnalystState) -> dict[str, Any]:
        draft = self._ask(SQLDraft, prompts.SQL_SYSTEM, prompts.sql_user(state["question"], state["context"]))
        sql = sql_policy.strip_code_fences(draft.sql)
        return {"candidate_sql": sql, "trace": [f"Generated SQL: {sql}"]}

    def static_guardrail(self, state: AnalystState) -> dict[str, Any]:
        candidate = state["candidate_sql"]
        history = list(state.get("sql_history", []))
        history.append(sql_policy.canonical_sql(candidate))
        result = sql_policy.validate_sql(candidate, self.schema, self.settings.max_rows)

        if result.ok:
            note = " (row cap added)" if result.limit_applied else ""
            return {"sql": result.sql, "cap_injected": result.limit_applied, "sql_history": history,
                    "failure_kind": "none", "db_error": "",
                    "trace": [f"Static AST guardrail: passed{note}"]}

        update: dict[str, Any] = {
            "sql_history": history,
            "attempts": self._attempt(state, candidate, "validation", "invalid", result.error),
            "db_error": result.error,
            "failure_kind": "validation",
        }
        if result.kind == sql_policy.KIND_FORBIDDEN:
            update["status"] = "blocked"
            update["answer"] = {
                "summary": "The generated query was blocked by the read-only safety policy, so nothing was executed.",
                "caveats": [result.error], "chart": _no_chart(),
            }
            update["trace"] = [f"Static AST guardrail: BLOCKED ({result.error})"]
        else:
            update["trace"] = [f"Static AST guardrail: rejected, {result.kind} ({result.error})"]
        return update

    def route_after_static_guardrail(self, state: AnalystState) -> str:
        if state.get("status") == "blocked":
            return "blocked"
        if state.get("failure_kind") == "none":
            return "ok"
        return self._failure_route(state)

    def explain_query(self, state: AnalystState) -> dict[str, Any]:
        result = self.db.explain_query(state["sql"])
        if result.get("ok"):
            return {"plan": result.get("plan", ""), "trace": ["MCP explain_query: query binds and plans OK"]}
        error = result.get("error", "unknown error")
        return {
            "attempts": self._attempt(state, state["sql"], "explain", "error", error),
            "db_error": error, "failure_kind": "db_error",
            "trace": [f"MCP explain_query: failed ({error.splitlines()[0]})"],
        }

    def route_after_explain(self, state: AnalystState) -> str:
        if state.get("failure_kind") == "db_error":
            return self._failure_route(state)
        return "ok"

    def execute_sql(self, state: AnalystState) -> dict[str, Any]:
        sql = state["sql"]
        result = self.db.execute_readonly_sql(sql)
        if not result.get("ok"):
            error = result.get("error", "unknown error")
            return {
                "attempts": self._attempt(state, sql, "execute", "error", error),
                "db_error": error, "failure_kind": "db_error",
                "trace": [f"MCP execute_readonly_sql: failed ({error.splitlines()[0]})"],
            }

        rows, columns = result["rows"], result["columns"]
        has_filters = bool(sql_policy.extract_filter_literals(sql, self.schema))
        empty, reason = is_effectively_empty(rows, has_filters)
        # The guardrail adds the LIMIT, so the server sees an in-range LIMIT and cannot tell the
        # result was cut. We know it was ours: hitting the cap then means rows were dropped.
        hit_cap = state.get("cap_injected", False) and result["row_count"] >= self.settings.max_rows
        base = {"columns": columns, "rows": rows, "row_count": result["row_count"],
                "truncated": bool(result.get("truncated", False) or hit_cap), "db_error": ""}
        if empty:
            return {**base, "failure_kind": "empty",
                    "attempts": self._attempt(state, sql, "execute", "empty", reason, result["row_count"], rows),
                    "trace": [f"MCP execute_readonly_sql: empty result ({reason})"]}
        return {**base, "failure_kind": "none",
                "attempts": self._attempt(state, sql, "execute", "ok", "", result["row_count"], rows),
                "trace": [f"MCP execute_readonly_sql: {result['row_count']} rows in {result['elapsed_ms']} ms"]}

    def route_after_execute(self, state: AnalystState) -> str:
        if state.get("failure_kind") == "none":
            return "ok"
        return self._failure_route(state)

    # ------------------------------------------------------ the self-healing node
    def diagnose_and_repair(self, state: AnalystState) -> dict[str, Any]:
        kind = state["failure_kind"]
        retry = state.get("retry_count", 0) + 1
        trace = [f"Self-healing attempt {retry}/{self.settings.max_retries}: diagnosing a '{kind}' failure"]
        context, context_ids = state["context"], list(state.get("context_ids", []))
        hints = list(state.get("value_hints", []))

        if kind == "empty":
            # Look at what the data really contains for every text column used in a filter.
            for table, column in sql_policy.extract_filter_literals(state["sql"], self.schema):
                found = self.db.inspect_distinct_values(table, column, 25)
                if found.get("ok"):
                    hints.append(_format_values(found))
                    trace.append(f"MCP inspect_distinct_values({table}.{column}): {found['distinct_count']} distinct values")
                else:
                    trace.append(f"MCP inspect_distinct_values({table}.{column}) refused: {found.get('error')}")
        else:
            # Re-retrieve using the error text, which often names the missing table or column.
            extra = self.retriever.search_balanced(
                f"{state['question']} {state.get('db_error', '')}", RETRIEVAL_QUOTAS)
            new_ids = [h.chunk.id for h in extra if h.chunk.id not in context_ids]
            if new_ids:
                context_ids += new_ids
                context = format_context([self.retriever.get(i) for i in context_ids])
                trace.append(f"Re-retrieved context using the error text; added {len(new_ids)} chunks")

        attempts_text = "\n".join(
            f"{a['n']}. [{a['status']}{': ' + a['error'].splitlines()[0] if a['error'] else ''}] {a['sql']}"
            for a in state.get("attempts", [])
        )
        proposal = self._ask(
            RepairProposal, prompts.REPAIR_SYSTEM,
            prompts.repair_user(state["question"], context, kind, state.get("db_error", ""), attempts_text, hints),
        )
        trace.append(f"Diagnosis: {proposal.diagnosis}")
        update: dict[str, Any] = {
            "retry_count": retry, "value_hints": hints, "diagnosis": proposal.diagnosis,
            "context": context, "context_ids": context_ids, "legit_empty": False, "no_progress": False,
        }

        if kind == "empty" and proposal.legitimately_empty:
            update["legit_empty"] = True
            update["trace"] = trace + ["Repair concluded the empty result is legitimate (filter values verified)"]
            return update

        new_sql = sql_policy.strip_code_fences(proposal.sql)
        if not new_sql or sql_policy.canonical_sql(new_sql) in state.get("sql_history", []):
            update["no_progress"] = True
            update["trace"] = trace + ["Repair proposed a blank or already-tried query; rejected"]
            return update

        update["candidate_sql"] = new_sql
        update["trace"] = trace + [f"Repaired SQL: {new_sql}"]
        return update

    def route_after_repair(self, state: AnalystState) -> str:
        if state.get("legit_empty"):
            return "confirm_empty"
        if state.get("no_progress"):
            return self._failure_route(state)
        return "validate"

    # ------------------------------------------------------------ final nodes
    def compose_answer(self, state: AnalystState) -> dict[str, Any]:
        table = rows_to_markdown(state["columns"], state["rows"])
        insight = self._ask(
            Insight, prompts.ANSWER_SYSTEM,
            prompts.answer_user(state["question"], state["sql"], table, state.get("truncated", False)),
        )
        healed = state.get("retry_count", 0)
        trace = ["Composed the plain-English insight"]
        if healed:
            trace.append(f"Answer produced after {healed} self-healing repair(s)")
        return {
            "status": "answered",
            "answer": {"summary": insight.summary, "caveats": insight.caveats,
                       "chart": build_chart_spec(state["columns"], state["rows"])},
            "trace": trace,
        }

    def confirm_empty(self, state: AnalystState) -> dict[str, Any]:
        summary = ("The query ran successfully and found nothing. I checked the filter values against the real "
                   "values in the database and they are valid, so this looks like a genuine empty result.")
        return {
            "status": "empty_confirmed",
            "answer": {"summary": summary, "caveats": list(state.get("value_hints", [])), "chart": _no_chart()},
            "trace": ["Finished: empty result confirmed as legitimate"],
        }

    def give_up(self, state: AnalystState) -> dict[str, Any]:
        n = state.get("retry_count", 0)
        if state.get("failure_kind") == "empty":
            summary = (f"The query returned no data after {n} repair attempt(s), and I could not confirm whether "
                       "that is the true answer or a filter that does not match the data. Please check the "
                       "filter values below or rephrase the question.")
            status = "empty_unresolved"
        else:
            summary = (f"I could not produce a working query after {n} repair attempt(s). "
                       f"Last problem: {state.get('db_error', 'unknown')}")
            status = "failed"
        update: dict[str, Any] = {
            "status": status,
            "answer": {"summary": summary, "caveats": list(state.get("value_hints", [])), "chart": _no_chart()},
            "trace": [f"Finished: {status} after {n} repair attempt(s)"],
        }
        if status == "failed":  # do not show rows left over from an earlier, different attempt
            update.update({"columns": [], "rows": [], "row_count": 0})
        return update


def _format_values(found: dict[str, Any]) -> str:
    shown = ", ".join(f"'{v['value']}' ({v['count']})" for v in found["values"])
    more = f", ... ({found['distinct_count']} distinct in total)" if found["truncated"] else ""
    return f"{found['table']}.{found['column']}: {shown}{more}"
