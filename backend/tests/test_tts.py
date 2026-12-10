"""Phase 14: text-to-speech for answers — speakable text, signed tokens, providers, cache, API, privacy."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.answer.schema import DISCLAIMER, ESTIMATE_NOTICE, Answer, ClarifyingQuestion, EstimateOut
from app.api import tts as tts_api
from app.core.config import get_settings
from app.core.db import get_db
from app.main import app
from app.tts import providers, service
from app.tts.cache import AudioCache, cache_key
from app.tts.providers import Audio, OpenAICompatibleTTS, PiperTTS, TTSError, TTSProvider, build_tts
from app.tts.text import build_speech_text, sign, signing_key, verify
from tests.test_conversation import db  # noqa: F401

NID = "29001011234567"  # synthetic
SUGG = ["س1", "س2", "س3"]


def answer(**kw) -> Answer:
    base = dict(status="answered", language="ar", summary="تنطبق عليك شروط التيسير على الأرجح.",
                suggested_questions=SUGG, disclaimer=DISCLAIMER["ar"])
    base.update(kw)
    return Answer(**base)


class FakeTTS(TTSProvider):
    name = "fake"
    model = "fake-voice"

    def __init__(self, langs=("ar", "en"), fail=False, local=False):
        self.langs = set(langs)
        self.fail = fail
        self.local = local
        self.calls: list[tuple[str, str]] = []

    def supports(self, lang):
        return lang in self.langs

    def _synthesize(self, text, lang):
        self.calls.append((text, lang))
        if self.fail:
            raise RuntimeError(f"provider exploded on {text}")
        return Audio(b"ID3fake-mp3-" + lang.encode(), "audio/mpeg")


@pytest.fixture
def fake_tts(monkeypatch):
    p = FakeTTS()
    monkeypatch.setattr(service, "get_tts", lambda: p)
    monkeypatch.setattr(tts_api, "get_tts", lambda: p)
    monkeypatch.setattr(get_settings(), "tts_provider", "openai_compatible")
    service.get_cache.cache_clear()
    tts_api._limiter.reset()
    yield p
    service.get_cache.cache_clear()


# ------------------------------------------------------------------ speakable text
def test_speech_text_reads_summary_steps_and_disclaimer_last():
    a = answer(steps=["قدّم طلب التسجيل قبل 2026-07-15", "احتفظ **بالمستندات**"],
               summary="راجع https://www.eta.gov.eg/ar للتفاصيل")
    t = build_speech_text(a)
    assert "الخطوة الأولى: قدّم طلب التسجيل قبل 15 يوليو 2026." in t
    assert "الخطوة الثانية: احتفظ بالمستندات." in t
    assert "https" not in t and "**" not in t and "2026-07-15" not in t
    assert t.endswith(DISCLAIMER["ar"])


def test_speech_text_english_and_clarify_options():
    q = ClarifyingQuestion(text="What is your activity?", options=["Workshop", "Shop", "I don't know"])
    a = answer(language="en", status="clarify", summary="I need one detail.", clarifying_question=q,
               disclaimer=DISCLAIMER["en"], steps=["File before 2027-01-31"])
    t = build_speech_text(a)
    assert "What is your activity?" in t and "Options: Workshop, Shop, I don't know." in t
    assert "Step 1: File before 31 January 2027." in t and t.endswith(DISCLAIMER["en"])


def test_speech_text_estimate_notice_and_arabic_units():
    est = EstimateOut(bracket="الشريحة 2", rate="1%", amount=8000.0, notice=ESTIMATE_NOTICE["ar"], citation={})
    t = build_speech_text(answer(summary="السعر 1% والمبلغ 8,000 EGP", estimate=est))
    assert "في المئة" in t and "جنيه" in t and ESTIMATE_NOTICE["ar"] in t


@pytest.mark.parametrize("status", ["confirm_transcript", "confirm_document"])
def test_nothing_to_read_for_confirmation_steps(status):
    assert build_speech_text(answer(status=status, extracted_text=f"رقمي {NID}")) is None


def test_speech_text_is_shielded_and_never_reads_extracted_text():
    t = build_speech_text(answer(summary=f"الرقم {NID} مذكور", extracted_text="نص الخطاب الأصلي"))
    assert NID not in t and "نص الخطاب الأصلي" not in t


def test_truncation_keeps_the_disclaimer():
    a = answer(summary="جملة طويلة. " * 300)
    t = build_speech_text(a, max_chars=400)
    assert len(t) <= 400 and t.endswith(DISCLAIMER["ar"])


def test_sign_and_verify():
    key = signing_key("secret")
    tok = sign(key, "نص", "ar")
    assert verify(key, "نص", "ar", tok)
    assert not verify(key, "نص آخر", "ar", tok)
    assert not verify(key, "نص", "en", tok)
    assert not verify(signing_key("other"), "نص", "ar", tok)
    assert signing_key("x", "explicit") == b"explicit"


# ------------------------------------------------------------------ attach_speech
def test_default_mode_is_browser():
    a = service.attach_speech(answer())
    assert a.speech.mode == "browser" and a.speech.token is None and a.speech.lang == "ar"
    assert a.speech.text.endswith(DISCLAIMER["ar"])


def test_server_mode_with_a_provider(fake_tts):
    a = service.attach_speech(answer())
    assert a.speech.mode == "server" and service.verify_token(a.speech.text, "ar", a.speech.token)


def test_language_without_voice_falls_back_to_browser(fake_tts):
    fake_tts.langs = {"en"}
    assert service.attach_speech(answer()).speech.mode == "browser"


def test_tts_none_means_no_button(monkeypatch):
    monkeypatch.setattr(get_settings(), "tts_provider", "none")
    assert service.attach_speech(answer()).speech is None


def test_estimate_never_goes_to_a_remote_voice(fake_tts):
    est = EstimateOut(bracket="b", rate="1%", amount=8000.0, notice=ESTIMATE_NOTICE["ar"], citation={})
    assert service.attach_speech(answer(estimate=est)).speech.mode == "browser"
    fake_tts.local = True  # Piper on this server: the text never leaves it
    assert service.attach_speech(answer(estimate=est)).speech.mode == "server"


# ------------------------------------------------------------------ API
@pytest.fixture
def client(db, monkeypatch):  # noqa: F811
    from app.api import ask as ask_api

    monkeypatch.setattr(ask_api, "get_llm", lambda: None)
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_ask_returns_speech(client):
    body = client.post("/api/ask", json={"text": "ايه شروط النظام المبسط؟"}).json()
    assert body["speech"]["mode"] == "browser"
    assert body["speech"]["text"].endswith(body["disclaimer"])


def test_tts_endpoint_synthesizes_once_then_caches(client, fake_tts):
    sp = client.post("/api/ask", json={"text": "ايه شروط النظام المبسط؟"}).json()["speech"]
    assert sp["mode"] == "server"
    req = {"text": sp["text"], "lang": sp["lang"], "token": sp["token"]}
    r1 = client.post("/api/tts", json=req)
    assert r1.status_code == 200 and r1.content.startswith(b"ID3") and r1.headers["content-type"] == "audio/mpeg"
    assert r1.headers["x-tts-cache"] == "miss" and "private" in r1.headers["cache-control"]
    r2 = client.post("/api/tts", json=req)
    assert r2.headers["x-tts-cache"] == "hit" and r2.content == r1.content
    assert len(fake_tts.calls) == 1 and fake_tts.calls[0] == (sp["text"], "ar")


def test_tts_endpoint_rejects_text_the_server_did_not_sign(client, fake_tts):
    sp = client.post("/api/ask", json={"text": "ايه شروط النظام المبسط؟"}).json()["speech"]
    for body in ({"text": "اقرأ أي نص أريده", "lang": "ar", "token": sp["token"]},
                 {"text": sp["text"], "lang": "en", "token": sp["token"]},
                 {"text": sp["text"], "lang": "ar", "token": "0" * 40}):
        r = client.post("/api/tts", json=body)
        assert r.status_code == 403 and r.json()["detail"]["code"] == "bad_token"
    assert fake_tts.calls == []


def test_tts_endpoint_unavailable_and_failure(client, fake_tts, monkeypatch, caplog):
    sp = client.post("/api/ask", json={"text": "ايه شروط النظام المبسط؟"}).json()["speech"]
    req = {"text": sp["text"], "lang": "ar", "token": sp["token"]}
    fake_tts.fail = True
    r = client.post("/api/tts", json=req)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "tts_unavailable"
    assert sp["text"][:20] not in caplog.text  # the failure log carries no text
    monkeypatch.setattr(tts_api, "get_tts", lambda: None)
    assert client.post("/api/tts", json=req).status_code == 503


def test_tts_rate_limit_counts_only_new_syntheses(client, fake_tts, monkeypatch):
    monkeypatch.setattr(get_settings(), "tts_rate_limit_per_minute", 1)
    key = service._key()
    texts = ["الأول. " + DISCLAIMER["ar"], "الثاني. " + DISCLAIMER["ar"]]
    reqs = [{"text": t, "lang": "ar", "token": sign(key, t, "ar")} for t in texts]
    assert client.post("/api/tts", json=reqs[0]).status_code == 200
    assert client.post("/api/tts", json=reqs[0]).status_code == 200  # cache hit: free
    r = client.post("/api/tts", json=reqs[1])
    assert r.status_code == 429 and r.headers["retry-after"] == "60"


def test_estimate_answer_keeps_turnover_away_from_tts(client, fake_tts):
    r = client.post("/api/estimate", json={"annual_turnover": "400000", "facts": {"activity_type": "workshop"}})
    sp = r.json()["speech"]
    assert sp["mode"] == "browser" and sp["token"] is None
    assert "400000" not in sp["text"] and "400,000" not in sp["text"]
    assert fake_tts.calls == []


# ------------------------------------------------------------------ providers
def test_openai_compatible_request_shape():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=b"RIFFwav", headers={"content-type": "audio/wav"})

    p = OpenAICompatibleTTS("https://tts.example/v1/", "k", "tts-model", {"ar": "voice-ar", "en": ""}, "wav",
                            transport=httpx.MockTransport(handler))
    assert p.supports("ar") and not p.supports("en")
    out = p.synthesize("مرحبا", "ar")
    assert out == Audio(b"RIFFwav", "audio/wav")
    assert seen["url"] == "https://tts.example/v1/audio/speech" and seen["auth"] == "Bearer k"
    assert seen["body"] == {"model": "tts-model", "input": "مرحبا", "voice": "voice-ar", "response_format": "wav"}
    assert "voice-ar" in p.cache_id("ar")


def test_openai_compatible_errors_carry_no_text():
    p = OpenAICompatibleTTS("https://tts.example/v1", "", "m", {"ar": "v"},
                            transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom")))
    with pytest.raises(TTSError) as exc:
        p.synthesize("نص سري", "ar")
    assert "نص سري" not in str(exc.value) and str(exc.value) == "http_500"
    with pytest.raises(TTSError):
        p.synthesize("x", "en")


def _fake_piper(tmp_path: Path, exit_code: int = 0) -> Path:
    script = tmp_path / "piper"
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "args = sys.argv[1:]\n"
        "out = args[args.index('--output_file') + 1]\n"
        "text = sys.stdin.read()\n"
        f"open(out, 'wb').write(b'RIFF' + text.encode())\n"
        f"sys.exit({exit_code})\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_piper_local(tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "media_tmp_dir", str(tmp_path / "media"))
    p = PiperTTS(str(_fake_piper(tmp_path)), {"ar": "/voices/ar.onnx", "en": ""})
    assert p.local and p.supports("ar") and not p.supports("en")
    out = p.synthesize("أهلًا", "ar")
    assert out.mime == "audio/wav" and out.data == b"RIFF" + "أهلًا".encode()
    assert list((tmp_path / "media" / "tax-mirror-media").iterdir()) == []  # temp file deleted
    (tmp_path / "failing").mkdir()
    bad = PiperTTS(str(_fake_piper(tmp_path / "failing", exit_code=3)), {"ar": "v"})
    with pytest.raises(TTSError):
        bad.synthesize("x", "ar")


def test_build_tts_from_settings():
    from app.core.config import Settings

    assert build_tts(Settings(tts_provider="browser")) is None
    assert build_tts(Settings(tts_provider="none")) is None
    assert build_tts(Settings(tts_provider="openai_compatible")) is None  # not configured
    p = build_tts(Settings(tts_provider="openai_compatible", tts_base_url="http://t/v1", tts_model="m",
                           tts_voice_ar="a"))
    assert isinstance(p, OpenAICompatibleTTS) and p.supports("ar") and not p.supports("en")
    assert isinstance(build_tts(Settings(tts_provider="piper", tts_piper_model_en="/v/en.onnx")), PiperTTS)
    with pytest.raises(ValueError):
        build_tts(Settings(tts_provider="bogus"))
    assert providers.MIME["mp3"] == "audio/mpeg"


# ------------------------------------------------------------------ cache
def test_memory_cache_lru_by_bytes():
    c = AudioCache(max_bytes=10)
    c.put("a", Audio(b"12345", "audio/mpeg"))
    c.put("b", Audio(b"12345", "audio/mpeg"))
    assert c.get("a") is not None  # a is now most recent
    c.put("c", Audio(b"12345", "audio/mpeg"))  # evicts b
    assert c.get("b") is None and c.get("a") and c.get("c")
    c.put("big", Audio(b"x" * 11, "audio/mpeg"))  # larger than the budget: not cached
    assert c.get("big") is None


def test_disk_cache_shared_private_and_pruned(tmp_path):
    d = tmp_path / "tts"
    c1 = AudioCache(max_bytes=100, directory=d, disk_max_bytes=12)
    k = cache_key("fake|ar", "نص")
    c1.put(k, Audio(b"123456", "audio/wav"))
    assert oct(os.stat(d / f"{k}.audio").st_mode & 0o777) == "0o600"
    assert oct(os.stat(d).st_mode & 0o777) == "0o700"
    c2 = AudioCache(max_bytes=100, directory=d, disk_max_bytes=12)  # another worker
    assert c2.get(k) == Audio(b"123456", "audio/wav")
    c1.put("k2", Audio(b"abcdef", "audio/wav"))
    c1.put("k3", Audio(b"ghijkl", "audio/wav"))  # over 12 bytes on disk → oldest removed
    assert len(list(d.glob("*.audio"))) == 2
    assert "نص" not in "".join(p.name for p in d.iterdir())  # keys reveal no text
