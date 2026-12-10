"""Provider-neutral LLM interface.

Callers (understanding, answer composer) depend only on this module.
Callers are responsible for passing ONLY shielded text (CLAUDE.md rule 2).
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Literal, TypeVar

from pydantic import BaseModel

from app.llm.usage import UsageRecord, get_recorder

Tier = Literal["fast", "main"]
T = TypeVar("T", bound=BaseModel)


class LLMError(Exception):
    """Base class. `kind` is a short machine label recorded in usage (never content); `status` is the
    HTTP status when there was one."""

    kind = "error"

    def __init__(self, *args, status: int | None = None):
        super().__init__(*args)
        self.status = status


class LLMUnavailable(LLMError):
    """Timeout, connection error, 5xx, rate limit, auth/config problem."""

    kind = "unavailable"


class LLMRefusal(LLMError):
    kind = "refusal"


class LLMInvalidOutput(LLMError):
    """Model output did not validate against the schema after one retry."""

    kind = "invalid_output"


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    def model_for(self, tier: Tier) -> str: ...

    @abstractmethod
    def _json(self, schema: type[T], system: str, user: str, model: str, max_tokens: int) -> tuple[T, int, int]:
        """Return (parsed, input_tokens, output_tokens). Retry once on invalid JSON internally."""

    @abstractmethod
    def _text(self, system: str, user: str, model: str, max_tokens: int) -> tuple[str, int, int]: ...

    def model_for_purpose(self, purpose: str, tier: Tier) -> str:
        """A provider may route one purpose to its own model (e.g. a LoRA-tuned understanding model)."""
        return self.model_for(tier)

    def complete_json(
        self, schema: type[T], system: str, user: str, tier: Tier = "fast", max_tokens: int = 2000, purpose: str = ""
    ) -> T:
        model = self.model_for_purpose(purpose, tier)
        return self._timed("json", purpose, model, lambda: self._json(schema, system, user, model, max_tokens))

    def complete_text(self, system: str, user: str, tier: Tier = "main", max_tokens: int = 2000, purpose: str = "") -> str:
        model = self.model_for(tier)
        return self._timed("text", purpose, model, lambda: self._text(system, user, model, max_tokens))

    def _timed(self, mode: str, purpose: str, model: str, fn):
        start = time.perf_counter()
        try:
            result, tin, tout = fn()
        except LLMError as e:
            self._record(mode, purpose, model, start, 0, 0, ok=False, error=e.kind, status=e.status)
            raise
        except Exception:
            self._record(mode, purpose, model, start, 0, 0, ok=False, error="unexpected")
            raise
        self._record(mode, purpose, model, start, tin, tout, ok=True, error=None)
        return result

    def _record(self, mode, purpose, model, start, tin, tout, ok, error, status=None):
        get_recorder().record(
            UsageRecord(
                provider=self.name,
                model=model,
                mode=mode,
                purpose=purpose,
                input_tokens=tin,
                output_tokens=tout,
                latency_ms=int((time.perf_counter() - start) * 1000),
                ok=ok,
                error=error,
                status=status if status is not None else (200 if ok else None),
            )
        )


def json_instructions(schema: type[BaseModel]) -> str:
    """Schema instructions for providers without native structured output."""
    import json

    return (
        "Respond with ONE JSON object only, no prose, no markdown fences. "
        "It must validate against this JSON Schema:\n"
        + json.dumps(schema.model_json_schema(), ensure_ascii=False)
    )
