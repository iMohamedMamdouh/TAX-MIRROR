"""OpenAI-compatible chat completions endpoint serving an open-source model (primary).

Works with any host exposing POST {base_url}/chat/completions (vLLM, TGI, Ollama,
hosted providers, or the organizers' LLM-as-a-service).
"""

from __future__ import annotations

import json
import random
import time

import httpx
from pydantic import BaseModel, ValidationError

from app.llm.base import LLMInvalidOutput, LLMProvider, LLMUnavailable, T, Tier, json_instructions


def _strip_fences(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    return t.strip()


RETRYABLE = {408, 409, 425, 429, 500, 502, 503, 504}
# Extra completion tokens for the hidden reasoning of reasoning models (they count against max tokens).
REASONING_BUDGET = {"none": 0, "low": 1024, "medium": 4096, "high": 8192}
MAX_RETRY_AFTER_S = 20.0


def _error_text(r: httpx.Response) -> str:
    """Lower-cased provider error message, used only to pick a fallback; never logged."""
    try:
        body = r.json()
    except ValueError:
        return ""
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        return " ".join(str(err.get(k, "")) for k in ("message", "param", "code")).lower()
    return str(err or "").lower()


class OpenAICompatibleProvider(LLMProvider):
    name = "openai_compatible"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model_fast: str,
        model_main: str,
        timeout_s: float = 30.0,
        json_mode: bool = True,
        transport: httpx.BaseTransport | None = None,
        temperature: float = 0.0,
        reasoning_effort: dict[str, str] | None = None,
        max_retries: int = 3,
        retry_base_s: float = 0.5,
        sleep=time.sleep,
        model_understanding: str = "",
    ):
        if not base_url or not model_fast or not model_main:
            raise ValueError("LLM_BASE_URL, LLM_MODEL_FAST and LLM_MODEL_MAIN are required")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout_s, transport=transport
        )
        self._models = {"fast": model_fast, "main": model_main}
        # Optional small model fine-tuned (LoRA) for the understanding step only (finetune/); empty = fast model.
        self._understanding = model_understanding
        self._json_mode = json_mode
        self.temperature = temperature
        # Per tier: "low" | "medium" | "high" (gpt-oss) or "none"/"default" (some others); empty = not sent.
        self._effort = {t: (reasoning_effort or {}).get(t, "") for t in ("fast", "main")}
        self._no_reasoning: set[str] = set()  # models that rejected reasoning_effort
        self.max_retries = max_retries
        self.retry_base_s = retry_base_s
        self._sleep = sleep

    def model_for(self, tier: Tier) -> str:
        return self._models[tier]

    def model_for_purpose(self, purpose: str, tier: Tier) -> str:
        if purpose == "understand" and self._understanding:
            return self._understanding
        return self.model_for(tier)

    def _effort_for(self, model: str) -> str:
        if model in self._no_reasoning or (self._understanding and model == self._understanding):
            return ""
        tier = "main" if model == self._models["main"] else "fast"
        return self._effort[tier]

    def _post(self, body: dict) -> httpx.Response:
        """POST with exponential backoff on network errors, 429 and 5xx (at most max_retries retries)."""
        attempt = 0
        while True:
            try:
                r = self._client.post("/chat/completions", json=body)
            except httpx.HTTPError as e:
                if attempt >= self.max_retries:
                    raise LLMUnavailable(type(e).__name__) from e
                r = None
            if r is not None and r.status_code not in RETRYABLE:
                return r
            if attempt >= self.max_retries:
                return r  # type: ignore[return-value]
            delay = self.retry_base_s * (2 ** attempt) * (1 + random.random() * 0.25)
            if r is not None:
                try:
                    delay = max(delay, min(float(r.headers.get("retry-after", 0)), MAX_RETRY_AFTER_S))
                except ValueError:
                    pass
            self._sleep(delay)
            attempt += 1

    def _chat(self, model: str, messages: list[dict], max_tokens: int, json_mode: bool) -> tuple[str, int, int]:
        effort = self._effort_for(model)
        body: dict = {"model": model, "messages": messages, "temperature": self.temperature,
                      "max_tokens": max_tokens + REASONING_BUDGET.get(effort, 0)}
        if effort:
            body["reasoning_effort"] = effort
        if json_mode and self._json_mode:
            body["response_format"] = {"type": "json_object"}
        r = self._post(body)
        if r.status_code == 400:
            msg = _error_text(r)
            if effort and "reasoning" in msg:
                # This model does not take reasoning_effort: remember and retry without it.
                self._no_reasoning.add(model)
                return self._chat(model, messages, max_tokens, json_mode)
            if json_mode and self._json_mode:
                # Some servers reject response_format; retry once without it.
                self._json_mode = False
                return self._chat(model, messages, max_tokens, json_mode)
        if r.status_code >= 400:
            raise LLMUnavailable(f"http_{r.status_code}", status=r.status_code)
        data = r.json()
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise LLMInvalidOutput("malformed_response") from e
        usage = data.get("usage") or {}
        return text, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))

    def _json(self, schema: type[T], system: str, user: str, model: str, max_tokens: int) -> tuple[T, int, int]:
        messages = [
            {"role": "system", "content": f"{system}\n\n{json_instructions(schema)}"},
            {"role": "user", "content": user},
        ]
        tin_total = tout_total = 0
        for attempt in range(2):
            text, tin, tout = self._chat(model, messages, max_tokens, json_mode=True)
            tin_total += tin
            tout_total += tout
            try:
                return schema.model_validate(json.loads(_strip_fences(text))), tin_total, tout_total
            except (json.JSONDecodeError, ValidationError) as e:
                if attempt == 1:
                    raise LLMInvalidOutput(type(e).__name__) from e
                messages += [
                    {"role": "assistant", "content": text},
                    {"role": "user", "content": "That was not valid JSON for the schema. Return only the corrected JSON object."},
                ]
        raise AssertionError("unreachable")

    def _text(self, system: str, user: str, model: str, max_tokens: int) -> tuple[str, int, int]:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        return self._chat(model, messages, max_tokens, json_mode=False)


__all__ = ["OpenAICompatibleProvider", "BaseModel"]
