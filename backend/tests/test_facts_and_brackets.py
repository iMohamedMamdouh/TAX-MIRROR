import json
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.core.config import BACKEND_DIR
from app.rules.brackets import BracketTable, load_bracket_tables, select_table
from app.rules.facts import load_facts
from app.rules.loader import RuleLoadError, load_rules
from app.rules.schema import Rule

DATA = BACKEND_DIR / "rules_data"
FACTS = load_facts(DATA / "facts.json")


def rule(**over):
    base = {
        "id": "R", "version": 1, "status": "published", "regime": "simplified",
        "title_ar": "x", "title_en": "x",
        "source": {"title": "s", "article": "a", "url": "https://example.invalid"},
        "effective_from": "2025-01-01",
        "conditions": [{"id": "C1", "label_ar": "x",
                        "logic": {"fact": "annual_revenue_range", "op": "in", "value": ["below_simplified_ceiling"]}}],
    }
    base.update(over)
    return Rule.model_validate(base)


def test_facts_file_loads_and_has_examples():
    assert "annual_revenue_range" in FACTS.ids()
    assert all(f.label_ar and f.label_en for f in FACTS.facts)
    assert all("unknown" in f.values for f in FACTS.facts)


def test_valid_rule_has_no_errors():
    assert FACTS.validate_rule(rule()) == []


def test_unknown_fact_rejected():
    r = rule(conditions=[{"id": "C1", "label_ar": "x", "logic": {"fact": "shoe_size", "op": "eq", "value": "42"}}])
    assert any("shoe_size" in e for e in FACTS.validate_rule(r))


def test_unknown_value_rejected():
    r = rule(conditions=[{"id": "C1", "label_ar": "x", "logic": {"fact": "activity_type", "op": "eq", "value": "spaceflight"}}])
    assert any("spaceflight" in e for e in FACTS.validate_rule(r))


def test_nested_logic_checked():
    r = rule(conditions=[{"id": "C1", "label_ar": "x", "logic": {"op": "any", "conditions": [
        {"fact": "activity_type", "op": "eq", "value": "retail"},
        {"fact": "ghost", "op": "exists"}]}}])
    assert any("ghost" in e for e in FACTS.validate_rule(r))


def test_ordered_op_on_enum_rejected():
    r = rule(conditions=[{"id": "C1", "label_ar": "x", "logic": {"fact": "business_start_period", "op": "lt", "value": "2025"}}])
    assert any("op 'lt'" in e for e in FACTS.validate_rule(r))


def test_required_fact_must_exist():
    assert any("nope" in e for e in FACTS.validate_rule(rule(required_facts=["nope"])))


def test_boolean_fact_values():
    r = rule(exclusions=[{"id": "X1", "label_ar": "x", "logic": {"fact": "has_pending_dispute", "op": "eq", "value": True}}])
    assert FACTS.validate_rule(r) == []


def test_loader_fails_on_unknown_fact(tmp_path):
    bad = rule(conditions=[{"id": "C1", "label_ar": "x", "logic": {"fact": "ghost", "op": "exists"}}])
    (tmp_path / "r.json").write_text(json.dumps(bad.model_dump(mode="json")), encoding="utf-8")
    with pytest.raises(RuleLoadError, match="ghost"):
        load_rules(tmp_path, facts=FACTS)


def test_shipped_rules_pass_fact_validation():
    load_rules(DATA / "rules", facts=FACTS)


# ------------------------------------------------------------- brackets

def table(**over):
    base = {
        "id": "B", "version": 1, "status": "published",
        "source": {"title": "s", "article": "a", "url": "https://example.invalid"},
        "effective_from": "2025-01-01", "regime_ceiling_egp": "300", "basis": "turnover",
        "brackets": [{"from_egp": "0", "to_egp": "100", "rate_percent": "1"},
                     {"from_egp": "100", "to_egp": "300", "rate_percent": "2.5"}],
    }
    base.update(over)
    return BracketTable.model_validate(base)


def test_sample_brackets_load_as_decimal():
    t = load_bracket_tables(DATA / "simplified_brackets.json")[0]
    assert t.is_sample and isinstance(t.brackets[0].rate_percent, Decimal)


def test_brackets_must_be_contiguous():
    with pytest.raises(ValidationError):
        table(brackets=[{"from_egp": "0", "to_egp": "100", "rate_percent": "1"},
                        {"from_egp": "150", "to_egp": "300", "rate_percent": "2"}])


def test_brackets_must_start_at_zero_and_end_at_ceiling():
    with pytest.raises(ValidationError):
        table(brackets=[{"from_egp": "10", "to_egp": "300", "rate_percent": "1"}])
    with pytest.raises(ValidationError):
        table(regime_ceiling_egp="400")


def test_bracket_rate_bounds():
    with pytest.raises(ValidationError):
        table(brackets=[{"from_egp": "0", "to_egp": "300", "rate_percent": "120"}])


def test_select_table_by_date_and_status():
    v1 = table(version=1, effective_to="2025-12-31")
    v2 = table(version=2, effective_from="2026-01-01")
    draft = table(version=3, status="draft", effective_from="2026-01-01")
    assert select_table([v1, v2, draft], date(2025, 6, 1)).version == 1
    assert select_table([v1, v2, draft], date(2026, 6, 1)).version == 2
    assert select_table([v1], date(2026, 6, 1)) is None


def test_sources_manifest_has_15_entries():
    data = json.loads((BACKEND_DIR / "corpus" / "sources.json").read_text(encoding="utf-8"))
    ids = [s["id"] for s in data["sources"]]
    assert len(ids) == 15 == len(set(ids))
