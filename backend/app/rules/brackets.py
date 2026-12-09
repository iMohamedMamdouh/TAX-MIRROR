"""Versioned simplified-regime brackets (rules_data/simplified_brackets.json).

Schema + loading + version selection only. The estimator (phase 5.5) uses this.
All money values are Decimal (given as strings in JSON) — never floats.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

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
    brackets: list[Bracket]
    exclusions_ar: list[str] = []
    reviewed_by: str | None = None
    reviewed_at: date | None = None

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
    return max(active, key=lambda t: t.version) if active else None
