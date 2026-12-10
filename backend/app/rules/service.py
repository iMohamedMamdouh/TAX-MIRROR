"""Glue between the pure evaluator, the rule registry, and the database."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import date
from functools import lru_cache
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.rules.brackets import BracketTable, load_bracket_tables
from app.rules.evaluator import EvaluationResult, evaluate
from app.rules.facts import FactVocabulary, load_facts
from app.rules.loader import RuleLoadError, RuleRegistry, load_rules
from app.rules.models import AuditLog, Evaluation, RuleVersion
from app.rules.schema import Rule
from app.updates.models import BracketVersion

log = logging.getLogger(__name__)


@lru_cache
def get_facts() -> FactVocabulary:
    return load_facts(get_settings().facts_path)


# ---------------------------------------------------------------- registry (files + approved updates)
# Rule files in rules_data/ are read once. Versions approved in the update workflow (phase 10) live in the
# database and are merged in; each worker checks a cheap revision key at most every RULES_REFRESH_SECONDS, and
# the worker that approves rebuilds at once. No rebuild or restart is needed for a rule update.

_store: Callable[[], Session] | None = None
_lock = threading.Lock()
_cache: dict[str, Any] = {"key": None, "checked": 0.0, "registry": None, "brackets": None}


def set_rule_store(session_factory: Callable[[], Session] | None) -> None:
    """Read approved workflow versions from this database (set at app startup; tests pass their own)."""
    global _store
    _store = session_factory
    invalidate()


def invalidate() -> None:
    with _lock:
        _cache["registry"] = None


@lru_cache
def _file_registry() -> RuleRegistry:
    s = get_settings()
    return load_rules(s.rules_path, include_samples=s.load_sample_rules, facts=get_facts())


@lru_cache
def _file_brackets() -> tuple[BracketTable, ...]:
    s = get_settings()
    return tuple(load_bracket_tables(s.brackets_path, include_samples=s.load_sample_rules))


def _revision(db: Session) -> tuple:
    rules = db.execute(select(func.count(), func.max(RuleVersion.id)).where(RuleVersion.origin == "workflow")).one()
    tables = db.execute(select(func.count(), func.max(BracketVersion.id))).one()
    return tuple(rules) + tuple(tables)


def _merge(db: Session) -> tuple[RuleRegistry, list[BracketTable]]:
    include_samples = get_settings().load_sample_rules
    files = _file_registry()
    registry = RuleRegistry(rules=list(files.rules))
    vocab = get_facts()
    rows = db.scalars(select(RuleVersion).where(RuleVersion.origin == "workflow").order_by(RuleVersion.id))
    for row in rows:
        try:
            rule = Rule.model_validate(row.payload)
            if rule.is_sample and not include_samples:
                continue
            problems = vocab.validate_rule(rule)
            if problems:
                raise RuleLoadError("; ".join(problems))
            registry.add(rule)
        except (ValueError, RuleLoadError) as exc:  # a stored version that no longer loads is skipped, not fatal
            log.error("approved rule version %s v%s skipped: %s", row.rule_id, row.version, str(exc)[:300])
    tables = list(_file_brackets())
    known = {(t.id, t.version) for t in tables}
    for row in db.scalars(select(BracketVersion).order_by(BracketVersion.id)):
        try:
            table = BracketTable.model_validate(row.payload)
        except ValueError as exc:
            log.error("approved bracket table %s v%s skipped: %s", row.table_id, row.version, str(exc)[:300])
            continue
        if (table.id, table.version) in known or (table.is_sample and not include_samples):
            continue
        tables.append(table)
    return registry, tables


def _current() -> tuple[RuleRegistry, list[BracketTable]]:
    now = time.monotonic()
    with _lock:
        fresh = _cache["registry"] is not None and now - _cache["checked"] < get_settings().rules_refresh_seconds
        if fresh:
            return _cache["registry"], _cache["brackets"]
        if _store is None:
            if _cache["registry"] is None:
                _cache.update(registry=_file_registry(), brackets=list(_file_brackets()), key=None)
            _cache["checked"] = now
            return _cache["registry"], _cache["brackets"]
        try:
            with _store() as db:
                key = _revision(db)
                if _cache["registry"] is None or key != _cache["key"]:
                    registry, tables = _merge(db)
                    _cache.update(registry=registry, brackets=tables, key=key)
        except SQLAlchemyError:
            log.exception("rule store unavailable; serving rule files only")
            if _cache["registry"] is None:
                _cache.update(registry=_file_registry(), brackets=list(_file_brackets()), key=None)
        _cache["checked"] = now
        return _cache["registry"], _cache["brackets"]


def get_registry() -> RuleRegistry:
    return _current()[0]


def get_brackets() -> list[BracketTable]:
    return _current()[1]


def reload_registry() -> RuleRegistry:
    get_facts.cache_clear()
    _file_registry.cache_clear()
    _file_brackets.cache_clear()
    invalidate()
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
