"""Rules engine (the Mirror) tests. No LLM, no network."""

import json
from datetime import date

import pytest
from pydantic import ValidationError

from app.core.config import BACKEND_DIR
from app.rules.evaluator import OverallStatus, evaluate, evaluate_condition, evaluate_rule, select_versions
from app.rules.loader import RuleLoadError, load_rules, parse_rule_file
from app.rules.schema import Condition, ConditionResult, Rule

TODAY = date(2026, 6, 1)


def make_rule(**over) -> Rule:
    base = {
        "id": "T-1",
        "version": 1,
        "status": "published",
        "regime": "simplified",
        "title_ar": "اختبار",
        "title_en": "Test",
        "source": {"title": "src", "article": "a1", "url": "https://example.invalid"},
        "effective_from": "2025-01-01",
        "conditions": [
            {"id": "C1", "label_ar": "إيراد", "logic": {"fact": "rev", "op": "in", "value": ["low"]}},
            {"id": "C2", "label_ar": "نشاط", "logic": {"fact": "act", "op": "eq", "value": "workshop"}},
        ],
    }
    base.update(over)
    return Rule.model_validate(base)


def cond(logic, **over) -> Condition:
    return Condition.model_validate({"id": "C", "label_ar": "x", "logic": logic, **over})


# ------------------------------------------------------------- operators

@pytest.mark.parametrize(
    "op,value,fact,expected",
    [
        ("eq", "a", "a", "met"),
        ("eq", "a", "b", "not_met"),
        ("neq", "a", "b", "met"),
        ("neq", "a", "a", "not_met"),
        ("in", ["a", "b"], "b", "met"),
        ("in", ["a", "b"], "c", "not_met"),
        ("not_in", ["a"], "b", "met"),
        ("not_in", ["a"], "a", "not_met"),
        ("lt", 10, 5, "met"),
        ("lt", 10, 10, "not_met"),
        ("lte", 10, 10, "met"),
        ("gt", 10, 11, "met"),
        ("gt", 10, 10, "not_met"),
        ("gte", 10, 10, "met"),
        ("lt", "2025-01-01", "2024-12-31", "met"),
        ("gte", "2025-01-01", "2024-12-31", "not_met"),
    ],
)
def test_operators(op, value, fact, expected):
    out = evaluate_condition(cond({"fact": "f", "op": op, "value": value}), {"f": fact})
    assert out.result.value == expected


def test_exists_operator():
    c = cond({"fact": "f", "op": "exists"})
    assert evaluate_condition(c, {"f": "x"}).result is ConditionResult.met
    assert evaluate_condition(c, {}).result is ConditionResult.not_met


@pytest.mark.parametrize("facts", [{}, {"f": None}, {"f": "unknown"}, {"f": "لا أعرف"}, {"f": ""}])
def test_unknown_fact_is_unknown_never_not_met(facts):
    out = evaluate_condition(cond({"fact": "f", "op": "eq", "value": "a"}), facts)
    assert out.result is ConditionResult.unknown
    assert out.missing_facts == ["f"]


def test_incomparable_types_are_unknown():
    out = evaluate_condition(cond({"fact": "f", "op": "lt", "value": 10}), {"f": "abc"})
    assert out.result is ConditionResult.unknown


def test_on_unknown_needs_review():
    c = cond({"fact": "f", "op": "eq", "value": "a"}, on_unknown="needs_review")
    assert evaluate_condition(c, {}).result is ConditionResult.needs_review


def test_condition_flagged_needs_review_overrides_data():
    c = cond({"fact": "f", "op": "eq", "value": "a"}, needs_review=True)
    assert evaluate_condition(c, {"f": "a"}).result is ConditionResult.needs_review


# ------------------------------------------------------------- composites

ALL = {"op": "all", "conditions": [
    {"fact": "a", "op": "eq", "value": 1},
    {"fact": "b", "op": "eq", "value": 1},
]}
ANY = {"op": "any", "conditions": [
    {"fact": "a", "op": "eq", "value": 1},
    {"fact": "b", "op": "eq", "value": 1},
]}


@pytest.mark.parametrize(
    "logic,facts,expected",
    [
        (ALL, {"a": 1, "b": 1}, "met"),
        (ALL, {"a": 1, "b": 2}, "not_met"),
        (ALL, {"a": 1}, "unknown"),
        (ALL, {"a": 2}, "not_met"),  # a definite FALSE beats unknown
        (ANY, {"a": 1}, "met"),  # a definite TRUE beats unknown
        (ANY, {"a": 2, "b": 2}, "not_met"),
        (ANY, {"a": 2}, "unknown"),
    ],
)
def test_composites(logic, facts, expected):
    assert evaluate_condition(cond(logic), facts).result.value == expected


def test_nested_composite_reports_all_missing_facts():
    logic = {"op": "all", "conditions": [ANY, {"fact": "c", "op": "exists"}, {"fact": "d", "op": "eq", "value": 1}]}
    out = evaluate_condition(cond(logic), {})
    assert set(out.missing_facts) == {"a", "b", "d"}


# ------------------------------------------------------------- overall status

def test_all_met_is_likely_applies():
    r = evaluate_rule(make_rule(), {"rev": "low", "act": "workshop"}, TODAY)
    assert r.status is OverallStatus.likely_applies
    assert r.missing_facts == []


def test_one_not_met_is_not_supported():
    r = evaluate_rule(make_rule(), {"rev": "high", "act": "workshop"}, TODAY)
    assert r.status is OverallStatus.not_supported


def test_mixed_unknown_and_met_needs_info():
    r = evaluate_rule(make_rule(), {"act": "workshop"}, TODAY)
    assert r.status is OverallStatus.needs_info
    assert r.missing_facts == ["rev"]


def test_not_met_beats_unknown():
    r = evaluate_rule(make_rule(), {"act": "retail"}, TODAY)
    assert r.status is OverallStatus.not_supported


def test_needs_review_beats_unknown():
    rule = make_rule(conditions=[
        {"id": "C1", "label_ar": "x", "logic": {"fact": "rev", "op": "eq", "value": "low"}, "needs_review": True},
        {"id": "C2", "label_ar": "y", "logic": {"fact": "act", "op": "eq", "value": "w"}},
    ])
    assert evaluate_rule(rule, {}, TODAY).status is OverallStatus.needs_review


def test_exclusion_met_means_not_supported():
    rule = make_rule(exclusions=[{"id": "X1", "label_ar": "ex", "logic": {"fact": "dispute", "op": "eq", "value": True}}])
    r = evaluate_rule(rule, {"rev": "low", "act": "workshop", "dispute": True}, TODAY)
    assert r.status is OverallStatus.not_supported
    assert r.conditions[-1].is_exclusion


def test_exclusion_unknown_means_needs_info():
    rule = make_rule(exclusions=[{"id": "X1", "label_ar": "ex", "logic": {"fact": "dispute", "op": "eq", "value": True}}])
    r = evaluate_rule(rule, {"rev": "low", "act": "workshop"}, TODAY)
    assert r.status is OverallStatus.needs_info
    assert "dispute" in r.missing_facts


def test_exclusion_not_met_keeps_likely_applies():
    rule = make_rule(exclusions=[{"id": "X1", "label_ar": "ex", "logic": {"fact": "dispute", "op": "eq", "value": True}}])
    r = evaluate_rule(rule, {"rev": "low", "act": "workshop", "dispute": False}, TODAY)
    assert r.status is OverallStatus.likely_applies


def test_required_facts_reported_missing():
    rule = make_rule(required_facts=["rev", "act", "start"])
    r = evaluate_rule(rule, {"rev": "low", "act": "workshop"}, TODAY)
    assert "start" in r.missing_facts


# ------------------------------------------------------------- dates / versions

def test_deadline_countdown():
    r = evaluate_rule(make_rule(deadline="2026-06-11"), {}, TODAY)
    assert r.deadline.days_left == 10
    assert r.deadline.approaching and not r.deadline.expired


def test_deadline_expired():
    r = evaluate_rule(make_rule(deadline="2026-05-31"), {}, TODAY)
    assert r.deadline.expired and r.deadline.days_left == -1


def test_deadline_far_not_approaching():
    r = evaluate_rule(make_rule(deadline="2027-06-01"), {}, TODAY)
    assert not r.deadline.approaching and not r.deadline.expired


def test_future_effective_rule_is_skipped():
    rules = [make_rule(effective_from="2027-01-01")]
    assert evaluate(rules, {}, TODAY).results == []


def test_expired_rule_returned_with_flag():
    rules = [make_rule(effective_to="2026-01-01")]
    res = evaluate(rules, {}, TODAY).results
    assert len(res) == 1 and res[0].expired


@pytest.mark.parametrize("status", ["draft", "under_review", "approved_for_testing", "suspended"])
def test_non_published_rules_ignored(status):
    assert evaluate([make_rule(status=status)], {}, TODAY).results == []


def test_suspended_latest_falls_back_to_published_previous():
    rules = [make_rule(version=1), make_rule(version=2, status="suspended")]
    res = evaluate(rules, {}, TODAY).results
    assert res[0].rule_version == 1


def test_version_switch_by_date():
    v1 = make_rule(version=1, effective_to="2025-12-31")
    v2 = make_rule(version=2, effective_from="2026-01-01",
                   conditions=[{"id": "C1", "label_ar": "x", "logic": {"fact": "rev", "op": "in", "value": ["low", "mid"]}}])
    facts = {"rev": "mid", "act": "workshop"}
    old = evaluate([v1, v2], facts, date(2025, 6, 1)).results[0]
    new = evaluate([v1, v2], facts, date(2026, 6, 1)).results[0]
    assert (old.rule_version, old.status) == (1, OverallStatus.not_supported)
    assert (new.rule_version, new.status) == (2, OverallStatus.likely_applies)


def test_overlapping_windows_prefer_highest_version():
    rules = [make_rule(version=1), make_rule(version=3), make_rule(version=2)]
    assert select_versions(rules, TODAY)[0][0].version == 3


def test_rule_ids_filter():
    rules = [make_rule(id="A"), make_rule(id="B")]
    assert [r.rule_id for r in evaluate(rules, {}, TODAY, rule_ids=["B"]).results] == ["B"]


# ------------------------------------------------------------- determinism

def test_determinism_identical_output():
    rules = [make_rule(id="B"), make_rule(id="A", deadline="2026-07-01")]
    facts = {"act": "workshop", "rev": "unknown"}
    a = evaluate(rules, facts, TODAY).model_dump_json()
    b = evaluate(list(reversed(rules)), dict(reversed(list(facts.items()))), TODAY).model_dump_json()
    assert a == b


def test_input_hash_changes_with_facts():
    rules = [make_rule()]
    assert evaluate(rules, {"rev": "low"}, TODAY).input_hash != evaluate(rules, {"rev": "high"}, TODAY).input_hash


def test_citation_carried():
    r = evaluate_rule(make_rule(), {}, TODAY)
    assert r.citation.url == "https://example.invalid"
    assert r.citation.effective_date == date(2025, 1, 1)


# ------------------------------------------------------------- schema / loader

def test_schema_rejects_bad_op():
    with pytest.raises(ValidationError):
        cond({"fact": "f", "op": "contains", "value": "x"})


def test_schema_rejects_in_without_list():
    with pytest.raises(ValidationError):
        cond({"fact": "f", "op": "in", "value": "x"})


def test_schema_rejects_inverted_window():
    with pytest.raises(ValidationError):
        make_rule(effective_from="2026-01-01", effective_to="2025-01-01")


def test_schema_rejects_duplicate_condition_ids():
    with pytest.raises(ValidationError):
        make_rule(conditions=[
            {"id": "C1", "label_ar": "x", "logic": {"fact": "a", "op": "exists"}},
            {"id": "C1", "label_ar": "y", "logic": {"fact": "b", "op": "exists"}},
        ])


def test_loader_reads_sample_rules():
    reg = load_rules(BACKEND_DIR / "rules_data" / "rules")
    assert "SAMPLE-SME-001" in reg.ids()
    assert [r.version for r in reg.versions("SAMPLE-DEADLINE-002")] == [1, 2]


def test_loader_can_exclude_samples():
    reg = load_rules(BACKEND_DIR / "rules_data" / "rules", include_samples=False)
    assert not any(r.is_sample for r in reg.rules)


def test_loader_rejects_invalid_file(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"id": "x"}), encoding="utf-8")
    with pytest.raises(RuleLoadError):
        parse_rule_file(p)


def test_loader_rejects_duplicate_versions(tmp_path):
    rule = make_rule().model_dump(mode="json")
    (tmp_path / "a.json").write_text(json.dumps(rule), encoding="utf-8")
    (tmp_path / "b.json").write_text(json.dumps(rule), encoding="utf-8")
    with pytest.raises(RuleLoadError):
        load_rules(tmp_path)


def test_sample_deadline_rule_extended_in_v2():
    reg = load_rules(BACKEND_DIR / "rules_data" / "rules")
    facts = {"business_start_period": "2025", "registration_status": "unregistered", "has_pending_dispute": False}
    r = evaluate(reg.rules, facts, date(2026, 6, 1), rule_ids=["SAMPLE-DEADLINE-002"]).results[0]
    assert r.rule_version == 2 and r.status is OverallStatus.likely_applies and not r.expired
    assert r.amended_by == ["SAMPLE-DECREE"]


# ------------------------------------------------------------- alternatives

def _alt_pair(alt_over=None, base_over=None):
    base = make_rule(id="OLD", effective_to="2026-01-01", alternatives=["NEW"],
                     alternatives_note_ar="البديل المتاح", **(base_over or {}))
    alt = make_rule(id="NEW", title_ar="بديل", **(alt_over or {}))
    return [base, alt]


def test_expired_rule_lists_effective_alternative():
    res = {r.rule_id: r for r in evaluate(_alt_pair(), {}, TODAY).results}
    assert res["OLD"].expired
    assert [a.rule_id for a in res["OLD"].alternatives] == ["NEW"]
    assert res["OLD"].alternatives[0].why_ar == "البديل المتاح"
    assert res["NEW"].alternatives == []  # not expired → no alternatives block


def test_expired_rule_whose_alternative_is_also_expired():
    res = {r.rule_id: r for r in evaluate(_alt_pair(alt_over={"effective_to": "2026-02-01"}), {}, TODAY).results}
    assert res["OLD"].expired and res["OLD"].alternatives == []


def test_alternative_with_passed_deadline_is_dropped():
    res = {r.rule_id: r for r in evaluate(_alt_pair(alt_over={"deadline": "2026-05-01"}), {}, TODAY).results}
    assert res["OLD"].alternatives == []


def test_alternative_not_yet_effective_is_dropped():
    res = {r.rule_id: r for r in evaluate(_alt_pair(alt_over={"effective_from": "2027-01-01"}), {}, TODAY).results}
    assert res["OLD"].alternatives == []


def test_deadline_expired_in_window_also_lists_alternatives():
    rules = [make_rule(id="OLD", deadline="2026-05-01", alternatives=["NEW"]), make_rule(id="NEW")]
    old = next(r for r in evaluate(rules, {}, TODAY).results if r.rule_id == "OLD")
    assert not old.expired and old.deadline.expired
    assert [a.rule_id for a in old.alternatives] == ["NEW"]


def test_rule_cannot_be_its_own_alternative():
    with pytest.raises(ValidationError):
        make_rule(alternatives=["T-1"])


def test_amended_rule_versioning():
    v1 = make_rule(version=1, effective_to="2025-12-31")
    v2 = make_rule(version=2, effective_from="2026-01-01", amended_by=["DECREE-420-2025"], changelog="amended")
    before = evaluate([v1, v2], {}, date(2025, 12, 31)).results[0]
    after = evaluate([v1, v2], {}, date(2026, 1, 1)).results[0]
    assert (before.rule_version, before.amended_by) == (1, [])
    assert (after.rule_version, after.amended_by) == (2, ["DECREE-420-2025"])


def test_loader_rejects_unknown_alternative(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps(make_rule(alternatives=["GHOST"]).model_dump(mode="json")), encoding="utf-8")
    with pytest.raises(RuleLoadError, match="GHOST"):
        load_rules(tmp_path)


def test_loader_rejects_unknown_supersedes(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps(make_rule(supersedes="GHOST").model_dump(mode="json")), encoding="utf-8")
    with pytest.raises(RuleLoadError, match="supersedes"):
        load_rules(tmp_path)


def test_schema_requires_regime():
    data = make_rule().model_dump(mode="json")
    del data["regime"]
    with pytest.raises(ValidationError):
        Rule.model_validate(data)
