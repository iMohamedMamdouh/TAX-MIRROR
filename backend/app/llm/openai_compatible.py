"""OpenAI-compatible chat completions endpoint serving an open-source model (primary).

Works with any host exposing POST {base_url}/chat/completions (vLLM, TGI, Ollama,
hosted providers, or the organizers' LLM-as-a-service).
"""

from __future__ import annotations

import json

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
    ):
        if not base_url or not model_fast or not model_main:
            raise ValueError("LLM_BASE_URL, LLM_MODEL_FAST and LLM_MODEL_MAIN are required")
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"), headers=headers, timeout=timeout_s, transport=transport
        )
        self._models = {"fast": model_fast, "main": model_main}
        self._json_mode = json_mode

    def model_for(self, tier: Tier) -> str:
        return self._models[tier]

    def _chat(self, model: str, messages: list[dict], max_tokens: int, json_mode: bool) -> tuple[str, int, int]:
        body: dict = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0}
        if json_mode and self._json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            r = self._client.post("/chat/completions", json=body)
        except httpx.HTTPError as e:
            raise LLMUnavailable(type(e).__name__) from e
        if r.status_code == 400 and json_mode and self._json_mode:
            # Some servers reject response_format; retry once without it.
            self._json_mode = False
            return self._chat(model, messages, max_tokens, json_mode)
        if r.status_code >= 400:
            raise LLMUnavailable(f"http_{r.status_code}")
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
