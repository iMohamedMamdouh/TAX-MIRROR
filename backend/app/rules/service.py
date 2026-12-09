"""Glue between the pure evaluator, the rule registry, and the database."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.rules.brackets import BracketTable, load_bracket_tables
from app.rules.evaluator import EvaluationResult, evaluate
from app.rules.facts import FactVocabulary, load_facts
from app.rules.loader import RuleRegistry, load_rules
from app.rules.models import AuditLog, Evaluation, RuleVersion


@lru_cache
def get_facts() -> FactVocabulary:
    return load_facts(get_settings().facts_path)


@lru_cache
def get_registry() -> RuleRegistry:
    s = get_settings()
    return load_rules(s.rules_path, include_samples=s.load_sample_rules, facts=get_facts())


@lru_cache
def get_brackets() -> list[BracketTable]:
    s = get_settings()
    return load_bracket_tables(s.brackets_path, include_samples=s.load_sample_rules)


def reload_registry() -> RuleRegistry:
    get_facts.cache_clear()
    get_registry.cache_clear()
    get_brackets.cache_clear()
    return get_registry()


def run_evaluation(
    facts: dict[str, Any],
    as_of: date,
    rule_ids: list[str] | None = None,
    registry: RuleRegistry | None = None,
) -> EvaluationResult:
    reg = registry or get_registry()
    return evaluate(reg.rules, facts, as_of, rule_ids=rule_ids)


def persist_evaluation(db: Session, result: EvaluationResult, session_id: str | None = None) -> None:
    for r in result.results:
        db.add(
            Evaluation(
                session_id=session_id,
                rule_id=r.rule_id,
                rule_version=r.rule_version,
                as_of=result.as_of,
                input_hash=result.input_hash,
                status=r.status.value,
                result=r.model_dump(mode="json"),
            )
        )
    db.commit()


def sync_rules_to_db(db: Session, registry: RuleRegistry, actor: str = "system") -> int:
    """Insert rule versions that are not yet stored. Existing versions are immutable."""
    existing = {(rid, v) for rid, v in db.execute(select(RuleVersion.rule_id, RuleVersion.version))}
    added = 0
    for r in registry.rules:
        if (r.id, r.version) in existing:
            continue
        db.add(
            RuleVersion(
                rule_id=r.id,
                version=r.version,
                status=r.status.value,
                effective_from=r.effective_from,
                effective_to=r.effective_to,
                payload=r.model_dump(mode="json"),
            )
        )
        db.add(AuditLog(actor=actor, action="rule_version_loaded", entity_type="rule", entity_id=f"{r.id}@v{r.version}"))
        added += 1
    db.commit()
    return added
