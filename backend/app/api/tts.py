"""POST /api/tts — audio for the «استمع» button (phase 14).

Only text signed by this server (Answer.speech.token) is synthesized, so the endpoint is not an open
"speak anything" proxy and no user input reaches a TTS provider. Audio is cached per text and voice; a
cache hit costs nothing and does not count against the rate limit. 503 tts_unavailable → the browser
uses the device's own voice for the same text.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.ratelimit import RateLimiter, client_key
from app.tts import service
from app.tts.providers import TTSError, get_tts

router = APIRouter(tags=["tts"])
_limiter = RateLimiter(limit=0)


class TTSIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    lang: Literal["ar", "en"]
    token: str = Field(min_length=1, max_length=128)


def _err(status: int, code: str, ar: str, en: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message_ar": ar, "message_en": en})


def _limited(request: Request) -> bool:
    limit = get_settings().tts_rate_limit_per_minute
    if _limiter.limit != limit:
        _limiter.limit = limit
    return not _limiter.allow(client_key(request))


@router.post("/tts", response_class=Response,
             responses={200: {"content": {"audio/mpeg": {}, "audio/wav": {}}, "description": "the answer read aloud"}})
async def tts(body: TTSIn, request: Request) -> Response:
    s = get_settings()
    if len(body.text) > s.tts_max_chars + 50:
        raise _err(413, "too_long", "النص أطول من المسموح.", "The text is too long.")
    if not service.verify_token(body.text, body.lang, body.token):
        raise _err(403, "bad_token", "لا يمكن قراءة هذا النص.", "This text cannot be read aloud.")
    provider = get_tts()
    if provider is None or not provider.supports(body.lang):
        raise _err(503, "tts_unavailable", "القراءة الصوتية من الخادم غير متاحة.", "Server voice is unavailable.")
    key, audio = service.lookup(body.text, body.lang)
    hit = audio is not None
    if audio is None:
        if _limited(request):
            raise HTTPException(429, {"code": "rate_limited", "message_ar": "طلبات كثيرة، حاول بعد دقيقة.",
                                      "message_en": "Too many requests, try again in a minute."},
                                headers={"Retry-After": "60"})
        try:
            audio = await run_in_threadpool(service.synthesize, key, body.text, body.lang)
        except TTSError:
            raise _err(503, "tts_unavailable", "تعذّرت القراءة الصوتية الآن.", "Reading aloud failed.") from None
    return Response(audio.data, media_type=audio.mime, headers={
        "Cache-Control": "private, max-age=86400", "ETag": f'"{key[:32]}"', "X-TTS-Cache": "hit" if hit else "miss"})
