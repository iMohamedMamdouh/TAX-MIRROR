"""LLM provider layer tests — no network. Real-API tests are marked `integration`."""

import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

from app.core.config import Settings
from app.llm import LLMInvalidOutput, LLMRefusal, LLMUnavailable, build_llm
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.chain import FallbackProvider
from app.llm.openai_compatible import OpenAICompatibleProvider
from app.llm.usage import get_recorder


class Intent(BaseModel):
    intent: str
    facts: dict[str, str] = {}


SECRET = "PROMPT_TEXT_MUST_NOT_BE_RECORDED"


@pytest.fixture(autouse=True)
def _clear_usage():
    get_recorder().clear()
    yield


def oa_provider(handler, **kw) -> OpenAICompatibleProvider:
    kw.setdefault("sleep", lambda s: None)
    return OpenAICompatibleProvider("http://llm.local/v1", "k", "small-model", "big-model",
                                    transport=httpx.MockTransport(handler), **kw)


def oa_reply(content: str, pt=11, ct=7, status=200):
    return httpx.Response(status, json={"choices": [{"message": {"content": content}}],
                                        "usage": {"prompt_tokens": pt, "completion_tokens": ct}})


# ------------------------------------------------------------- openai-compatible

def test_oa_json_success_and_usage_recorded():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return oa_reply('{"intent": "discover", "facts": {"activity_type": "workshop"}}')

    out = oa_provider(handler).complete_json(Intent, "sys", SECRET, tier="fast", purpose="understand")
    assert out.intent == "discover"
    assert seen["model"] == "small-model" and seen["temperature"] == 0
    assert seen["response_format"] == {"type": "json_object"}
    rec = get_recorder().records()[-1]
    assert (rec.provider, rec.model, rec.input_tokens, rec.output_tokens, rec.ok) == (
        "openai_compatible", "small-model", 11, 7, True)
    assert SECRET not in repr(get_recorder().records())


def test_oa_strips_code_fences():
    out = oa_provider(lambda r: oa_reply('```json\n{"intent": "greeting"}\n```')).complete_json(Intent, "s", "u")
    assert out.intent == "greeting"


def test_oa_retries_once_on_invalid_json_then_succeeds():
    calls = []

    def handler(req):
        calls.append(1)
        return oa_reply("not json" if len(calls) == 1 else '{"intent": "conditions"}')

    assert oa_provider(handler).complete_json(Intent, "s", "u").intent == "conditions"
    assert len(calls) == 2
    assert get_recorder().records()[-1].input_tokens == 22  # both attempts counted


def test_oa_invalid_twice_raises():
    with pytest.raises(LLMInvalidOutput):
        oa_provider(lambda r: oa_reply('{"wrong": 1}')).complete_json(Intent, "s", "u")
    assert get_recorder().records()[-1].error == "invalid_output"


def test_oa_server_error_is_unavailable():
    with pytest.raises(LLMUnavailable):
        oa_provider(lambda r: httpx.Response(503)).complete_text("s", "u")


def test_oa_connection_error_is_unavailable():
    def handler(req):
        raise httpx.ConnectError("down")

    with pytest.raises(LLMUnavailable):
        oa_provider(handler).complete_text("s", "u")


def test_oa_falls_back_when_response_format_unsupported():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "unsupported"})
        return oa_reply('{"intent": "documents"}')

    assert oa_provider(handler).complete_json(Intent, "s", "u").intent == "documents"
    assert "response_format" not in bodies[-1]


def test_oa_text_uses_main_model():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return oa_reply("مرحبا")

    assert oa_provider(handler).complete_text("s", "u") == "مرحبا"
    assert seen["model"] == "big-model"


# ------------------------------------------------------------- anthropic (fake client)

class FakeMessages:
    def __init__(self, parse_results=(), create_result=None, exc=None):
        self.parse_results = list(parse_results)
        self.create_result = create_result
        self.exc = exc
        self.calls = []

    def parse(self, **kw):
        self.calls.append(kw)
        if self.exc:
            raise self.exc
        return self.parse_results.pop(0)

    def create(self, **kw):
        self.calls.append(kw)
        return self.create_result


def resp(parsed=None, stop="end_turn", text=None, tin=5, tout=3):
    content = [SimpleNamespace(type="text", text=text)] if text is not None else []
    return SimpleNamespace(parsed_output=parsed, stop_reason=stop, content=content,
                           usage=SimpleNamespace(input_tokens=tin, output_tokens=tout))


def anth(messages) -> AnthropicProvider:
    return AnthropicProvider("k", client=SimpleNamespace(messages=messages))


def test_anthropic_json_uses_parse_with_schema_and_low_effort_for_fast():
    m = FakeMessages(parse_results=[resp(parsed=Intent(intent="discover"))])
    assert anth(m).complete_json(Intent, "sys", "u", tier="fast").intent == "discover"
    call = m.calls[0]
    assert call["model"] == "claude-haiku-5-5" and call["output_format"] is Intent
    assert call["output_config"] == {"effort": "low"}
    assert get_recorder().records()[-1].provider == "anthropic"


def test_anthropic_refusal_raises():
    with pytest.raises(LLMRefusal):
        anth(FakeMessages(parse_results=[resp(stop="refusal")])).complete_json(Intent, "s", "u")


def test_anthropic_retry_then_invalid():
    m = FakeMessages(parse_results=[resp(), resp()])
    with pytest.raises(LLMInvalidOutput):
        anth(m).complete_json(Intent, "s", "u")
    assert len(m.calls) == 2


def test_anthropic_text_main_model():
    m = FakeMessages(create_result=resp(text="نص"))
    assert anth(m).complete_text("s", "u") == "نص"
    assert m.calls[0]["model"] == "claude-sonnet-5-5" and m.calls[0]["output_config"] == {}


def test_anthropic_connection_error_is_unavailable():
    import anthropic

    exc = anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))
    with pytest.raises(LLMUnavailable):
        anth(FakeMessages(exc=exc)).complete_json(Intent, "s", "u")


# ------------------------------------------------------------- chain + factory

def test_chain_falls_back_and_records_both():
    primary = oa_provider(lambda r: httpx.Response(503))
    fallback = anth(FakeMessages(parse_results=[resp(parsed=Intent(intent="deadline"))]))
    out = FallbackProvider(primary, fallback).complete_json(Intent, "s", "u")
    assert out.intent == "deadline"
    recs = get_recorder().records()
    assert [(r.provider, r.ok) for r in recs] == [("openai_compatible", False), ("anthropic", True)]


def test_chain_both_fail_raises_for_degraded_mode():
    primary = oa_provider(lambda r: httpx.Response(503))
    fallback = anth(FakeMessages(parse_results=[resp(stop="refusal")]))
    with pytest.raises((LLMUnavailable, LLMRefusal)):
        FallbackProvider(primary, fallback).complete_json(Intent, "s", "u")


def test_factory_none_when_unconfigured():
    assert build_llm(Settings(llm_provider="openai_compatible", llm_base_url="", _env_file=None)) is None
    assert build_llm(Settings(llm_provider="none", _env_file=None)) is None


def test_factory_primary_only():
    s = Settings(llm_base_url="http://x/v1", llm_model_fast="a", llm_model_main="b", _env_file=None)
    assert isinstance(build_llm(s), OpenAICompatibleProvider)


def test_factory_primary_plus_claude_fallback():
    s = Settings(llm_base_url="http://x/v1", llm_model_fast="a", llm_model_main="b",
                 llm_fallback_provider="anthropic", anthropic_api_key="sk-test", _env_file=None)
    llm = build_llm(s)
    assert isinstance(llm, FallbackProvider) and llm.name == "openai_compatible+anthropic"


def test_factory_rejects_unknown_provider():
    with pytest.raises(ValueError):
        build_llm(Settings(llm_provider="magic", _env_file=None))


# ------------------------------------------------------------- temperature, reasoning, retries (Groq setup)

def test_oa_sends_temperature_and_reasoning_effort_per_tier():
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return oa_reply('{"intent": "documents"}')

    p = oa_provider(handler, temperature=0.2, reasoning_effort={"fast": "low", "main": "medium"})
    p.complete_json(Intent, "s", "u", tier="fast", max_tokens=600)
    p.complete_text("s", "u", tier="main", max_tokens=900)
    assert bodies[0]["temperature"] == 0.2 and bodies[0]["reasoning_effort"] == "low"
    assert bodies[0]["max_tokens"] == 600 + 1024  # room for hidden reasoning tokens
    assert bodies[1]["model"] == "big-model" and bodies[1]["reasoning_effort"] == "medium"


def test_oa_no_reasoning_effort_when_not_configured():
    bodies = []
    oa_provider(lambda r: bodies.append(json.loads(r.content)) or oa_reply("ok")).complete_text("s", "u")
    assert "reasoning_effort" not in bodies[0] and bodies[0]["max_tokens"] == 2000


def test_oa_drops_reasoning_effort_for_models_that_reject_it():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": {"message": "reasoning_effort is not supported with this model",
                                                       "param": "reasoning_effort"}})
        return oa_reply('{"intent": "documents"}')

    p = oa_provider(handler, reasoning_effort={"fast": "low", "main": "low"})
    assert p.complete_json(Intent, "s", "u").intent == "documents"
    assert "response_format" in bodies[-1]  # JSON mode kept: only the unsupported field was dropped
    p.complete_json(Intent, "s", "u")
    assert "reasoning_effort" not in bodies[-1] and len(bodies) == 3  # remembered, no second 400


def test_oa_retries_429_and_5xx_with_exponential_backoff():
    calls, sleeps = [], []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "2"})
        if len(calls) == 2:
            return httpx.Response(503)
        return oa_reply("ok")

    assert oa_provider(handler, sleep=sleeps.append, retry_base_s=0.5).complete_text("s", "u") == "ok"
    assert len(calls) == 3 and sleeps[0] >= 2.0 and 1.0 <= sleeps[1] <= 1.25


def test_oa_gives_up_after_three_retries_then_degraded():
    calls, sleeps = [], []

    def handler(req):
        calls.append(1)
        return httpx.Response(500)

    with pytest.raises(LLMUnavailable) as e:
        oa_provider(handler, sleep=sleeps.append).complete_text("s", "u")
    assert len(calls) == 4 and len(sleeps) == 3 and sleeps == sorted(sleeps) and e.value.status == 500
    rec = get_recorder().records()[-1]
    assert rec.ok is False and rec.status == 500 and rec.error == "unavailable"


def test_oa_network_errors_are_retried():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ReadTimeout("slow")
        return oa_reply("ok")

    assert oa_provider(handler).complete_text("s", "u") == "ok" and len(calls) == 3


def test_oa_client_errors_are_not_retried():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(401)

    with pytest.raises(LLMUnavailable):
        oa_provider(handler).complete_text("s", "u")
    assert len(calls) == 1


def test_usage_logs_never_contain_prompt_or_response(caplog):
    caplog.set_level("DEBUG")
    oa_provider(lambda r: oa_reply('{"intent": "RESPONSE_TEXT_SECRET"}')).complete_json(Intent, SECRET, SECRET)
    assert SECRET not in caplog.text and "RESPONSE_TEXT_SECRET" not in caplog.text
    rec = get_recorder().records()[-1]
    assert rec.status == 200 and rec.input_tokens == 11 and rec.model == "small-model"


def test_factory_passes_groq_settings():
    s = Settings(llm_provider="openai_compatible", llm_base_url="https://api.groq.com/openai/v1", llm_api_key="k",
                 llm_model_main="openai/gpt-oss-120b", llm_model_fast="openai/gpt-oss-20b", llm_temperature=0.2,
                 llm_reasoning_effort_main="medium", llm_reasoning_effort_fast="low", llm_max_retries=2)
    p = build_llm(s)
    assert isinstance(p, OpenAICompatibleProvider) and p.temperature == 0.2 and p.max_retries == 2
    assert p._effort == {"fast": "low", "main": "medium"} and p.model_for("main") == "openai/gpt-oss-120b"
