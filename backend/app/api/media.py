"""Voice notes and documents → shielded text for the user to confirm → POST /api/ask.

POST /api/ask/voice     multipart: file (webm/ogg/mp3/m4a, ≤ MAX_AUDIO_MB, ≤ MAX_AUDIO_SECONDS), session_id?, lang?
POST /api/ask/document  multipart: file (jpeg/png/webp/pdf, ≤ MAX_UPLOAD_MB, ≤ MAX_DOCUMENT_PAGES), session_id?, lang?

Both return the Answer contract with status confirm_transcript / confirm_document and `extracted_text`
already passed through the PII shield. Nothing raw is stored, logged, or returned; the original upload is
processed in memory (or a private temp file deleted right away). After the user confirms (and possibly
edits) the text, the client sends it to POST /api/ask with input_source "voice" or "document".
"""

from __future__ import annotations

import logging

import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.answer import templates as tpl
from app.answer.models import InsightEvent
from app.answer.schema import DISCLAIMER, Answer
from app.answer.session import load_session
from app.core.config import get_settings
from app.core.db import get_db
from app.core.ratelimit import limit_media
from app.media import stt as stt_mod
from app.media.ocr import process_document
from app.media.tempfiles import ephemeral_file
from app.media.validate import AUDIO_TYPES, DOCUMENT_TYPES, SUFFIX, UploadRejected, check_upload
from app.shield.normalize import detect_input_language
from app.shield.redact import redact, redaction_notice

log = logging.getLogger(__name__)
router = APIRouter(tags=["media"])

MESSAGES = {
    "unsupported_type": ("نوع الملف غير مدعوم.", "This file type is not supported."),
    "type_mismatch": ("محتوى الملف لا يطابق نوعه.", "The file content does not match its type."),
    "file_too_large": ("حجم الملف أكبر من المسموح.", "The file is too large."),
    "empty_file": ("الملف فارغ.", "The file is empty."),
    "audio_too_long": ("التسجيل أطول من دقيقتين.", "The recording is longer than allowed."),
    "unreadable_audio": ("تعذر قراءة التسجيل.", "The recording could not be read."),
    "unreadable_image": ("تعذر قراءة الصورة.", "The image could not be read."),
    "image_too_large": ("أبعاد الصورة أكبر من المسموح.", "The image dimensions are too large."),
    "unreadable_pdf": ("تعذر قراءة ملف PDF.", "The PDF could not be read."),
    "too_many_pages": ("عدد صفحات الملف أكبر من المسموح.", "The PDF has too many pages."),
    "missing_file": ("لم يتم إرسال ملف.", "No file was sent."),
    "stt_unavailable": ("خدمة تحويل الصوت إلى نص غير متاحة حاليًا، يمكنك كتابة سؤالك.",
                        "Speech-to-text is not available right now; please type your question."),
    "stt_failed": ("تعذر تحويل التسجيل إلى نص، حاول مرة أخرى أو اكتب سؤالك.",
                   "The recording could not be transcribed; try again or type your question."),
    "ocr_failed": ("تعذرت قراءة النص من الملف.", "The text could not be read from the file."),
}
CONFIRM = {
    "voice": ("هذا ما فهمته من التسجيل. راجِع النص وعدّله إن لزم، ثم أكّد لإرسال السؤال.",
              "This is what I heard. Check and edit the text if needed, then confirm to send it."),
    "document": ("هذا النص الذي قرأته من الملف (بعد إخفاء البيانات الشخصية). راجِعه وعدّله إن لزم، ثم أكّد.",
                 "This is the text read from your file (personal data hidden). Check and edit it, then confirm."),
    "empty": ("لم أتمكن من استخراج نص واضح. جرّب تسجيلًا أو صورة أوضح، أو اكتب سؤالك.",
              "I could not extract clear text. Try a clearer recording or photo, or type your question."),
}


def _fail(code: str, status: int) -> HTTPException:
    ar, en = MESSAGES[code]
    return HTTPException(status, {"code": code, "message_ar": ar, "message_en": en})


async def _read_upload(request: Request, max_bytes: int) -> tuple[bytes, str | None, str | None, str | None]:
    """→ (data, content_type, session_id, lang). Rejects oversize bodies before reading them."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes + 64 * 1024:
        raise _fail("file_too_large", 413)
    try:
        form = await request.form(max_files=1, max_fields=4)
    except Exception:  # noqa: BLE001 — malformed multipart
        raise _fail("missing_file", 422) from None
    try:
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise _fail("missing_file", 422)
        data = await upload.read(max_bytes + 1)
        content_type = upload.content_type
    finally:
        await form.close()  # Starlette's spooled temp files are anonymous and are released here
    session_id = form.get("session_id") if isinstance(form.get("session_id"), str) else None
    lang = form.get("lang") if form.get("lang") in ("ar", "en") else None
    if session_id and len(session_id) > 64:
        session_id = None
    return data, content_type, session_id, lang


def _confirm_answer(db: Session, kind: str, status: str, text: str, findings, session_id: str | None,
                    lang_hint: str | None, started: float, extra: dict | None = None) -> Answer:
    now = datetime.now(timezone.utc)
    session = load_session(db, session_id, now)
    lang = lang_hint or ("en" if text and detect_input_language(text) == "en" else (session.language or "ar"))
    lang = "en" if lang == "en" else "ar"
    i = 1 if lang == "en" else 0
    summary = CONFIRM[kind][i] if text.strip() else CONFIRM["empty"][i]
    session.updated_at = now
    answer = Answer(status=status, language=lang, summary=summary, extracted_text=text,
                    suggested_questions=list(tpl.T[lang]["q_generic"][:3]), disclaimer=DISCLAIMER[lang],
                    redaction_notice=redaction_notice(findings, lang), session_id=session.id, **(extra or {}))
    db.add(InsightEvent(intent="intake", language=lang, input_language=detect_input_language(text) if text else lang,
                        status=status, gate=f"{kind}_extracted" if text.strip() else f"{kind}_empty", topics=[],
                        rule_ids=[], redacted_types=sorted({f.type for f in findings}), degraded=False,
                        validator_fallback=False, understanding_source="none", retrieval_top_score=None,
                        latency_ms=int((time.perf_counter() - started) * 1000), input_mode=kind))
    db.commit()
    return answer


def _transcribe(data: bytes, fmt: str, lang: str | None) -> stt_mod.Transcript:
    s = get_settings()
    provider = stt_mod.get_stt()
    if provider is None:
        raise _fail("stt_unavailable", 503)
    with ephemeral_file(data, SUFFIX[fmt]) as path:  # deleted when the block ends
        duration = stt_mod.audio_duration(path)
    if duration is None:
        if stt_mod.can_measure_duration():
            raise _fail("unreadable_audio", 422)
        # No ffmpeg/ffprobe/PyAV on this machine (e.g. a local run without `brew install ffmpeg`): do not reject
        # every recording; the size limit still applies and the length is checked from the transcript below.
        log.warning("audio length unknown: install ffmpeg to check it before transcription")
    elif duration > s.max_audio_seconds + 1:
        raise _fail("audio_too_long", 413)
    try:
        transcript = provider.transcribe(data, f"audio{SUFFIX[fmt]}", language=lang or get_settings().stt_language)
    except stt_mod.STTError:
        raise _fail("stt_failed", 502) from None
    if duration is None and transcript.duration_s and transcript.duration_s > s.max_audio_seconds + 1:
        raise _fail("audio_too_long", 413)
    return transcript


@router.post("/ask/voice", response_model=Answer, dependencies=[Depends(limit_media)],
             openapi_extra={"requestBody": {"content": {"multipart/form-data": {"schema": {
                 "type": "object", "required": ["file"], "properties": {
                     "file": {"type": "string", "format": "binary"}, "session_id": {"type": "string"},
                     "lang": {"type": "string", "enum": ["ar", "en"]}}}}}}})
async def ask_voice(request: Request, db: Session = Depends(get_db)) -> Answer:
    """Voice note → shielded transcript for confirmation (status confirm_transcript)."""
    started = time.perf_counter()
    s = get_settings()
    data, content_type, session_id, lang = await _read_upload(request, s.max_audio_mb * 1024 * 1024)
    try:
        fmt = check_upload(data, content_type, AUDIO_TYPES, s.max_audio_mb * 1024 * 1024)
    except UploadRejected as exc:
        raise _fail(exc.code, exc.status) from None
    transcript = await run_in_threadpool(_transcribe, data, fmt, lang)
    del data
    text, findings = redact(transcript.text) if transcript.text.strip() else ("", [])
    extra = {"extraction": {"method": "stt", "duration_s": transcript.duration_s,
                            "warnings": list(transcript.warnings)}}
    del transcript
    return _confirm_answer(db, "voice", "confirm_transcript", text, findings, session_id, lang, started, extra)


@router.post("/ask/document", response_model=Answer, dependencies=[Depends(limit_media)],
             openapi_extra={"requestBody": {"content": {"multipart/form-data": {"schema": {
                 "type": "object", "required": ["file"], "properties": {
                     "file": {"type": "string", "format": "binary"}, "session_id": {"type": "string"},
                     "lang": {"type": "string", "enum": ["ar", "en"]}}}}}}})
async def ask_document(request: Request, db: Session = Depends(get_db)) -> Answer:
    """Photo or PDF → OCR → shielded text + masked preview for confirmation (status confirm_document)."""
    started = time.perf_counter()
    s = get_settings()
    max_bytes = s.max_upload_mb * 1024 * 1024
    data, content_type, session_id, lang = await _read_upload(request, max_bytes)
    try:
        fmt = check_upload(data, content_type, DOCUMENT_TYPES, max_bytes)
        result = await run_in_threadpool(process_document, data, fmt, s.max_image_pixels, s.max_document_pages)
    except UploadRejected as exc:
        raise _fail(exc.code, exc.status) from None
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 — tesseract/poppler failure; never echo content
        raise _fail("ocr_failed", 422) from None
    finally:
        del data
    extra = {"masked_preview": result.preview_data_url(),
             "extraction": {"method": result.method, "pages": result.pages, "mean_confidence": result.mean_confidence,
                            "masked_boxes": result.masked_boxes, "truncated": result.truncated,
                            "warnings": result.warnings}}
    return _confirm_answer(db, "document", "confirm_document", result.text, result.findings, session_id, lang,
                           started, extra)
