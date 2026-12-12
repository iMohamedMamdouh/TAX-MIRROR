"""The real rules and brackets drafted from the official texts (backend/rules_data, non-SAMPLE).

Other pipeline tests run on the SAMPLE fixtures (see conftest.py); these load the shipped files directly.
"""

from __future__ import annotations

import shutil
import unicodedata
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.knowledge.extract import extract_source
from app.knowledge.manifest import load_manifest
from app.knowledge.spans import _fold
from app.rules.brackets import load_bracket_tables, select_table
from app.rules.estimator import EstimateStatus, estimate_simplified_tax
from app.rules.evaluator import OverallStatus, evaluate
from app.rules.facts import load_facts
from app.rules.loader import load_rules

BACKEND = Path(__file__).resolve().parents[1]
DATA = BACKEND / "rules_data"
CORPUS = BACKEND / "corpus"
TODAY = date(2026, 12, 11)

REAL_IDS = {"LAW6-2025-SIMPLIFIED", "LAW5-2025-REGISTRATION", "LAW5-2025-RETURNS", "LAW5-2025-DISPUTES",
            "LAW152-2026-DISPUTE-END", "LAW150-2026-TEMP-CARD",
            "LAW5-2025-PROPERTY-SECURITIES", "LAW6-2025-FEES-STAMP-EXEMPTION", "LAW6-2025-CAPGAINS-DIVIDENDS",
            "LAW6-2025-NO-WITHHOLDING", "LAW6-2025-RETURNS-EXAM", "LAW6-2025-SIMPLIFIED-BOOKS",
            "LAW7-2025-LATE-CHARGE-CAP", "LAW7-2025-RECONCILIATION", "LAW7-2025-WITHHOLDING-RECONCILIATION",
            "LAW151-2026-PAST-PERIODS-SME", "LAW151-2026-REAL-ESTATE-DISPOSAL", "LAW151-2026-BAD-DEBTS",
            "LAW151-2026-LISTED-CAPGAINS-WAIVER", "LAW151-2026-IPO-INCENTIVE", "LAW149-2026-MACHINERY-VAT",
            "LAW149-2026-VAT-REFUND-SIMPLIFIED", "LAW153-2026-LISTED-SECURITIES-STAMP", "LAW148-2026-RESOURCE-FEE"}
LAW6_BENEFITS = ["LAW6-2025-FEES-STAMP-EXEMPTION", "LAW6-2025-CAPGAINS-DIVIDENDS", "LAW6-2025-NO-WITHHOLDING",
                 "LAW6-2025-RETURNS-EXAM", "LAW6-2025-SIMPLIFIED-BOOKS"]


@pytest.fixture(scope="module")
def rules():
    return load_rules(DATA / "rules", include_samples=False, facts=load_facts(DATA / "facts.json")).rules


def one(rules, rule_id, facts, as_of=TODAY):
    res = evaluate(rules, facts, as_of, rule_ids=[rule_id]).results
    assert len(res) == 1, rule_id
    return res[0]


def test_real_rules_load_and_cite_official_sources(rules):
    assert {r.id for r in rules} == REAL_IDS
    for r in rules:
        assert not r.is_sample and r.status.value == "published"
        assert r.source.url.startswith("https://eta.gov.eg/") and r.source.article and r.effective_from
        assert r.source_spans, f"{r.id} needs quotes from the official text"
        assert "SAMPLE" not in r.title_ar + r.title_en and "تجريبي" not in r.title_ar
        assert r.reviewed_by is None and r.changelog, "drafted rules stay marked as not yet reviewed"


def test_simplified_regime(rules):
    ok = one(rules, "LAW6-2025-SIMPLIFIED", {"annual_revenue_range": "below_simplified_ceiling", "activity_type": "retail"})
    assert ok.status is OverallStatus.likely_applies and not ok.deadline.expired
    assert ok.citation.effective_date == date(2025, 3, 1)
    above = one(rules, "LAW6-2025-SIMPLIFIED", {"annual_revenue_range": "above_simplified_ceiling", "activity_type": "retail"})
    assert above.status is OverallStatus.not_supported
    # Article 4(1): professional consultancy with >= 90% of turnover from one or two clients.
    prof = {"annual_revenue_range": "below_simplified_ceiling", "activity_type": "professional"}
    assert one(rules, "LAW6-2025-SIMPLIFIED", prof).status is OverallStatus.needs_info
    assert one(rules, "LAW6-2025-SIMPLIFIED", {**prof, "consulting_client_concentration": True}).status \
        is OverallStatus.not_supported
    assert one(rules, "LAW6-2025-SIMPLIFIED", {**prof, "consulting_client_concentration": False}).status \
        is OverallStatus.likely_applies
    # Not in force before 1 March 2025.
    assert evaluate(rules, prof, date(2025, 2, 28), rule_ids=["LAW6-2025-SIMPLIFIED"]).results == []


def test_law5_windows_expired_with_alternatives(rules):
    reg = one(rules, "LAW5-2025-REGISTRATION", {"registration_status": "unregistered"})
    assert reg.expired and reg.deadline.date == date(2025, 8, 12)  # extended by Decree 167 of 2025
    assert [a.rule_id for a in reg.alternatives] == ["LAW6-2025-SIMPLIFIED"]
    disp = one(rules, "LAW5-2025-DISPUTES", {"has_pending_dispute": True})
    assert disp.expired and [a.rule_id for a in disp.alternatives] == ["LAW152-2026-DISPUTE-END"]
    # Before the extended deadline the window was open, with a countdown.
    open_ = one(rules, "LAW5-2025-REGISTRATION", {"registration_status": "unregistered"}, as_of=date(2025, 8, 1))
    assert not open_.expired and open_.deadline.days_left == 11
    returns = one(rules, "LAW5-2025-RETURNS", {"registration_status": "registered"})
    assert returns.expired and returns.alternatives == []


def test_property_and_securities_article_7(rules):
    facts = {"property_or_securities_disposal": True, "has_other_taxable_activity": False}
    ev = one(rules, "LAW5-2025-PROPERTY-SECURITIES", facts)
    assert ev.status is OverallStatus.likely_applies and ev.expired and ev.deadline.date == date(2025, 8, 12)
    assert [a.rule_id for a in ev.alternatives] == ["LAW152-2026-DISPUTE-END"]
    other = one(rules, "LAW5-2025-PROPERTY-SECURITIES", {**facts, "has_other_taxable_activity": True})
    assert other.status is OverallStatus.not_supported
    assert one(rules, "LAW5-2025-PROPERTY-SECURITIES", {"property_or_securities_disposal": True}).status \
        is OverallStatus.needs_info
    before = one(rules, "LAW5-2025-PROPERTY-SECURITIES", facts, as_of=date(2025, 8, 12))
    assert not before.expired and before.deadline.days_left == 0


@pytest.mark.parametrize("rule_id", LAW6_BENEFITS)
def test_simplified_regime_benefits_follow_law6_eligibility(rules, rule_id):
    ok = {"annual_revenue_range": "below_simplified_ceiling", "activity_type": "retail"}
    ev = one(rules, rule_id, ok)
    assert ev.status is OverallStatus.likely_applies and ev.citation.effective_date == date(2025, 3, 1)
    assert ev.citation.url.endswith("law_no.6.of_.2025.pdf") and ev.deadline.date is None
    assert one(rules, rule_id, {**ok, "annual_revenue_range": "above_simplified_ceiling"}).status \
        is OverallStatus.not_supported
    assert one(rules, rule_id, {**ok, "activity_type": "professional", "consulting_client_concentration": True}).status \
        is OverallStatus.not_supported


def test_law7_late_charge_cap_and_settlements(rules):
    cap = one(rules, "LAW7-2025-LATE-CHARGE-CAP", {"has_overdue_tax": True})
    assert cap.status is OverallStatus.likely_applies and cap.citation.effective_date == date(2025, 2, 13)
    assert one(rules, "LAW7-2025-LATE-CHARGE-CAP", {}).status is OverallStatus.needs_info
    rec = {"tax_offense_type": "no_tax_dues"}
    assert one(rules, "LAW7-2025-RECONCILIATION", rec).status is OverallStatus.likely_applies
    assert one(rules, "LAW7-2025-WITHHOLDING-RECONCILIATION", rec).status is OverallStatus.not_supported
    wh = {"tax_offense_type": "withholding_art135"}
    assert one(rules, "LAW7-2025-WITHHOLDING-RECONCILIATION", wh).status is OverallStatus.likely_applies
    assert one(rules, "LAW7-2025-RECONCILIATION", wh).status is OverallStatus.not_supported
    assert evaluate(rules, wh, date(2025, 2, 12), rule_ids=["LAW7-2025-RECONCILIATION"]).results == []


def test_law151_past_periods_for_small_businesses(rules):
    rid = "LAW151-2026-PAST-PERIODS-SME"
    small = {"turnover_2023_2025_range": "up_to_10m", "has_nonfinal_tax_2023_2025": True}
    res = one(rules, rid, small)
    assert res.status is OverallStatus.likely_applies and res.citation.effective_date == date(2026, 7, 29)
    assert one(rules, rid, {**small, "turnover_2023_2025_range": "above_10m"}).status is OverallStatus.not_supported
    assert one(rules, rid, {"turnover_2023_2025_range": "up_to_10m"}).status is OverallStatus.needs_info
    # Not in force before the day after publication (28 July 2026).
    assert evaluate(rules, small, date(2026, 7, 28), rule_ids=[rid]).results == []


def test_corrected_texts_follow_the_official_erratum(rules):
    by_id = {r.id: r for r in rules}
    # The erratum of 8 Aug 2026 moved the start of the periods to 2023 and renumbered the real-estate article to 42.
    assert "2023" in by_id["LAW151-2026-PAST-PERIODS-SME"].summary_ar
    assert "2022" not in by_id["LAW151-2026-PAST-PERIODS-SME"].summary_ar
    assert "42" in by_id["LAW151-2026-REAL-ESTATE-DISPOSAL"].source.article
    for rid in ("LAW151-2026-PAST-PERIODS-SME", "LAW151-2026-REAL-ESTATE-DISPOSAL", "LAW149-2026-MACHINERY-VAT"):
        assert "CORR-149-150-151-2026" in by_id[rid].amended_by


def test_vat_refund_follows_law6_eligibility(rules):
    rid = "LAW149-2026-VAT-REFUND-SIMPLIFIED"
    ok = {"annual_revenue_range": "below_simplified_ceiling", "activity_type": "manufacturing", "has_vat_credit_balance": True}
    assert one(rules, rid, ok).status is OverallStatus.likely_applies
    assert one(rules, rid, {**ok, "annual_revenue_range": "above_simplified_ceiling"}).status is OverallStatus.not_supported


@pytest.mark.parametrize("rule_id,facts", [
    ("LAW151-2026-REAL-ESTATE-DISPOSAL", {"real_estate_sale": True}),
    ("LAW151-2026-BAD-DEBTS", {"has_bad_debts": True}),
    ("LAW151-2026-LISTED-CAPGAINS-WAIVER", {"listed_shares_capgains_unpaid": True}),
    ("LAW149-2026-MACHINERY-VAT", {"buying_production_machinery": True}),
    ("LAW153-2026-LISTED-SECURITIES-STAMP", {"trades_listed_securities": True}),
    ("LAW148-2026-RESOURCE-FEE", {"resource_fee_case": "cement_production"}),
])
def test_2026_package_rules(rules, rule_id, facts):
    assert one(rules, rule_id, facts).status is OverallStatus.likely_applies
    negative = {k: (False if v is True else "none") for k, v in facts.items()}
    assert one(rules, rule_id, negative).status is OverallStatus.not_supported


def test_ipo_incentive_thresholds_need_review(rules):
    # The value and float thresholds are not collected as facts: they stay with a reviewer.
    assert one(rules, "LAW151-2026-IPO-INCENTIVE", {"planning_ipo": True}).status is OverallStatus.needs_review


def test_dispute_termination_until_end_of_2026(rules):
    ev = one(rules, "LAW152-2026-DISPUTE-END", {"has_pending_dispute": True})
    assert ev.status is OverallStatus.likely_applies and ev.deadline.days_left == 20 and not ev.deadline.expired
    later = evaluate(rules, {"has_pending_dispute": True}, date(2027, 1, 5), rule_ids=["LAW5-2025-DISPUTES"]).results[0]
    assert later.alternatives == []  # the renewal ended too; no alternative is offered


def test_temporary_tax_card(rules):
    yes = one(rules, "LAW150-2026-TEMP-CARD", {"registration_status": "unregistered", "licensing_in_progress": True})
    assert yes.status is OverallStatus.likely_applies
    no = one(rules, "LAW150-2026-TEMP-CARD", {"registration_status": "unregistered", "licensing_in_progress": False})
    assert no.status is OverallStatus.not_supported
    assert evaluate(rules, {}, date(2026, 7, 28), rule_ids=["LAW150-2026-TEMP-CARD"]).results == []


@pytest.mark.parametrize("turnover,rate,amount", [
    ("499999.99", "0.4", "2000.00"), ("500000", "0.5", "2500.00"), ("2000000", "0.75", "15000.00"),
    ("3000000", "1", "30000.00"), ("10000000", "1.5", "150000.00"), ("20000000", "1.5", "300000.00"),
])
def test_law6_brackets(rules, turnover, rate, amount):
    from app.rules.loader import RuleRegistry

    tables = [t for t in load_bracket_tables(DATA / "simplified_brackets.json", include_samples=False)]
    assert select_table(tables, TODAY).id == "SIMPLIFIED-BRACKETS-LAW6-2025"
    r = estimate_simplified_tax(Decimal(turnover), TODAY, {"activity_type": "retail"}, tables, RuleRegistry(rules=rules))
    assert r.status is EstimateStatus.estimated
    assert r.bracket.rate_percent == Decimal(rate) and str(r.amount_egp) == amount


def test_law6_ceiling_is_inclusive(rules):
    from app.rules.loader import RuleRegistry

    tables = load_bracket_tables(DATA / "simplified_brackets.json", include_samples=False)
    r = estimate_simplified_tax(Decimal("20000000.01"), TODAY, {"activity_type": "retail"}, tables,
                                RuleRegistry(rules=rules))
    assert r.status is EstimateStatus.not_eligible and r.amount_egp is None


def test_real_table_beats_sample_on_the_same_date():
    tables = load_bracket_tables(DATA / "simplified_brackets.json", include_samples=True)
    assert any(t.is_sample for t in tables)
    assert select_table(tables, TODAY).id == "SIMPLIFIED-BRACKETS-LAW6-2025"


@pytest.mark.skipif(shutil.which("pdftotext") is None, reason="pdftotext not installed")
def test_every_quote_is_in_the_official_text(rules):
    manifest = {s.id: s for s in load_manifest(CORPUS / "sources.json").sources}
    texts: dict[str, str] = {}
    for r in rules:
        for span in r.source_spans:
            s = manifest[span.source_id]
            if not (CORPUS / s.file).exists():
                pytest.skip(f"{s.file} not in this checkout")
            if s.id not in texts:
                pages = extract_source(CORPUS, s.id, s.file, s.text_layer)
                texts[s.id] = _fold(" ".join(unicodedata.normalize("NFKC", p.text) for p in pages))
            assert _fold(span.quote_ar) in texts[s.id], f"{r.id}: quote not found in {s.id}: {span.quote_ar}"
