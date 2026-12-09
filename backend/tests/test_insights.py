"""Phase 9: dashboard ("ambiguity radar") and operations/cost panel — privacy rules first."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.answer import models as answer_models  # noqa: F401
from app.answer.models import InsightEvent
from app.answer.orchestrator import AskIn, Deps, handle_ask
from app.api import ask as ask_api
from app.api import insights as insights_api
from app.api import staff as staff_api
from app.core.db import Base, get_db
from app.insights import clustering
from app.insights.clustering import _Paraphrase, cluster, paraphrase, shared_keywords
from app.insights.models import QuestionSample, mask_sample
from app.insights.seed import clear_synthetic, seed
from app.insights.service import build_dashboard, build_ops, p95, parse_prices, purge_old_samples
from app.knowledge.embeddings import HashingEmbedder
from app.llm.base import LLMProvider, LLMUnavailable
from app.llm.usage import UsageRecord, collect_usage, current_usage, get_recorder, summarize_usage
from app.main import app
from app.rules.service import get_facts, get_registry
from app.staff import auth
from app.staff.models import StaffUser
from app.understanding.understand import LLMUnderstanding

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
PASSWORD = "correct-horse-battery"
TITLES = {"sme_simplified": "النظام المبسط", "time_limited": "التسوية"}


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _clear_label_cache():
    clustering._label_cache.clear()


class LabelLLM(LLMProvider):
    name = "fake"

    def __init__(self, label="سؤال عام", fail=False, understand=None):
        self.label, self.fail, self.understand = label, fail, understand
        self.prompts: list[str] = []

    def model_for(self, tier):
        return f"fake-{tier}"

    def _json(self, schema, system, user, model, max_tokens):
        self.prompts.append(user)
        if self.fail:
            raise LLMUnavailable("down")
        if schema is _Paraphrase:
            return _Paraphrase(question=self.label), 30, 8
        if schema is LLMUnderstanding:
            return self.understand(user), 100, 20
        raise LLMUnavailable("not scripted")

    def _text(self, *a):
        raise AssertionError


def add_samples(db, texts, gate="answered", topics=("sme_simplified",), intent="conditions", synthetic=False,
                when=NOW - timedelta(days=1)):
    for t in texts:
        db.add(QuestionSample(text_masked=mask_sample(t), language="ar", intent=intent, gate=gate,
                              topics=list(topics), synthetic=synthetic, created_at=when))
    db.commit()


def add_events(db, n, **kw):
    base = dict(intent="conditions", language="ar", input_language="ar", status="answered", gate="answered",
                topics=[], rule_ids=[], redacted_types=[], understanding_source="llm", latency_ms=1000,
                input_mode="text", created_at=NOW - timedelta(days=1))
    base.update(kw)
    for _ in range(n):
        db.add(InsightEvent(**base))
    db.commit()


def dash(db, llm=None, **kw):
    return build_dashboard(db, NOW, kw.pop("days", 30), kw.pop("include_synthetic", True), HashingEmbedder(), llm,
                           get_registry(), TITLES, **kw)


SAME = ["عندي ورشة صغيرة ينفع أدخل النظام المبسط؟"] * 2 + [
    "ورشة صغيرة ينفع تدخل النظام المبسط؟", "هل ورشة صغيرة ينفع تدخل النظام المبسط؟",
    "عندي ورشة صغيرة ينفع ادخل النظام المبسط", "ينفع ورشتي الصغيرة تدخل النظام المبسط؟"]


# ---------------------------------------------------------------- what gets stored

def test_mask_sample_removes_digits_and_caps_length():
    assert mask_sample("دخلي ٢٤٠٬٠٠٠ جنيه و 15 عامل") == "دخلي # جنيه و # عامل"
    assert len(mask_sample("س" * 1000)) == 300


def test_ask_stores_usage_conditions_and_masked_sample(db):
    def und(user):
        return LLMUnderstanding(intent="conditions", topics=["sme_simplified"],
                                facts=[{"fact": "activity_type", "value": "workshop"},
                                       {"fact": "annual_revenue_range", "value": "below_simplified_ceiling"}])

    llm = LabelLLM(understand=und)
    deps = Deps(llm=llm, embedder=None, index=None, registry=get_registry(), vocab=get_facts())
    a = handle_ask(db, AskIn(text="عندي ورشة فيها 3 عمال ورقمي 01012345678، النظام المبسط؟"), deps,
                   as_of=NOW.date(), now=NOW)
    assert a.status == "answered"
    ev = db.scalars(select(InsightEvent)).one()
    assert ev.llm_usage["fake-fast"][0] == 1 and ev.llm_usage["fake-fast"][1] == 100
    assert ["SAMPLE-SME-001", "C1", "met"] in ev.condition_results
    sample = db.scalars(select(QuestionSample)).one()
    assert sample.event_id == ev.id and sample.gate == "answered"
    assert "01012345678" not in sample.text_masked and "3" not in sample.text_masked
    assert "#" in sample.text_masked or "مخفي" in sample.text_masked


def test_button_answers_and_estimator_store_no_sample(db):
    deps = Deps(llm=None, embedder=None, index=None, registry=get_registry(), vocab=get_facts())
    first = handle_ask(db, AskIn(text="عندي ورشة، ينفع النظام المبسط؟"), deps, as_of=NOW.date(), now=NOW)
    handle_ask(db, AskIn(session_id=first.session_id, answer={"fact": "annual_revenue_range", "value": "unknown"}),
               deps, as_of=NOW.date(), now=NOW)
    assert db.scalar(select(func.count()).select_from(QuestionSample)) == 1  # the typed question only


def test_usage_is_collected_per_request_only():
    rec = UsageRecord("p", "m", "json", "x", 10, 2, 5, True, None)
    get_recorder().record(rec)
    assert current_usage() == []
    with collect_usage() as bucket:
        get_recorder().record(rec)
        get_recorder().record(UsageRecord("p", "m", "json", "x", 1, 1, 5, False, "unavailable"))
        assert summarize_usage(current_usage()) == {"m": [2, 11, 3, 1]}
    assert len(bucket) == 2 and current_usage() == []


# ---------------------------------------------------------------- grouping + labels

def test_cluster_is_deterministic_and_groups_similar_questions():
    texts = SAME + ["إيه الأوراق المطلوبة للتسجيل؟"] * 5
    v = HashingEmbedder().embed(texts)
    a, b = cluster(v, 0.45), cluster(v, 0.45)
    assert [c.members for c in a] == [c.members for c in b]
    assert sorted(len(c.members) for c in a) == [5, 6]


def test_groups_below_minimum_are_hidden(db):
    add_samples(db, SAME[:4])
    assert dash(db).top_questions == []
    add_samples(db, SAME[4:5])
    groups = dash(db).top_questions
    assert len(groups) == 1 and groups[0].count == 5


def test_labels_never_show_member_text(db):
    add_samples(db, SAME)
    g = dash(db).top_questions[0]
    assert g.label_source == "topic" and g.label.startswith("الشروط: النظام المبسط")
    assert all(mask_sample(t) != g.label for t in SAME)
    # an LLM that just copies a member, or adds a number or PII, is rejected
    for bad in (SAME[0], "هل أستحق النظام المبسط لو عندي 3 عمال؟", "هل يستحق أحمد 29001011234567 ذلك؟"):
        clustering._label_cache.clear()
        assert dash(db, LabelLLM(label=bad)).top_questions[0].label_source != "llm"
    clustering._label_cache.clear()
    g = dash(db, LabelLLM(label="هل يمكن لورشة صغيرة الانضمام إلى النظام المبسط؟")).top_questions[0]
    assert g.label_source == "llm" and g.label == "هل يمكن لورشة صغيرة الانضمام إلى النظام المبسط؟"


def test_paraphrase_prompt_wraps_data_and_survives_outage():
    assert paraphrase(LabelLLM(fail=True), SAME, "ar") is None
    llm = LabelLLM(label="سؤال عام عن النظام")
    assert paraphrase(llm, SAME, "ar") == "سؤال عام عن النظام"
    assert llm.prompts[0].startswith("<questions>")
    paraphrase(llm, SAME, "ar")
    assert len(llm.prompts) == 1  # cached


def test_uncovered_questions_and_keywords(db):
    texts = ["إزاي أطلع بطاقة ضريبية جديدة؟", "عايز أطلع بطاقة ضريبية جديدة", "البطاقة الضريبية الجديدة بتطلع إزاي؟",
             "استخراج بطاقة ضريبية جديدة إزاي؟", "خطوات بطاقة ضريبية جديدة"]
    add_samples(db, texts, gate="no_match", topics=())
    d = dash(db)
    assert d.top_questions == [] and len(d.uncovered) == 1
    assert d.uncovered[0].label_source == "keywords" and "ضريبية" in d.uncovered[0].keywords
    assert "إزاي" not in d.uncovered[0].keywords


def test_shared_keywords_need_most_members():
    assert shared_keywords(["أ ب نادرة", "تسجيل ورشة", "تسجيل ورشة", "تسجيل ورشة", "كلمة ورشة"]) == ["ورشة", "تسجيل"]


# ---------------------------------------------------------------- KPIs, splits, trend, friction

def test_kpis_and_small_buckets_hidden(db):
    add_events(db, 6)
    add_events(db, 2, status="handoff", gate="handoff")
    add_events(db, 2, input_language="franco", status="clarify", gate="clarify_fact", input_mode="voice")
    add_events(db, 3, input_mode="form", intent="estimate_tax", gate="estimate_estimated")
    d = dash(db)
    assert d.kpis.total_questions == 10 and d.kpis.answered_pct == 60.0 and d.kpis.handoff_pct == 20.0
    assert d.kpis.estimator_uses == 3
    assert [b.key for b in d.languages.buckets] == ["ar"] and d.languages.hidden == 2
    assert [b.key for b in d.channels.buckets] == ["text"] and d.channels.hidden == 2
    day = next(r for r in d.trend if r.total == 10)
    assert day.answered == 6 and day.handoff == 2


def test_trend_hides_breakdown_of_small_days(db):
    add_events(db, 3)
    day = next(r for r in dash(db).trend if r.total == 3)
    assert day.answered is None and day.clarify is None


def test_friction_points_from_real_condition_ids(db):
    add_events(db, 4, condition_results=[["SAMPLE-SME-001", "C1", "unknown"], ["SAMPLE-SME-001", "C2", "met"]])
    assert dash(db).friction == []  # 4 < minimum group
    add_events(db, 2, condition_results=[["SAMPLE-SME-001", "C1", "not_met"], ["SAMPLE-SME-001", "C2", "met"]])
    f = dash(db).friction
    assert len(f) == 1 and f[0].condition_id == "C1" and f[0].unknown == 4 and f[0].not_met == 2
    assert "الإيرادات" in f[0].condition_label and f[0].friction_pct == 100.0


def test_synthetic_flag_and_filter(db):
    add_events(db, 5, synthetic=True)
    add_events(db, 1)
    d = dash(db)
    assert d.synthetic_events == 5 and d.real_events == 1
    assert dash(db, include_synthetic=False).kpis.total_questions == 1
    add_samples(db, SAME, synthetic=True)
    assert dash(db).top_questions[0].synthetic is True
    assert dash(db, include_synthetic=False).top_questions == []


def test_window_and_sample_retention(db):
    add_events(db, 5, created_at=NOW - timedelta(days=40))
    assert dash(db, days=30).kpis.total_questions == 0
    assert dash(db, days=60).kpis.total_questions == 5
    add_samples(db, ["قديم"], when=NOW - timedelta(days=100))
    add_samples(db, ["جديد"])
    assert purge_old_samples(db, NOW, 90) == 1
    assert db.scalar(select(func.count()).select_from(QuestionSample)) == 1


# ---------------------------------------------------------------- operations / cost

def test_ops_cost_tokens_latency(db):
    add_events(db, 4, llm_usage={"m-fast": [1, 1000, 200, 0], "m-main": [1, 2000, 500, 0]}, latency_ms=1000)
    add_events(db, 1, llm_usage={"m-fast": [1, 0, 0, 1]}, degraded=True, latency_ms=9000)
    add_events(db, 2, input_mode="form", intent="estimate_tax", latency_ms=50)
    o = build_ops(db, NOW, 30, True, '{"m-fast": [0.1, 0.5], "m-main": [1, 2]}')
    assert o.requests == 7 and o.estimator_uses == 2
    fast = next(m for m in o.models if m.model == "m-fast")
    assert fast.calls == 5 and fast.failed_calls == 1 and fast.cost_usd == pytest.approx((4000 * 0.1 + 800 * 0.5) / 1e6)
    total = (4000 * 0.1 + 800 * 0.5 + 8000 * 1 + 2000 * 2) / 1e6
    assert o.cost_per_1000_questions_usd == pytest.approx(round(total / 7 * 1000, 4))
    assert o.p95_latency_ms == 9000 and o.degraded_pct == pytest.approx(14.3)
    assert o.llm_error_pct == pytest.approx(11.1)
    unpriced = build_ops(db, NOW, 30, True, '{"m-fast": [0.1, 0.5]}')
    assert unpriced.cost_per_1000_questions_usd is None and unpriced.unpriced_models == ["m-main"]


def test_prices_and_p95_helpers():
    assert parse_prices('{"a": [1, 2]}') == {"a": (1.0, 2.0)}
    assert parse_prices("not json") == {} and parse_prices("") == {}
    assert p95([]) == 0 and p95(list(range(1, 101))) == 95


# ---------------------------------------------------------------- seed

def test_seed_is_labelled_deterministic_and_clearable(db):
    add_events(db, 2)  # real
    e1, s1 = seed(db, days=3, per_day=10, seed_value=1, now=NOW)
    assert e1 > 0 and s1 > 0
    assert db.scalar(select(func.count()).select_from(InsightEvent).where(InsightEvent.synthetic.is_(False))) == 2
    assert all(e.synthetic for e in db.scalars(select(InsightEvent).where(InsightEvent.input_mode == "form")))
    real_cond = [e for e in db.scalars(select(InsightEvent)) if e.condition_results]
    assert real_cond and real_cond[0].condition_results[0][0].startswith("SAMPLE-")
    clear_synthetic(db)
    assert db.scalar(select(func.count()).select_from(InsightEvent)) == 2
    assert db.scalar(select(func.count()).select_from(QuestionSample)) == 0
    e2, s2 = seed(db, days=3, per_day=10, seed_value=1, now=NOW)
    assert (e2, s2) == (e1, s1)


def test_seeded_dashboard_has_every_section(db):
    seed(db, days=10, per_day=30, seed_value=3, now=NOW)
    d = dash(db)
    assert d.kpis.total_questions > 100 and d.top_questions and d.uncovered and d.friction
    assert all(g.synthetic for g in d.top_questions) and d.synthetic_events > 0


# ---------------------------------------------------------------- API + roles

@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setattr(ask_api, "get_llm", lambda: None)
    monkeypatch.setattr(staff_api, "get_llm", lambda: None)
    monkeypatch.setattr(insights_api, "get_llm", lambda: None)
    monkeypatch.setattr(insights_api, "_embedder", lambda: HashingEmbedder())
    monkeypatch.setattr(insights_api, "utcnow", lambda: NOW)
    staff_api._login_limiter.reset()
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _token(client, db, role):
    email = f"{role}@example.com"
    db.add(StaffUser(email=email, display_name=role, password_hash=auth.hash_password(PASSWORD), role=role))
    db.commit()
    r = client.post("/api/staff/login", json={"email": email, "password": PASSWORD})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_dashboard_api_roles(client, db):
    add_events(db, 5)
    assert client.get("/api/staff/dashboard").status_code == 401
    staff = _token(client, db, "staff")
    r = client.get("/api/staff/dashboard?days=7", headers=staff)
    assert r.status_code == 200 and r.json()["kpis"]["total_questions"] == 5 and r.json()["min_group"] == 5
    assert client.get("/api/staff/ops", headers=staff).status_code == 403
    admin = _token(client, db, "admin")
    r = client.get("/api/staff/ops", headers=admin)
    assert r.status_code == 200 and r.json()["requests"] == 5
    assert client.get("/api/staff/dashboard?days=0", headers=staff).status_code == 422


def test_dashboard_response_contains_no_sample_text(client, db):
    add_samples(db, SAME)
    add_samples(db, ["سؤال فريد جدًا لا يشبه غيره"])
    body = client.get("/api/staff/dashboard", headers=_token(client, db, "staff")).text
    assert "فريد" not in body and mask_sample(SAME[0]) not in body


def test_vectors_have_unit_norm_for_cosine():
    v = HashingEmbedder().embed(SAME)
    assert np.allclose(np.linalg.norm(v, axis=1), 1.0, atol=1e-5)
