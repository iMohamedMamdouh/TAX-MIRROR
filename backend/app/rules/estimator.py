"""Simplified-regime estimator (guided, NON-BINDING).

Deterministic: the same turnover, facts and date always give the same result. All arithmetic is Decimal.
The LLM never sees the turnover or the amount and computes nothing.

    estimate_simplified_tax(annual_turnover, as_of, facts, tables, registry)

1. Pick the bracket table effective on `as_of` (published only, highest version).
2. Eligibility through the rules engine: the table's `eligibility_rule_ids` are evaluated with the session's
   categorical facts plus `annual_revenue_range` derived from the turnover and the table's ceiling. A turnover
   above the ceiling is refused even if a rule forgot that condition (fail closed).
3. Only when every eligibility rule is `likely_applies`: bracket, rate and amount, rounded ROUND_HALF_UP to the
   table's `amount_rounding_egp`, with the table's citation and the non-binding notice.
Otherwise no amount is produced, and the result says why.

Privacy: the turnover lives only in this call's memory. It is not part of the result object, not logged and
not stored; callers must not log it either.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import Enum
from typing import Any

from pydantic import BaseModel

from app.rules.brackets import Bracket, BracketTable, select_table
from app.rules.evaluator import OverallStatus, RuleEvaluation, evaluate
from app.rules.loader import RuleRegistry
from app.shield.normalize import to_ascii_digits

REVENUE_FACT = "annual_revenue_range"
BELOW, ABOVE = "below_simplified_ceiling", "above_simplified_ceiling"

MAX_INPUT_CHARS = 40
_SEPARATORS = re.compile(r"[,\s'’٬_]")  # thousands separators users type (incl. Arabic ٬)
_NUMBER = re.compile(r"\d+(?:\.\d{1,2})?")


class TurnoverError(ValueError):
    """Invalid turnover input. The message never contains the value."""


class EstimateStatus(str, Enum):
    estimated = "estimated"
    not_eligible = "not_eligible"
    needs_info = "needs_info"
    needs_review = "needs_review"
    unavailable = "unavailable"


class EstimateReason(str, Enum):
    ok = "ok"
    above_ceiling = "above_ceiling"
    conditions_not_met = "conditions_not_met"
    rule_expired = "rule_expired"
    missing_facts = "missing_facts"
    needs_review = "needs_review"
    no_table = "no_table"
    no_eligibility_rule = "no_eligibility_rule"


class BracketInfo(BaseModel):
    index: int  # 1-based position in the table
    from_egp: Decimal
    to_egp: Decimal
    rate_percent: Decimal


class TableCitation(BaseModel):
    title: str
    article: str
    url: str
    effective_date: date


class EstimateResult(BaseModel):
    """Everything the UI and the explainer need. Deliberately has no turnover field."""

    status: EstimateStatus
    reason: EstimateReason
    as_of: date
    table_id: str | None = None
    table_version: int | None = None
    is_sample: bool = False
    method: str | None = None
    boundary: str | None = None
    ceiling_egp: Decimal | None = None
    bracket: BracketInfo | None = None
    amount_egp: Decimal | None = None
    currency: str = "EGP"
    citation: TableCitation | None = None
    evaluations: list[RuleEvaluation] = []
    missing_facts: list[str] = []


# ---------------------------------------------------------------- input

def parse_turnover(raw: Any) -> Decimal:
    """Accept a JSON number or a numeric string (ASCII or Arabic-Indic digits, thousands separators,
    Arabic decimal mark). At most 2 decimals. Rejects negatives, words, NaN and infinities."""
    if isinstance(raw, bool) or raw is None:
        raise TurnoverError("turnover must be a number")
    if isinstance(raw, int):
        text = str(raw)
    elif isinstance(raw, float):
        if raw != raw or raw in (float("inf"), float("-inf")):
            raise TurnoverError("turnover must be a finite number")
        text = repr(raw)
    elif isinstance(raw, str):
        text = raw
    else:
        raise TurnoverError("turnover must be a number")
    if len(text) > MAX_INPUT_CHARS:
        raise TurnoverError("turnover is too long")
    text = to_ascii_digits(text).strip().replace("٫", ".")
    if text.startswith("-") or text.startswith("−"):
        raise TurnoverError("turnover cannot be negative")
    text = _SEPARATORS.sub("", text.lstrip("+"))
    if "e" in text.lower():
        try:
            value = Decimal(text)
        except InvalidOperation as exc:
            raise TurnoverError("turnover must be a number") from exc
        text = format(value, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
    if not _NUMBER.fullmatch(text):
        raise TurnoverError("turnover must be a number with at most 2 decimals")
    return Decimal(text)


# ---------------------------------------------------------------- arithmetic

def within_regime(turnover: Decimal, table: BracketTable) -> bool:
    if table.ceiling_inside:
        return turnover <= table.regime_ceiling_egp
    return turnover < table.regime_ceiling_egp


def find_bracket(turnover: Decimal, table: BracketTable) -> tuple[int, Bracket] | None:
    if turnover < 0 or not within_regime(turnover, table):
        return None
    for i, b in enumerate(table.brackets):
        if table.boundary == "upper_inclusive":
            inside = (b.from_egp < turnover or (i == 0 and turnover == b.from_egp)) and turnover <= b.to_egp
        else:
            last = i == len(table.brackets) - 1
            inside = b.from_egp <= turnover < b.to_egp or (last and table.ceiling_inside and turnover == b.to_egp)
        if inside:
            return i, b
    return None


def compute_amount(turnover: Decimal, table: BracketTable, bracket_index: int) -> Decimal:
    hundred = Decimal(100)
    if table.method == "whole_turnover":
        raw = turnover * table.brackets[bracket_index].rate_percent / hundred
    else:
        raw = Decimal(0)
        for b in table.brackets[: bracket_index + 1]:
            portion = min(turnover, b.to_egp) - b.from_egp
            if portion > 0:
                raw += portion * b.rate_percent / hundred
    return raw.quantize(table.amount_rounding_egp, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------- main

def estimate_simplified_tax(
    annual_turnover: Decimal,
    as_of: date,
    facts: dict[str, Any],
    tables: list[BracketTable],
    registry: RuleRegistry,
) -> EstimateResult:
    if not isinstance(annual_turnover, Decimal):
        raise TypeError("annual_turnover must be a Decimal (use parse_turnover)")
    if annual_turnover < 0:
        raise TurnoverError("turnover cannot be negative")

    table = select_table(tables, as_of)
    if table is None:
        return EstimateResult(status=EstimateStatus.unavailable, reason=EstimateReason.no_table, as_of=as_of)

    base = dict(
        as_of=as_of, table_id=table.id, table_version=table.version, is_sample=table.is_sample,
        method=table.method, boundary=table.boundary, ceiling_egp=table.regime_ceiling_egp,
        citation=TableCitation(title=table.source.title, article=table.source.article, url=table.source.url,
                               effective_date=table.effective_from),
    )
    known = {r.id for r in registry.rules}
    rule_ids = [rid for rid in table.eligibility_rule_ids if rid in known]
    if not rule_ids:
        return EstimateResult(status=EstimateStatus.unavailable, reason=EstimateReason.no_eligibility_rule, **base)

    inside = within_regime(annual_turnover, table)
    eval_facts = {k: v for k, v in facts.items() if k != REVENUE_FACT}
    eval_facts[REVENUE_FACT] = BELOW if inside else ABOVE
    evals = evaluate(registry.rules, eval_facts, as_of, rule_ids=rule_ids).results
    if not evals:  # rules exist but none has a published version in force or expired by as_of
        return EstimateResult(status=EstimateStatus.unavailable, reason=EstimateReason.no_eligibility_rule, **base)
    order = {rid: i for i, rid in enumerate(rule_ids)}
    evals.sort(key=lambda e: order.get(e.rule_id, 999))
    base["evaluations"] = evals

    if not inside:
        return EstimateResult(status=EstimateStatus.not_eligible, reason=EstimateReason.above_ceiling, **base)
    if any(e.expired or e.deadline.expired for e in evals):
        return EstimateResult(status=EstimateStatus.not_eligible, reason=EstimateReason.rule_expired, **base)
    statuses = {e.status for e in evals}
    if OverallStatus.not_supported in statuses:
        return EstimateResult(status=EstimateStatus.not_eligible, reason=EstimateReason.conditions_not_met, **base)
    if OverallStatus.needs_review in statuses:
        return EstimateResult(status=EstimateStatus.needs_review, reason=EstimateReason.needs_review, **base)
    if OverallStatus.needs_info in statuses:
        missing: list[str] = []
        for e in evals:
            missing += [f for f in e.missing_facts if f not in missing and f != REVENUE_FACT]
        return EstimateResult(status=EstimateStatus.needs_info, reason=EstimateReason.missing_facts,
                              missing_facts=missing, **base)

    found = find_bracket(annual_turnover, table)
    if found is None:  # unreachable for a valid table; fail closed
        return EstimateResult(status=EstimateStatus.not_eligible, reason=EstimateReason.above_ceiling, **base)
    i, b = found
    return EstimateResult(
        status=EstimateStatus.estimated, reason=EstimateReason.ok,
        bracket=BracketInfo(index=i + 1, from_egp=b.from_egp, to_egp=b.to_egp, rate_percent=b.rate_percent),
        amount_egp=compute_amount(annual_turnover, table, i), **base,
    )


# ---------------------------------------------------------------- formatting (deterministic)

def fmt_egp(value: Decimal) -> str:
    """12500 → '12,500' ; 12500.5 → '12,500.50'."""
    if value == value.to_integral_value():
        return f"{int(value):,}"
    return f"{value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"


def fmt_rate(rate: Decimal) -> str:
    text = format(rate.normalize(), "f")
    return f"{text}%"


def bracket_label(b: BracketInfo, lang: str) -> str:
    if lang == "en":
        if b.index == 1:
            return f"up to EGP {fmt_egp(b.to_egp)}"
        return f"EGP {fmt_egp(b.from_egp)} – {fmt_egp(b.to_egp)}"
    if b.index == 1:
        return f"حتى {fmt_egp(b.to_egp)} جنيه"
    return f"من {fmt_egp(b.from_egp)} إلى {fmt_egp(b.to_egp)} جنيه"
