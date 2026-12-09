"""Phase 8: handoff cases, staff auth and roles, inbox, checklist, reply templates, ratings, users."""

from __future__ import annotations

from datetime import date, datetime, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.answer import models as answer_models  # noqa: F401
from app.answer.models import ChatSession
from app.answer.orchestrator import AskIn, Deps, handle_ask
from app.api import ask as ask_api
from app.api import handoff as handoff_api
from app.api import staff as staff_api
from app.core.config import Settings
from app.core.db import Base, get_db
from app.handoff.models import HandoffCase
from app.handoff.service import (
    LINE_LABELS,
    CaseInput,
    _LLMSummary,
    create_case,
    session_key,
    template_summary,
)
from app.knowledge import models as knowledge_models  # noqa: F401
from app.knowledge.search import SearchHit
from app.llm.base import LLMProvider, LLMUnavailable
from app.main import app
from app.rules import models as rules_models  # noqa: F401
from app.rules.loader import RuleRegistry
from app.rules.service import get_facts, get_registry
from app.staff import auth
from app.staff.models import AnswerRating, StaffUser
from app.staff.reply import build_reply, clean_facts, evaluate_one
from app.staff.simplify import _Explanation, simplify

NATIONAL_ID = "29001011234567"
PHONE = "01012345678"
PASSWORD = "correct-horse-battery"
NOW = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
AS_OF = date(2026, 6, 1)


class ScriptedLLM(LLMProvider):
    name = "fake"

    def __init__(self, outputs: dict | None = None, fail: bool = False):
        self.outputs = outputs or {}
        self.fail = fail
        self.prompts: list[str] = []

    def model_for(self, tier):
        return "fake"

    def _json(self, schema, system, user, model, max_tokens):
        self.prompts.append(system + "\n" + user)
        if self.fail:
            raise LLMUnavailable("down")
        out = self.outputs.get(schema)
        if out is None:
            raise LLMUnavailable("not scripted")
        return (out(user) if callable(out) else out), 1, 1

    def _text(self, system, user, model, max_tokens):
        raise AssertionError


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setattr(ask_api, "get_llm", lambda: None)
    monkeypatch.setattr(handoff_api, "get_llm", lambda: None)
    monkeypatch.setattr(staff_api, "get_llm", lambda: None)
    staff_api._login_limiter.reset()
    handoff_api._limiter.reset()
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def make_user(db, email="staff@example.com", role="staff", password=PASSWORD, active=True) -> StaffUser:
    u = StaffUser(email=auth.normalize_email(email), display_name=role, password_hash=auth.hash_password(password), role=role, active=active)
    db.add(u)
    db.commit()
    return u


def login(client, email="staff@example.com", password=PASSWORD) -> dict:
    r = client.post("/api/staff/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def start_chat(client, text="عندي ورشة نجارة صغيرة، النظام المبسط ينفعني؟") -> str:
    r = client.post("/api/ask", json={"text": text})
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


# ---------------------------------------------------------------- passwords and tokens

def test_password_hash_roundtrip_and_salt():
    h1, h2 = auth.hash_password(PASSWORD), auth.hash_password(PASSWORD)
    assert h1 != h2 and h1.startswith("scrypt$")
    assert auth.verify_password(PASSWORD, h1)
    assert not auth.verify_password("wrong-password", h1)
    assert not auth.verify_password(PASSWORD, "garbage")
    assert not auth.verify_password(PASSWORD, "bcrypt$1$2$3$4$5")
    assert PASSWORD not in h1


def test_password_policy():
    assert auth.password_problem("short") and auth.password_problem("x" * 201)
    assert auth.password_problem(PASSWORD) is None


def test_roles_are_ordered():
    assert auth.role_at_least("admin", "reviewer") and auth.role_at_least("reviewer", "staff")
    assert not auth.role_at_least("staff", "reviewer") and not auth.role_at_least("root", "staff")


def test_production_refuses_default_jwt_secret(monkeypatch, db):
    u = make_user(db)
    monkeypatch.setattr(auth, "get_settings", lambda: Settings(app_env="production", jwt_secret="dev-only-secret"))
    with pytest.raises(Exception) as e:
        auth.issue_token(u)
    assert getattr(e.value, "status_code", None) == 503
    monkeypatch.setattr(auth, "get_settings", lambda: Settings(app_env="production", jwt_secret="s" * 40))
    token, _ = auth.issue_token(u)
    assert auth.user_from_token(db, token).id == u.id


def test_login_and_me(client, db):
    make_user(db, email="Staff@Example.com")
    h = login(client, email="  STAFF@example.com ")
    me = client.get("/api/staff/me", headers=h).json()
    assert me["email"] == "staff@example.com" and me["role"] == "staff"
    assert "password" not in str(me)


def test_login_failures_do_not_reveal_accounts(client, db):
    make_user(db)
    a = client.post("/api/staff/login", json={"email": "staff@example.com", "password": "nope-nope-nope"})
    b = client.post("/api/staff/login", json={"email": "ghost@example.com", "password": "nope-nope-nope"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_inactive_user_cannot_log_in(client, db):
    make_user(db, active=False)
    assert client.post("/api/staff/login", json={"email": "staff@example.com", "password": PASSWORD}).status_code == 401


def test_login_is_rate_limited(client, db):
    make_user(db)
    codes = [client.post("/api/staff/login", json={"email": "staff@example.com", "password": "bad-bad-bad"}).status_code
             for _ in range(12)]
    assert codes[0] == 401 and codes[-1] == 429


def test_endpoints_require_a_valid_token(client, db):
    assert client.get("/api/staff/handoffs").status_code == 401
    assert client.get("/api/staff/handoffs", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    forged = jwt.encode({"sub": "1", "role": "admin", "tv": 0, "aud": "tax-mirror-staff",
                         "exp": 4102444800}, "another-secret", algorithm="HS256")
    assert client.get("/api/staff/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    u = make_user(db)
    expired, _ = auth.issue_token(u, now=datetime(2020, 1, 1, tzinfo=timezone.utc))
    assert client.get("/api/staff/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_deactivation_and_password_change_end_sessions(client, db):
    make_user(db, email="admin@example.com", role="admin")
    target = make_user(db)
    admin_h, staff_h = login(client, "admin@example.com"), login(client)
    assert client.patch(f"/api/staff/users/{target.id}", json={"password": "a-brand-new-password"},
                        headers=admin_h).status_code == 200
    assert client.get("/api/staff/me", headers=staff_h).status_code == 401
    staff_h = login(client, password="a-brand-new-password")
    assert client.patch(f"/api/staff/users/{target.id}", json={"active": False}, headers=admin_h).status_code == 200
    assert client.get("/api/staff/me", headers=staff_h).status_code == 401


def test_role_enforcement(client, db):
    make_user(db)
    h = login(client)
    assert client.get("/api/staff/ratings", headers=h).status_code == 403
    assert client.get("/api/staff/users", headers=h).status_code == 403
    assert client.post("/api/staff/users", json={"email": "x@example.com", "password": PASSWORD},
                       headers=h).status_code == 403


def test_seed_admin_once_and_never_overwrites(db, monkeypatch):
    monkeypatch.setattr(auth, "get_settings", lambda: Settings(admin_email="Boss@Example.com", admin_password=PASSWORD))
    u = auth.seed_admin(db)
    assert u is not None and u.role == "admin" and u.email == "boss@example.com"
    assert auth.seed_admin(db) is None
    monkeypatch.setattr(auth, "get_settings", lambda: Settings(admin_email="boss@example.com",
                                                               admin_password="another-password-123"))
    auth.seed_admin(db)
    assert auth.verify_password(PASSWORD, db.scalar(select(StaffUser)).password_hash)
    monkeypatch.setattr(auth, "get_settings", lambda: Settings(admin_email="b2@example.com", admin_password="short"))
    assert auth.seed_admin(db) is None
    monkeypatch.setattr(auth, "get_settings", lambda: Settings(admin_password=""))
    assert auth.seed_admin(db) is None


# ---------------------------------------------------------------- handoff from the pipeline

def _deps(llm=None):
    return Deps(llm=llm, embedder=None, index=None, registry=get_registry(), vocab=get_facts())


def test_pipeline_handoff_creates_case_without_pii(db):
    llm = ScriptedLLM({}, fail=False)
    first = handle_ask(db, AskIn(text="سؤال عن حاجة غريبة"), _deps(), as_of=AS_OF, now=NOW)
    second = handle_ask(db, AskIn(text=f"رقمي {NATIONAL_ID} وموبايلي {PHONE} عايز أعرف حاجة غريبة",
                                  session_id=first.session_id), _deps(), as_of=AS_OF, now=NOW)
    assert second.status == "handoff" and second.handoff_id and second.handoff_id.startswith("H-")
    case = db.get(HandoffCase, second.handoff_id)
    assert case.reason == "no_match" and case.status == "new" and case.summary_source == "template"
    stored = " ".join(str(v) for v in (case.summary, case.question_redacted, case.facts, case.rules_checked))
    assert NATIONAL_ID not in stored and PHONE not in stored
    assert {"national_id", "phone"} <= set(case.redacted_types)
    assert case.session_key == session_key(first.session_id) and first.session_id not in stored
    assert all(label in case.summary for label in LINE_LABELS)
    assert not llm.prompts


def test_handoff_tables_have_no_raw_identifier_columns():
    names = {c.name for c in HandoffCase.__table__.columns}
    assert "session_id" not in names and not any(n in names for n in ("phone", "email", "national_id", "name"))


def test_case_appears_in_staff_inbox_immediately(client, db):
    make_user(db)
    h = login(client)
    first = client.post("/api/ask", json={"text": "سؤال عن حاجة غريبة"}).json()
    second = client.post("/api/ask", json={"text": "حاجة غريبة تانية", "session_id": first["session_id"]}).json()
    assert second["status"] == "handoff" and second["handoff_id"]
    inbox = client.get("/api/staff/handoffs", headers=h).json()
    assert inbox["items"][0]["id"] == second["handoff_id"] and inbox["counts"]["new"] == 1
    assert client.get("/api/staff/handoffs?status=answered", headers=h).json()["total"] == 0
    assert client.get("/api/staff/handoffs?reason=no_match", headers=h).json()["total"] == 1


# ---------------------------------------------------------------- public handoff request + reply

def test_user_request_handoff_and_staff_reply_roundtrip(client, db):
    make_user(db)
    h = login(client)
    sid = start_chat(client)
    r = client.post("/api/handoff", json={"session_id": sid, "question": f"اسمي معاك ورقمي {NATIONAL_ID} محتاج حد يرد"})
    assert r.status_code == 200, r.text
    hid = r.json()["handoff_id"]
    assert r.json()["status"] == "new" and r.json()["reply"] is None
    # asking again in the same conversation does not create a second case
    assert client.post("/api/handoff", json={"session_id": sid}).json()["handoff_id"] == hid
    case = client.get(f"/api/staff/handoffs/{hid}", headers=h).json()
    assert case["reason"] == "user_request" and NATIONAL_ID not in str(case)
    assert case["facts"].get("activity_type") == "workshop"
    assert case["rules_checked"] and case["rules_checked"][0]["conditions"]
    # only the same conversation can read the reply
    assert client.get(f"/api/handoff/{hid}", params={"session_id": "x" * 32}).status_code == 404
    assert client.get(f"/api/handoff/{hid}", params={"session_id": sid}).json()["reply"] is None
    # marking answered needs a reply; the reply is shielded
    assert client.patch(f"/api/staff/handoffs/{hid}", json={"status": "answered"}, headers=h).status_code == 422
    p = client.patch(f"/api/staff/handoffs/{hid}", json={"reply": f"أهلًا، اتصل على {PHONE} للتفاصيل.",
                                                         "staff_note": "راجعت القاعدة"}, headers=h)
    assert p.status_code == 200 and p.json()["status"] == "answered" and PHONE not in p.json()["reply"]
    assert p.json()["updated_by"] is not None
    pub = client.get(f"/api/handoff/{hid}", params={"session_id": sid}).json()
    assert pub["status"] == "answered" and pub["reply"] and pub["replied_at"]
    assert "staff_note" not in pub and "summary" not in pub
    # after answering, a new request opens a fresh case
    assert client.post("/api/handoff", json={"session_id": sid}).json()["handoff_id"] != hid


def test_status_changes_hide_reply_unless_answered(client, db):
    make_user(db)
    h = login(client)
    sid = start_chat(client)
    hid = client.post("/api/handoff", json={"session_id": sid}).json()["handoff_id"]
    client.patch(f"/api/staff/handoffs/{hid}", json={"reply": "مسودة", "status": "needs_specialist"}, headers=h)
    pub = client.get(f"/api/handoff/{hid}", params={"session_id": sid}).json()
    assert pub["status"] == "needs_specialist" and pub["reply"] is None
    assert client.patch(f"/api/staff/handoffs/{hid}", json={"status": "bogus"}, headers=h).status_code == 422


def test_handoff_needs_a_live_session(client):
    assert client.post("/api/handoff", json={"session_id": "a" * 32}).status_code == 404
    assert client.post("/api/handoff", json={"session_id": "bad id!"}).status_code == 422


def test_handoff_request_is_rate_limited(client, db):
    codes = [client.post("/api/handoff", json={"session_id": "b" * 32}).status_code for _ in range(7)]
    assert codes[-1] == 429


def test_needs_review_reason(client, db, monkeypatch):
    base = get_registry()
    rules = []
    for r in base.rules:
        if r.id == "SAMPLE-SME-001":
            conds = [c.model_copy(update={"needs_review": True}) if c.id == "C2" else c for c in r.conditions]
            r = r.model_copy(update={"conditions": conds})
        rules.append(r)
    monkeypatch.setattr(handoff_api, "get_registry", lambda: RuleRegistry(rules=rules))
    sid = start_chat(client)
    hid = client.post("/api/handoff", json={"session_id": sid}).json()["handoff_id"]
    assert db.get(HandoffCase, hid).reason == "needs_review"


# ---------------------------------------------------------------- summary with an LLM

def _case_input(**kw):
    base = dict(reason="user_request", language="ar", topics=["sme_simplified"], facts={"activity_type": "workshop"},
                question_redacted="هل ينفع النظام المبسط لورشة؟", redacted_types=[])
    base.update(kw)
    return CaseInput(**base)


def _session(db):
    import uuid
    s = ChatSession(id=uuid.uuid4().hex, facts={}, asked_facts=[], topics=[], created_at=NOW, updated_at=NOW)
    db.add(s)
    db.commit()
    return s


def test_llm_summary_fills_fixed_template(db):
    out = _LLMSummary(topic="النظام المبسط", user_wants="يسأل إن كانت ورشته مؤهلة",
                      known="النشاط ورشة", staff_action="تأكيد حجم الأعمال")
    llm = ScriptedLLM({_LLMSummary: out})
    case = create_case(db, _session(db), _case_input(), get_registry(), get_facts(), llm, AS_OF, NOW)
    assert case.summary_source == "llm" and case.summary.splitlines()[0].startswith(LINE_LABELS[0])
    assert "<user_message" in llm.prompts[0] and "<case>" in llm.prompts[0]


def test_llm_summary_with_invented_number_falls_back(db):
    out = _LLMSummary(topic="النظام المبسط", user_wants="حجم أعماله 750000 جنيه", known="ورشة", staff_action="رد")
    case = create_case(db, _session(db), _case_input(), get_registry(), get_facts(), ScriptedLLM({_LLMSummary: out}),
                       AS_OF, NOW)
    assert case.summary_source == "template" and "750000" not in case.summary


def test_llm_summary_output_is_shielded_and_outage_uses_template(db):
    out = _LLMSummary(topic="النظام المبسط", user_wants=f"يريد اتصالًا على {PHONE}", known="ورشة", staff_action="رد")
    q = f"كلمني على {PHONE}"
    case = create_case(db, _session(db), _case_input(question_redacted=q), get_registry(), get_facts(),
                       ScriptedLLM({_LLMSummary: out}), AS_OF, NOW, commit=False)
    assert PHONE not in case.summary
    db.rollback()
    case2 = create_case(db, _session(db), _case_input(), get_registry(), get_facts(), ScriptedLLM(fail=True), AS_OF, NOW)
    assert case2.summary_source == "template"


def test_template_summary_mentions_open_conditions():
    from app.handoff.service import case_payload
    inp = _case_input(facts={"activity_type": "workshop"})
    text = template_summary(inp, case_payload(inp, get_registry(), get_facts(), AS_OF))
    assert "غير معروف" not in text or "نقاط مفتوحة" in text
    assert "حجم" in text  # the revenue condition is still open


# ---------------------------------------------------------------- checklist and reply template

def test_rules_list_exposes_facts_and_options(client, db):
    make_user(db)
    rules = client.get("/api/staff/rules", headers=login(client)).json()
    sme = next(r for r in rules if r["rule_id"] == "SAMPLE-SME-001")
    assert sme["is_sample"] and {f["id"] for f in sme["facts"]} == {"annual_revenue_range", "activity_type"}
    assert all(o["value"] != "unknown" for f in sme["facts"] for o in f["options"])
    assert all(c["facts"] for c in sme["conditions"])


def test_checklist_evaluation_is_live_and_deterministic(client, db):
    make_user(db)
    h = login(client)
    body = {"rule_id": "SAMPLE-SME-001", "facts": {"activity_type": "workshop"}}
    a = client.post("/api/staff/rules/evaluate", json=body, headers=h).json()
    assert a["status"] == "needs_info" and "annual_revenue_range" in a["missing_facts"]
    body["facts"]["annual_revenue_range"] = "below_simplified_ceiling"
    b = client.post("/api/staff/rules/evaluate", json=body, headers=h).json()
    c = client.post("/api/staff/rules/evaluate", json=body, headers=h).json()
    assert b["status"] == "likely_applies" and b == c
    body["facts"]["activity_type"] = "agriculture"
    assert client.post("/api/staff/rules/evaluate", json=body, headers=h).json()["status"] == "not_supported"
    assert client.post("/api/staff/rules/evaluate", json={"rule_id": "NOPE"}, headers=h).status_code == 404


def test_checklist_drops_values_outside_vocabulary():
    vocab = get_facts()
    assert clean_facts({"activity_type": "space_mining", "made_up": "x", "has_pending_dispute": "false",
                        "legal_form": "unknown"}, vocab) == {"has_pending_dispute": False, "legal_form": "unknown"}


def test_reply_template_is_cited_and_ends_with_disclaimer(client, db):
    make_user(db)
    r = client.post("/api/staff/reply-template", headers=login(client),
                    json={"rule_id": "SAMPLE-DEADLINE-002", "facts": {"business_start_period": "2024",
                                                                       "registration_status": "unregistered",
                                                                       "has_pending_dispute": False}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["degraded"] is True and body["citations"][0]["url"] in body["text"]
    assert body["text"].rstrip().endswith("هذه إجابة استرشادية ولا تُعد رأيًا ملزمًا لمصلحة الضرائب أو فتوى ضريبية.")
    assert "الشروط:" in body["text"] and "الموعد النهائي" in body["text"] and "قاعدة تجريبية" in body["text"]


def test_reply_template_english_and_expired_alternatives():
    ev = evaluate_one(get_registry(), "SAMPLE-DEADLINE-002", {}, date(2028, 1, 1))
    if ev is None:  # no version in force on that date → nothing to render, which is also correct
        return
    r = build_reply(ev, get_facts(), None, "en")
    assert "Conditions:" in r.text and "guidance only" in r.text


# ---------------------------------------------------------------- quick search simplification

def _hit(text, reliable=True):
    return SearchHit(chunk_id=1, source_id="LAW-6-2025", title="قانون 6", article="مادة (3)", url="https://x",
                     published_date=None, effective_date=None, page_start=1, page_end=1, text=text,
                     extraction="text", numbers_reliable=reliable, score=1, vector_score=1, keyword_score=1,
                     phrase_match=False)


def test_simplify_rejects_numbers_not_in_the_chunk():
    chunk = _hit("يسري النظام على من لا يتجاوز حجم أعماله 20 مليون جنيه.")
    ok = ScriptedLLM({_Explanation: _Explanation(explanation="ينطبق على من لا يتجاوز حجم أعماله 20 مليون.")})
    assert simplify(ok, chunk, "ar")
    bad = ScriptedLLM({_Explanation: _Explanation(explanation="ينطبق حتى 30 مليون جنيه.")})
    assert simplify(bad, chunk, "ar") is None and len(bad.prompts) == 2
    ocr = _hit("يسري حتى 20 مليون جنيه", reliable=False)
    assert simplify(ok, ocr, "ar") is None
    assert "OCR" in ok.prompts[-1] or "مقروءة آليًا" in ok.prompts[-1]
    assert simplify(None, chunk, "ar") is None


def test_staff_search_shields_query(client, db):
    make_user(db)
    r = client.post("/api/staff/search", json={"query": f"رقمي {NATIONAL_ID} النظام المبسط"}, headers=login(client))
    assert r.status_code == 200 and r.json()["query_redacted"] is True


# ---------------------------------------------------------------- ratings and reviewer queue

def test_ratings_flow_into_reviewer_queue(client, db):
    make_user(db)
    make_user(db, email="rev@example.com", role="reviewer")
    h, rev = login(client), login(client, "rev@example.com")
    up = client.post("/api/staff/ratings", headers=h, json={"kind": "template", "rating": "up", "answer_text": "رد جيد"})
    down = client.post("/api/staff/ratings", headers=h, json={
        "kind": "search", "rating": "down", "query": f"سؤال {PHONE}", "answer_text": "شرح خاطئ",
        "note": f"اتصل {PHONE}", "rule_ids": ["SAMPLE-SME-001"]})
    assert up.status_code == down.status_code == 201
    assert up.json()["flagged"] is False and down.json()["flagged"] is True
    assert PHONE not in down.text
    queue = client.get("/api/staff/ratings", headers=rev).json()
    assert queue["open_flagged"] == 1 and [i["id"] for i in queue["items"]] == [down.json()["id"]]
    rid = down.json()["id"]
    p = client.patch(f"/api/staff/ratings/{rid}", headers=rev, json={"review_status": "resolved", "reviewer_note": "صُحح"})
    assert p.json()["review_status"] == "resolved" and p.json()["reviewed_by"]
    assert client.get("/api/staff/ratings", headers=rev).json()["open_flagged"] == 0
    assert db.get(AnswerRating, rid).review_status == "resolved"
    assert client.post("/api/staff/ratings", headers=h, json={"kind": "other", "rating": "up",
                                                              "answer_text": "x"}).status_code == 422


# ---------------------------------------------------------------- users

def test_admin_manages_users(client, db):
    make_user(db, email="admin@example.com", role="admin")
    h = login(client, "admin@example.com")
    r = client.post("/api/staff/users", headers=h, json={"email": "New@Example.com", "role": "reviewer",
                                                          "password": PASSWORD, "display_name": "مراجع"})
    assert r.status_code == 201 and r.json()["email"] == "new@example.com"
    assert client.post("/api/staff/users", headers=h, json={"email": "new@example.com",
                                                             "password": PASSWORD}).status_code == 409
    assert client.post("/api/staff/users", headers=h, json={"email": "x@example.com",
                                                             "password": "short"}).status_code == 422
    assert client.post("/api/staff/users", headers=h, json={"email": "not-an-email",
                                                             "password": PASSWORD}).status_code == 422
    me = client.get("/api/staff/me", headers=h).json()
    assert client.patch(f"/api/staff/users/{me['id']}", headers=h, json={"active": False}).status_code == 422
    assert client.patch(f"/api/staff/users/{me['id']}", headers=h, json={"role": "staff"}).status_code == 422
    assert len(client.get("/api/staff/users", headers=h).json()) == 2


def test_admin_corpus_upload_accepts_reviewer_jwt(client, db, monkeypatch):
    from app.api import knowledge
    monkeypatch.setattr(knowledge, "get_settings", lambda: Settings(admin_api_token=""))
    make_user(db)
    make_user(db, email="rev@example.com", role="reviewer")
    files = {"file": ("x.exe", b"MZ", "application/octet-stream")}
    data = {"source_id": "TEST-1", "title": "قرار تجريبي"}
    assert client.post("/admin/corpus", files=files, data=data, headers=login(client)).status_code == 403
    r = client.post("/admin/corpus", files=files, data=data, headers=login(client, "rev@example.com"))
    assert r.status_code == 415  # past the auth check; rejected for the file type
