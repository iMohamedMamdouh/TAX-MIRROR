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


def oa_provider(handler) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider("http://llm.local/v1", "k", "small-model", "big-model",
                                    transport=httpx.MockTransport(handler))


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
