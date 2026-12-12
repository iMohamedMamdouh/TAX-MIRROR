from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    app_domain: str = "localhost"
    cors_origins: str = "http://localhost:5173"

    database_url: str = "sqlite:///./taxmirror.db"

    # Primary LLM: open-source model behind an OpenAI-compatible endpoint.
    llm_provider: str = "openai_compatible"  # openai_compatible | anthropic | none
    llm_fallback_provider: str = "none"  # none | anthropic | openai_compatible
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model_fast: str = ""
    llm_model_main: str = ""
    # Optional: the LoRA-tuned small model for the understanding step only (finetune/README.md), served on the
    # same OpenAI-compatible endpoint (e.g. vLLM --lora-modules name). Empty = LLM_MODEL_FAST.
    llm_model_understanding: str = ""
    # Set when that model runs on its own server (vLLM/llama.cpp); the main models stay on LLM_BASE_URL.
    llm_understanding_base_url: str = ""
    llm_understanding_api_key: str = ""
    llm_timeout_s: float = 30.0
    llm_temperature: float = 0.2
    # Sent only to models that accept it (dropped automatically after a 400 that names it). Empty = not sent.
    llm_reasoning_effort_main: str = ""
    llm_reasoning_effort_fast: str = ""
    llm_max_retries: int = 3  # on 429 / 5xx / network errors, exponential backoff
    llm_retry_base_s: float = 0.5

    # Optional Claude fallback / comparison.
    anthropic_api_key: str = ""
    anthropic_model_fast: str = "claude-haiku-5-5"
    anthropic_model_main: str = "claude-sonnet-5-5"

    stt_mode: str = "api"  # api | local
    stt_provider: str = "groq"  # groq | openai | openai_compatible (api mode)
    stt_api_key: str = ""
    stt_base_url: str = ""  # default per provider; required for openai_compatible
    stt_model: str = ""  # default per provider (groq: whisper-large-v3, openai: whisper-1)
    stt_model_alt: str = ""  # second model for comparison only (eval/compare_models.py)
    stt_language: str = "ar"  # used when the request does not say
    stt_local_model: str = "medium"  # faster-whisper size or path (local mode; audio never leaves the server)
    stt_local_compute_type: str = "int8"
    stt_timeout_s: float = 60.0

    # Voice notes and documents (phase 6). Originals are processed in memory / a private temp dir and
    # deleted immediately; nothing is kept.
    max_audio_mb: int = 10
    max_audio_seconds: int = 120
    max_document_pages: int = 5
    max_image_pixels: int = 40_000_000
    media_tmp_dir: str = ""  # empty → system temp dir
    media_rate_limit_per_minute: int = 10
    # Behind Caddy: take the client address from X-Forwarded-For (only enable behind a trusted proxy).
    trust_proxy_headers: bool = False

    # Text-to-speech for answers (phase 14). browser = the user's device reads the text (default: no cost, the
    # text never leaves the device) | openai_compatible = POST {TTS_BASE_URL}/audio/speech (a self-hosted
    # open-source TTS server or a host) | piper = local Piper CLI | none = no listen button.
    tts_provider: str = "browser"
    tts_base_url: str = ""
    tts_api_key: str = ""
    tts_model: str = ""
    tts_voice_ar: str = ""  # empty → Arabic answers fall back to the device's voice
    tts_voice_en: str = ""
    tts_format: str = "mp3"  # mp3 | wav (openai_compatible); piper always writes wav
    tts_timeout_s: float = 30.0
    tts_piper_bin: str = "piper"
    tts_piper_model_ar: str = ""  # path to a Piper .onnx voice
    tts_piper_model_en: str = ""
    tts_max_chars: int = 1500
    tts_cache_mb: int = 64  # in-memory audio cache per worker
    tts_cache_dir: str = ""  # optional disk cache shared by workers (production: a volume)
    tts_rate_limit_per_minute: int = 20  # syntheses per client (cache hits are free)
    tts_signing_key: str = ""  # empty → derived from JWT_SECRET

    sentry_dsn: str = ""
    app_release: str = ""  # set by deploy.sh (git commit) so Sentry groups errors per release

    embedding_model: str = "BAAI/bge-m3"
    # sentence_transformers (bge-m3, local CPU) | hashing (deterministic offline fallback for tests/CI)
    embedding_backend: str = "sentence_transformers"
    embedding_preload: bool = True  # load the model once at startup
    ocr_dpi: int = 300
    corpus_dir: str = "corpus"

    # Trust gate: minimum cosine similarity (bge-m3) for a retrieved chunk to count as support.
    retrieval_min_score: float = 0.5
    retrieval_k: int = 4
    timezone: str = "Africa/Cairo"

    # Shared secret for /admin/* scripts (CLI/CI). Staff with the reviewer or admin role can use a JWT instead.
    admin_api_token: str = ""
    max_upload_mb: int = 15

    # Staff console (phase 8). In production JWT_SECRET must be set (>= 32 chars) or staff login is refused.
    jwt_secret: str = "dev-only-secret"
    jwt_ttl_minutes: int = 480
    admin_email: str = "admin@example.com"
    admin_password: str = ""  # empty → no admin is seeded
    login_rate_limit_per_minute: int = 10
    handoff_rate_limit_per_minute: int = 5

    # Dashboard (phase 9)
    insight_min_group: int = 5  # nothing is shown for a group smaller than this
    insight_sample_retention_days: int = 90
    insight_cluster_threshold: float = 0.0  # 0 = default for the embedding backend
    # Per-model prices in USD per million tokens, JSON: {"model-id": [input, output]}. Empty → no cost shown.
    llm_prices: str = ""

    rules_dir: str = "rules_data"
    load_sample_rules: bool = False
    # How often each worker checks the database for rule versions approved in the update workflow.
    rules_refresh_seconds: float = 5.0

    # Official-update watcher (app/updates/watch.py): pages listing laws/decisions, checked by cron or a reviewer.
    # New or changed files are stored, ingested and drafted for review; nothing is published automatically.
    watch_urls: str = ("https://eta.gov.eg/ar/content/aladlt-altryfyt-lmbadrt-alhwafz-w-altshylat-aldrybyt,"
                       "https://eta.gov.eg/ar/news")
    watch_allowed_hosts: str = "eta.gov.eg,www.eta.gov.eg,mof.gov.eg,www.mof.gov.eg"
    watch_max_new: int = 10  # new documents imported per run (the rest wait for the next run)

    @property
    def rules_data_path(self) -> Path:
        p = Path(self.rules_dir)
        return p if p.is_absolute() else BACKEND_DIR / p

    @property
    def rules_path(self) -> Path:
        return self.rules_data_path / "rules"

    @property
    def facts_path(self) -> Path:
        return self.rules_data_path / "facts.json"

    @property
    def brackets_path(self) -> Path:
        return self.rules_data_path / "simplified_brackets.json"

    @property
    def corpus_path(self) -> Path:
        p = Path(self.corpus_dir)
        return p if p.is_absolute() else BACKEND_DIR / p

    @property
    def manifest_path(self) -> Path:
        return self.corpus_path / "sources.json"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
