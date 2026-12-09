"""Claude via the official Anthropic SDK — fallback / comparison only (organizer rule:
the primary model must be open-source)."""

from __future__ import annotations

from typing import Any

from app.llm.base import LLMInvalidOutput, LLMProvider, LLMRefusal, LLMUnavailable, T, Tier


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(
        self,
        api_key: str,
        model_fast: str = "claude-haiku-5-5",
        model_main: str = "claude-sonnet-5-5",
        timeout_s: float = 30.0,
        client: Any | None = None,
    ):
        if client is None:
            import anthropic

            # max_retries=1: the app has its own degraded mode, so fail fast.
            client = anthropic.Anthropic(api_key=api_key or None, timeout=timeout_s, max_retries=1)
        self._client = client
        self._models = {"fast": model_fast, "main": model_main}

    def model_for(self, tier: Tier) -> str:
        return self._models[tier]

    def _call(self, fn, **kwargs):
        import anthropic

        try:
            return fn(**kwargs)
        except (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.AuthenticationError,
                anthropic.PermissionDeniedError, anthropic.NotFoundError) as e:
            raise LLMUnavailable(type(e).__name__) from e
        except anthropic.APIStatusError as e:
            raise LLMUnavailable(f"http_{e.status_code}") from e

    @staticmethod
    def _effort(model: str) -> dict:
        # Keep the fast tier cheap and quick; the main tier uses the model default.
        return {"effort": "low"} if "haiku" in model else {}

    @staticmethod
    def _check_stop(resp) -> None:
        if getattr(resp, "stop_reason", None) == "refusal":
            raise LLMRefusal("refusal")
        if getattr(resp, "stop_reason", None) == "max_tokens":
            raise LLMInvalidOutput("max_tokens")

    @staticmethod
    def _usage(resp) -> tuple[int, int]:
        u = getattr(resp, "usage", None)
        return (getattr(u, "input_tokens", 0) or 0, getattr(u, "output_tokens", 0) or 0)

    def _json(self, schema: type[T], system: str, user: str, model: str, max_tokens: int) -> tuple[T, int, int]:
        tin_total = tout_total = 0
        for attempt in range(2):
            resp = self._call(
                self._client.messages.parse,
                model=model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=schema,
                output_config=self._effort(model),
            )
            tin, tout = self._usage(resp)
            tin_total += tin
            tout_total += tout
            self._check_stop(resp)
            parsed = getattr(resp, "parsed_output", None)
            if parsed is not None:
                return parsed, tin_total, tout_total
            if attempt == 1:
                raise LLMInvalidOutput("no_parsed_output")
        raise AssertionError("unreachable")

    def _text(self, system: str, user: str, model: str, max_tokens: int) -> tuple[str, int, int]:
        resp = self._call(
            self._client.messages.create,
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config=self._effort(model),
        )
        self._check_stop(resp)
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        tin, tout = self._usage(resp)
        return text, tin, tout
