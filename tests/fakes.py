"""A scripted stand-in for the LLM, so the graph can be tested deterministically and offline.

The script is a dict {SchemaName: [response, response, ...]}. Each call to
`with_structured_output(Schema).invoke(...)` pops the next response for that schema. An
unexpected extra call fails loudly, which lets tests assert exactly how many LLM calls were made.
"""

from __future__ import annotations

from typing import Any


class ScriptedLLM:
    def __init__(self, script: dict[str, list[Any]]):
        self.script = {name: list(items) for name, items in script.items()}
        self.calls: list[tuple[str, list[Any]]] = []
        self.structured_kwargs: list[dict[str, Any]] = []

    def with_structured_output(self, schema: type, **kwargs: Any) -> Any:
        outer = self
        outer.structured_kwargs.append(kwargs)

        class _Runnable:
            def invoke(self, messages: list[Any]) -> Any:
                queue = outer.script.get(schema.__name__)
                if not queue:
                    raise AssertionError(f"Unexpected LLM call for {schema.__name__}")
                outer.calls.append((schema.__name__, messages))
                return queue.pop(0)

        return _Runnable()

    def calls_for(self, name: str) -> list[list[Any]]:
        return [messages for schema_name, messages in self.calls if schema_name == name]

    def remaining(self) -> dict[str, int]:
        return {name: len(items) for name, items in self.script.items() if items}
