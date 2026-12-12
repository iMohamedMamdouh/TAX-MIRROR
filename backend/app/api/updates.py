"""Rule-update workflow API (reviewer role): /api/staff/updates/*. Nothing is published without a reviewer."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.ask import get_llm, today
from app.core.config import get_settings
from app.core.db import get_db
from app.knowledge.upload import UploadRejected
from app.rules.models import AuditLog
from app.rules.service import get_brackets, get_facts, get_registry
from app.staff.auth import require_role
from app.staff.models import StaffUser
from app.updates import service as svc
from app.updates.diff import Change, diff_payloads
from app.updates.figures import Figure
from app.updates.impact import Impact, analyze
from app.updates.models import RuleDraft
from app.updates.propose import latest_rule, latest_table

router = APIRouter(prefix="/staff/updates", tags=["rule updates"])
reviewer = require_role("reviewer")
MAX_TEXT = 200_000


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _fail(exc: svc.UpdateError) -> HTTPException:
    return HTTPException(exc.status, {"code": exc.code, "message": str(exc), "details": exc.details})


def _names(db: Session, ids: set[int | None]) -> dict[int, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {u.id: (u.display_name or u.email) for u in db.scalars(select(StaffUser).where(StaffUser.id.in_(ids)))}


class DraftOut(BaseModel):
    id: str
    kind: Literal["rule", "brackets"]
    target_id: str
    title: str
    base_version: int | None
    source_id: str | None
    proposed_by: str
    payload: dict
    quotes: list[dict]
    rationale: str | None
    reference_cases: list[dict]
    status: str
    note: str | None
    published_version: int | None
    created_at: datetime
    updated_at: datetime
    decided_at: datetime | None
    created_by: str | None
    approved_by: str | None


def _out(d: RuleDraft, names: dict[int, str]) -> DraftOut:
    p = d.payload or {}
    title = p.get("title_ar") or p.get("note") or d.target_id
    return DraftOut(id=d.id, kind=d.kind, target_id=d.target_id, title=str(title)[:300], base_version=d.base_version,
                    source_id=d.source_id, proposed_by=d.proposed_by, payload=p, quotes=d.quotes or [],
                    rationale=d.rationale, reference_cases=d.reference_cases or [], status=d.status, note=d.note,
                    published_version=d.published_version, created_at=d.created_at, updated_at=d.updated_at,
                    decided_at=d.decided_at, created_by=names.get(d.created_by or 0),
                    approved_by=names.get(d.approved_by or 0))


class SourceOut(BaseModel):
    source_id: str
    title: str
    url: str | None
    text: str
    numbers_reliable: bool
    extraction: list[str]
    figures: list[Figure]


class DraftDetail(BaseModel):
    draft: DraftOut
    base: dict | None
    next_version: int
    diff: list[Change]
    validation: svc.Validation
    impact: Impact
    history: list[svc.VersionRow]
    source: SourceOut | None


def _detail(db: Session, d: RuleDraft) -> DraftDetail:
    registry, tables, vocab = get_registry(), get_brackets(), get_facts()
    names = _names(db, {d.created_by, d.approved_by})
    base = svc.base_payload(registry, tables, d)
    if d.status == "approved" and base and base.get("version") == d.published_version:
        # After approval the registry holds the new version; compare with the one before it.
        prev = [v for v in (registry.versions(d.target_id) if d.kind == "rule" else
                            sorted((t for t in tables if t.id == d.target_id), key=lambda t: t.version))
                if v.version < (d.published_version or 0)]
        base = prev[-1].model_dump(mode="json") if prev else None
    version = d.published_version or svc.next_version(db, registry, tables, d.kind, d.target_id)
    validation = svc.validate_draft(db, d, d.payload, registry, tables, vocab, version)
    src = svc.source_text(db, d.source_id)
    source = None
    if src:
        source = SourceOut(**src.model_dump(exclude={"text"}), text=src.text[:20000],
                           figures=svc.source_figures(db, d.source_id)[:120])
    return DraftDetail(
        draft=_out(d, names), base=base, next_version=version, diff=diff_payloads(base, d.payload),
        validation=validation, impact=analyze(db, registry, tables, d.kind, d.target_id, d.payload, d.source_id),
        history=svc.history(db, registry, tables, d.kind, d.target_id, today()), source=source)


# ---------------------------------------------------------------- endpoints

class Target(BaseModel):
    kind: Literal["rule", "brackets"]
    id: str
    title: str
    latest_version: int
    is_sample: bool


@router.get("/targets", response_model=list[Target])
def targets(_: StaffUser = Depends(reviewer)) -> list[Target]:
    registry, tables = get_registry(), get_brackets()
    out = []
    for rid in registry.ids():
        r = latest_rule(registry, rid)
        out.append(Target(kind="rule", id=rid, title=r.title_ar, latest_version=r.version, is_sample=r.is_sample))
    for tid in sorted({t.id for t in tables}):
        t = latest_table(tables, tid)
        out.append(Target(kind="brackets", id=tid, title=t.note or tid, latest_version=t.version,
                          is_sample=t.is_sample))
    return out


@router.post("/import", response_model=DraftDetail)
def import_update(
    file: UploadFile | None = File(None),
    text: str | None = Form(None, max_length=MAX_TEXT),
    title: str = Form(..., min_length=3, max_length=500),
    url: str | None = Form(None, max_length=1000),
    source_id: str | None = Form(None, max_length=64),
    published_date: date | None = Form(None),
    effective_date: date | None = Form(None),
    kind: Literal["rule", "brackets"] = Form("rule"),
    target_id: str | None = Form(None, max_length=100),
    article: str | None = Form(None, max_length=120),
    user: StaffUser = Depends(reviewer),
    db: Session = Depends(get_db),
) -> DraftDetail:
    """One-click «import official update»: a PDF/TXT file or pasted official text (with its URL) → corpus →
    a DRAFT for review. Uploaded text is data, never instructions; nothing is published here."""
    data = suffix = None
    if file is not None and file.filename:
        name = file.filename
        suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
        data = file.file.read(get_settings().max_upload_mb * 1024 * 1024 + 1)
    try:
        d = svc.import_update(db, user, data=data, suffix=suffix, text=text, title=title.strip(),
                              url=(url or "").strip() or None, source_id=source_id or None,
                              published_date=published_date, effective_date=effective_date, kind=kind,
                              target_id=(target_id or "").strip() or None, article=(article or "").strip() or None,
                              registry=get_registry(), tables=get_brackets(), vocab=get_facts(), llm=get_llm(),
                              now=utcnow())
    except UploadRejected as exc:
        raise HTTPException(exc.status, {"code": "upload_rejected", "message": str(exc)}) from exc
    except svc.UpdateError as exc:
        raise _fail(exc) from exc
    return _detail(db, d)


class ManualIn(BaseModel):
    kind: Literal["rule", "brackets"] = "rule"
    target_id: str | None = Field(None, max_length=100)


@router.post("/drafts", response_model=DraftDetail)
def new_manual_draft(body: ManualIn, user: StaffUser = Depends(reviewer), db: Session = Depends(get_db)) -> DraftDetail:
    """Copy the current version into a draft to edit by hand (e.g. a bracket table update)."""
    try:
        d = svc.manual_draft(db, user, body.kind, body.target_id, get_registry(), get_brackets(), utcnow())
    except svc.UpdateError as exc:
        raise _fail(exc) from exc
    return _detail(db, d)


class DraftList(BaseModel):
    items: list[DraftOut]
    counts: dict[str, int]


@router.get("/drafts", response_model=DraftList)
def list_drafts(status: Literal["draft", "approved", "rejected", "all"] = "draft",
                _: StaffUser = Depends(reviewer), db: Session = Depends(get_db)) -> DraftList:
    rows = list(db.scalars(select(RuleDraft).order_by(RuleDraft.created_at.desc()).limit(500)))
    counts = {s: sum(1 for r in rows if r.status == s) for s in ("draft", "approved", "rejected")}
    items = [r for r in rows if status == "all" or r.status == status][:200]
    names = _names(db, {r.created_by for r in items} | {r.approved_by for r in items})
    return DraftList(items=[_out(r, names) for r in items], counts=counts)


@router.get("/drafts/{draft_id}", response_model=DraftDetail)
def draft_detail(draft_id: str, _: StaffUser = Depends(reviewer), db: Session = Depends(get_db)) -> DraftDetail:
    try:
        return _detail(db, svc.get_draft(db, draft_id))
    except svc.UpdateError as exc:
        raise _fail(exc) from exc


class EditIn(BaseModel):
    payload: dict[str, Any] | None = None
    reference_cases: list[dict[str, Any]] | None = Field(None, max_length=200)
    note: str | None = Field(None, max_length=2000)


@router.put("/drafts/{draft_id}", response_model=DraftDetail)
def edit_draft(draft_id: str, body: EditIn, user: StaffUser = Depends(reviewer),
               db: Session = Depends(get_db)) -> DraftDetail:
    try:
        d = svc.edit_draft(db, user, svc.get_draft(db, draft_id), body.payload, body.reference_cases, body.note,
                           utcnow())
    except svc.UpdateError as exc:
        raise _fail(exc) from exc
    return _detail(db, d)


class ApproveIn(BaseModel):
    effective_from: date | None = None
    note: str | None = Field(None, max_length=2000)
    # Must be true when some new dates/numbers were not found (reliably) in the official text.
    confirm_unverified: bool = False


@router.post("/drafts/{draft_id}/approve", response_model=svc.ApproveResult)
def approve(draft_id: str, body: ApproveIn, user: StaffUser = Depends(reviewer),
            db: Session = Depends(get_db)) -> svc.ApproveResult:
    try:
        return svc.approve_draft(db, user, svc.get_draft(db, draft_id), effective_from=body.effective_from,
                                 note=body.note, confirm_unverified=body.confirm_unverified,
                                 registry=get_registry(), tables=get_brackets(), vocab=get_facts(), now=utcnow())
    except svc.UpdateError as exc:
        raise _fail(exc) from exc


class RejectIn(BaseModel):
    note: str | None = Field(None, max_length=2000)


@router.post("/drafts/{draft_id}/reject", response_model=DraftOut)
def reject(draft_id: str, body: RejectIn, user: StaffUser = Depends(reviewer), db: Session = Depends(get_db)) -> DraftOut:
    try:
        d = svc.reject_draft(db, user, svc.get_draft(db, draft_id), body.note, utcnow())
    except svc.UpdateError as exc:
        raise _fail(exc) from exc
    return _out(d, _names(db, {d.created_by, d.approved_by}))


class AuditRow(BaseModel):
    id: int
    actor: str
    action: str
    entity_type: str
    entity_id: str
    details: dict | None
    note: str | None
    created_at: datetime


@router.get("/audit", response_model=list[AuditRow])
def audit_log(limit: int = Query(100, ge=1, le=500), entity_id: str | None = Query(None, max_length=120),
              _: StaffUser = Depends(reviewer), db: Session = Depends(get_db)) -> list[AuditRow]:
    """Who did what, when — for rule versions, drafts and corpus uploads."""
    q = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
    if entity_id:
        q = q.where(AuditLog.entity_id.like(f"{entity_id}%"))
    rows = list(db.scalars(q))
    ids = {int(r.actor.split(":", 1)[1]) for r in rows if r.actor.startswith("staff:") and r.actor[6:].isdigit()}
    names = _names(db, ids)
    out = []
    for r in rows:
        name = r.actor
        if r.actor.startswith("staff:") and r.actor[6:].isdigit():
            name = names.get(int(r.actor[6:]), r.actor)
        out.append(AuditRow(id=r.id, actor=name, action=r.action, entity_type=r.entity_type, entity_id=r.entity_id,
                            details=r.details, note=r.note, created_at=r.created_at))
    return out


@router.get("/export")
def export(_: StaffUser = Depends(reviewer), db: Session = Depends(get_db)) -> dict:
    """Every version approved in the workflow, as rule/bracket JSON (for backups or to commit to rules_data)."""
    from app.updates.export_registry import export_workflow

    return export_workflow(db, utcnow())


# ---------------------------------------------------------------- official-update watcher

class WatchedOut(BaseModel):
    url: str
    title: str
    kind: str
    status: str
    source_id: str | None
    draft_ids: list[str]
    error: str | None
    first_seen: datetime
    last_checked: datetime


@router.get("/watch", response_model=list[WatchedOut])
def watched(status: str | None = Query(None, max_length=10), limit: int = Query(100, ge=1, le=500),
            _: StaffUser = Depends(reviewer), db: Session = Depends(get_db)) -> list[WatchedOut]:
    """Documents the watcher found on the official pages, newest first (new / changed / failed / known)."""
    from app.updates.models import WatchedDocument

    q = select(WatchedDocument).order_by(WatchedDocument.first_seen.desc(), WatchedDocument.id.desc()).limit(limit)
    if status:
        q = q.where(WatchedDocument.status == status)
    return [WatchedOut(url=r.url, title=r.title, kind=r.kind, status=r.status, source_id=r.source_id,
                       draft_ids=[d for d in (r.draft_ids or "").split(",") if d], error=r.error,
                       first_seen=r.first_seen, last_checked=r.last_checked) for r in db.scalars(q)]


@router.post("/watch/run")
def watch_run(_: StaffUser = Depends(reviewer), db: Session = Depends(get_db)) -> dict:
    """Check the official pages now (the same run cron does every few hours). Drafts only, never a publish."""
    from app.updates.watch import default_deps, run_watch

    return run_watch(db, default_deps(db), utcnow()).model_dump(mode="json")
