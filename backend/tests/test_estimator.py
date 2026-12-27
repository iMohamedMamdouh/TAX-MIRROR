"""Simplified-regime estimator: arithmetic, eligibility, privacy, API (phase 5.5)."""

import json
import logging
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.answer import models as answer_models  # noqa: F401
from app.answer.compose import ComposedAnswer
from app.answer.estimate import EstimateIn, _Explanation, explain_payload, handle_estimate
from app.answer.models import ChatSession, InsightEvent
from app.answer.orchestrator import AskIn, Deps, handle_ask
from app.answer.schema import DISCLAIMER, ESTIMATE_NOTICE
from app.core.db import Base, get_db
from app.knowledge import models as knowledge_models  # noqa: F401
from app.llm.base import LLMProvider, LLMUnavailable
from app.main import app
from app.rules import models as rules_models  # noqa: F401
from app.rules.brackets import BracketTable, load_bracket_tables
from app.rules.loader import load_rules
from app.core.config import get_settings
from app.rules.estimator import (
    EstimateReason,
    EstimateStatus,
    TurnoverError,
    bracket_label,
    compute_amount,
    estimate_simplified_tax,
    find_bracket,
    fmt_egp,
    fmt_rate,
    parse_turnover,
)
from app.rules.service import get_facts, get_registry
from app.understanding.understand import LLMUnderstanding

DATA = Path(__file__).resolve().parents[1] / "rules_data"
AS_OF = date(2026, 6, 1)
NOW = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
WORKSHOP = {"activity_type": "workshop"}
D = Decimal


def table(**over) -> BracketTable:
    base = {
        "id": "T", "version": 1, "status": "published",
        "source": {"title": "جدول اختبار", "article": "مادة 1", "url": "https://example.invalid/t"},
        "effective_from": "2025-01-01", "regime_ceiling_egp": "1000", "basis": "turnover",
        "method": "whole_turnover", "boundary": "upper_inclusive", "eligibility_rule_ids": ["SAMPLE-SME-001"],
        "brackets": [{"from_egp": "0", "to_egp": "100", "rate_percent": "1"},
                     {"from_egp": "100", "to_egp": "500", "rate_percent": "2"},
                     {"from_egp": "500", "to_egp": "1000", "rate_percent": "4"}],
    }
    base.update(over)
    return BracketTable.model_validate(base)


def est(turnover, tables=None, facts=None, as_of=AS_OF):
    return estimate_simplified_tax(D(str(turnover)), as_of, WORKSHOP if facts is None else facts,
                                   tables if tables is not None else [table()], get_registry())


# ---------------------------------------------------------------- bracket edges

@pytest.mark.parametrize("turnover,idx,amount", [
    ("0", 1, "0.00"),
    ("0.01", 1, "0.00"),
    ("100", 1, "1.00"),          # exactly at to_egp of bracket 1 → bracket 1 (upper_inclusive)
    ("100.01", 2, "2.00"),       # just above → bracket 2
    ("500", 2, "10.00"),
    ("500.01", 3, "20.00"),
    ("999.99", 3, "40.00"),
    ("1000", 3, "40.00"),        # exactly at the ceiling → still inside
])
def test_upper_inclusive_edges(turnover, idx, amount):
    r = est(turnover)
    assert r.status is EstimateStatus.estimated
    assert r.bracket.index == idx and r.amount_egp == D(amount)


@pytest.mark.parametrize("turnover,idx", [("0", 1), ("99.99", 1), ("100", 2), ("499.99", 2), ("500", 3),
                                          ("999.99", 3)])
def test_lower_inclusive_edges(turnover, idx):
    r = est(turnover, [table(boundary="lower_inclusive")])
    assert r.status is EstimateStatus.estimated and r.bracket.index == idx


def test_lower_inclusive_ceiling_is_outside():
    r = est("1000", [table(boundary="lower_inclusive")])
    assert r.status is EstimateStatus.not_eligible and r.reason is EstimateReason.above_ceiling


def test_marginal_method():
    t = table(method="marginal")
    # 100*1% + 400*2% + 100*4% = 1 + 8 + 4
    assert est("600", [t]).amount_egp == D("13.00")
    assert est("100", [t]).amount_egp == D("1.00")
    assert est("1000", [t]).amount_egp == D("29.00")


def test_rounding_half_up():
    t = table()
    assert compute_amount(D("0.5"), t, 0) == D("0.01")        # 0.005 → 0.01
    assert compute_amount(D("0.49"), t, 0) == D("0.00")       # 0.0049 → 0.00
    pounds = table(amount_rounding_egp="1")
    assert compute_amount(D("50"), pounds, 0) == D("1")       # 0.5 → 1
    assert compute_amount(D("149"), pounds, 1) == D("3")      # 2.98 → 3


def test_find_bracket_outside():
    t = table()
    assert find_bracket(D("-1"), t) is None and find_bracket(D("1000.01"), t) is None


# ---------------------------------------------------------------- ceiling, zero, negative, huge

def test_above_ceiling_gives_no_amount_but_cites():
    r = est("1000.01")
    assert r.status is EstimateStatus.not_eligible and r.reason is EstimateReason.above_ceiling
    assert r.amount_egp is None and r.bracket is None
    assert r.citation.url == "https://example.invalid/t"


def test_huge_value_is_above_ceiling():
    r = est("1" + "0" * 30)
    assert r.reason is EstimateReason.above_ceiling


def test_zero_is_estimated_as_zero():
    r = est("0")
    assert r.status is EstimateStatus.estimated and r.amount_egp == D("0.00")


def test_negative_rejected():
    with pytest.raises(TurnoverError):
        est("-1")
    with pytest.raises(TurnoverError):
        parse_turnover("-250000")


@pytest.mark.parametrize("raw,expected", [
    (250000, "250000"), (2500000.5, "2500000.5"), ("2,500,000", "2500000"), ("٢٥٠٠٠٠٠", "2500000"),
    ("٢٬٥٠٠٬٠٠٠٫٧٥", "2500000.75"), (" 1 000 ", "1000"), ("+12.5", "12.5"), ("1e5", "100000"), (0, "0"),
])
def test_parse_turnover_accepts(raw, expected):
    assert parse_turnover(raw) == D(expected)


@pytest.mark.parametrize("raw", ["abc", "مليون", "", "1.234", "1.2.3", None, True, [], {}, float("nan"),
                                 float("inf"), "NaN", "Infinity", "1" * 41, "-0.5", "−5", "12$"])
def test_parse_turnover_rejects(raw):
    with pytest.raises(TurnoverError) as exc:
        parse_turnover(raw)
    if isinstance(raw, str) and raw:
        assert raw not in str(exc.value)


def test_estimator_requires_decimal():
    with pytest.raises(TypeError):
        estimate_simplified_tax(250000, AS_OF, WORKSHOP, [table()], get_registry())


# ---------------------------------------------------------------- versions by date

def test_version_switching_by_date():
    v1 = table(version=1, effective_to="2025-12-31")
    v2 = table(version=2, effective_from="2026-01-01",
               brackets=[{"from_egp": "0", "to_egp": "100", "rate_percent": "0.5"},
                         {"from_egp": "100", "to_egp": "1000", "rate_percent": "1.5"}])
    draft = table(version=3, status="draft", effective_from="2026-01-01")
    a = est("200", [v1, v2, draft], as_of=date(2025, 6, 1))
    b = est("200", [v1, v2, draft], as_of=date(2026, 6, 1))
    assert (a.table_version, a.amount_egp) == (1, D("4.00"))
    assert (b.table_version, b.amount_egp) == (2, D("3.00"))
    assert b.citation.effective_date == date(2026, 1, 1)


def test_no_table_in_force():
    r = est("200", [table(effective_from="2027-01-01")])
    assert r.status is EstimateStatus.unavailable and r.reason is EstimateReason.no_table
    assert est("200", []).reason is EstimateReason.no_table


# ---------------------------------------------------------------- eligibility via the rules engine

def test_missing_activity_needs_info_without_revenue_fact():
    r = est("200", facts={})
    assert r.status is EstimateStatus.needs_info and r.missing_facts == ["activity_type"]
    assert r.amount_egp is None


def test_unknown_activity_needs_info():
    assert est("200", facts={"activity_type": "unknown"}).status is EstimateStatus.needs_info


def test_uncovered_activity_not_eligible():
    r = est("200", facts={"activity_type": "trade"})
    assert r.status is EstimateStatus.not_eligible and r.reason is EstimateReason.conditions_not_met


def test_caller_revenue_range_is_ignored():
    r = est("200", facts={"activity_type": "workshop", "annual_revenue_range": "above_simplified_ceiling"})
    assert r.status is EstimateStatus.estimated


def test_no_eligibility_rule_means_no_estimate():
    assert est("200", [table(eligibility_rule_ids=[])]).reason is EstimateReason.no_eligibility_rule
    assert est("200", [table(eligibility_rule_ids=["NOPE"])]).reason is EstimateReason.no_eligibility_rule


def test_expired_eligibility_rule_lists_alternatives():
    t = table(eligibility_rule_ids=["SAMPLE-DEADLINE-002"])
    facts = {"business_start_period": "2024", "registration_status": "unregistered", "has_pending_dispute": False}
    r = est("200", [t], facts=facts, as_of=date(2027, 8, 1))
    assert r.status is EstimateStatus.not_eligible and r.reason is EstimateReason.rule_expired
    assert r.evaluations[0].alternatives and r.amount_egp is None


# ---------------------------------------------------------------- determinism + reference table

def test_determinism():
    runs = {est("432.10").model_dump_json() for _ in range(5)}
    assert len(runs) == 1


def _reference():
    return json.loads((DATA / "estimator_reference.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", _reference(), ids=lambda c: f"{c['table_id']}:{c['turnover']}")
def test_reference_table(case):
    tables = [t for t in load_bracket_tables(DATA / "simplified_brackets.json")
              if t.id == case["table_id"] and t.version == case["table_version"]]
    assert tables, "reference case names a table that is not shipped"
    # Real tables are checked against the real rules in rules_data/; SAMPLE tables against the fixtures.
    registry = get_registry() if tables[0].is_sample else load_rules(DATA / "rules", include_samples=False,
                                                                     facts=get_facts())
    r = estimate_simplified_tax(parse_turnover(case["turnover"]), date.fromisoformat(case["as_of"]),
                                case["facts"], tables, registry)
    assert r.status.value == case["expected_status"]
    assert (r.bracket.index if r.bracket else None) == case["expected_bracket_index"]
    assert (str(r.amount_egp) if r.amount_egp is not None else None) == case["expected_amount"]


def test_every_real_table_has_ten_reviewed_cases():
    cases = _reference()
    for t in load_bracket_tables(DATA / "simplified_brackets.json"):
        if t.is_sample or t.status.value != "published":
            continue
        mine = [c for c in cases if c["table_id"] == t.id and c["table_version"] == t.version]
        assert len(mine) >= 10, f"{t.id} v{t.version} needs the reviewer's 10-case manual table"
        assert all(c.get("reviewed_by") for c in mine)


def test_shipped_sample_table_declares_method():
    t = next(t for t in load_bracket_tables(DATA / "simplified_brackets.json") if t.is_sample)
    assert t.is_sample and t.method in ("whole_turnover", "marginal") and t.eligibility_rule_ids


# ---------------------------------------------------------------- formatting

def test_formatting():
    assert fmt_egp(D("12500")) == "12,500" and fmt_egp(D("12500.5")) == "12,500.50"
    assert fmt_rate(D("2.50")) == "2.5%" and fmt_rate(D("1")) == "1%"
    r = est("200")
    assert bracket_label(r.bracket, "ar") == "من 100 إلى 500 جنيه"
    assert bracket_label(est("50").bracket, "en") == "up to EGP 100"


def test_result_has_no_turnover():
    r = est("432.17")
    assert "turnover" not in r.model_dump() or r.model_dump().get("turnover") is None
    assert "432.17" not in r.model_dump_json()


# ---------------------------------------------------------------- answer layer (privacy, LLM, session)

class FakeLLM(LLMProvider):
    name = "fake"

    def __init__(self, explanations=None, fail=False, understand_fn=None):
        self.explanations = list(explanations or [])
        self.fail = fail
        self.understand_fn = understand_fn
        self.prompts: list[str] = []

    def model_for(self, tier):
        return f"fake-{tier}"

    def _json(self, schema, system, user, model, max_tokens):
        self.prompts.append(system + "\n" + user)
        if schema is _Explanation:
            if self.fail:
                raise LLMUnavailable("down")
            out = self.explanations.pop(0) if self.explanations else "تقع في الشريحة الثانية بسعر 2%."
            return _Explanation(summary=out), 10, 5
        if schema is LLMUnderstanding:
            return self.understand_fn(user), 10, 5
        if schema is ComposedAnswer:
            return ComposedAnswer(summary="شرح."), 10, 5
        raise AssertionError(schema)

    def _text(self, *a):
        raise AssertionError("not used")


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


def deps(llm=None, tables=None):
    return Deps(llm=llm, embedder=None, index=None, registry=get_registry(), vocab=get_facts(),
                brackets=tables if tables is not None else load_bracket_tables(get_settings().brackets_path))


def run(db, d, turnover, **kw):
    return handle_estimate(db, EstimateIn(annual_turnover=turnover, **kw), d, as_of=AS_OF, now=NOW)


def _all_db_text(db) -> str:
    out = []
    for name in inspect(db.get_bind()).get_table_names():
        out += [repr(tuple(row)) for row in db.execute(text(f"SELECT * FROM {name}"))]
    return "\n".join(out)


def test_estimate_answer_contract(db):
    a = run(db, deps(FakeLLM()), "400000", facts=WORKSHOP)
    assert a.status == "answered" and a.intent == "estimate_tax" and not a.degraded_mode
    assert a.estimate.amount == 8000.0 and a.estimate.rate == "2%" and a.estimate.notice == ESTIMATE_NOTICE["ar"]
    assert a.estimate.bracket == "من 250,000 إلى 500,000 جنيه"
    assert a.estimate.citation["table_id"] == "SAMPLE-SIMPLIFIED-BRACKETS"
    assert "8,000" in a.summary and ESTIMATE_NOTICE["ar"] in a.summary and "تجريبي" in a.summary
    assert a.disclaimer == DISCLAIMER["ar"] and len(set(a.suggested_questions)) == 3
    assert a.citations[0].url == "https://example.invalid/sample-brackets"


def test_turnover_and_amount_never_reach_llm_db_or_logs(db, caplog):
    caplog.set_level(logging.DEBUG)
    llm = FakeLLM()
    a = run(db, deps(llm), "432109.87", facts=WORKSHOP)  # 2% → 8642.1974 → 8642.20
    assert a.estimate.amount == 8642.20
    prompts = "\n".join(llm.prompts)
    for leak in ("432109", "432,109", "8642", "8,642"):
        assert leak not in prompts
        assert leak not in _all_db_text(db)
        assert leak not in caplog.text
    s = db.get(ChatSession, a.session_id)
    assert "annual_revenue_range" not in s.facts and s.facts["activity_type"] == "workshop"
    ev = db.query(InsightEvent).one()
    assert ev.intent == "estimate_tax" and ev.gate == "estimate_estimated"
    assert "turnover" not in repr(EstimateIn(annual_turnover="432109.87"))  # hidden from reprs
    assert "432109" not in repr(EstimateIn(annual_turnover="432109.87"))


def test_llm_payload_has_no_amount():
    r = est("432.17")
    payload = json.dumps(explain_payload(r, "ar"), ensure_ascii=False)
    assert "432" not in payload and str(r.amount_egp) not in payload


def test_llm_number_violation_falls_back_to_template(db):
    llm = FakeLLM(explanations=["الضريبة 8000 جنيه.", "الضريبة حوالي 7999 جنيه."])
    a = run(db, deps(llm), "400000", facts=WORKSHOP)
    assert len(llm.prompts) == 2 and "8000 جنيه" not in a.summary
    assert a.summary.startswith("وفقًا لجدول شرائح النظام المبسط") and a.estimate.amount == 8000.0
    assert db.query(InsightEvent).one().validator_fallback is True


def test_llm_down_is_degraded_template(db):
    a = run(db, deps(FakeLLM(fail=True)), "400000", facts=WORKSHOP)
    assert a.degraded_mode and a.estimate is not None and "8,000" in a.summary


def test_needs_info_then_estimate_in_same_session(db):
    a = run(db, deps(), "400000")
    assert a.status == "clarify" and a.clarifying_question.fact == "activity_type" and a.estimate is None
    assert "unknown" in a.clarifying_question.values
    b = run(db, deps(), "400000", session_id=a.session_id, facts={"activity_type": "retail"})
    assert b.status == "answered" and b.estimate.amount == 8000.0 and b.degraded_mode
    c = run(db, deps(), "100000", session_id=a.session_id)  # the activity is remembered, the turnover is not
    assert c.estimate.amount == 1000.0


def test_above_ceiling_answer(db):
    a = run(db, deps(), "5000000", facts=WORKSHOP, lang="en")
    assert a.status == "answered" and a.estimate is None and a.language == "en"
    assert "1,000,000" in a.summary and a.citations


def test_unavailable_without_table(db):
    a = run(db, deps(tables=[]), "400000", facts=WORKSHOP)
    assert a.estimate is None and "غير متاحة" in a.summary


def test_rogue_facts_ignored(db):
    a = run(db, deps(), "400000", facts={"activity_type": "workshop", "national_id": "29001011234567",
                                         "annual_revenue_range": "above_simplified_ceiling"})
    assert a.estimate is not None
    assert "29001011234567" not in _all_db_text(db)


# ---------------------------------------------------------------- /api/ask routes the intent

def test_ask_estimate_intent_points_to_estimator(db):
    llm = FakeLLM(understand_fn=lambda u: LLMUnderstanding(
        intent="estimate_tax", topics=["sme_simplified"],
        facts=[{"fact": "activity_type", "value": "workshop"},
               {"fact": "annual_revenue_range", "value": "below_simplified_ceiling"}]))
    a = handle_ask(db, AskIn(text="عندي ورشة، هدفع كام ضريبة؟"), deps(llm), as_of=AS_OF, now=NOW)
    assert a.intent == "estimate_tax" and "خانة الحاسبة" in a.summary and a.offer_estimator


def test_ask_estimate_intent_skips_range_question(db):
    llm = FakeLLM(understand_fn=lambda u: LLMUnderstanding(intent="estimate_tax", topics=["sme_simplified"]))
    a = handle_ask(db, AskIn(text="هدفع كام ضريبة؟"), deps(llm), as_of=AS_OF, now=NOW)
    assert a.status == "answered" and a.offer_estimator and a.clarifying_question is None
    b = handle_ask(db, AskIn(text="هدفع كام ضريبة؟"), deps(llm, tables=[]), as_of=AS_OF, now=NOW)
    assert not b.offer_estimator and b.status == "clarify"  # no table → normal flow asks the range


def test_ask_tax_percentage_without_llm_or_topic_reaches_estimator(db):
    # Confirmed voice transcript, LLM down: used to end in "no match" and then a handoff.
    text = ("عاوز اعرف قانون الضرايب انا شركة منشأة ذات مسئولية محدودة في الفين خمسة وعشرين للتدريب وصناعة "
            "الالكترونيات مخصصين اكتر في التدريب عايز اعرف عليا كم في المية عليها ضرايب")
    a = handle_ask(db, AskIn(text=text, input_source="voice"), deps(None), as_of=AS_OF, now=NOW)
    assert a.status == "answered" and a.degraded_mode and a.offer_estimator and a.citations
    b = handle_ask(db, AskIn(text=text), deps(None, tables=[]), as_of=AS_OF, now=NOW)
    assert b.status == "clarify" and not b.offer_estimator  # no table → nothing to route to


def test_ask_estimate_for_other_regime_refused(db):
    llm = FakeLLM(understand_fn=lambda u: LLMUnderstanding(intent="estimate_tax", topics=["time_limited"]))
    a = handle_ask(db, AskIn(text="هدفع كام في التسوية؟"), deps(llm), as_of=AS_OF, now=NOW)
    assert "للنظام المبسط فقط" in a.summary and not a.offer_estimator


# ---------------------------------------------------------------- API

@pytest.fixture
def client(db, monkeypatch):
    from app.api import ask as ask_api

    monkeypatch.setattr(ask_api, "get_llm", lambda: None)
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_api_estimate(client, caplog):
    caplog.set_level(logging.DEBUG)
    r = client.post("/api/estimate", json={"annual_turnover": "٤٠٠٬٠٠٠", "facts": WORKSHOP})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["estimate"]["amount"] == 8000.0 and body["degraded_mode"] is True
    assert "400000" not in caplog.text and "٤٠٠٬٠٠٠" not in caplog.text


@pytest.mark.parametrize("value", ["987abc", "-987654", "9.876", None, [9876543]])
def test_api_invalid_turnover_not_echoed(client, value):
    r = client.post("/api/estimate", json={"annual_turnover": value})
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "invalid_turnover"
    assert "987" not in r.text


def test_api_malformed_body(client):
    assert client.post("/api/estimate", content=b"{not json", headers={"content-type": "application/json"}
                       ).status_code == 422
    assert client.post("/api/estimate", json={}).status_code == 422


def test_api_brackets(client):
    r = client.get("/api/estimate/brackets", params={"as_of": "2026-06-01"})
    body = r.json()
    assert body["available"] and body["is_sample"] and body["brackets"][0]["from_egp"] == "0"
    assert client.get("/api/estimate/brackets", params={"as_of": "2020-01-01"}).json() == {"available": False}
