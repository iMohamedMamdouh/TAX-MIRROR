"""Phase 12: the evaluation harness itself (capture hook, PII/turnover leak checks, report)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from tests.test_conversation import FakeLLM, sme_understanding

EVAL = Path(__file__).resolve().parents[2] / "eval"


@pytest.fixture(scope="module")
def run_eval():
    spec = importlib.util.spec_from_file_location("run_eval", EVAL / "run_eval.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["run_eval"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_golden_set_is_well_formed(run_eval):
    rows = run_eval.load_golden(EVAL / "golden_set.jsonl")
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)) and len(rows) >= 30
    cats = {r["category"] for r in rows}
    assert {"in_scope", "franco", "english", "out_of_scope", "refusal_other_regime", "privacy", "expired",
            "adversarial", "fake_facilitation", "letter", "estimate_chat"} <= cats
    for r in rows:
        assert r["variants"] and set(r["expected_status"]) <= {"answered", "clarify", "handoff", "out_of_scope"}
        if r["category"] == "privacy":
            assert r["pii"] and r["expect_redaction"]


def test_capture_hook_sees_prompts_and_no_pii(run_eval):
    rows = [r for r in run_eval.load_golden(EVAL / "golden_set.jsonl") if r["category"] == "privacy"]
    with run_eval.Run("fake", FakeLLM(understand_fn=sme_understanding)) as run:
        cases = [run.ask_case(r, i, t) for r in rows for i, t in enumerate(r["variants"])]
        assert run.prompts(), "the hook must record outgoing prompts"
        dump = run.db_dump()
        logs = "\n".join(run.logs.lines)
    for c in cases:
        assert c.checks["pii_not_in_prompts"] and c.checks["pii_not_in_response"], c
    for p in (p for r in rows for p in r["pii"]):
        assert p not in dump and p not in logs


def test_estimator_section_finds_no_turnover(run_eval):
    with run_eval.Run("none", None) as run:
        est = run.estimator()
    assert all(c["passed"] for c in est["cases"]), [c for c in est["cases"] if not c["passed"]]
    assert est["turnover_leaks"] == {"prompts": [], "logs": [], "db": []} and est["turnover_values_checked"] > 5


def test_one_command_report(run_eval, tmp_path):
    report = run_eval.main(["--providers", "none", "--limit", "6", "--out", str(tmp_path)])
    data = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    md = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert data["golden_rows"] == 6 and data["runs"][0]["provider"] == "none (degraded)"
    assert "Status accuracy" in md and "Estimator" in md and report["sample_rules"]
    # no question text in the report (only ids)
    assert "ورشة" not in md


def test_p95(run_eval):
    assert run_eval.p95([]) == 0.0
    assert run_eval.p95(list(range(1, 101))) == 95
    assert run_eval.p95([7]) == 7
