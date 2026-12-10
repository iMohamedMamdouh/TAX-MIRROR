"""The Answer contract (backend → frontend), as specified in CLAUDE.md."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

AnswerStatus = Literal["answered", "clarify", "handoff", "out_of_scope", "confirm_transcript", "confirm_document"]
Lang = Literal["ar", "en"]

DISCLAIMER = {
    "ar": "هذه إجابة استرشادية ولا تُعد رأيًا ملزمًا لمصلحة الضرائب أو فتوى ضريبية.",
    "en": "This is guidance only and is not a binding opinion of the Egyptian Tax Authority or a tax ruling.",
}
ESTIMATE_NOTICE = {"ar": "هذا تقدير استرشادي غير ملزم.", "en": "This is a non-binding, indicative estimate."}


class ConditionOut(BaseModel):
    label: str
    result: Literal["met", "not_met", "unknown", "needs_review"]
    explanation: str = ""


class DeadlineOut(BaseModel):
    date: str | None = None
    days_left: int | None = None
    expired: bool = False


class AlternativeOut(BaseModel):
    rule_id: str
    title: str
    why: str = ""


class CitationOut(BaseModel):
    title: str
    article: str
    url: str
    effective_date: str


class EstimateOut(BaseModel):
    bracket: str
    rate: str
    amount: float
    currency: Literal["EGP"] = "EGP"
    notice: str
    citation: dict[str, Any]


class ClarifyingQuestion(BaseModel):
    text: str
    options: list[str]
    # Machine-readable twin of `options` so the UI can send a structured answer back.
    fact: str | None = None
    values: list[Any] = []


class LetterDateOut(BaseModel):
    raw: str  # as read from the letter (OCR text may be wrong)
    date: str  # ISO
    days_left: int | None = None  # computed by code against today, never by the model
    passed: bool = False
    context: str = ""


class LetterOut(BaseModel):
    """Deterministic reading of an uploaded letter (explain_letter). Nothing here is stored."""
    kinds: list[str] = []  # keys from app.answer.letter.KINDS
    labels: list[str] = []
    actions: list[str] = []
    dates: list[LetterDateOut] = []
    periods: list[str] = []  # e.g. "خلال 30 يومًا", as written
    reliable: bool = False  # False for OCR text: dates must be checked against the original
    notice: str = ""
    account_specific: bool = False  # payment/assessment/penalty: the assistant cannot check the user's file


class SpeechOut(BaseModel):
    """What the «استمع» button reads (phase 14), built by the server from this answer.

    mode "server": POST /api/tts {text, lang, token} returns audio (cached per text).
    mode "browser": the device's own voice reads `text` (no server voice for this language)."""

    text: str
    lang: Lang
    mode: Literal["server", "browser"]
    token: str | None = None


class Answer(BaseModel):
    status: AnswerStatus
    language: Lang
    summary: str
    conditions: list[ConditionOut] = []
    documents: list[str] = []
    steps: list[str] = []
    deadline: DeadlineOut = Field(default_factory=DeadlineOut)
    alternatives: list[AlternativeOut] = []
    estimate: EstimateOut | None = None
    citations: list[CitationOut] = []
    clarifying_question: ClarifyingQuestion | None = None
    suggested_questions: list[str] = Field(default_factory=list, min_length=3, max_length=3)
    redaction_notice: str | None = None
    handoff_id: str | None = None
    degraded_mode: bool = False
    disclaimer: str
    # Extensions beyond the CLAUDE.md contract
    session_id: str | None = None
    rule_ids: list[str] = []
    # Understood intent; the UI shows the estimator card (numeric turnover field) for "estimate_tax".
    intent: str | None = None
    # True when the UI should show the estimator card (simplified regime, bracket table in force).
    offer_estimator: bool = False
    # confirm_transcript / confirm_document: the shielded text to show, edit and confirm (then sent to /api/ask
    # with input_source), a masked preview of the page (PII boxes blacked out; data URL, never stored) and
    # extraction details (method, pages, mean_confidence, masked_boxes, truncated, warnings).
    extracted_text: str | None = None
    masked_preview: str | None = None
    extraction: dict[str, Any] | None = None
    # explain_letter: what the uploaded letter asks, its dates and periods (deterministic), see LetterOut.
    letter: LetterOut | None = None
    # Listen button (phase 14); None when there is nothing to read or TTS_PROVIDER=none.
    speech: SpeechOut | None = None
