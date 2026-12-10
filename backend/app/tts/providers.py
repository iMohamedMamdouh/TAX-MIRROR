"""TTS providers behind one interface. A provider either speaks a language or says it cannot; the answer then
tells the browser to use the device's own voice (mode "browser"), so the button always works.

- OpenAICompatibleTTS: POST {base}/audio/speech {model, input, voice, response_format}. Works with
  self-hosted open-source TTS servers that expose this API, and with hosted APIs.
- PiperTTS: the open-source Piper CLI on the server (audio never leaves the machine).
Only the answer text built in app.tts.text is ever sent; failures carry no content.
"""

from __future__ import annotations

import logging
import subprocess
import time
from dataclasses import dataclass
from functools import lru_cache

import httpx

from app.core.config import Settings, get_settings

log = logging.getLogger(__name__)

MIME = {"mp3": "audio/mpeg", "wav": "audio/wav", "opus": "audio/ogg", "aac": "audio/aac", "flac": "audio/flac"}


class TTSError(Exception):
    """Synthesis failed. The message is a short code, never the text."""


@dataclass(frozen=True)
class Audio:
    data: bytes
    mime: str


class TTSProvider:
    name = "base"
    model = ""
    local = False  # True when audio is made on this server (text never leaves it)

    def supports(self, lang: str) -> bool:
        raise NotImplementedError

    def cache_id(self, lang: str) -> str:
        """Everything that changes the audio for the same text (part of the cache key)."""
        return f"{self.name}|{self.model}|{lang}"

    def synthesize(self, text: str, lang: str) -> Audio:
        started = time.perf_counter()
        try:
            audio = self._synthesize(text, lang)
        except Exception as exc:  # noqa: BLE001 — every failure becomes TTSError with no content
            log.warning("tts failed provider=%s error=%s", self.name, type(exc).__name__)
            raise TTSError(exc.args[0] if isinstance(exc, TTSError) and exc.args else type(exc).__name__) from None
        if not audio.data:
            raise TTSError("empty_audio")
        # Cost tracking without content: provider, size of the input, latency.
        log.info("tts synth provider=%s model=%s chars=%d ms=%d", self.name, self.model, len(text),
                 int((time.perf_counter() - started) * 1000))
        return audio

    def _synthesize(self, text: str, lang: str) -> Audio:
        raise NotImplementedError


class OpenAICompatibleTTS(TTSProvider):
    name = "openai_compatible"

    def __init__(self, base_url: str, api_key: str, model: str, voices: dict[str, str], fmt: str = "mp3",
                 timeout_s: float = 30.0, transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.voices = {k: v for k, v in voices.items() if v}
        self.fmt = fmt if fmt in MIME else "mp3"
        self._client = httpx.Client(timeout=timeout_s, transport=transport)

    def supports(self, lang: str) -> bool:
        return lang in self.voices

    def cache_id(self, lang: str) -> str:
        return f"{self.name}|{self.base_url}|{self.model}|{self.voices.get(lang, '')}|{self.fmt}|{lang}"

    def _synthesize(self, text: str, lang: str) -> Audio:
        if lang not in self.voices:
            raise TTSError("no_voice")
        r = self._client.post(
            f"{self.base_url}/audio/speech",
            headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
            json={"model": self.model, "input": text, "voice": self.voices[lang], "response_format": self.fmt},
        )
        if r.status_code >= 400:
            raise TTSError(f"http_{r.status_code}")
        mime = r.headers.get("content-type", "").split(";")[0].strip()
        return Audio(r.content, mime if mime.startswith("audio/") else MIME[self.fmt])


class PiperTTS(TTSProvider):
    """Piper (open-source, local): `piper --model voice.onnx --output_file out.wav`, text on stdin. The WAV is
    written to a private temp dir (0700) and deleted at once."""

    name = "piper"
    local = True

    def __init__(self, binary: str, models: dict[str, str], timeout_s: float = 30.0):
        self.binary = binary
        self.models = {k: v for k, v in models.items() if v}
        self.model = ",".join(sorted(self.models.values()))
        self.timeout_s = timeout_s

    def supports(self, lang: str) -> bool:
        return lang in self.models

    def cache_id(self, lang: str) -> str:
        return f"{self.name}|{self.models.get(lang, '')}|{lang}"

    def _synthesize(self, text: str, lang: str) -> Audio:
        if lang not in self.models:
            raise TTSError("no_voice")
        from app.media.tempfiles import ephemeral_dir

        with ephemeral_dir() as d:
            out = d / "speech.wav"
            proc = subprocess.run(  # noqa: S603 — fixed argv, no shell; the text goes through stdin
                [self.binary, "--model", self.models[lang], "--output_file", str(out)],
                input=text.encode("utf-8"), capture_output=True, timeout=self.timeout_s, check=False,
            )
            if proc.returncode != 0 or not out.is_file():
                raise TTSError(f"exit_{proc.returncode}")
            return Audio(out.read_bytes(), "audio/wav")


def build_tts(settings: Settings | None = None) -> TTSProvider | None:
    """None = no server voice (browser or none mode, or not configured)."""
    s = settings or get_settings()
    if s.tts_provider in ("browser", "none", ""):
        return None
    if s.tts_provider == "openai_compatible":
        if not s.tts_base_url or not s.tts_model:
            return None
        return OpenAICompatibleTTS(s.tts_base_url, s.tts_api_key, s.tts_model,
                                   {"ar": s.tts_voice_ar, "en": s.tts_voice_en}, s.tts_format, s.tts_timeout_s)
    if s.tts_provider == "piper":
        models = {"ar": s.tts_piper_model_ar, "en": s.tts_piper_model_en}
        return PiperTTS(s.tts_piper_bin, models, s.tts_timeout_s) if any(models.values()) else None
    raise ValueError(f"unknown TTS_PROVIDER: {s.tts_provider}")


@lru_cache
def get_tts() -> TTSProvider | None:
    return build_tts()
