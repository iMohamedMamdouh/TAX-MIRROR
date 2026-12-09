from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.rules.evaluator import EvaluationResult
from app.rules.facts import FactVocabulary
from app.rules.service import get_facts, get_registry, run_evaluation

router = APIRouter(prefix="/rules", tags=["rules"])
facts_router = APIRouter(tags=["rules"])


@facts_router.get("/facts", response_model=FactVocabulary)
def list_facts() -> FactVocabulary:
    """Canonical fact vocabulary (ranges/categories only — no personal data)."""
    return get_facts()


class RuleSummary(BaseModel):
    id: str
    version: int
    status: str
    title_ar: str
    title_en: str
    regime: str
    is_sample: bool
    effective_from: date
    effective_to: date | None
    deadline: date | None


class EvaluateIn(BaseModel):
    facts: dict[str, Any] = Field(default_factory=dict)
    as_of: date | None = None
    rule_ids: list[str] | None = None


@router.get("", response_model=list[RuleSummary])
def list_rules() -> list[RuleSummary]:
    return [
        RuleSummary(
            id=r.id,
            version=r.version,
            status=r.status.value,
            title_ar=r.title_ar,
            title_en=r.title_en,
            regime=r.regime,
            is_sample=r.is_sample,
            effective_from=r.effective_from,
            effective_to=r.effective_to,
            deadline=r.deadline,
        )
        for r in sorted(get_registry().rules, key=lambda r: (r.id, r.version))
    ]


@router.get("/{rule_id}")
def get_rule(rule_id: str) -> list[dict]:
    versions = get_registry().versions(rule_id)
    if not versions:
        raise HTTPException(404, "rule not found")
    return [v.model_dump(mode="json") for v in versions]


@router.post("/evaluate", response_model=EvaluationResult)
def evaluate_rules(body: EvaluateIn) -> EvaluationResult:
    """Deterministic evaluation. Facts must be categorical ranges — never personal data."""
    return run_evaluation(body.facts, body.as_of or date.today(), body.rule_ids)
