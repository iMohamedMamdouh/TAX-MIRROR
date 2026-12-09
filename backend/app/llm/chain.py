"""Primary → fallback chain. If both fail the caller enters degraded mode (CLAUDE.md rule 11)."""

from __future__ import annotations

from app.llm.base import LLMInvalidOutput, LLMProvider, LLMRefusal, LLMUnavailable, T, Tier

_FALLBACK_ON = (LLMUnavailable, LLMRefusal, LLMInvalidOutput)


class FallbackProvider(LLMProvider):
    def __init__(self, primary: LLMProvider, fallback: LLMProvider):
        self.primary = primary
        self.fallback = fallback
        self.name = f"{primary.name}+{fallback.name}"

    def model_for(self, tier: Tier) -> str:
        return self.primary.model_for(tier)

    # Delegate at the public level so each provider records its own usage.
    def complete_json(self, schema: type[T], system: str, user: str, tier: Tier = "fast",
                      max_tokens: int = 2000, purpose: str = "") -> T:
        try:
            return self.primary.complete_json(schema, system, user, tier, max_tokens, purpose)
        except _FALLBACK_ON:
            return self.fallback.complete_json(schema, system, user, tier, max_tokens, purpose)

    def complete_text(self, system: str, user: str, tier: Tier = "main", max_tokens: int = 2000,
                      purpose: str = "") -> str:
        try:
            return self.primary.complete_text(system, user, tier, max_tokens, purpose)
        except _FALLBACK_ON:
            return self.fallback.complete_text(system, user, tier, max_tokens, purpose)

    def _json(self, *a, **k):  # pragma: no cover - not used
        raise NotImplementedError

    def _text(self, *a, **k):  # pragma: no cover - not used
        raise NotImplementedError
