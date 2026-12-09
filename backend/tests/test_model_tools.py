"""check_models and the comparison harness, without network."""

import json

import httpx

from app.core.config import Settings
from app.llm.check_models import closest, run

GROQ = "https://api.groq.com/openai/v1"
IDS = ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "whisper-large-v3", "whisper-large-v3-turbo",
       "llama-3.3-70b-versatile"]


def transport(ids=IDS, status=200, seen=None):
    def handler(req):
        if seen is not None:
            seen.append(req)
        return httpx.Response(status, json={"object": "list", "data": [{"id": i} for i in ids]})
    return httpx.MockTransport(handler)


def settings(**kw):
    base = dict(llm_base_url=GROQ, llm_api_key="secret-key", llm_model_main="openai/gpt-oss-120b",
                llm_model_fast="openai/gpt-oss-20b", stt_mode="api", stt_provider="groq", stt_api_key="secret-key",
                stt_model="whisper-large-v3", stt_model_alt="whisper-large-v3-turbo")
    base.update(kw)
    return Settings(**base)


def test_all_ids_present():
    lines, seen = [], []
    assert run(settings(), transport(seen=seen), out=lines.append) == 0
    text = "\n".join(lines)
    assert "OK   LLM_MODEL_MAIN = openai/gpt-oss-120b" in text and "OK   STT_MODEL_ALT" in text
    assert "secret-key" not in text
    assert len(seen) == 1 and seen[0].url.path.endswith("/models")  # same endpoint + key → one call
    assert seen[0].headers["authorization"] == "Bearer secret-key"


def test_wrong_id_gets_closest_matches():
    lines = []
    assert run(settings(llm_model_main="openai/gpt-oss-12b"), transport(), out=lines.append) == 1
    miss = next(line for line in lines if "MISSING" in line)
    assert "openai/gpt-oss-120b" in miss


def test_closest_matches_without_vendor_prefix():
    assert closest("gpt-oss-20b", IDS)[0] == "openai/gpt-oss-20b"


def test_auth_error_and_unconfigured():
    lines = []
    assert run(settings(), transport(status=401), out=lines.append) == 2 and "API key" in lines[-1]
    assert run(settings(llm_base_url=""), transport(), out=lines.append) == 2


def test_separate_stt_endpoint_is_listed_separately():
    seen = []
    assert run(settings(stt_api_key="other-key"), transport(seen=seen), out=lambda *_: None) == 0
    assert len(seen) == 2


def test_models_response_shape_list():
    t = httpx.MockTransport(lambda r: httpx.Response(200, json=[{"id": i} for i in IDS]))
    assert run(settings(), t, out=lambda *_: None) == 0
    json.dumps(IDS)
