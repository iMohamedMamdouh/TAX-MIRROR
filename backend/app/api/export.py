"""Exports: readiness report PDF and deadline calendar files.

POST /api/export/report         {session_id?, rule_id, lang} → application/pdf
GET  /api/export/deadline.ics   ?rule_id=…&lang=…            → text/calendar (the rule's deadline)
GET  /api/export/deadline.ics   ?date=YYYY-MM-DD&lang=…      → text/calendar (a date read from a letter)

Both are rebuilt on the server from the rules engine (and the session's categorical facts): nothing the client
types is put into a file, so no personal data can end up in it.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.answer import templates as tpl
from app.answer.models import ChatSession
from app.answer.orchestrator import engine_parts
from app.answer.schema import DISCLAIMER
from app.answer.session import SESSION_TTL, _aware
from app.api import ask as ask_api
from app.core.db import get_db
from app.core.ratelimit import limit_media
from app.report.ics import deadline_ics
from app.report.pdf import T as REPORT_T
from app.report.pdf import ReportData, ReportUnavailable, render_pdf
from app.rules.evaluator import RuleEvaluation, evaluate
from app.rules.service import get_facts, get_registry

router = APIRouter(prefix="/export", tags=["export"])

_RULE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
MESSAGES = {
    "unknown_rule": ("هذا التيسير غير موجود.", "This facilitation does not exist."),
    "no_deadline": ("لا يوجد موعد نهائي لهذا التيسير.", "This facilitation has no deadline."),
    "deadline_passed": ("هذا الموعد انتهى بالفعل.", "This date has already passed."),
    "bad_request": ("طلب غير صالح.", "Invalid request."),
    "report_unavailable": ("إنشاء التقرير غير متاح حاليًا على الخادم.", "Report generation is not available on "
                                                                         "this server right now."),
}
ICS_TEXT = {
    "ar": {"rule": "آخر موعد: {title}", "letter": "موعد ورد في خطاب مصلحة الضرائب",
           "letter_desc": "تاريخ مقروء من خطاب رفعته؛ راجعه على الخطاب الأصلي قبل الاعتماد عليه.",
           "source": "المصدر: {title} — {article}"},
    "en": {"rule": "Deadline: {title}", "letter": "Date from a Tax Authority letter",
           "letter_desc": "A date read from a letter you uploaded; check it on the original letter first.",
           "source": "Source: {title} — {article}"},
}


def _fail(code: str, status: int) -> HTTPException:
    ar, en = MESSAGES[code]
    return HTTPException(status, {"code": code, "message_ar": ar, "message_en": en})


def _evaluate(rule_id: str, facts: dict, as_of: date) -> RuleEvaluation:
    if not _RULE_ID.match(rule_id):
        raise _fail("bad_request", 422)
    registry = get_registry()
    if not any(r.id == rule_id for r in registry.rules):
        raise _fail("unknown_rule", 404)
    result = evaluate(registry.rules, facts, as_of, rule_ids=[rule_id])
    if not result.results:
        raise _fail("unknown_rule", 404)
    return result.results[0]


def _session_facts(db: Session, session_id: str | None) -> dict:
    """Categorical facts of a live session (read only; a missing or expired session means no facts)."""
    if not session_id or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", session_id):
        return {}
    s = db.get(ChatSession, session_id)
    if s is None or datetime.now(timezone.utc) - _aware(s.updated_at) > SESSION_TTL:
        return {}
    return dict(s.facts or {})


def build_report(ev: RuleEvaluation, lang: str, as_of: date) -> ReportData:
    vocab = get_facts()
    parts = engine_parts(ev, lang, {})
    t = REPORT_T["en" if lang == "en" else "ar"]
    gaps = [f"{c.label} — {t['status_' + c.result]}" for c in parts["conditions"]
            if c.result in ("not_met", "unknown", "needs_review")]
    for fid in ev.missing_facts:
        f = vocab.get(fid)
        label = ((f.label_en if lang == "en" else f.label_ar) if f else fid)
        line = t["missing"].format(label=label)
        if line not in gaps:
            gaps.append(line)
    return ReportData(
        lang=lang, title=tpl.title_of(ev, lang), summary=tpl.summary_for(ev, vocab, lang),
        conditions=[c.model_dump() for c in parts["conditions"]], gaps=gaps, documents=parts["documents"],
        steps=parts["steps"], deadline=parts["deadline"].model_dump(), alternatives=[a.model_dump() for a in
                                                                                     parts["alternatives"]],
        citations=[c.model_dump() for c in parts["citations"]], disclaimer=DISCLAIMER[lang], generated=as_of,
        is_sample=ev.is_sample)


class ReportIn(BaseModel):
    rule_id: str = Field(max_length=64)
    session_id: str | None = Field(default=None, max_length=64)
    lang: str = "ar"


@router.post("/report", response_class=Response, dependencies=[Depends(limit_media)],
             responses={200: {"content": {"application/pdf": {}}}})
async def readiness_report(body: ReportIn, db: Session = Depends(get_db)) -> Response:
    """Readiness report PDF for one facilitation, from the engine and the session's categorical facts."""
    lang = "en" if body.lang == "en" else "ar"
    as_of = ask_api.today()
    ev = _evaluate(body.rule_id, _session_facts(db, body.session_id), as_of)
    data = build_report(ev, lang, as_of)
    try:
        pdf = await run_in_threadpool(render_pdf, data)
    except ReportUnavailable:
        raise _fail("report_unavailable", 503) from None
    name = f"tax-mirror-report-{ev.rule_id}.pdf"
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.get("/deadline.ics", response_class=Response, responses={200: {"content": {"text/calendar": {}}}})
def deadline_calendar(rule_id: str | None = Query(None, max_length=64),
                      date_: str | None = Query(None, alias="date", max_length=10),
                      lang: str = Query("ar", max_length=2)) -> Response:
    """Calendar file (.ics) for a facilitation deadline or a date read from a letter; reminder 7 days before."""
    lang = "en" if lang == "en" else "ar"
    t = ICS_TEXT[lang]
    as_of = ask_api.today()
    if rule_id:
        ev = _evaluate(rule_id, {}, as_of)
        if ev.deadline.date is None:
            raise _fail("no_deadline", 404)
        if ev.deadline.expired or ev.deadline.date < as_of:
            raise _fail("deadline_passed", 409)
        title = tpl.title_of(ev, lang)
        desc = "\n".join([
            t["source"].format(title=ev.citation.title, article=ev.citation.article),
            ev.citation.url, DISCLAIMER[lang]])
        body = deadline_ics(f"{ev.rule_id}-v{ev.rule_version}-{ev.deadline.date.isoformat()}@taxmirror",
                            ev.deadline.date, t["rule"].format(title=title), desc, ev.official_service_url)
        name = f"deadline-{ev.rule_id}.ics"
    elif date_:
        try:
            day = date.fromisoformat(date_)
        except ValueError:
            raise _fail("bad_request", 422) from None
        if day < as_of:
            raise _fail("deadline_passed", 409)
        body = deadline_ics(f"letter-{day.isoformat()}@taxmirror", day, t["letter"],
                            f"{t['letter_desc']}\n{DISCLAIMER[lang]}")
        name = f"letter-date-{day.isoformat()}.ics"
    else:
        raise _fail("bad_request", 422)
    return Response(body, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})
