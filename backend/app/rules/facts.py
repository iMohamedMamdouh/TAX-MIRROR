"""Canonical fact vocabulary (rules_data/facts.json).

Rules may only reference facts (and values) declared here; the understanding
layer may only emit them.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from app.rules.schema import Rule, iter_facts

ORDERED_OPS = {"lt", "lte", "gt", "gte"}


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    type: Literal["enum", "boolean"]
    values: list[Any]
    label_ar: str
    label_en: str
    question_ar: str | None = None
    question_en: str | None = None
    colloquial_examples: list[str] = []
    franco_examples: list[str] = []
    # Option texts for clarifying questions, keyed by str(value).
    value_labels_ar: dict[str, str] = {}
    value_labels_en: dict[str, str] = {}
    # Deterministic phrase → value hints (used when the LLM is unavailable). Never numbers.
    value_keywords: dict[str, list[str]] = {}
    note: str | None = None

    def label(self, value: Any, lang: str = "ar") -> str:
        labels = self.value_labels_en if lang == "en" else self.value_labels_ar
        return labels.get(_key(value), str(value))

    def parse_value(self, raw: Any) -> Any:
        """Map a raw answer ("true", "registered", True) onto an allowed value, else None."""
        for v in self.values:
            if raw == v or _key(raw) == _key(v):
                return v
        return None


def _key(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


class FactVocabulary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    note: str | None = None
    facts: list[Fact]

    def get(self, fact_id: str) -> Fact | None:
        return next((f for f in self.facts if f.id == fact_id), None)

    def ids(self) -> set[str]:
        return {f.id for f in self.facts}

    def is_valid_value(self, fact_id: str, value: Any) -> bool:
        f = self.get(fact_id)
        return f is not None and value in f.values

    def validate_rule(self, rule: Rule) -> list[str]:
        """Return human-readable problems; empty list means the rule only uses known facts/values."""
        errors: list[str] = []
        for fid in rule.required_facts:
            if self.get(fid) is None:
                errors.append(f"{rule.id}: required fact '{fid}' is not in facts.json")
        for cond in rule.conditions + rule.exclusions:
            for leaf in iter_facts(cond.logic):
                fact = self.get(leaf.fact)
                where = f"{rule.id}/{cond.id}"
                if fact is None:
                    errors.append(f"{where}: fact '{leaf.fact}' is not in facts.json")
                    continue
                if leaf.op in ORDERED_OPS:
                    errors.append(f"{where}: op '{leaf.op}' is not valid for {fact.type} fact '{fact.id}'")
                    continue
                values = leaf.value if isinstance(leaf.value, list) else ([] if leaf.op == "exists" else [leaf.value])
                for v in values:
                    if v not in fact.values:
                        errors.append(f"{where}: value {v!r} not allowed for fact '{fact.id}'")
        return errors


def load_facts(path: Path) -> FactVocabulary:
    vocab = FactVocabulary.model_validate(json.loads(path.read_text(encoding="utf-8")))
    ids = [f.id for f in vocab.facts]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate fact id in facts.json")
    return vocab
