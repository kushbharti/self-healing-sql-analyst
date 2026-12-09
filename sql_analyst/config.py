"""Central configuration, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

# The demo dataset is frozen in time so that every answer (and every eval) is reproducible.
# "Last 30 days", "this year", etc. are all relative to this date, never to today.
AS_OF_DATE = "2025-12-31"

# How many chunks of each kind are retrieved for every question (see HybridRetriever.search_balanced).
RETRIEVAL_QUOTAS = {"schema": 4, "glossary": 3, "example": 3}

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-4o",
    "gemini": "gemini-2.5-flash",
    # Any OpenAI-compatible endpoint (Groq, Ollama, OpenRouter...). Set LLM_BASE_URL and LLM_MODEL.
    "compat": "llama-3.3-70b-versatile",
}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    return float(raw) if raw else default


def _resolve(path_str: str) -> Path:
    path = Path(path_str)
    return path if path.is_absolute() else PROJECT_ROOT / path


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    llm_model: str
    llm_temperature: float | None
    anthropic_structured_method: str
    db_path: Path
    knowledge_dir: Path
    max_retries: int
    max_rows: int
    query_timeout_s: float

    @classmethod
    def from_env(cls) -> "Settings":
        provider = os.getenv("LLM_PROVIDER", "anthropic").strip().lower()
        if provider not in DEFAULT_MODELS:
            raise ValueError(
                f"LLM_PROVIDER must be one of {sorted(DEFAULT_MODELS)}, got '{provider}'"
            )
        method = os.getenv("ANTHROPIC_STRUCTURED_METHOD", "json_schema").strip().lower()
        if method not in {"json_schema", "function_calling"}:
            raise ValueError("ANTHROPIC_STRUCTURED_METHOD must be 'json_schema' or 'function_calling'")
        temperature_raw = os.getenv("LLM_TEMPERATURE", "0").strip()
        return cls(
            llm_provider=provider,
            llm_model=os.getenv("LLM_MODEL", "").strip() or DEFAULT_MODELS[provider],
            llm_temperature=float(temperature_raw) if temperature_raw else None,
            anthropic_structured_method=method,
            db_path=_resolve(os.getenv("WAREHOUSE_DB_PATH", "data/warehouse.duckdb")),
            knowledge_dir=PROJECT_ROOT / "data" / "knowledge",
            max_retries=_env_int("MAX_RETRIES", 3),
            max_rows=_env_int("MAX_ROWS", 1000),
            query_timeout_s=_env_float("QUERY_TIMEOUT_S", 10.0),
        )
