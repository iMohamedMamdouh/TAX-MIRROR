"""Pydantic models for the versioned rule JSON files in backend/rules_data/.

The schema mirrors the template the tax researcher fills from official texts.
Nothing in this module decides anything; it only validates structure.
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RuleStatus(str, Enum):
    draft = "draft"
    under_review = "under_review"
    approved_for_testing = "approved_for_testing"
    published = "published"
    suspended = "suspended"


class ConditionResult(str, Enum):
    met = "met"
    not_met = "not_met"
    unknown = "unknown"
    needs_review = "needs_review"


COMPARISON_OPS = ("eq", "neq", "in", "not_in", "lt", "lte", "gt", "gte", "exists")
COMPOSITE_OPS = ("all", "any")


class FactLogic(BaseModel):
    """Leaf: compare one fact to a value."""

    model_config = ConfigDict(extra="forbid")

    fact: str
    op: Literal["eq", "neq", "in", "not_in", "lt", "lte", "gt", "gte", "exists"]
    value: Any = None

    @model_validator(mode="after")
    def _check_value(self) -> "FactLogic":
        if self.op in ("in", "not_in") and not isinstance(self.value, list):
            raise ValueError(f"op '{self.op}' requires a list value")
        if self.op != "exists" and self.value is None:
            raise ValueError(f"op '{self.op}' requires a value")
        return self


class CompositeLogic(BaseModel):
    """Branch: all/any over nested logic nodes."""

    model_config = ConfigDict(extra="forbid")

    op: Literal["all", "any"]
    conditions: list["Logic"] = Field(min_length=1)


Logic = Union[CompositeLogic, FactLogic]
CompositeLogic.model_rebuild()


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label_ar: str
    label_en: str | None = None
    explanation_ar: str | None = None
    explanation_en: str | None = None
    logic: Logic
    on_unknown: Literal["unknown", "needs_review"] = "unknown"
    # Set true when the official text is ambiguous: the engine never returns met/not_met for it.
    needs_review: bool = False
    documents_ar: list[str] = []
    documents_en: list[str] = []


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    article: str
    url: str
    paragraph: str | None = None
    accessed_at: date | None = None


class SourceSpan(BaseModel):
    """Short quote from the official text backing this rule (validated against the corpus in phase 4)."""

    model_config = ConfigDict(extra="forbid")

    source_id: str
    article: str
    quote_ar: str


def iter_facts(logic: "Logic"):
    """Yield every FactLogic leaf in a logic tree."""
    if isinstance(logic, FactLogic):
        yield logic
    else:
        for c in logic.conditions:
            yield from iter_facts(c)


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    version: int = Field(ge=1)
    status: RuleStatus
    regime: Literal["simplified", "general", "settlement", "procedural"]
    title_ar: str
    title_en: str
    summary_ar: str | None = None
    summary_en: str | None = None
    topic: str | None = None
    # Words/phrases (Arabic, English, Franco) that point a question at this rule; used for routing
    # when the LLM is unavailable and as a hint to it. Routing only — never eligibility.
    keywords: list[str] = []
    source: Source
    published_date: date | None = None
    effective_from: date
    effective_to: date | None = None
    deadline: date | None = None
    required_facts: list[str] = []
    conditions: list[Condition] = Field(min_length=1)
    exclusions: list[Condition] = []
    documents_ar: list[str] = []
    documents_en: list[str] = []
    steps_ar: list[str] = []
    steps_en: list[str] = []
    official_service_url: str | None = None
    reviewed_by: str | None = None
    reviewed_at: date | None = None
    changelog: str | None = None
    # Shown when this rule (or its deadline) has expired; resolved only if the alternative is effective.
    alternatives: list[str] = []
    alternatives_note_ar: str | None = None
    alternatives_note_en: str | None = None
    supersedes: str | None = None  # rule id this rule replaces
    amended_by: list[str] = []  # ids of amending rules/decisions (source ids)
    source_spans: list[SourceSpan] = []

    @property
    def is_sample(self) -> bool:
        return self.id.startswith("SAMPLE-")

    @model_validator(mode="after")
    def _check(self) -> "Rule":
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValueError("effective_to is before effective_from")
        if self.id in self.alternatives:
            raise ValueError("a rule cannot be its own alternative")
        ids = [c.id for c in self.conditions + self.exclusions]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate condition id")
        return self
