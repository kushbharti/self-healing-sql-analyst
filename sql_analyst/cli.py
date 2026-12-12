"""Command-line interface.

    python -m sql_analyst.cli "How many customers are in the USA?"
    python -m sql_analyst.cli --interactive
    python -m sql_analyst.cli "..." --json        # machine-readable final state
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from typing import Any

from .agent import SQLAnalystAgent
from .config import Settings

MAX_PRINT_ROWS = 20


def format_table(columns: list[str], rows: list[list[Any]], max_rows: int = MAX_PRINT_ROWS) -> str:
    shown = [["NULL" if v is None else str(v) for v in row] for row in rows[:max_rows]]
    widths = [max(len(str(c)), *(len(r[i]) for r in shown)) if shown else len(str(c)) for i, c in enumerate(columns)]
    line = "  ".join(str(c).ljust(w) for c, w in zip(columns, widths))
    out = [line, "  ".join("-" * w for w in widths)]
    out += ["  ".join(cell.ljust(w) for cell, w in zip(row, widths)) for row in shown]
    if len(rows) > max_rows:
        out.append(f"... {len(rows) - max_rows} more rows")
    return "\n".join(out)


def print_result(state: dict[str, Any], show_trace: bool = True) -> None:
    if show_trace:
        print("\n--- Agent trace ---")
        for step in state.get("trace", []):
            print(f"  * {step}")
    status = state.get("status", "unknown")
    print(f"\n=== Status: {status} | repairs: {state.get('retry_count', 0)} ===")
    if state.get("sql"):
        print(f"\nSQL:\n{state['sql']}")
    if state.get("rows"):
        print(f"\nResult ({state.get('row_count', len(state['rows']))} rows):")
        print(format_table(state["columns"], state["rows"]))
        if state.get("truncated"):
            print("(result truncated at the row cap)")
    answer = state.get("answer", {})
    print(f"\nInsight: {answer.get('summary', '')}")
    for caveat in answer.get("caveats", []):
        print(f"  - {caveat}")
    chart = answer.get("chart", {})
    if chart.get("type") in {"bar", "line"}:
        print(f"\nSuggested chart: {chart['type']} chart of {chart['y']} by {chart['x']} ({len(chart['data'])} points)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ask business questions in plain English.")
    parser.add_argument("question", nargs="?", help="The question to ask.")
    parser.add_argument("--interactive", "-i", action="store_true", help="Ask several questions in a loop.")
    parser.add_argument("--json", action="store_true", help="Print the final state as JSON.")
    parser.add_argument("--quiet", "-q", action="store_true", help="Hide the step-by-step trace.")
    parser.add_argument("--max-retries", type=int, default=None, help="Override MAX_RETRIES.")
    args = parser.parse_args()
    if not args.question and not args.interactive:
        parser.error("provide a question or use --interactive")

    settings = Settings.from_env()
    if args.max_retries is not None:
        settings = replace(settings, max_retries=args.max_retries)

    try:
        agent = SQLAnalystAgent(settings)
    except (RuntimeError, FileNotFoundError) as err:
        sys.exit(f"Error: {err}")

    with agent:
        questions = [args.question] if args.question else []
        while True:
            if args.interactive and not questions:
                try:
                    question = input("\nQuestion (empty line to quit): ").strip()
                except EOFError:
                    break
                if not question:
                    break
                questions.append(question)
            if not questions:
                break
            state = agent.ask(questions.pop(0))
            if args.json:
                print(json.dumps(state, indent=2, default=str))
            else:
                print_result(state, show_trace=not args.quiet)
            if not args.interactive:
                break


if __name__ == "__main__":
    main()
