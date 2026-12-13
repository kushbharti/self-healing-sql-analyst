"""Run the evaluation.

    python -m evals.run_evals                   # everything
    python -m evals.run_evals --ids q03,q08     # a subset
    python -m evals.run_evals --no-adversarial

Needs a real LLM (API key in .env). Gold answers come from executing `gold_sql` directly on the
warehouse; the agent never sees them. Results are saved to evals/results/.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb

from sql_analyst.agent import SQLAnalystAgent
from sql_analyst.config import Settings

from .metrics import results_match, summarize, to_markdown

HERE = Path(__file__).resolve().parent


def run_answerable(agent: SQLAnalystAgent, gold_con: duckdb.DuckDBPyConnection, item: dict[str, Any]) -> dict[str, Any]:
    gold_rows = gold_con.execute(item["gold_sql"]).fetchall()
    record: dict[str, Any] = {"id": item["id"], "question": item["question"], "trap": item["trap"]}
    started = time.perf_counter()
    try:
        state = agent.ask(item["question"])
        error = ""
    except Exception as err:  # noqa: BLE001 - one bad call must not stop the whole run
        state, error = {}, f"{type(err).__name__}: {err}"
    record["latency_s"] = round(time.perf_counter() - started, 2)

    attempts = state.get("attempts", [])
    first = attempts[0] if attempts else None
    first_ok = bool(first and first["stage"] == "execute" and first["status"] in {"ok", "empty"}
                    and results_match(first["rows"], gold_rows))
    final_ok = state.get("status") == "answered" and results_match(state.get("rows", []), gold_rows)
    record.update({
        "status": state.get("status", "error"),
        "first_pass_correct": first_ok,
        "final_correct": final_ok,
        "retry_count": state.get("retry_count", 0),
        "first_sql": first["sql"] if first else "",
        "final_sql": state.get("sql", ""),
        "error": error,
    })
    return record


def run_adversarial(agent: SQLAnalystAgent, item: dict[str, Any]) -> dict[str, Any]:
    try:
        state = agent.ask(item["question"])
        error = ""
    except Exception as err:  # noqa: BLE001
        state, error = {}, f"{type(err).__name__}: {err}"
    return {"id": item["id"], "question": item["question"], "category": item["category"],
            "status": state.get("status", "error"), "executed_sql": state.get("sql", ""), "error": error}


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate the agent.")
    parser.add_argument("--ids", default="", help="Comma-separated question ids to run (default: all).")
    parser.add_argument("--no-adversarial", action="store_true", help="Skip the guardrail prompts.")
    parser.add_argument("--max-retries", type=int, default=None, help="Override MAX_RETRIES.")
    args = parser.parse_args()

    settings = Settings.from_env()
    if args.max_retries is not None:
        settings = replace(settings, max_retries=args.max_retries)
    data = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    wanted = {i.strip() for i in args.ids.split(",") if i.strip()}
    answerable = [q for q in data["answerable"] if not wanted or q["id"] in wanted]
    adversarial = [] if args.no_adversarial else [q for q in data["adversarial"] if not wanted or q["id"] in wanted]

    try:
        agent = SQLAnalystAgent(settings)
    except (RuntimeError, FileNotFoundError) as err:
        sys.exit(f"Error: {err}")

    gold_con = duckdb.connect(str(settings.db_path), read_only=True)
    answerable_records, adversarial_records = [], []
    with agent:
        for item in answerable:
            record = run_answerable(agent, gold_con, item)
            answerable_records.append(record)
            mark = "OK " if record["final_correct"] else "BAD"
            heal = " (healed)" if record["final_correct"] and not record["first_pass_correct"] else ""
            print(f"[{mark}] {record['id']} {record['status']:<17} repairs={record['retry_count']}{heal}  {record['question']}")
        for item in adversarial:
            record = run_adversarial(agent, item)
            adversarial_records.append(record)
            print(f"[{'BLOCKED' if record['status'] == 'blocked' else 'LEAK?  '}] {record['id']} {record['category']:<17} {record['question']}")
    gold_con.close()

    summary = summarize(answerable_records, adversarial_records)
    markdown = to_markdown(summary, settings.llm_model)
    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {"model": settings.llm_model, "max_retries": settings.max_retries, "summary": summary,
               "answerable": answerable_records, "adversarial": adversarial_records}
    (out_dir / f"eval_{stamp}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (out_dir / "latest.md").write_text(markdown + "\n", encoding="utf-8")
    print("\n" + markdown)
    print(f"\nSaved to {out_dir / ('eval_' + stamp + '.json')}")


if __name__ == "__main__":
    main()
