"""Synchronous client for the warehouse MCP server.

LangGraph nodes here are plain synchronous functions, while the MCP SDK is async. This class
bridges the two: it starts the MCP server as a subprocess (stdio transport) and keeps ONE
session open on a background thread that runs its own event loop. The whole session lives
inside a single long-running task, which is what the SDK's task groups require, and callers
simply use ordinary blocking methods.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STARTUP_TIMEOUT_S = 60


class MCPToolError(RuntimeError):
    """The MCP server could not be reached or returned a protocol-level error."""


class MCPDatabaseClient:
    def __init__(
        self,
        db_path: Path | str,
        max_rows: int = 1000,
        query_timeout_s: float = 10.0,
    ):
        self.query_timeout_s = query_timeout_s
        self._env = {
            **os.environ,
            "WAREHOUSE_DB_PATH": str(db_path),
            "MAX_ROWS": str(max_rows),
            "QUERY_TIMEOUT_S": str(query_timeout_s),
            "PYTHONPATH": os.pathsep.join(filter(None, [str(PROJECT_ROOT), os.environ.get("PYTHONPATH")])),
        }
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._session: ClientSession | None = None
        self._stop: asyncio.Event | None = None
        self._ready = threading.Event()
        self._startup_error: BaseException | None = None

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> "MCPDatabaseClient":
        if self._thread is not None:
            return self
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="mcp-client", daemon=True)
        self._thread.start()
        if not self._ready.wait(STARTUP_TIMEOUT_S):
            raise MCPToolError("Timed out while starting the MCP database server.")
        if self._startup_error is not None:
            raise MCPToolError(f"Could not start the MCP database server: {self._startup_error}")
        return self

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._session_main())
        finally:
            self._loop.close()

    async def _session_main(self) -> None:
        self._stop = asyncio.Event()
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "sql_analyst.mcp_server.server"],
            env=self._env,
            cwd=str(PROJECT_ROOT),
        )
        try:
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    self._session = session
                    self._ready.set()
                    await self._stop.wait()
        except BaseException as err:  # noqa: BLE001 - surfaced to start() through _startup_error
            if not self._ready.is_set():
                self._startup_error = err
                self._ready.set()
            else:
                raise

    def close(self) -> None:
        if self._thread is None:
            return
        if self._loop is not None and self._stop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(timeout=15)
        self._thread = None
        self._session = None

    def __enter__(self) -> "MCPDatabaseClient":
        return self.start()

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # -------------------------------------------------------------------- calls
    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if self._session is None or self._loop is None:
            raise MCPToolError("MCP client is not started. Call start() first.")
        timeout = self.query_timeout_s + 30  # the server enforces the real query timeout
        future = asyncio.run_coroutine_threadsafe(self._session.call_tool(name, arguments), self._loop)
        try:
            result = future.result(timeout=timeout)
        except Exception as err:  # noqa: BLE001
            raise MCPToolError(f"MCP call '{name}' failed: {err}") from err
        text = "".join(getattr(block, "text", "") for block in result.content)
        if result.isError:
            raise MCPToolError(f"MCP tool '{name}' returned an error: {text}")
        try:
            return json.loads(text)
        except json.JSONDecodeError as err:
            raise MCPToolError(f"MCP tool '{name}' returned invalid JSON: {text[:200]}") from err

    def list_tool_names(self) -> list[str]:
        if self._session is None or self._loop is None:
            raise MCPToolError("MCP client is not started. Call start() first.")
        future = asyncio.run_coroutine_threadsafe(self._session.list_tools(), self._loop)
        return sorted(tool.name for tool in future.result(timeout=30).tools)

    # Typed convenience wrappers: one per server tool.
    def get_schema(self) -> dict[str, dict[str, str]]:
        result = self.call_tool("get_schema", {})
        return result["tables"]

    def explain_query(self, sql: str) -> dict[str, Any]:
        return self.call_tool("explain_query", {"sql": sql})

    def inspect_distinct_values(self, table: str, column: str, limit: int = 25) -> dict[str, Any]:
        return self.call_tool("inspect_distinct_values", {"table": table, "column": column, "limit": limit})

    def execute_readonly_sql(self, sql: str) -> dict[str, Any]:
        return self.call_tool("execute_readonly_sql", {"sql": sql, "timeout_s": self.query_timeout_s})
