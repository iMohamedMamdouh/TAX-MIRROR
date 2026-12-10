"""Rule-update workflow: import → draft → (edit) → approve | reject. Human approval is the only way to publish.

Approval writes a NEW version (the old one is kept), sets effective_from, links the amending decision
(amended_by), marks stored answers that relied on the affected rules as stale, writes the audit log, and makes
the registry reload — the engine uses the new version for any date on or after effective_from.
"""

from __future__ import annotations

import json
import re
import secrets
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.knowledge.models import KnowledgeChunk, KnowledgeSource
from app.knowledge.spans import SpanCheck, check_spans
from app.knowledge.upload import store_and_ingest
from app.llm.base import LLMProvider
from app.rules.brackets import BracketTable
from app.rules.estimator import TurnoverError, estimate_simplified_tax
from app.rules.facts import FactVocabulary
from app.rules.loader import RuleRegistry
from app.rules.models import AuditLog, RuleVersion
from app.rules.schema import Rule
from app.rules.service import invalidate
from app.staff.models import StaffUser
from app.updates.diff import Change, diff_payloads
from app.updates.figures import DraftFigure, Figure, check_figures, extract_figures
from app.updates.impact import Impact, analyze, mark_stale
from app.updates.models import BracketVersion, RuleDraft
from app.updates.propose import latest_rule, latest_table, propose

ID_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,99}$")
MIN_REFERENCE_CASES = 10


class UpdateError(Exception):
    def __init__(self, status: int, message: str, code: str = "invalid", details: Any = None):
        super().__init__(message)
        self.status, self.code, self.details = status, code, details


def actor(user: StaffUser | None) -> str:
    return f"staff:{user.id}" if user else "system"


def reviewer_name(user: StaffUser) -> str:
    return user.display_name.strip() or f"staff #{user.id}"


def load_template() -> dict:
    path = get_settings().rules_path.parent / "templates" / "rule.template.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def audit(db: Session, user: StaffUser | None, action: str, entity_type: str, entity_id: str,
          details: dict | None = None, note: str | None = None) -> None:
    db.add(AuditLog(actor=actor(user), action=action, entity_type=entity_type, entity_id=entity_id,
                    details=details, note=note))


# ---------------------------------------------------------------- source text

class SourceText(BaseModel):
    source_id: str
    title: str
    url: str | None
    text: str
    numbers_reliable: bool
    extraction: list[str]


def source_text(db: Session, source_id: str | None) -> SourceText | None:
    if not source_id:
        return None
    src = db.get(KnowledgeSource, source_id)
    chunks = list(db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.source_id == source_id)
                             .order_by(KnowledgeChunk.chunk_index)))
    if src is None or not chunks:
        return None
    return SourceText(source_id=source_id, title=src.title, url=src.url, text="\n\n".join(c.text for c in chunks),
                      numbers_reliable=all(c.numbers_reliable for c in chunks),
                      extraction=sorted({c.extraction for c in chunks}))


def source_figures(db: Session, source_id: str | None) -> list[Figure]:
    out: list[Figure] = []
    if not source_id:
        return out
    for c in db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.source_id == source_id)
                        .order_by(KnowledgeChunk.chunk_index)):
        out += extract_figures(c.text, reliable=c.numbers_reliable)
    return out


# ---------------------------------------------------------------- versions

def next_version(db: Session, registry: RuleRegistry, tables: list[BracketTable], kind: str, target_id: str) -> int:
    if kind == "brackets":
        known = [t.version for t in tables if t.id == target_id]
        stored = db.scalar(select(func.max(BracketVersion.version)).where(BracketVersion.table_id == target_id))
    else:
        known = [r.version for r in registry.versions(target_id)]
        stored = db.scalar(select(func.max(RuleVersion.version)).where(RuleVersion.rule_id == target_id))
    return max(known + [stored or 0, 0]) + 1


def base_payload(registry: RuleRegistry, tables: list[BracketTable], draft: RuleDraft) -> dict | None:
    if draft.kind == "brackets":
        t = latest_table(tables, draft.target_id)
        return t.model_dump(mode="json") if t else None
    r = latest_rule(registry, draft.target_id)
    return r.model_dump(mode="json") if r else None


class VersionRow(BaseModel):
    version: int
    status: str
    effective_from: date
    effective_to: date | None
    origin: str  # file | workflow
    is_current: bool = False


def history(db: Session, registry: RuleRegistry, tables: list[BracketTable], kind: str, target_id: str,
            as_of: date) -> list[VersionRow]:
    if kind == "brackets":
        stored = {v for (v,) in db.execute(select(BracketVersion.version).where(BracketVersion.table_id == target_id))}
        items = [(t.version, t.status.value, t.effective_from, t.effective_to) for t in tables if t.id == target_id]
    else:
        stored = {v for (v,) in db.execute(select(RuleVersion.version).where(
            RuleVersion.rule_id == target_id, RuleVersion.origin == "workflow"))}
        items = [(r.version, r.status.value, r.effective_from, r.effective_to) for r in registry.versions(target_id)]
    rows = [VersionRow(version=v, status=s, effective_from=f, effective_to=t,
                       origin="workflow" if v in stored else "file") for v, s, f, t in sorted(items)]
    live = [r for r in rows if r.status == "published" and r.effective_from <= as_of
            and (r.effective_to is None or as_of <= r.effective_to)]
    if live:
        max(live, key=lambda r: r.version).is_current = True
    return rows


# ---------------------------------------------------------------- validation

class Validation(BaseModel):
    errors: list[str]
    warnings: list[str]
    figures: list[DraftFigure]
    spans: list[SpanCheck]
    unverified: int  # figures not found (reliably) in the source text: approval needs explicit confirmation


def _pydantic_errors(exc: ValidationError) -> list[str]:
    out = []
    for e in exc.errors()[:10]:
        loc = ".".join(str(x) for x in e.get("loc", ()))
        out.append(f"{loc}: {e.get('msg')}" if loc else str(e.get("msg")))
    return out


def run_reference_cases(table: BracketTable, cases: list[dict], registry: RuleRegistry) -> list[str]:
    errors = []
    for i, case in enumerate(cases, 1):
        try:
            turnover = Decimal(str(case["turnover"]))
            as_of = date.fromisoformat(case.get("as_of") or table.effective_from.isoformat())
            res = estimate_simplified_tax(turnover, as_of, case.get("facts") or {}, [table], registry)
        except (KeyError, InvalidOperation, ValueError, TurnoverError) as exc:
            errors.append(f"حالة مرجعية {i}: بيانات غير صالحة ({type(exc).__name__})")
            continue
        want = case.get("expected_status", "estimated")
        if res.status.value != want:
            errors.append(f"حالة مرجعية {i}: النتيجة {res.status.value} والمتوقع {want}")
            continue
        if want == "estimated":
            if case.get("expected_bracket_index") is not None and res.bracket and \
                    res.bracket.index != int(case["expected_bracket_index"]):
                errors.append(f"حالة مرجعية {i}: الشريحة {res.bracket.index} والمتوقع {case['expected_bracket_index']}")
            if case.get("expected_amount") is not None and res.amount_egp != Decimal(str(case["expected_amount"])):
                errors.append(f"حالة مرجعية {i}: المبلغ {res.amount_egp} والمتوقع {case['expected_amount']}")
    return errors


def validate_draft(db: Session, draft: RuleDraft, payload: dict, registry: RuleRegistry,
                   tables: list[BracketTable], vocab: FactVocabulary, version: int) -> Validation:
    errors: list[str] = []
    warnings: list[str] = []
    spans: list[SpanCheck] = []
    final = {**payload, "version": version, "status": "published"}
    if not ID_RE.match(str(payload.get("id") or "")):
        errors.append("المعرّف id يجب أن يكون حروفًا إنجليزية كبيرة وأرقامًا وشرطات (مثال SME-RELIEF-001)")
    if payload.get("id") != draft.target_id:
        errors.append(f"المعرّف id يجب أن يبقى {draft.target_id}")
    obj: Rule | BracketTable | None = None
    try:
        obj = BracketTable.model_validate(final) if draft.kind == "brackets" else Rule.model_validate(final)
    except ValidationError as exc:
        errors += _pydantic_errors(exc)
    base = base_payload(registry, tables, draft)
    if isinstance(obj, Rule):
        errors += vocab.validate_rule(obj)
        known = set(registry.ids()) | {obj.id}
        errors += [f"البديل {a} ليس قاعدة محمّلة" for a in obj.alternatives if a not in known]
        if obj.supersedes and obj.supersedes not in known:
            errors.append(f"supersedes يشير إلى قاعدة غير محمّلة: {obj.supersedes}")
        if not obj.is_sample and not obj.source.url.startswith(("http://", "https://")):
            errors.append("رابط المصدر الرسمي (source.url) مطلوب")
        spans = check_spans(db, [obj])
        errors += [f"اقتباس غير موجود في النص الرسمي: «{s.quote_ar[:60]}» ({s.source_id})" for s in spans if s.failing]
        warnings += [f"اقتباس من نص OCR — راجع الأرقام يدويًا: «{s.quote_ar[:60]}»" for s in spans if s.status == "ocr_only"]
        if base and obj.effective_from < date.fromisoformat(base["effective_from"]):
            warnings.append("تاريخ السريان أقدم من تاريخ سريان الإصدار الحالي")
    if isinstance(obj, BracketTable):
        missing = [r for r in obj.eligibility_rule_ids if r not in set(registry.ids())]
        if not obj.eligibility_rule_ids:
            errors.append("eligibility_rule_ids مطلوبة: بدونها لا يُحسب أي تقدير")
        errors += [f"قاعدة الأهلية {r} غير محمّلة" for r in missing]
        cases = draft.reference_cases or []
        if not obj.is_sample and len(cases) < MIN_REFERENCE_CASES:
            errors.append(f"جدول حقيقي يحتاج {MIN_REFERENCE_CASES} حالات مرجعية محسوبة يدويًا على الأقل "
                          f"(الموجود {len(cases)})")
        if not missing:
            errors += run_reference_cases(obj, cases, registry)
    if obj is not None and getattr(obj, "is_sample", False):
        warnings.append("هذا معرّف تجريبي SAMPLE- — قيمه ليست نصًا قانونيًا")
    figures = check_figures(payload, base, source_figures(db, draft.source_id))
    if not draft.source_id:
        figures = [f.model_copy(update={"status": "not_in_source"}) for f in figures]
    unverified = sum(1 for f in figures if f.status != "in_source")
    if unverified:
        warnings.append(f"{unverified} من التواريخ/الأرقام الجديدة لم تُطابق النص الرسمي بشكل موثوق — راجعها يدويًا")
    return Validation(errors=errors, warnings=warnings, figures=figures, spans=spans, unverified=unverified)


# ---------------------------------------------------------------- drafts

def new_draft_id() -> str:
    return "D" + secrets.token_hex(5).upper()


def create_draft(db: Session, user: StaffUser | None, kind: str, target_id: str, payload: dict,
                 proposed_by: str, base_version: int | None, source_id: str | None = None,
                 quotes: list[dict] | None = None, rationale: str | None = None, now: datetime | None = None,
                 details: dict | None = None) -> RuleDraft:
    payload = {**payload, "status": "draft"}
    draft = RuleDraft(id=new_draft_id(), kind=kind, target_id=target_id, base_version=base_version,
                      source_id=source_id, proposed_by=proposed_by, payload=payload, quotes=quotes or [],
                      rationale=rationale, reference_cases=[], status="draft",
                      created_by=user.id if user else None, updated_by=user.id if user else None)
    if now:
        draft.created_at = draft.updated_at = now
    db.add(draft)
    audit(db, user, "draft_created", "rule_draft", draft.id,
          {"kind": kind, "target": target_id, "base_version": base_version, "source_id": source_id,
           "proposed_by": proposed_by, **(details or {})})
    db.commit()
    return draft


def manual_draft(db: Session, user: StaffUser, kind: str, target_id: str | None, registry: RuleRegistry,
                 tables: list[BracketTable], now: datetime) -> RuleDraft:
    """A draft copied from the current version (or the template for a new rule), to edit by hand."""
    if kind == "brackets":
        base = latest_table(tables, target_id or "") if target_id else (tables[-1] if tables else None)
        if base is None:
            raise UpdateError(404, "no bracket table to copy", "not_found")
        return create_draft(db, user, kind, base.id, base.model_dump(mode="json"), "copy", base.version, now=now)
    if target_id:
        base_rule = latest_rule(registry, target_id)
        if base_rule is None:
            raise UpdateError(404, "rule not found", "not_found")
        return create_draft(db, user, kind, target_id, base_rule.model_dump(mode="json"), "copy",
                            base_rule.version, now=now)
    raise UpdateError(422, "target_id is required for a manual rule draft (import a text to draft a new rule)")


def import_update(db: Session, user: StaffUser, *, data: bytes | None, suffix: str | None, text: str | None,
                  title: str, url: str | None, source_id: str | None, published_date: date | None,
                  effective_date: date | None, kind: str, target_id: str | None, article: str | None,
                  registry: RuleRegistry, tables: list[BracketTable], vocab: FactVocabulary,
                  llm: LLMProvider | None, now: datetime) -> RuleDraft:
    """One click: store the official text in the corpus, ingest it, and draft the change for review."""
    started = time.perf_counter()
    if text is not None and text.strip():
        data, suffix = text.strip().encode("utf-8"), ".txt"
    if not data or not suffix:
        raise UpdateError(422, "a PDF/TXT file or pasted official text is required")
    if kind == "rule" and target_id and latest_rule(registry, target_id) is None:
        raise UpdateError(404, "rule not found", "not_found")
    sid = (source_id or f"UPD-{now:%Y%m%d-%H%M%S}").strip().upper()
    store_and_ingest(db, data, suffix, sid, title, "decision", url, published_date, effective_date, actor(user))
    src = source_text(db, sid)
    if src is None:
        raise UpdateError(422, "no text could be extracted from the document")
    source = {"title": title, "url": url, "article": article}
    p = propose(kind, target_id, src.text, registry, tables, vocab, llm, load_template(), source=source,
                source_id=sid)
    if effective_date and p.proposed_by != "llm":
        p.payload["effective_from"] = effective_date.isoformat()
    return create_draft(db, user, kind, p.target_id, p.payload, p.proposed_by, p.base_version, source_id=sid,
                        quotes=p.quotes, rationale=p.rationale, now=now,
                        details={"import_ms": int((time.perf_counter() - started) * 1000),
                                 "dropped_quotes": p.dropped_quotes, "numbers_reliable": src.numbers_reliable})


def get_draft(db: Session, draft_id: str) -> RuleDraft:
    draft = db.get(RuleDraft, draft_id)
    if draft is None:
        raise UpdateError(404, "draft not found", "not_found")
    return draft


def edit_draft(db: Session, user: StaffUser, draft: RuleDraft, payload: dict | None,
               reference_cases: list[dict] | None, note: str | None, now: datetime) -> RuleDraft:
    if draft.status != "draft":
        raise UpdateError(409, "only open drafts can be edited", "not_open")
    changes: list[Change] = []
    if payload is not None:
        if not isinstance(payload, dict):
            raise UpdateError(422, "payload must be a JSON object")
        payload = {**payload, "status": "draft"}
        changes = diff_payloads(draft.payload, payload)
        draft.payload = payload
    if reference_cases is not None:
        if not all(isinstance(c, dict) for c in reference_cases):
            raise UpdateError(422, "reference_cases must be a list of objects")
        draft.reference_cases = reference_cases
    if note is not None:
        draft.note = note.strip()[:2000] or None
    draft.updated_by, draft.updated_at = user.id, now
    audit(db, user, "draft_edited", "rule_draft", draft.id,
          {"changed_paths": [c.path for c in changes][:100], "reference_cases": len(draft.reference_cases or [])})
    db.commit()
    return draft


def reject_draft(db: Session, user: StaffUser, draft: RuleDraft, note: str | None, now: datetime) -> RuleDraft:
    if draft.status != "draft":
        raise UpdateError(409, "draft is already decided", "not_open")
    draft.status, draft.decided_at, draft.updated_by, draft.updated_at = "rejected", now, user.id, now
    if note:
        draft.note = note.strip()[:2000]
    audit(db, user, "draft_rejected", "rule_draft", draft.id, {"target": draft.target_id}, note=note)
    db.commit()
    return draft


class ApproveResult(BaseModel):
    draft_id: str
    kind: str
    target_id: str
    version: int
    effective_from: date
    stale_handoff_replies: int
    stale_ratings: int
    impact: Impact


def approve_draft(db: Session, user: StaffUser, draft: RuleDraft, *, effective_from: date | None,
                  note: str | None, confirm_unverified: bool, registry: RuleRegistry,
                  tables: list[BracketTable], vocab: FactVocabulary, now: datetime) -> ApproveResult:
    """The ONLY way a draft becomes a published version. Requires a reviewer (checked by the API)."""
    if draft.status != "draft":
        raise UpdateError(409, "draft is already decided", "not_open")
    payload = dict(draft.payload)
    if effective_from is not None:
        payload["effective_from"] = effective_from.isoformat()
    if draft.kind == "rule" and draft.source_id and draft.base_version is not None:
        amended = list(payload.get("amended_by") or [])
        if draft.source_id not in amended:
            payload["amended_by"] = amended + [draft.source_id]
    version = next_version(db, registry, tables, draft.kind, draft.target_id)
    check = validate_draft(db, draft, payload, registry, tables, vocab, version)
    if check.errors:
        raise UpdateError(422, "the draft does not validate", "invalid_draft", check.errors)
    if check.unverified and not confirm_unverified:
        raise UpdateError(409, "some dates/numbers were not found in the official text", "unverified_figures",
                          [f.model_dump() for f in check.figures if f.status != "in_source"])
    payload.update(version=version, status="published", reviewed_by=reviewer_name(user),
                   reviewed_at=now.date().isoformat())
    if draft.kind == "rule" and not payload.get("changelog"):
        payload["changelog"] = f"تحديث معتمد من مسودة {draft.id}" + (f" بناءً على {draft.source_id}" if draft.source_id else "")
    if draft.kind == "brackets":
        obj = BracketTable.model_validate(payload)
        db.add(BracketVersion(table_id=obj.id, version=obj.version, status="published",
                              effective_from=obj.effective_from, effective_to=obj.effective_to,
                              payload=obj.model_dump(mode="json"), draft_id=draft.id, approved_by=user.id))
    else:
        obj = Rule.model_validate(payload)
        db.add(RuleVersion(rule_id=obj.id, version=obj.version, status="published",
                           effective_from=obj.effective_from, effective_to=obj.effective_to,
                           payload=obj.model_dump(mode="json"), origin="workflow", draft_id=draft.id,
                           approved_by=user.id))
    impact = analyze(db, registry, tables, draft.kind, draft.target_id, obj.model_dump(mode="json"), draft.source_id)
    reason = f"تحديث {draft.target_id} إلى الإصدار {version} (يسري من {obj.effective_from.isoformat()})"
    cases, ratings = mark_stale(db, set(impact.rule_ids) | {draft.target_id}, reason, now)
    draft.payload = obj.model_dump(mode="json")
    draft.status, draft.published_version = "approved", version
    draft.approved_by, draft.decided_at, draft.updated_by, draft.updated_at = user.id, now, user.id, now
    if note:
        draft.note = note.strip()[:2000]
    base = base_payload(registry, tables, draft)
    audit(db, user, "version_published", "brackets" if draft.kind == "brackets" else "rule",
          f"{draft.target_id}@v{version}",
          {"draft_id": draft.id, "effective_from": obj.effective_from.isoformat(), "source_id": draft.source_id,
           "changed_paths": [c.path for c in diff_payloads(base, obj.model_dump(mode="json"))][:100],
           "unverified_confirmed": check.unverified, "stale_handoff_replies": cases, "stale_ratings": ratings,
           "previous_version_kept": draft.base_version},
          note=note)
    db.commit()
    invalidate()
    return ApproveResult(draft_id=draft.id, kind=draft.kind, target_id=draft.target_id, version=version,
                         effective_from=obj.effective_from, stale_handoff_replies=cases, stale_ratings=ratings,
                         impact=impact)
