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
