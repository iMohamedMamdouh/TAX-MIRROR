from __future__ import annotations

from app.core.config import Settings, get_settings
from app.llm.base import LLMProvider


def _make(kind: str, s: Settings) -> LLMProvider | None:
    if kind == "openai_compatible":
        if not (s.llm_base_url and s.llm_model_fast and s.llm_model_main):
            return None
        from app.llm.openai_compatible import OpenAICompatibleProvider

        return OpenAICompatibleProvider(
            s.llm_base_url, s.llm_api_key, s.llm_model_fast, s.llm_model_main, timeout_s=s.llm_timeout_s,
            temperature=s.llm_temperature,
            reasoning_effort={"fast": s.llm_reasoning_effort_fast, "main": s.llm_reasoning_effort_main},
            max_retries=s.llm_max_retries, retry_base_s=s.llm_retry_base_s,
            # Same endpoint: the understanding model is just another model id there (e.g. a vLLM LoRA module).
            model_understanding="" if s.llm_understanding_base_url else s.llm_model_understanding)
    if kind == "anthropic":
        if not s.anthropic_api_key:
            return None
        from app.llm.anthropic_provider import AnthropicProvider

        return AnthropicProvider(s.anthropic_api_key, s.anthropic_model_fast, s.anthropic_model_main,
                                 timeout_s=s.llm_timeout_s)
    if kind in ("", "none"):
        return None
    raise ValueError(f"unknown LLM provider: {kind}")


def build_llm(settings: Settings | None = None) -> LLMProvider | None:
    """Return the configured provider chain, or None → the app runs in degraded (template) mode."""
    s = settings or get_settings()
    primary = _make(s.llm_provider, s)
    fallback = _make(s.llm_fallback_provider, s) if s.llm_fallback_provider != s.llm_provider else None
    chain = primary or fallback
    if primary and fallback:
        from app.llm.chain import FallbackProvider

        chain = FallbackProvider(primary, fallback)
    return _with_understanding_endpoint(chain, s)


def _with_understanding_endpoint(chain: LLMProvider | None, s: Settings) -> LLMProvider | None:
    """LLM_UNDERSTANDING_BASE_URL: the LoRA-tuned understanding model on its own (self-hosted) endpoint.
    Only the understanding step goes there; if it fails, the normal chain understands instead."""
    if chain is None or not (s.llm_understanding_base_url and s.llm_model_understanding):
        return chain
    from app.llm.chain import FallbackProvider, RoutedProvider
    from app.llm.openai_compatible import OpenAICompatibleProvider

    nlu = OpenAICompatibleProvider(
        s.llm_understanding_base_url, s.llm_understanding_api_key, s.llm_model_understanding,
        s.llm_model_understanding, timeout_s=s.llm_timeout_s, temperature=0.0,
        max_retries=1, retry_base_s=s.llm_retry_base_s)
    nlu.name = "understanding"
    return RoutedProvider(chain, {"understand": FallbackProvider(nlu, chain)})
