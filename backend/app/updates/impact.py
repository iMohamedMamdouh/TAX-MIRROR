"""What an approved update touches: related rules, bracket tables, FAQ (follow-up) questions, staff reply
templates, and stored answers that relied on the rule (marked stale on approval)."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.answer.templates import tr
from app.handoff.models import HandoffCase
from app.rules.brackets import BracketTable
from app.rules.loader import RuleRegistry
from app.rules.schema import Rule
from app.staff.models import AnswerRating

RELATION_AR = {
    "self": "القاعدة نفسها", "alternative_of": "تذكرها كبديل", "alternative": "بديل مذكور فيها",
    "supersedes": "تحل محلها", "superseded_by": "حلت محلها", "same_topic": "نفس الموضوع",
    "amended_by_same_source": "معدّلة بنفس القرار", "eligibility": "شرط أهلية لجدول الشرائح",
}


class RelatedRule(BaseModel):
    rule_id: str
    title: str
    relation: str
    relation_ar: str
    is_sample: bool


class RelatedTable(BaseModel):
    table_id: str
    version: int
    relation_ar: str


class StoredAnswers(BaseModel):
    handoff_replies: int
    handoff_ids: list[str]
    ratings: int


class Impact(BaseModel):
    rule_ids: list[str]
    rules: list[RelatedRule]
    bracket_tables: list[RelatedTable]
    faq_questions: list[str]
    staff_templates: list[str]
    stored_answers: StoredAnswers


def _latest(registry: RuleRegistry) -> dict[str, Rule]:
    out: dict[str, Rule] = {}
    for r in registry.rules:
        if r.id not in out or r.version > out[r.id].version:
            out[r.id] = r
    return out


def related_rules(registry: RuleRegistry, target: Rule | None, target_id: str,
                  source_id: str | None = None) -> list[RelatedRule]:
    latest = _latest(registry)
    found: dict[str, str] = {}

    def add(rid: str, rel: str) -> None:
        if rid in latest and rid not in found:
            found[rid] = rel

    add(target_id, "self")
    for r in latest.values():
        if target_id in r.alternatives:
            add(r.id, "alternative_of")
        if r.supersedes == target_id:
            add(r.id, "superseded_by")
        if source_id and source_id in r.amended_by:
            add(r.id, "amended_by_same_source")
    if target is not None:
        for alt in target.alternatives:
            add(alt, "alternative")
        if target.supersedes:
            add(target.supersedes, "supersedes")
        if target.topic:
            for r in latest.values():
                if r.topic == target.topic:
                    add(r.id, "same_topic")
    return [RelatedRule(rule_id=rid, title=latest[rid].title_ar, relation=rel, relation_ar=RELATION_AR[rel],
                        is_sample=latest[rid].is_sample) for rid, rel in found.items()]


def stored_answers(db: Session, rule_ids: set[str]) -> tuple[list[HandoffCase], list[AnswerRating]]:
    cases = [c for c in db.scalars(select(HandoffCase).where(HandoffCase.reply.is_not(None)))
             if any(r.get("rule_id") in rule_ids for r in (c.rules_checked or []))]
    ratings = [r for r in db.scalars(select(AnswerRating)) if set(r.rule_ids or []) & rule_ids]
    return cases, ratings


def analyze(db: Session, registry: RuleRegistry, tables: list[BracketTable], kind: str, target_id: str,
            draft_payload: dict | None = None, source_id: str | None = None) -> Impact:
    target: Rule | None = None
    if kind == "rule" and draft_payload:
        try:
            target = Rule.model_validate(draft_payload)
        except ValueError:
            target = None
    if kind == "rule":
        rules = related_rules(registry, target or _latest(registry).get(target_id), target_id, source_id)
        rule_ids = {r.rule_id for r in rules} | {target_id}
        related_tables = [RelatedTable(table_id=t.id, version=t.version, relation_ar=RELATION_AR["eligibility"])
                          for t in tables if target_id in t.eligibility_rule_ids]
    else:
        table_rules = set((draft_payload or {}).get("eligibility_rule_ids") or [])
        for t in tables:
            if t.id == target_id:
                table_rules |= set(t.eligibility_rule_ids)
        latest = _latest(registry)
        rules = [RelatedRule(rule_id=rid, title=latest[rid].title_ar, relation="eligibility",
                             relation_ar=RELATION_AR["eligibility"], is_sample=latest[rid].is_sample)
                 for rid in sorted(table_rules) if rid in latest]
        rule_ids = {r.rule_id for r in rules}
        related_tables = [RelatedTable(table_id=t.id, version=t.version, relation_ar="الجدول نفسه")
                          for t in tables if t.id == target_id]

    latest = _latest(registry)
    faq: list[str] = []
    templates: list[str] = []
    for rid in sorted(rule_ids):
        rule = latest.get(rid) if rid != target_id or target is None else target
        if rule is None:
            continue
        for key in ("q_conditions", "q_documents", "q_steps") + (("q_deadline",) if rule.deadline else ()):
            faq.append(tr("ar", key, title=rule.title_ar))
        templates.append(f"قالب الرد وفحص الحالة: {rule.title_ar}")
    if kind == "brackets":
        faq.append("أسئلة تقدير الضريبة في النظام المبسط (أداة التقدير)")
    cases, ratings = stored_answers(db, rule_ids)
    return Impact(
        rule_ids=sorted(rule_ids), rules=rules, bracket_tables=related_tables, faq_questions=faq,
        staff_templates=templates,
        stored_answers=StoredAnswers(handoff_replies=len(cases), handoff_ids=[c.id for c in cases][:50],
                                     ratings=len(ratings)),
    )


def mark_stale(db: Session, rule_ids: set[str], reason: str, now: datetime) -> tuple[int, int]:
    """Flag stored staff replies and rated answers that relied on these rules. Returns (cases, ratings)."""
    cases, ratings = stored_answers(db, rule_ids)
    reason = reason[:200]
    if cases:
        db.execute(update(HandoffCase).where(HandoffCase.id.in_([c.id for c in cases]))
                   .values(stale_at=now, stale_reason=reason))
    if ratings:
        db.execute(update(AnswerRating).where(AnswerRating.id.in_([r.id for r in ratings]))
                   .values(stale_at=now, stale_reason=reason))
    return len(cases), len(ratings)
