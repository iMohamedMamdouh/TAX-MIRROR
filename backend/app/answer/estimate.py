"""POST /api/estimate: the simplified-regime estimator wrapped in the Answer contract.

The exact turnover exists only inside `handle_estimate`'s frame: it is parsed, passed to the deterministic
estimator, and dropped. It is never stored (no DB column takes it), never logged, never put in an insight event
and never sent to the LLM. The LLM receives a payload WITHOUT the turnover and WITHOUT the amount (the amount
could reveal the turnover) and only explains the bracket, rate and method in plain language. The amount sentence
is appended by code. Any number in the LLM text that is not in that payload rejects it (template fallback).
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.answer import templates as tpl
from app.answer.models import InsightEvent
from app.llm.usage import collect_usage, current_usage, summarize_usage
from app.answer.orchestrator import Deps, _clarify_question, _engine_parts
from app.answer.schema import DISCLAIMER, ESTIMATE_NOTICE, Answer, CitationOut, EstimateOut
from app.answer.session import load_session, merge_facts
from app.answer.validator import allowed_numbers, find_violations
from app.llm.base import LLMError, LLMProvider
from app.rules.estimator import (
    EstimateReason,
    EstimateResult,
    EstimateStatus,
    bracket_label,
    estimate_simplified_tax,
    fmt_egp,
    fmt_rate,
    parse_turnover,
)


class EstimateIn(BaseModel):
    session_id: str | None = Field(None, max_length=64)
    # Exact annual turnover in EGP: a JSON number or a numeric string. repr=False keeps it out of reprs/tracebacks.
    annual_turnover: str | int | float = Field(repr=False)
    lang: str | None = Field(None, pattern="^(ar|en)$")
    # Categorical answers to eligibility questions (facts.json vocabulary only).
    facts: dict[str, str | bool] = Field(default_factory=dict, max_length=20)


class _Explanation(BaseModel):
    summary: str = Field(min_length=1, max_length=1000)


SYSTEM = {
    "ar": """أنت تشرح نتيجة جاهزة لحاسبة النظام الضريبي المبسط في مصر. لست أنت من يحسب أو يقرر.
- اكتب فقرة قصيرة بالعربية الفصحى المبسطة تشرح الشريحة والسعر وطريقة تطبيقه كما في <estimate_result>.
- لا تذكر أي رقم غير موجود في <estimate_result>، ولا تحسب أي مبلغ. قيمة الضريبة يضيفها النظام بعدك.
- لا تقل إن الشخص مستحق بشكل قاطع، ولا تطلب بيانات شخصية.
- أعد JSON فقط بالحقل summary.""",
    "en": """You explain a ready-made result of Egypt's simplified-regime tax estimator. You compute and decide nothing.
- Write one short plain-English paragraph explaining the bracket, the rate and how it applies, as in <estimate_result>.
- Mention no number that is not in <estimate_result> and compute no amount; the system appends the tax amount.
- Never state eligibility as certain and never ask for personal data.
- Return JSON only with the field summary.""",
}


def explain_payload(r: EstimateResult, lang: str) -> dict[str, Any]:
    """What the LLM may see. No turnover, no amount."""
    b = r.bracket
    return {
        "bracket": bracket_label(b, lang) if b else None,
        "bracket_index": b.index if b else None,
        "rate": fmt_rate(b.rate_percent) if b else None,
        "method": r.method,
        "source": r.citation.title if r.citation else None,
        "article": r.citation.article if r.citation else None,
        "is_sample_table": r.is_sample,
    }


def explain(llm: LLMProvider, r: EstimateResult, lang: str, feedback: str | None = None) -> str:
    user = f"<estimate_result>\n{json.dumps(explain_payload(r, lang), ensure_ascii=False)}\n</estimate_result>"
    if feedback:
        user += f"\n\n{feedback}"
    out = llm.complete_json(_Explanation, SYSTEM["en" if lang == "en" else "ar"], user, tier="main",
                            max_tokens=400, purpose="explain_estimate")
    return out.summary


def template_explanation(r: EstimateResult, lang: str) -> str:
    b, c = r.bracket, r.citation
    method = tpl.tr(lang, "est_method_whole" if r.method == "whole_turnover" else "est_method_marginal")
    return f"{tpl.tr(lang, 'est_bracket', source=c.title, article=c.article, bracket=bracket_label(b, lang), rate=fmt_rate(b.rate_percent))} {method}"


def _explained(deps: Deps, r: EstimateResult, lang: str) -> tuple[str, bool, bool]:
    """→ (text, degraded, validator_fallback)."""
    template = template_explanation(r, lang)
    if deps.llm is None:
        return template, True, False
    allowed = allowed_numbers(explain_payload(r, lang), [])
    feedback = None
    for _ in range(2):
        try:
            text = explain(deps.llm, r, lang, feedback)
        except LLMError:
            return template, True, False
        bad = find_violations([text], allowed)
        if not bad:
            return text, False, False
        feedback = f"Your text contained numbers not in estimate_result: {', '.join(bad[:10])}. Use only those numbers."
    return template, False, True


def _failed_labels(r: EstimateResult, lang: str, results: set[str]) -> str:
    labels: list[str] = []
    for e in r.evaluations:
        for c in e.conditions:
            hit = (c.result.value in results and not c.is_exclusion) or (c.is_exclusion and c.result.value == "met"
                                                                         and "not_met" in results)
            if hit:
                lab = (c.label_en or c.label_ar) if lang == "en" else c.label_ar
                if lab not in labels:
                    labels.append(lab)
    return tpl.T[lang]["list_sep"].join(labels)


def handle_estimate(db, req: EstimateIn, deps: Deps, as_of: date, now: datetime) -> Answer:
    """Raises app.rules.estimator.TurnoverError on bad input (the API turns it into 422 without the value)."""
    with collect_usage():
        return _handle_estimate(db, req, deps, as_of, now)


def _handle_estimate(db, req: EstimateIn, deps: Deps, as_of: date, now: datetime) -> Answer:
    started = time.perf_counter()
    turnover = parse_turnover(req.annual_turnover)  # in memory only

    session = load_session(db, req.session_id, now)
    lang = req.lang or session.language or "ar"
    lang = "en" if lang == "en" else "ar"

    new_facts: dict[str, Any] = {}
    for fid, raw in req.facts.items():
        fact = deps.vocab.get(fid)
        if fact is None or fid == "annual_revenue_range":  # the range is derived from the turnover, never taken
            continue
        value = fact.parse_value(raw)
        new_facts[fid] = value if value is not None else "unknown"
    facts = merge_facts(session.facts or {}, new_facts)

    r = estimate_simplified_tax(turnover, as_of, facts, deps.brackets, deps.registry)
    del turnover  # nothing below needs it

    primary = r.evaluations[0] if r.evaluations else None
    degraded, validator_fallback = deps.llm is None, False
    parts: dict[str, Any] = {}
    clarifying = None
    estimate = None
    status = "answered"
    table_cite = ([CitationOut(title=r.citation.title, article=r.citation.article, url=r.citation.url,
                               effective_date=r.citation.effective_date.isoformat())] if r.citation else [])
    if primary is not None:
        parts = _engine_parts(primary, lang, {})
        parts["citations"] = table_cite + [c for c in parts["citations"] if c not in table_cite]
    else:
        parts = {"citations": table_cite}

    if r.status is EstimateStatus.estimated:
        text, degraded_llm, validator_fallback = _explained(deps, r, lang)
        degraded = degraded or degraded_llm
        summary = f"{text} {tpl.tr(lang, 'est_amount', amount=fmt_egp(r.amount_egp))} {ESTIMATE_NOTICE[lang]}"
        estimate = EstimateOut(
            bracket=bracket_label(r.bracket, lang), rate=fmt_rate(r.bracket.rate_percent),
            amount=float(r.amount_egp), notice=ESTIMATE_NOTICE[lang],
            citation={"title": r.citation.title, "article": r.citation.article, "url": r.citation.url,
                      "effective_date": r.citation.effective_date.isoformat(), "table_id": r.table_id,
                      "table_version": r.table_version},
        )
    elif r.status is EstimateStatus.unavailable:
        summary = tpl.tr(lang, "estimate_unavailable")
    elif r.reason is EstimateReason.above_ceiling:
        summary = tpl.tr(lang, "est_above_ceiling", ceiling=fmt_egp(r.ceiling_egp))
    elif r.reason is EstimateReason.rule_expired:
        summary = f"{tpl.tr(lang, 'est_expired', title=tpl.title_of(primary, lang))} {tpl.summary_for(primary, deps.vocab, lang)}"
    elif r.reason is EstimateReason.conditions_not_met:
        summary = tpl.tr(lang, "est_not_met", failed=_failed_labels(r, lang, {"not_met"}))
    elif r.status is EstimateStatus.needs_review:
        summary = tpl.tr(lang, "est_needs_review", review=_failed_labels(r, lang, {"needs_review"}))
    else:  # needs_info: ask the first missing categorical fact
        clarifying = next((q for f in r.missing_facts if (q := _clarify_question(f, deps.vocab, lang))), None)
        if clarifying is not None:
            status = "clarify"
            summary = tpl.tr(lang, "est_needs_info", question=clarifying.text)
        else:
            summary = tpl.summary_for(primary, deps.vocab, lang)
    if r.is_sample:
        summary = f"{summary} {tpl.tr(lang, 'est_sample')}"

    others = r.evaluations[1:]
    suggestions = tpl.suggestions(primary, others, lang, "estimate_tax")
    answer = Answer(status=status, language=lang, summary=summary, estimate=estimate,
                    clarifying_question=clarifying, suggested_questions=suggestions,
                    disclaimer=DISCLAIMER[lang], rule_ids=[e.rule_id for e in r.evaluations],
                    intent="estimate_tax", **parts)

    # session keeps categorical facts only — never the turnover, the derived range, the bracket or the amount
    session.facts = facts
    session.language = lang
    session.turns = (session.turns or 0) + 1
    session.updated_at = now
    answer.session_id = session.id
    answer.degraded_mode = degraded
    db.add(InsightEvent(
        intent="estimate_tax", language=lang, input_language=lang, status=answer.status,
        gate=f"estimate_{r.status.value}", topics=[], rule_ids=answer.rule_ids, redacted_types=[],
        degraded=degraded, validator_fallback=validator_fallback, understanding_source="form",
        retrieval_top_score=None, latency_ms=int((time.perf_counter() - started) * 1000), input_mode="form",
        llm_usage=summarize_usage(current_usage()),  # tokens only; the turnover is never part of an event
    ))
    db.commit()
    return answer
