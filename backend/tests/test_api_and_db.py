from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.db import Base, make_engine
from app.main import app
from app.rules import models  # noqa: F401  (register tables)
from app.rules.models import AuditLog, Evaluation, RuleVersion
from app.rules.service import get_registry, persist_evaluation, run_evaluation, sync_rules_to_db

client = TestClient(app)


def test_health():
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/api/health").status_code == 200


def test_list_rules_marks_samples():
    rows = client.get("/api/rules").json()
    assert any(r["id"] == "SAMPLE-SME-001" and r["is_sample"] for r in rows)


def test_get_rule_versions_and_404():
    assert len(client.get("/api/rules/SAMPLE-DEADLINE-002").json()) == 2
    assert client.get("/api/rules/NOPE").status_code == 404


def test_evaluate_endpoint():
    body = {"facts": {"activity_type": "workshop"}, "as_of": "2026-06-01", "rule_ids": ["SAMPLE-SME-001"]}
    res = client.post("/api/rules/evaluate", json=body).json()
    r = res["results"][0]
    assert r["status"] == "needs_info"
    assert r["missing_facts"] == ["annual_revenue_range"]


def test_db_sync_and_persist():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        reg = get_registry()
        assert sync_rules_to_db(db, reg) == len(reg.rules)
        assert sync_rules_to_db(db, reg) == 0  # idempotent; versions immutable
        result = run_evaluation({"activity_type": "workshop"}, date(2026, 6, 1))
        persist_evaluation(db, result, session_id="s1")
        assert db.query(Evaluation).count() == len(result.results)
        assert db.query(RuleVersion).count() == len(reg.rules)
        assert db.query(AuditLog).count() == len(reg.rules)


def test_facts_endpoint():
    ids = {f["id"] for f in client.get("/api/facts").json()["facts"]}
    assert "annual_revenue_range" in ids


def test_expired_rule_alternatives_via_api():
    body = {"facts": {}, "as_of": "2027-08-01", "rule_ids": ["SAMPLE-DEADLINE-002"]}
    r = client.post("/api/rules/evaluate", json=body).json()["results"][0]
    assert r["rule_version"] == 2 and r["expired"] and r["deadline"]["expired"]
    assert [a["rule_id"] for a in r["alternatives"]] == ["SAMPLE-SME-001"]
