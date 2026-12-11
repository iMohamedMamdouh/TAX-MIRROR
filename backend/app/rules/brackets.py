"""Versioned simplified-regime brackets (rules_data/simplified_brackets.json).

Schema + loading + version selection. The estimator (app/rules/estimator.py) computes with it.
All money values are Decimal (given as strings in JSON) — never floats.

How the law applies the rates is a legal fact, so the tax reviewer states it explicitly per table:
- `method`: "whole_turnover" (the rate of the bracket the turnover falls in applies to the whole turnover)
  or "marginal" (each slice of turnover is taxed at its own bracket's rate).
- `boundary`: "upper_inclusive" (a value exactly at a bracket's to_egp belongs to that bracket, and the
  ceiling itself is inside the regime) or "lower_inclusive" (it belongs to the next bracket; the ceiling
  itself is outside the regime).
- `ceiling_inclusive` (optional): whether a turnover exactly at the ceiling is inside the regime, when the
  law words it differently from the inner boundaries (Law 6/2025: inner brackets are "يبلغ … ويقل عن" =
  lower_inclusive, but the last one is "ولا يجاوز عشرين مليون" = ceiling inside). Default: follows `boundary`.
- `eligibility_rule_ids`: the rules (rules_data/rules) that decide who may use the simplified regime.
  Without them the estimator refuses to estimate.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from app.rules.schema import RuleStatus, Source


class Bracket(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_egp: Decimal
    to_egp: Decimal
    rate_percent: Decimal

    @model_validator(mode="after")
    def _check(self) -> "Bracket":
        if self.from_egp < 0 or self.to_egp <= self.from_egp:
            raise ValueError("bracket must satisfy 0 <= from_egp < to_egp")
        if not (0 <= self.rate_percent <= 100):
            raise ValueError("rate_percent must be within 0..100")
        return self


class BracketTable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    version: int
    status: RuleStatus
    note: str | None = None
    source: Source
    effective_from: date
    effective_to: date | None = None
    regime_ceiling_egp: Decimal
    basis: str
    method: Literal["whole_turnover", "marginal"]
    boundary: Literal["upper_inclusive", "lower_inclusive"]
    ceiling_inclusive: bool | None = None
    eligibility_rule_ids: list[str] = []
    # Display rounding of the estimated amount (ROUND_HALF_UP), e.g. "0.01" (piasters) or "1" (pounds).
    amount_rounding_egp: Decimal = Decimal("0.01")
    brackets: list[Bracket]
    exclusions_ar: list[str] = []
    reviewed_by: str | None = None
    reviewed_at: date | None = None

    @property
    def ceiling_inside(self) -> bool:
        if self.ceiling_inclusive is not None:
            return self.ceiling_inclusive
        return self.boundary == "upper_inclusive"

    @property
    def is_sample(self) -> bool:
        return self.id.startswith("SAMPLE-")

    @model_validator(mode="after")
    def _check(self) -> "BracketTable":
        if not self.brackets:
            raise ValueError("at least one bracket is required")
        if self.brackets[0].from_egp != 0:
            raise ValueError("first bracket must start at 0")
        for a, b in zip(self.brackets, self.brackets[1:]):
            if a.to_egp != b.from_egp:
                raise ValueError("brackets must be contiguous (to_egp == next from_egp)")
        if self.brackets[-1].to_egp != self.regime_ceiling_egp:
            raise ValueError("last bracket must end at regime_ceiling_egp")
        if self.amount_rounding_egp <= 0:
            raise ValueError("amount_rounding_egp must be positive")
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to is before effective_from")
        return self


def load_bracket_tables(path: Path, include_samples: bool = True) -> list[BracketTable]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else [data]
    tables = [BracketTable.model_validate(i) for i in items]
    return [t for t in tables if include_samples or not t.is_sample]


def select_table(tables: list[BracketTable], as_of: date) -> BracketTable | None:
    active = [
        t
        for t in tables
        if t.status is RuleStatus.published
        and t.effective_from <= as_of
        and (t.effective_to is None or as_of <= t.effective_to)
    ]
    # A real table always wins over a SAMPLE placeholder effective on the same date.
    return max(active, key=lambda t: (not t.is_sample, t.version)) if active else None
