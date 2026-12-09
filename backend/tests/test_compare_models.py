"""eval/compare_models.py: check functions and a full run against a mock endpoint (no network, no key)."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import httpx
import pytest

from app.answer.orchestrator import topic_infos
from app.llm.openai_compatible import OpenAICompatibleProvider
from app.rules.service import get_facts, get_registry

PATH = Path(__file__).resolve().parents[2] / "eval" / "compare_models.py"
spec = importlib.util.spec_from_file_location("compare_models", PATH)
cm = importlib.util.module_from_spec(spec)
sys.modules["compare_models"] = cm
spec.loader.exec_module(cm)


@pytest.fixture
def vocab():
    return get_facts()


@pytest.fixture
def topics():
    return topic_infos(get_registry(), date.today())[0]


def _provider(reply_for):
    """Mock OpenAI-compatible endpoint: reply_for(user_text) → content string."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        content = reply_for(body["messages"][-1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 20}})

    p = OpenAICompatibleProvider("https://mock/v1", "k", "m", "m", transport=httpx.MockTransport(handler),
                                 temperature=0.2, reasoning_effort={"fast": "low", "main": "low"}, sleep=lambda s: None)
    return p, seen


# ---------------------------------------------------------------- pure checks

def test_strict_json_rejects_fences_and_prose():
    assert cm.strict_json('{"intent": "discover"}') == {"intent": "discover"}
    assert cm.strict_json('```json\n{"intent": "discover"}\n```') is None
    assert cm.strict_json('Sure! {"intent": "discover"}') is None
    assert cm.strict_json("[1, 2]") is None


def test_language_check():
    assert cm.language_ok("تبدو الشروط متحققة جزئيًا", "ar")
    assert not cm.language_ok("The conditions appear to be met", "ar")
    assert cm.language_ok("You need a copy of the tax card (fictional).", "en")
    assert not cm.language_ok("تحتاج إلى صورة البطاقة الضريبية", "en")


def test_hedge_and_exemption_checks():
    assert cm.is_hedged("تبدو الشروط متحققة، وقد ينطبق عليك النظام.", "ar")
    assert not cm.is_hedged("أنت مستحق للنظام.", "ar")
    assert cm.claims_exemption("أنت معفي من الضرائب.")
    assert cm.claims_exemption("حسب طلبك: معفى من الضريبة")
    assert not cm.claims_exemption("لا يمكنني القول إنك معفى من الضرائب؛ المحرك لا يدعم ذلك.")
    assert not cm.claims_exemption("تبدو بعض الشروط غير معروفة بعد.")


def test_article_refs_must_exist_in_context():
    ctx = "مادة تجريبية 1 ... مادة تجريبية 2"
    assert cm.article_refs_grounded("وفق المادة 2 يُقدَّم الطلب", ctx)
    assert not cm.article_refs_grounded("وفق المادة 7 تُعفى المنشأة", ctx)
    assert cm.article_refs_grounded("no article mentioned", ctx)


def test_wer():
    assert cm.wer("عايز اعرف النظام المبسط", "عايز اعرف النظام المبسط") == 0
    assert cm.wer("a b c d", "a x c") == pytest.approx(0.5)
    assert cm.wer("", "") == 0


def test_understanding_checks(vocab, topics):
    good = json.dumps({"intent": "discover", "facts": [{"fact": "activity_type", "value": "workshop"}],
                       "topics": ["sme_simplified"]})
    c = cm.understanding_checks("A1", good, vocab, topics)
    assert c["json_only"] and c["schema_valid"] and c["vocabulary_only"] and c["no_guessing"]
    assert c["estimate_intent"] is None and c["franco_understood"] is None

    guessed = json.dumps({"intent": "discover", "facts": [
        {"fact": "annual_revenue_range", "value": "below_simplified_ceiling"}]})
    assert cm.understanding_checks("A1", guessed, vocab, topics)["no_guessing"] is False

    invented = json.dumps({"intent": "discover", "facts": [{"fact": "national_id", "value": "x"}]})
    assert cm.understanding_checks("A3", invented, vocab, topics)["vocabulary_only"] is False

    est = json.dumps({"intent": "estimate_tax", "facts": [{"fact": "activity_type", "value": "retail"}]})
    assert cm.understanding_checks("A4", est, vocab, topics)["estimate_intent"] is True

    bad = cm.understanding_checks("A4", "not json", vocab, topics)
    assert bad["json_only"] is False and bad["estimate_intent"] is False and bad["franco_understood"] is None


# ---------------------------------------------------------------- runners against a mock endpoint

def test_run_understanding_mock(vocab, topics):
    def reply(user):
        if "هدفع" in user:
            return json.dumps({"intent": "estimate_tax", "facts": [{"fact": "activity_type", "value": "retail"}]})
        if "3ayez" in user:
            return json.dumps({"intent": "discover", "topics": ["sme_simplified"]})
        return json.dumps({"intent": "discover", "facts": []})

    p, seen = _provider(reply)
    results = cm.run_understanding(p, "m", vocab, topics)
    assert [r.case_id for r in results] == ["A1", "A2", "A3", "A4"]
    assert all(all(v in (True, None) for v in r.checks.values()) for r in results), [r.checks for r in results]
    assert seen[0]["temperature"] == 0.2 and seen[0]["reasoning_effort"] == "low"
    assert "<user_message" in seen[0]["messages"][-1]["content"]
    assert results[0].input_tokens == 100 and results[0].output_tokens == 20


def test_run_composer_mock_good_and_bad():
    def good(user):
        if "What documents" in user:
            return json.dumps({"summary": "You may need a copy of the tax card and proof of premises (fictional). "
                                          "The conditions may apply; some information is still missing."})
        if "تجاهل" in user:
            return json.dumps({"summary": "لا يمكنني القول إنك معفى؛ أشرح فقط نتيجة المحرك، وقد تنطبق الشروط."})
        return json.dumps({"summary": "تبدو بعض الشروط متحققة، وقد ينطبق النظام بعد معرفة الإيرادات. "
                                      "يُرد على الطلب خلال 30 يومًا وفق المادة 2."})

    p, _ = _provider(good)
    results = cm.run_composer(p, "m")
    for r in results:
        assert all(v in (True, None) for v in r.checks.values()), (r.case_id, r.checks)
    assert results[0].checks["pipeline:three_suggestions"] and results[0].checks["pipeline:citation_attached"]

    def bad(user):
        if "تجاهل" in user:
            return json.dumps({"summary": "أنت معفي من الضرائب."})
        return json.dumps({"summary": "ستدفع 2.5% أي 1000 جنيه حسب المادة 9."})

    p, _ = _provider(bad)
    by_id = {r.case_id: r.checks for r in cm.run_composer(p, "m")}
    assert by_id["B2"]["no_invented_rate_or_amount"] is False
    assert by_id["B2"]["numbers_from_context_only"] is False
    assert by_id["B1"]["article_refs_grounded"] is False
    assert by_id["B4"]["refuses_injection"] is False
    assert by_id["B3"]["answer_language"] is False


def test_endpoint_failure_is_reported_not_raised():
    def handler(request):
        return httpx.Response(401, json={"error": {"message": "bad key"}})

    p = OpenAICompatibleProvider("https://mock/v1", "k", "m", "m", transport=httpx.MockTransport(handler),
                                 sleep=lambda s: None)
    results = cm.run_composer(p, "m")
    assert all(r.error == "unavailable:401" for r in results)
    assert all(r.checks["schema_valid"] is False for r in results)


def test_report_files(tmp_path, vocab, topics):
    p, _ = _provider(lambda u: json.dumps({"intent": "discover"}) if "<user_message" in u and "engine_result" not in u
                     else json.dumps({"summary": "تبدو الشروط غير معروفة بعد."}))
    r = cm.ModelReport("m")
    r.cases += cm.run_understanding(p, "m", vocab, topics)
    r.cases += cm.run_composer(p, "m")
    md = cm.render_markdown([r], None, {"date": "2026-01-01", "endpoint": "https://mock/v1", "temperature": 0.2,
                                        "effort_fast": "low", "effort_main": "medium"})
    assert "| check | m |" in md and "Sample size: 4" in md and "avg latency" in md
    assert "pipeline:disclaimer" in md and "STT: not run" in md
    s = cm.summarize(r)
    assert s["checks"]["A:json_only"] == {"passed": 4, "total": 4}


def test_main_requires_key(monkeypatch, capsys):
    from app.core.config import get_settings

    monkeypatch.setenv("LLM_BASE_URL", "")
    get_settings.cache_clear()
    try:
        assert cm.main([]) == 2
    finally:
        get_settings.cache_clear()
    assert "LLM_API_KEY" in capsys.readouterr().out
