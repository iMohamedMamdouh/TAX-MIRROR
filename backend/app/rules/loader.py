"""Load and validate versioned rule JSON files.

Each file holds one rule version (or a list of versions). All versions are kept;
the evaluator picks the right one by date.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from app.rules.facts import FactVocabulary
from app.rules.schema import Rule


class RuleLoadError(Exception):
    pass


@dataclass
class RuleRegistry:
    rules: list[Rule] = field(default_factory=list)

    def versions(self, rule_id: str) -> list[Rule]:
        return sorted((r for r in self.rules if r.id == rule_id), key=lambda r: r.version)

    def ids(self) -> list[str]:
        return sorted({r.id for r in self.rules})

    def add(self, rule: Rule) -> None:
        if any(r.id == rule.id and r.version == rule.version for r in self.rules):
            raise RuleLoadError(f"duplicate rule version {rule.id} v{rule.version}")
        self.rules.append(rule)


def parse_rule_file(path: Path) -> list[Rule]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise RuleLoadError(f"{path.name}: invalid JSON: {e}") from e
    items = data if isinstance(data, list) else [data]
    out = []
    for i, item in enumerate(items):
        try:
            out.append(Rule.model_validate(item))
        except ValidationError as e:
            raise RuleLoadError(f"{path.name}[{i}]: {e}") from e
    return out


def validate_references(registry: RuleRegistry) -> list[str]:
    """alternatives / supersedes must point at rule ids present in the registry."""
    known = set(registry.ids())
    errors = []
    for r in registry.rules:
        for alt in r.alternatives:
            if alt not in known:
                errors.append(f"{r.id}@v{r.version}: alternative '{alt}' is not a loaded rule")
        if r.supersedes and r.supersedes not in known:
            errors.append(f"{r.id}@v{r.version}: supersedes unknown rule '{r.supersedes}'")
    return errors


def load_rules(directory: Path, include_samples: bool = True, facts: FactVocabulary | None = None) -> RuleRegistry:
    """Load every *.json rule file. Fails if a rule uses a fact/value missing from facts.json
    or references an unknown alternative."""
    registry = RuleRegistry()
    if not directory.exists():
        return registry
    errors: list[str] = []
    for path in sorted(directory.glob("*.json")):
        if path.name.startswith("_"):
            continue
        for rule in parse_rule_file(path):
            if rule.is_sample and not include_samples:
                continue
            if facts is not None:
                errors += [f"{path.name}: {e}" for e in facts.validate_rule(rule)]
            registry.add(rule)
    errors += validate_references(registry)
    if errors:
        raise RuleLoadError("\n".join(errors))
    return registry
