"""Speech-to-text provider abstraction.

- STT_MODE=api   → Whisper behind an OpenAI-compatible `/audio/transcriptions` endpoint (Groq or OpenAI), for the demo.
- STT_MODE=local → faster-whisper on CPU; raw audio never leaves the server (production).

Transcripts are returned to the caller only; the caller shields them before they are shown or stored.
Usage records hold provider, model, audio seconds, latency and success — never text.
"""

from __future__ import annotations

import io
import logging
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import httpx

from app.core.config import Settings, get_settings

log = logging.getLogger("tax_mirror.stt")

# No vocabulary prompt is sent: on unclear audio Whisper tends to echo the prompt instead of transcribing
# (observed in testing), which would put words in the user's mouth.

PROVIDER_DEFAULTS = {
    "groq": ("https://api.groq.com/openai/v1", "whisper-large-v3"),
    "openai": ("https://api.openai.com/v1", "whisper-1"),
}


class STTError(Exception):
    pass


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None
    duration_s: float | None
    warnings: tuple[str, ...] = ()


def looks_looped(text: str, n: int = 3, max_repeats: int = 3) -> bool:
    """Whisper's classic failure on unclear audio: the same phrase repeated over and over."""
    words = text.split()
    counts: dict[tuple[str, ...], int] = {}
    for i in range(len(words) - n + 1):
        key = tuple(words[i:i + n])
        counts[key] = counts.get(key, 0) + 1
        if counts[key] > max_repeats:
            return True
    return False


def _with_checks(t: Transcript) -> Transcript:
    warnings = list(t.warnings)
    if not t.text.strip():
        warnings.append("no_speech")
    elif looks_looped(t.text):
        warnings.append("transcript_unreliable")
    return Transcript(t.text, t.language, t.duration_s, tuple(warnings))


@dataclass(frozen=True)
class STTUsage:
    provider: str
    model: str
    audio_seconds: float | None
    latency_ms: int
    ok: bool
    error: str | None
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class STTProvider:
    name = "base"
    model = ""

    def transcribe(self, audio: bytes, filename: str, language: str = "ar") -> Transcript:
        started = time.perf_counter()
        try:
            out = _with_checks(self._transcribe(audio, filename, language))
        except Exception as exc:  # noqa: BLE001 — every failure becomes STTError; no content in the message
            _record(STTUsage(self.name, self.model, None, _ms(started), False, type(exc).__name__))
            raise STTError(type(exc).__name__) from None
        _record(STTUsage(self.name, self.model, out.duration_s, _ms(started), True, None))
        return out

    def _transcribe(self, audio: bytes, filename: str, language: str) -> Transcript:
        raise NotImplementedError


class WhisperAPIProvider(STTProvider):
    """OpenAI-compatible transcription endpoint (Groq, OpenAI, or a self-hosted server)."""

    def __init__(self, base_url: str, api_key: str, model: str, name: str = "whisper_api", timeout_s: float = 60.0,
                 transport: httpx.BaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.name = name
        self._client = httpx.Client(timeout=timeout_s, transport=transport)

    def _transcribe(self, audio: bytes, filename: str, language: str) -> Transcript:
        data = {"model": self.model, "response_format": "verbose_json", "temperature": "0",
                "language": "en" if language == "en" else "ar"}
        r = self._client.post(f"{self.base_url}/audio/transcriptions",
                              headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
                              data=data, files={"file": (filename, audio)})
        if r.status_code >= 400:
            raise STTError(f"http_{r.status_code}")
        body = r.json()
        return Transcript(text=(body.get("text") or "").strip(), language=body.get("language"),
                          duration_s=body.get("duration"))


class LocalWhisperProvider(STTProvider):
    """faster-whisper on CPU. The model loads once, lazily, and is shared across requests."""

    name = "faster_whisper"

    def __init__(self, model: str = "small", compute_type: str = "int8"):
        self.model = model
        self.compute_type = compute_type
        self._model = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel  # optional dependency (requirements-ml.txt)

                self._model = WhisperModel(self.model, device="cpu", compute_type=self.compute_type)
        return self._model

    def _transcribe(self, audio: bytes, filename: str, language: str) -> Transcript:
        model = self._load()
        # Default temperature fallback + no conditioning on previous text + n-gram block: the standard
        # guards against repetition loops.
        segments, info = model.transcribe(io.BytesIO(audio), language="en" if language == "en" else "ar",
                                          beam_size=5, vad_filter=True, condition_on_previous_text=False,
                                          no_repeat_ngram_size=3)
        text = " ".join(s.text.strip() for s in segments).strip()
        return Transcript(text=text, language=info.language, duration_s=info.duration)


def build_stt(settings: Settings | None = None) -> STTProvider | None:
    s = settings or get_settings()
    if s.stt_mode == "local":
        return LocalWhisperProvider(s.stt_local_model, s.stt_local_compute_type)
    if s.stt_mode != "api":
        raise ValueError(f"unknown STT_MODE: {s.stt_mode}")
    base, model = PROVIDER_DEFAULTS.get(s.stt_provider, ("", ""))
    base = s.stt_base_url or base
    model = s.stt_model or model
    if not base or not model or (s.stt_provider in PROVIDER_DEFAULTS and not s.stt_api_key):
        return None  # not configured → voice endpoint answers 503, the rest of the app keeps working
    return WhisperAPIProvider(base, s.stt_api_key, model, name=s.stt_provider, timeout_s=s.stt_timeout_s)


@lru_cache
def get_stt() -> STTProvider | None:
    return build_stt()


# ---------------------------------------------------------------- duration

def can_measure_duration() -> bool:
    """True when some tool can read audio length: ffprobe/ffmpeg (Docker image, `brew install ffmpeg`) or PyAV."""
    if shutil.which("ffprobe") or shutil.which("ffmpeg"):
        return True
    try:
        import av  # noqa: F401 — optional (requirements-ml.txt)
    except ImportError:
        return False
    return True


def audio_duration(path: Path) -> float | None:
    """Duration in seconds via ffprobe (then a full decode, then PyAV), or None when it cannot be determined."""
    exe = shutil.which("ffprobe")
    if exe is None:
        if shutil.which("ffmpeg"):
            try:
                return _decode_duration(path)
            except (subprocess.TimeoutExpired, OSError):
                return None
        return _av_duration(path)
    try:
        out = subprocess.run(
            [exe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=20, check=False)
        value = out.stdout.strip()
        return float(value) if value and value != "N/A" else _decode_duration(path)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None


def _av_duration(path: Path) -> float | None:
    """PyAV fallback (bundles its own FFmpeg libraries): container duration, else the last decoded frame."""
    try:
        import av
    except ImportError:
        return None
    try:
        with av.open(str(path)) as container:
            if container.duration:
                return container.duration / 1_000_000
            stream = container.streams.audio[0]
            end = 0.0
            for frame in container.decode(stream):
                if frame.time is not None:
                    end = frame.time + frame.samples / (frame.sample_rate or 1)
            return end or None
    except Exception:  # noqa: BLE001 — unreadable file
        return None


def _decode_duration(path: Path) -> float | None:
    """MediaRecorder webm often has no duration header; decode to count it (bounded by a timeout)."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return None
    out = subprocess.run([ffmpeg, "-v", "quiet", "-stats", "-i", str(path), "-f", "null", "-"],
                         capture_output=True, text=True, timeout=30, check=False)
    times = [p.split("time=")[1].split()[0] for p in out.stderr.replace("\r", "\n").split("\n") if "time=" in p]
    if not times:
        return None
    try:
        h, m, sec = times[-1].split(":")
        return int(h) * 3600 + int(m) * 60 + float(sec)
    except ValueError:
        return None


# ---------------------------------------------------------------- usage

_usage: list[STTUsage] = []
_usage_lock = threading.Lock()


def _ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def _record(rec: STTUsage) -> None:
    with _usage_lock:
        _usage.append(rec)
        del _usage[:-2000]
    log.info("stt_usage %s", asdict(rec))


def usage_records() -> list[STTUsage]:
    with _usage_lock:
        return list(_usage)
