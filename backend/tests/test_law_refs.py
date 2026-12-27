"""Questions that name a law by number: parsing, the real catalogue, and the answers (LLM off and on)."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.answer.laws import match_law
from app.answer.orchestrator import AskIn, Deps, handle_ask
from app.core.db import Base
from app.knowledge.manifest import cached_sources
from app.rules.brackets import load_bracket_tables
from app.rules.facts import load_facts
from app.rules.loader import load_rules
from app.understanding.law_refs import LawRef, digits_for_words, find_law_refs
from app.understanding.understand import LLMUnderstanding
from tests.test_conversation import FakeLLM
from tests.test_real_rules import CORPUS, DATA

AS_OF = date(2026, 12, 11)
NOW = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


@pytest.fixture(scope="module")
def real():
    facts = load_facts(DATA / "facts.json")
    registry = load_rules(DATA / "rules", include_samples=False, facts=facts)
    tables = [t for t in load_bracket_tables(DATA / "simplified_brackets.json") if not t.id.startswith("SAMPLE-")]
    return dict(registry=registry, vocab=facts, brackets=tables, sources=cached_sources(CORPUS / "sources.json"))


def ask(db, real, text, llm=None, **kw):
    return handle_ask(db, AskIn(text=text, **kw), Deps(llm=llm, embedder=None, index=None, **real), AS_OF, NOW)


@pytest.mark.parametrize("text,refs", [
    ("قانون 264 لسنة 2025", [LawRef("law", 264, 2025)]),
    ("القانون رقم ٢٦٤ لسنة ٢٠٢٥؟", [LawRef("law", 264, 2025)]),
    ("قانون ميتين أربعة وستين لسنة الفين خمسة وعشرين", [LawRef("law", 264, 2025)]),
    ("قانون ستة لسنة ألفين وخمسة وعشرين", [LawRef("law", 6, 2025)]),
    ("قانون 6/2025", [LawRef("law", 6, 2025)]),
    ("قانون 91 سنة 2005", [LawRef("law", 91, 2005)]),
    ("Law No. 6 of 2025", [LawRef("law", 6, 2025)]),
    ("kanoon 6 lesanet 2025", [LawRef("law", 6, 2025)]),
    ("قرار وزير المالية رقم 420 لسنة 2025", [LawRef("decree", 420, 2025)]),
    ("قانون 151", [LawRef("law", 151)]),
    ("قانون رقم 151 لسنة 2026 بتعديل قانون الضريبة الصادر بالقانون رقم 91 لسنة 2005",
     [LawRef("law", 151, 2026), LawRef("law", 91, 2005)]),
    # Not references
    ("ايه قانون الضرايب الجديد؟", []),
    ("فتحت النشاط في 2025", []),
    ("القانون بيقول 20 مليون جنيه", []),
    ("قانون 20 مليون", []),
    ("شركة منشأة في الفين خمسة وعشرين", []),
])
def test_find_law_refs(text, refs):
    assert find_law_refs(text) == refs


def test_spelled_numbers():
    assert digits_for_words("ميه واحد وخمسين") == "151"
    assert digits_for_words("خمسه لسنه الفين وعشرين") == "5 لسنه 2020"
    assert digits_for_words("ربعميه وعشرين") == "420"
    assert digits_for_words("عندي ورشه") == "عندي ورشه"


def test_every_real_rule_is_reachable_by_its_law_number(real):
    for r in real["registry"].rules:
        ref = find_law_refs(r.source.title)[0]
        m = match_law(ref, real["sources"], real["registry"].rules)
        assert m.source is not None and r in m.rules, r.id


@pytest.mark.parametrize("text", ["قانون 264 لسنة 2025", "ايه هو القانون رقم 264 لسنة 2025؟", "قانون 264/2025",
                                  "قانون ميتين أربعة وستين لسنة الفين خمسة وعشرين"])
def test_unknown_law_is_named_as_missing_never_replaced(db, real, text):
    a = ask(db, real, text)
    assert a.status == "clarify" and "264" in a.summary and "غير موجود" in a.summary
    assert not a.rule_ids and not a.citations and len(a.suggested_questions) == 3
    assert "قانون رقم 6 لسنة 2025" in a.clarifying_question.options


def test_model_cannot_route_an_unknown_law(db, real):
    for intent in ("discover", "out_of_scope", "conditions"):
        llm = FakeLLM(understand_fn=lambda u: LLMUnderstanding(intent=intent, topics=["sme_simplified"]))
        a = ask(db, real, "قانون 264 لسنة 2025", llm)
        assert a.status == "clarify" and "غير موجود" in a.summary and not a.rule_ids


def test_unknown_law_next_to_a_covered_topic_answers_the_topic_with_a_notice(db, real):
    a = ask(db, real, "شروط النظام المبسط طبقا لقانون 264 لسنة 2025")
    assert a.rule_ids == ["LAW6-2025-SIMPLIFIED"] and a.summary.startswith("عذرًا، «قانون رقم 264 لسنة 2025»")


def test_known_law_overview_lists_its_rules_with_citations(db, real):
    for text in ("قانون 151 لسنة 2026", "قانون 151"):
        a = ask(db, real, text)
        assert a.status == "answered" and len(a.rule_ids) == 5
        assert all(i.startswith("LAW151-2026-") for i in a.rule_ids)
        assert all(c.article and c.url.startswith("https://eta.gov.eg/") and c.effective_date for c in a.citations)
        assert len(a.suggested_questions) == 3 and a.disclaimer


def test_expired_law_overview_warns_and_offers_alternatives(db, real):
    a = ask(db, real, "قانون رقم 5 لسنة 2025 بيقول ايه")
    assert a.status == "answered" and "2025-08-12" in a.summary and "البدائل" in a.summary and a.alternatives


def test_law_plus_specific_question_uses_the_engine_on_that_law(db, real):
    a = ask(db, real, "عندي ورشة، هل ينطبق عليا قانون 6 لسنة 2025؟")
    assert a.status == "clarify" and a.rule_ids[0] == "LAW6-2025-SIMPLIFIED"


def test_text_held_without_own_rules_and_law_known_only_from_amendments(db, real):
    a = ask(db, real, "قرار وزير المالية رقم 420 لسنة 2025")
    assert a.status == "answered" and a.citations and a.rule_ids == ["LAW6-2025-SIMPLIFIED-BOOKS"]
    b = ask(db, real, "قانون 67 لسنة 2016")
    assert "نفسه غير متاح" in b.summary and all(i.startswith("LAW149-") for i in b.rule_ids)


def test_calculation_under_a_named_law_stays_out_of_scope(db, real):
    a = ask(db, real, "احسبلي ضريبة القيمة المضافة طبقا لقانون 67 لسنة 2016")
    assert a.status == "out_of_scope"
