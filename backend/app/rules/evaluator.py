"""The Mirror: deterministic rule evaluation.

Pure functions only: no LLM, no database, no clock (the caller passes `as_of`).
Same (rules, facts, as_of) → byte-identical output.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from enum import Enum
from typing import Any

from pydantic import BaseModel

from app.rules.schema import (
    CompositeLogic,
    Condition,
    ConditionResult,
    FactLogic,
    Logic,
    Rule,
    RuleStatus,
)

UNKNOWN_SENTINELS = {"unknown", "لا أعرف", "لا اعرف", "dont_know", ""}

# Deadline is "approaching" when this many days or fewer remain.
APPROACHING_DAYS = 30


class Tri(Enum):
    TRUE = 1
    FALSE = 0
    UNKNOWN = -1


class OverallStatus(str, Enum):
    likely_applies = "likely_applies"  # data supports the conditions — NOT a legal decision
    needs_info = "needs_info"
    not_supported = "not_supported"
    needs_review = "needs_review"


class ConditionOutcome(BaseModel):
    id: str
    label_ar: str
    label_en: str | None
    result: ConditionResult
    facts_used: dict[str, Any]
    missing_facts: list[str]
    explanation_ar: str | None
    explanation_en: str | None
    documents_ar: list[str]
    documents_en: list[str]
    is_exclusion: bool = False


class DeadlineInfo(BaseModel):
    date: date | None
    days_left: int | None
    expired: bool
    approaching: bool


class Citation(BaseModel):
    title: str
    article: str
    url: str
    effective_date: date
    paragraph: str | None = None


class AlternativeRef(BaseModel):
    rule_id: str
    rule_version: int
    title_ar: str
    title_en: str
    why_ar: str | None
    why_en: str | None


class RuleEvaluation(BaseModel):
    rule_id: str
    rule_version: int
    is_sample: bool
    regime: str
    title_ar: str
    title_en: str
    topic: str | None
    status: OverallStatus
    expired: bool  # the rule's effective window ended before as_of
    effective_to: date | None = None
    conditions: list[ConditionOutcome]
    missing_facts: list[str]
    deadline: DeadlineInfo
    documents_ar: list[str]
    documents_en: list[str]
    steps_ar: list[str]
    steps_en: list[str]
    citation: Citation
    official_service_url: str | None
    # Filled when the rule or its deadline has expired; only currently-effective alternatives are listed.
    alternatives: list[AlternativeRef] = []
    amended_by: list[str] = []
    supersedes: str | None = None


class EvaluationResult(BaseModel):
    as_of: date
    input_hash: str
    results: list[RuleEvaluation]


# ---------------------------------------------------------------- facts


def _is_unknown(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip().lower() in UNKNOWN_SENTINELS:
        return True
    return False


def _coerce_pair(a: Any, b: Any) -> tuple[Any, Any]:
    """Make ordered comparisons work for ISO dates given as strings."""
    if isinstance(a, date) and isinstance(b, str):
        return a, date.fromisoformat(b)
    if isinstance(a, str) and isinstance(b, date):
        return date.fromisoformat(a), b
    return a, b


def _eval_fact(node: FactLogic, facts: dict[str, Any], used: dict, missing: list) -> Tri:
    present = node.fact in facts and not _is_unknown(facts[node.fact])
    if node.op == "exists":
        if present:
            used[node.fact] = facts[node.fact]
        return Tri.TRUE if present else Tri.FALSE
    if not present:
        if node.fact not in missing:
            missing.append(node.fact)
        return Tri.UNKNOWN
    v = facts[node.fact]
    used[node.fact] = v
    target = node.value
    try:
        if node.op == "eq":
            ok = v == target
        elif node.op == "neq":
            ok = v != target
        elif node.op == "in":
            ok = v in target
        elif node.op == "not_in":
            ok = v not in target
        else:
            a, b = _coerce_pair(v, target)
            ok = {
                "lt": a < b,
                "lte": a <= b,
                "gt": a > b,
                "gte": a >= b,
            }[node.op]
    except (TypeError, ValueError):
        # Incomparable types → we cannot decide; never silently "not met".
        if node.fact not in missing:
            missing.append(node.fact)
        return Tri.UNKNOWN
    return Tri.TRUE if ok else Tri.FALSE


def _eval_logic(node: Logic, facts: dict[str, Any], used: dict, missing: list) -> Tri:
    if isinstance(node, FactLogic):
        return _eval_fact(node, facts, used, missing)
    assert isinstance(node, CompositeLogic)
    # Evaluate every child (no short-circuit) so missing facts are fully reported.
    vals = [_eval_logic(c, facts, used, missing) for c in node.conditions]
    if node.op == "all":
        if Tri.FALSE in vals:
            return Tri.FALSE
        return Tri.UNKNOWN if Tri.UNKNOWN in vals else Tri.TRUE
    if Tri.TRUE in vals:
        return Tri.TRUE
    return Tri.UNKNOWN if Tri.UNKNOWN in vals else Tri.FALSE


def evaluate_condition(cond: Condition, facts: dict[str, Any], is_exclusion: bool = False) -> ConditionOutcome:
    used: dict[str, Any] = {}
    missing: list[str] = []
    tri = _eval_logic(cond.logic, facts, used, missing)
    if cond.needs_review:
        result = ConditionResult.needs_review
    elif tri is Tri.TRUE:
        result = ConditionResult.met
    elif tri is Tri.FALSE:
        result = ConditionResult.not_met
    else:
        result = ConditionResult(cond.on_unknown)
    return ConditionOutcome(
        id=cond.id,
        label_ar=cond.label_ar,
        label_en=cond.label_en,
        result=result,
        facts_used=dict(sorted(used.items())),
        missing_facts=missing,
        explanation_ar=cond.explanation_ar,
        explanation_en=cond.explanation_en,
        documents_ar=cond.documents_ar,
        documents_en=cond.documents_en,
        is_exclusion=is_exclusion,
    )


# ---------------------------------------------------------------- rules


def _overall(conds: list[ConditionOutcome], excls: list[ConditionOutcome]) -> OverallStatus:
    # An exclusion that is "met" means the rule does NOT apply.
    if any(e.result is ConditionResult.met for e in excls):
        return OverallStatus.not_supported
    if any(c.result is ConditionResult.not_met for c in conds):
        return OverallStatus.not_supported
    everything = conds + excls
    if any(c.result is ConditionResult.needs_review for c in everything):
        return OverallStatus.needs_review
    if any(c.result is ConditionResult.unknown for c in everything):
        return OverallStatus.needs_info
    return OverallStatus.likely_applies


def _deadline(rule: Rule, as_of: date) -> DeadlineInfo:
    if rule.deadline is None:
        return DeadlineInfo(date=None, days_left=None, expired=False, approaching=False)
    days = (rule.deadline - as_of).days
    return DeadlineInfo(
        date=rule.deadline,
        days_left=days,
        expired=days < 0,
        approaching=0 <= days <= APPROACHING_DAYS,
    )


def resolve_alternatives(rule: Rule, all_rules: list[Rule], as_of: date) -> list[AlternativeRef]:
    if not rule.alternatives:
        return []
    effective = {r.id: r for r, exp in select_versions(all_rules, as_of) if not exp}
    out = []
    for alt_id in rule.alternatives:  # keep the author's order
        alt = effective.get(alt_id)
        if alt is None:
            continue
        if alt.deadline is not None and alt.deadline < as_of:
            continue
        out.append(
            AlternativeRef(
                rule_id=alt.id,
                rule_version=alt.version,
                title_ar=alt.title_ar,
                title_en=alt.title_en,
                why_ar=rule.alternatives_note_ar,
                why_en=rule.alternatives_note_en,
            )
        )
    return out


def evaluate_rule(
    rule: Rule,
    facts: dict[str, Any],
    as_of: date,
    expired: bool = False,
    all_rules: list[Rule] | None = None,
) -> RuleEvaluation:
    conds = [evaluate_condition(c, facts) for c in rule.conditions]
    excls = [evaluate_condition(c, facts, is_exclusion=True) for c in rule.exclusions]
    missing: list[str] = []
    for c in conds + excls:
        for f in c.missing_facts:
            if f not in missing:
                missing.append(f)
    for f in rule.required_facts:
        if (f not in facts or _is_unknown(facts.get(f))) and f not in missing:
            missing.append(f)
    deadline = _deadline(rule, as_of)
    alternatives = (
        resolve_alternatives(rule, all_rules or [rule], as_of) if (expired or deadline.expired) else []
    )
    return RuleEvaluation(
        rule_id=rule.id,
        rule_version=rule.version,
        is_sample=rule.is_sample,
        regime=rule.regime,
        title_ar=rule.title_ar,
        title_en=rule.title_en,
        topic=rule.topic,
        status=_overall(conds, excls),
        expired=expired,
        effective_to=rule.effective_to,
        conditions=conds + excls,
        missing_facts=missing,
        deadline=deadline,
        documents_ar=rule.documents_ar,
        documents_en=rule.documents_en,
        steps_ar=rule.steps_ar,
        steps_en=rule.steps_en,
        citation=Citation(
            title=rule.source.title,
            article=rule.source.article,
            url=rule.source.url,
            effective_date=rule.effective_from,
            paragraph=rule.source.paragraph,
        ),
        official_service_url=rule.official_service_url,
        alternatives=alternatives,
        amended_by=rule.amended_by,
        supersedes=rule.supersedes,
    )


def _in_window(rule: Rule, as_of: date) -> bool:
    return rule.effective_from <= as_of and (rule.effective_to is None or as_of <= rule.effective_to)


def select_versions(rules: list[Rule], as_of: date) -> list[tuple[Rule, bool]]:
    """Pick, per rule id, the version to evaluate on `as_of`.

    Returns (rule, expired) pairs sorted by rule id. Non-published versions are
    ignored. Rules whose first effective date is in the future are skipped.
    """
    by_id: dict[str, list[Rule]] = {}
    for r in rules:
        if r.status is RuleStatus.published:
            by_id.setdefault(r.id, []).append(r)
    chosen: list[tuple[Rule, bool]] = []
    for rid in sorted(by_id):
        versions = sorted(by_id[rid], key=lambda r: r.version, reverse=True)
        active = [r for r in versions if _in_window(r, as_of)]
        if active:
            chosen.append((active[0], False))
            continue
        ended = [r for r in versions if r.effective_to is not None and r.effective_to < as_of]
        if ended:
            latest_end = max(ended, key=lambda r: (r.effective_to, r.version))
            chosen.append((latest_end, True))
    return chosen


def input_hash(facts: dict[str, Any], as_of: date, rule_keys: list[tuple[str, int]]) -> str:
    payload = json.dumps(
        {"facts": facts, "as_of": as_of.isoformat(), "rules": rule_keys},
        sort_keys=True,
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def evaluate(
    rules: list[Rule],
    facts: dict[str, Any],
    as_of: date,
    rule_ids: list[str] | None = None,
) -> EvaluationResult:
    selected = select_versions(rules, as_of)
    if rule_ids is not None:
        wanted = set(rule_ids)
        selected = [(r, e) for r, e in selected if r.id in wanted]
    results = [evaluate_rule(r, facts, as_of, expired=e, all_rules=rules) for r, e in selected]
    return EvaluationResult(
        as_of=as_of,
        input_hash=input_hash(facts, as_of, [(r.id, r.version) for r, _ in selected]),
        results=results,
    )
