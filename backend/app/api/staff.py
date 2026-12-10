"""Staff console API (/api/staff): login, handoff inbox, quick search, case checklist, reply templates,
answer ratings and the reviewer queue, user management.

Every text a staff member types (search query, reply, notes) also passes shield.redact() before it is
used or stored. Roles: staff < reviewer < admin.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.ask import get_llm, today
from app.core.config import get_settings
from app.core.db import get_db
from app.core.ratelimit import RateLimiter, client_key
from app.handoff.models import CASE_STATUSES, HandoffCase
from app.knowledge.embeddings import get_embedder
from app.knowledge.search import get_index
from app.rules.evaluator import RuleEvaluation, select_versions
from app.rules.schema import iter_facts
from app.rules.service import get_facts, get_registry
from app.shield.redact import redact
from app.staff.auth import (
    EMAIL_RE,
    authenticate,
    current_user,
    hash_password,
    issue_token,
    normalize_email,
    password_problem,
    require_role,
)
from app.staff.models import RATING_KINDS, ROLES, AnswerRating, StaffUser
from app.staff.reply import build_reply, clean_facts, evaluate_one
from app.staff.simplify import related_rules, simplify

router = APIRouter(prefix="/staff", tags=["staff"])
_login_limiter = RateLimiter(limit=10)


def _shield(text: str | None, limit: int) -> str | None:
    if text is None:
        return None
    clean, _ = redact(text[:limit])
    return clean.strip() or None


# ---------------------------------------------------------------- auth

class UserOut(BaseModel):
    id: int
    email: str
    display_name: str
    role: str
    active: bool
    last_login_at: datetime | None = None


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)


class LoginOut(BaseModel):
    token: str
    expires_at: datetime
    user: UserOut


def _user_out(u: StaffUser) -> UserOut:
    return UserOut.model_validate(u, from_attributes=True)


@router.post("/login", response_model=LoginOut)
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)) -> LoginOut:
    _login_limiter.limit = get_settings().login_rate_limit_per_minute
    email_key = hashlib.sha256(normalize_email(body.email).encode()).hexdigest()[:24]
    if not (_login_limiter.allow("ip:" + client_key(request)) and _login_limiter.allow("em:" + email_key)):
        raise HTTPException(429, "too many attempts, try again in a minute", headers={"Retry-After": "60"})
    user = authenticate(db, body.email, body.password)
    if user is None:
        raise HTTPException(401, {"code": "bad_credentials", "message_ar": "البريد أو كلمة المرور غير صحيحة.",
                                  "message_en": "Wrong email or password."})
    token, exp = issue_token(user)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    return LoginOut(token=token, expires_at=exp, user=_user_out(user))


@router.get("/me", response_model=UserOut)
def me(user: StaffUser = Depends(current_user)) -> UserOut:
    return _user_out(user)


# ---------------------------------------------------------------- handoff inbox

class CaseOut(BaseModel):
    id: str
    language: str
    reason: str
    topics: list[str]
    facts: dict[str, Any]
    rules_checked: list[dict]
    question_redacted: str | None
    redacted_types: list[str]
    summary: str
    summary_source: str
    status: str
    reply: str | None
    staff_note: str | None
    created_at: datetime
    updated_at: datetime
    replied_at: datetime | None
    updated_by: int | None
    stale_at: datetime | None = None  # a rule it relied on was updated after the reply (phase 10)
    stale_reason: str | None = None


class CaseList(BaseModel):
    items: list[CaseOut]
    counts: dict[str, int]
    total: int


@router.get("/handoffs", response_model=CaseList)
def list_handoffs(
    status: str | None = Query(None), reason: str | None = Query(None), language: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    user: StaffUser = Depends(current_user), db: Session = Depends(get_db),
) -> CaseList:
    q = select(HandoffCase)
    if status:
        q = q.where(HandoffCase.status == status)
    if reason:
        q = q.where(HandoffCase.reason == reason)
    if language:
        q = q.where(HandoffCase.language == language)
    total = db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = db.scalars(q.order_by(HandoffCase.created_at.desc()).limit(limit).offset(offset)).all()
    counts = {s: 0 for s in CASE_STATUSES}
    for s, n in db.execute(select(HandoffCase.status, func.count()).group_by(HandoffCase.status)):
        counts[s] = n
    return CaseList(items=[CaseOut.model_validate(r, from_attributes=True) for r in rows], counts=counts, total=total)


@router.get("/handoffs/{case_id}", response_model=CaseOut)
def get_handoff(case_id: str, user: StaffUser = Depends(current_user), db: Session = Depends(get_db)) -> CaseOut:
    case = db.get(HandoffCase, case_id)
    if case is None:
        raise HTTPException(404, "not found")
    return CaseOut.model_validate(case, from_attributes=True)


class CasePatch(BaseModel):
    status: Literal["new", "answered", "needs_specialist", "content_gap"] | None = None
    reply: str | None = Field(None, max_length=6000)
    staff_note: str | None = Field(None, max_length=2000)


@router.patch("/handoffs/{case_id}", response_model=CaseOut)
def update_handoff(case_id: str, body: CasePatch, user: StaffUser = Depends(current_user),
                   db: Session = Depends(get_db)) -> CaseOut:
    case = db.get(HandoffCase, case_id)
    if case is None:
        raise HTTPException(404, "not found")
    now = datetime.now(timezone.utc)
    if body.reply is not None:
        reply = _shield(body.reply, 6000)
        if reply != case.reply:
            case.reply, case.replied_at = reply, (now if reply else None)
            case.stale_at = case.stale_reason = None  # a new reply is written against the current rules
        if reply and body.status is None and case.status == "new":
            case.status = "answered"
    if body.staff_note is not None:
        case.staff_note = _shield(body.staff_note, 2000)
    if body.status is not None:
        if body.status == "answered" and not case.reply:
            raise HTTPException(422, {"code": "reply_required", "message_ar": "اكتب ردًا قبل تحديد الحالة «تم الرد».",
                                      "message_en": "Write a reply before marking the case answered."})
        case.status = body.status
    case.updated_at, case.updated_by = now, user.id
    db.commit()
    return CaseOut.model_validate(case, from_attributes=True)


# ---------------------------------------------------------------- quick search

class StaffSearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    lang: Literal["ar", "en"] = "ar"
    k: int = Field(5, ge=1, le=10)
    simplify: bool = True


class StaffHit(BaseModel):
    chunk_id: int
    source_id: str
    title: str
    article: str | None
    url: str | None
    effective_date: date | None
    published_date: date | None
    text: str
    numbers_reliable: bool
    extraction: str
    score: float
    simplified: str | None
    related_rules: list[dict]


class StaffSearchOut(BaseModel):
    query_redacted: bool
    degraded: bool
    hits: list[StaffHit]


@router.post("/search", response_model=StaffSearchOut)
def staff_search(body: StaffSearchIn, user: StaffUser = Depends(current_user),
                 db: Session = Depends(get_db)) -> StaffSearchOut:
    clean, findings = redact(body.query)
    embedder = get_embedder()
    index = get_index(db, embedder.name)
    hits = index.search(clean, embedder, k=body.k)
    llm = get_llm() if body.simplify else None
    registry, as_of = get_registry(), today()
    out = [StaffHit(chunk_id=h.chunk_id, source_id=h.source_id, title=h.title, article=h.article, url=h.url,
                    effective_date=h.effective_date, published_date=h.published_date, text=h.text,
                    numbers_reliable=h.numbers_reliable, extraction=h.extraction, score=h.score,
                    simplified=simplify(llm, h, body.lang) if i < 3 else None,
                    related_rules=related_rules(registry, h.source_id, as_of))
           for i, h in enumerate(hits)]
    return StaffSearchOut(query_redacted=bool(findings), degraded=llm is None and body.simplify, hits=out)


# ---------------------------------------------------------------- case checklist

class FactOption(BaseModel):
    value: Any
    label: str


class FactOut(BaseModel):
    id: str
    label: str
    type: str
    options: list[FactOption]


class ConditionInfo(BaseModel):
    id: str
    label: str
    facts: list[str]
    is_exclusion: bool
    needs_review: bool


class RuleInfo(BaseModel):
    rule_id: str
    version: int
    title: str
    regime: str
    topic: str | None
    is_sample: bool
    expired: bool
    conditions: list[ConditionInfo]
    facts: list[FactOut]


@router.get("/rules", response_model=list[RuleInfo])
def staff_rules(lang: Literal["ar", "en"] = "ar", user: StaffUser = Depends(current_user)) -> list[RuleInfo]:
    """Rules in force today, with the facts each condition reads and the allowed values (facts.json)."""
    registry, vocab, en = get_registry(), get_facts(), lang == "en"
    out = []
    for r, expired in select_versions(registry.rules, today()):
        conds, fact_ids = [], []
        for c, excl in [(c, False) for c in r.conditions] + [(c, True) for c in r.exclusions]:
            ids = list(dict.fromkeys(leaf.fact for leaf in iter_facts(c.logic)))
            fact_ids += [f for f in ids if f not in fact_ids]
            conds.append(ConditionInfo(id=c.id, label=(c.label_en or c.label_ar) if en else c.label_ar, facts=ids,
                                       is_exclusion=excl, needs_review=c.needs_review))
        facts = []
        for fid in fact_ids:
            f = vocab.get(fid)
            if f is None:
                continue
            facts.append(FactOut(id=f.id, label=f.label_en if en else f.label_ar, type=f.type,
                                 options=[FactOption(value=v, label=f.label(v, lang)) for v in f.values
                                          if v != "unknown"]))
        out.append(RuleInfo(rule_id=r.id, version=r.version, title=r.title_en if en else r.title_ar,
                            regime=r.regime, topic=r.topic, is_sample=r.is_sample, expired=expired,
                            conditions=conds, facts=facts))
    return out


class EvaluateIn(BaseModel):
    rule_id: str = Field(max_length=100)
    facts: dict[str, Any] = {}


@router.post("/rules/evaluate", response_model=RuleEvaluation)
def staff_evaluate(body: EvaluateIn, user: StaffUser = Depends(current_user)) -> RuleEvaluation:
    """The same deterministic engine the chat uses; only facts.json values are accepted."""
    ev = evaluate_one(get_registry(), body.rule_id, clean_facts(body.facts, get_facts()), today())
    if ev is None:
        raise HTTPException(404, "rule not found or not in force")
    return ev


# ---------------------------------------------------------------- reply template

class ReplyIn(EvaluateIn):
    lang: Literal["ar", "en"] = "ar"


class ReplyOut(BaseModel):
    text: str
    rule_id: str
    rule_version: int
    status: str
    citations: list[dict]
    degraded: bool
    validator_fallback: bool


@router.post("/reply-template", response_model=ReplyOut)
def reply_template(body: ReplyIn, user: StaffUser = Depends(current_user), db: Session = Depends(get_db)) -> ReplyOut:
    vocab = get_facts()
    ev = evaluate_one(get_registry(), body.rule_id, clean_facts(body.facts, vocab), today())
    if ev is None:
        raise HTTPException(404, "rule not found or not in force")
    embedder = index = None
    try:
        embedder = get_embedder()
        index = get_index(db, embedder.name)
    except Exception:  # noqa: BLE001 — sources are support only
        index = None
    s = get_settings()
    r = build_reply(ev, vocab, get_llm(), body.lang, index, embedder, s.retrieval_min_score)
    return ReplyOut(**r.__dict__)


# ---------------------------------------------------------------- ratings / reviewer queue

class RatingIn(BaseModel):
    kind: Literal["search", "template", "handoff"]
    rating: Literal["up", "down"]
    flag: bool = False
    rule_ids: list[str] = Field(default_factory=list, max_length=20)
    handoff_id: str | None = Field(None, max_length=16)
    query: str | None = Field(None, max_length=500)
    answer_text: str = Field(min_length=1, max_length=8000)
    note: str | None = Field(None, max_length=1000)


class RatingOut(BaseModel):
    id: int
    user_id: int
    kind: str
    rating: str
    flagged: bool
    rule_ids: list[str]
    handoff_id: str | None
    query_redacted: str | None
    answer_snapshot: str
    note: str | None
    review_status: str
    reviewer_note: str | None
    reviewed_by: int | None
    reviewed_at: datetime | None
    created_at: datetime
    stale_at: datetime | None = None
    stale_reason: str | None = None


@router.post("/ratings", response_model=RatingOut, status_code=201)
def rate(body: RatingIn, user: StaffUser = Depends(current_user), db: Session = Depends(get_db)) -> RatingOut:
    assert body.kind in RATING_KINDS
    r = AnswerRating(user_id=user.id, kind=body.kind, rating=body.rating, flagged=body.flag or body.rating == "down",
                     rule_ids=[x[:100] for x in body.rule_ids], handoff_id=body.handoff_id,
                     query_redacted=_shield(body.query, 500), answer_snapshot=_shield(body.answer_text, 8000) or "",
                     note=_shield(body.note, 1000), review_status="open")
    db.add(r)
    db.commit()
    return RatingOut.model_validate(r, from_attributes=True)


class RatingList(BaseModel):
    items: list[RatingOut]
    open_flagged: int


@router.get("/ratings", response_model=RatingList)
def list_ratings(review_status: Literal["open", "resolved"] | None = "open", flagged_only: bool = True,
                 limit: int = Query(100, ge=1, le=500), user: StaffUser = Depends(require_role("reviewer")),
                 db: Session = Depends(get_db)) -> RatingList:
    q = select(AnswerRating)
    if review_status:
        q = q.where(AnswerRating.review_status == review_status)
    if flagged_only:
        q = q.where(AnswerRating.flagged.is_(True))
    rows = db.scalars(q.order_by(AnswerRating.created_at.desc()).limit(limit)).all()
    open_flagged = db.scalar(select(func.count()).select_from(AnswerRating).where(
        AnswerRating.flagged.is_(True), AnswerRating.review_status == "open")) or 0
    return RatingList(items=[RatingOut.model_validate(r, from_attributes=True) for r in rows],
                      open_flagged=open_flagged)


class RatingPatch(BaseModel):
    review_status: Literal["open", "resolved"]
    reviewer_note: str | None = Field(None, max_length=1000)


@router.patch("/ratings/{rating_id}", response_model=RatingOut)
def review_rating(rating_id: int, body: RatingPatch, user: StaffUser = Depends(require_role("reviewer")),
                  db: Session = Depends(get_db)) -> RatingOut:
    r = db.get(AnswerRating, rating_id)
    if r is None:
        raise HTTPException(404, "not found")
    r.review_status = body.review_status
    if body.reviewer_note is not None:
        r.reviewer_note = _shield(body.reviewer_note, 1000)
    r.reviewed_by, r.reviewed_at = user.id, datetime.now(timezone.utc)
    db.commit()
    return RatingOut.model_validate(r, from_attributes=True)


# ---------------------------------------------------------------- users (admin)

class UserIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    display_name: str = Field("", max_length=100)
    role: Literal["staff", "reviewer", "admin"] = "staff"
    password: str = Field(min_length=1, max_length=200)


class UserPatch(BaseModel):
    display_name: str | None = Field(None, max_length=100)
    role: Literal["staff", "reviewer", "admin"] | None = None
    active: bool | None = None
    password: str | None = Field(None, max_length=200)


@router.get("/users", response_model=list[UserOut])
def list_users(user: StaffUser = Depends(require_role("admin")), db: Session = Depends(get_db)) -> list[UserOut]:
    return [_user_out(u) for u in db.scalars(select(StaffUser).order_by(StaffUser.id))]


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserIn, user: StaffUser = Depends(require_role("admin")),
                db: Session = Depends(get_db)) -> UserOut:
    email = normalize_email(body.email)
    if not EMAIL_RE.match(email):
        raise HTTPException(422, "invalid email")
    if problem := password_problem(body.password):
        raise HTTPException(422, problem)
    if db.scalar(select(StaffUser).where(StaffUser.email == email)):
        raise HTTPException(409, "an account with this email exists")
    u = StaffUser(email=email, display_name=body.display_name.strip(), role=body.role,
                  password_hash=hash_password(body.password), active=True)
    db.add(u)
    db.commit()
    return _user_out(u)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserPatch, user: StaffUser = Depends(require_role("admin")),
                db: Session = Depends(get_db)) -> UserOut:
    u = db.get(StaffUser, user_id)
    if u is None:
        raise HTTPException(404, "not found")
    if u.id == user.id and (body.active is False or (body.role and body.role != "admin")):
        raise HTTPException(422, "you cannot deactivate or demote your own account")
    revoke = False
    if body.display_name is not None:
        u.display_name = body.display_name.strip()
    if body.role is not None and body.role != u.role:
        assert body.role in ROLES
        u.role, revoke = body.role, True
    if body.active is not None and body.active != u.active:
        u.active, revoke = body.active, True
    if body.password:
        if problem := password_problem(body.password):
            raise HTTPException(422, problem)
        u.password_hash, revoke = hash_password(body.password), True
    if revoke:
        u.token_version += 1  # existing sessions of this account end now
    db.commit()
    return _user_out(u)
