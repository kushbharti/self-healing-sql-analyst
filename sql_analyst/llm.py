"""LLM factory. The rest of the code only needs `.with_structured_output(Schema).invoke(messages)`."""

from __future__ import annotations

import os

from langchain_core.language_models.chat_models import BaseChatModel

from .config import Settings

_KEY_VARS = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "gemini": "GOOGLE_API_KEY",
    "compat": "LLM_API_KEY",
}


def get_llm(settings: Settings) -> BaseChatModel:
    key_var = _KEY_VARS[settings.llm_provider]
    if not os.getenv(key_var):
        raise RuntimeError(
            f"{key_var} is not set. Copy .env.example to .env and add your key "
            f"(LLM_PROVIDER is '{settings.llm_provider}')."
        )
    extra = {} if settings.llm_temperature is None else {"temperature": settings.llm_temperature}
    if settings.llm_provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(model=settings.llm_model, max_tokens=2048, max_retries=6, **extra)
    if settings.llm_provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=settings.llm_model,
            google_api_key=os.environ["GOOGLE_API_KEY"],
            max_retries=6,
            **extra,
        )
    from langchain_openai import ChatOpenAI

    if settings.llm_provider == "compat":
        base_url = os.getenv("LLM_BASE_URL", "").strip()
        if not base_url:
            raise RuntimeError("LLM_BASE_URL is not set (needed when LLM_PROVIDER is 'compat').")
        return ChatOpenAI(
            model=settings.llm_model,
            api_key=os.environ["LLM_API_KEY"],
            base_url=base_url,
            max_retries=6,
            **extra,
        )
    return ChatOpenAI(model=settings.llm_model, max_retries=6, **extra)
