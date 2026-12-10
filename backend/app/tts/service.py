"""Attach the speakable text to an answer, and synthesize (cached) audio for a signed text."""

from __future__ import annotations

from functools import lru_cache

from app.answer.schema import Answer, SpeechOut
from app.core.config import get_settings
from app.tts.cache import AudioCache, cache_key
from app.tts.providers import Audio, get_tts
from app.tts.text import build_speech_text, sign, signing_key


def _key() -> bytes:
    s = get_settings()
    return signing_key(s.jwt_secret, s.tts_signing_key)


def attach_speech(answer: Answer) -> Answer:
    s = get_settings()
    if s.tts_provider == "none":
        return answer
    text = build_speech_text(answer, s.tts_max_chars)
    if not text:
        return answer
    provider = get_tts()
    lang = answer.language
    # An estimate's amount could reveal the user's exact turnover, which never leaves this server
    # (CLAUDE.md rule 3): such answers are read by a local voice or by the device, never by a remote API.
    remote_ok = answer.estimate is None or (provider is not None and provider.local)
    if provider is not None and provider.supports(lang) and remote_ok:
        answer.speech = SpeechOut(text=text, lang=lang, mode="server", token=sign(_key(), text, lang))
    else:
        answer.speech = SpeechOut(text=text, lang=lang, mode="browser")
    return answer


@lru_cache
def get_cache() -> AudioCache:
    s = get_settings()
    return AudioCache(s.tts_cache_mb * 1024 * 1024, s.tts_cache_dir or None)


def lookup(text: str, lang: str) -> tuple[str, Audio | None]:
    provider = get_tts()
    assert provider is not None
    key = cache_key(provider.cache_id(lang), text)
    return key, get_cache().get(key)


def synthesize(key: str, text: str, lang: str) -> Audio:
    provider = get_tts()
    assert provider is not None
    audio = provider.synthesize(text, lang)
    get_cache().put(key, audio)
    return audio


def verify_token(text: str, lang: str, token: str) -> bool:
    from app.tts.text import verify

    return verify(_key(), text, lang, token)
