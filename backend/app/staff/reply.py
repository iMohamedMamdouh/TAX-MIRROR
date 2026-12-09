"""Reply template for staff: a cited, editable answer for one rule and a set of categorical facts.

Built from the engine result (deterministic); the LLM only rewords the summary through the same
validated composer the chat uses. Ends with the disclaimer, like every answer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.answer.compose import compose_validated
from app.answer.schema import DISCLAIMER
from app.knowledge.embeddings import Embedder
from app.knowledge.search import KnowledgeIndex, SearchHit
from app.llm.base import LLMProvider
from app.rules.evaluator import RuleEvaluation, evaluate
from app.rules.facts import FactVocabulary
from app.rules.loader import RuleRegistry

RESULT = {
    "ar": {"met": "مستوفى", "not_met": "غير مستوفى", "unknown": "غير معروف", "needs_review": "يحتاج مراجعة"},
    "en": {"met": "met", "not_met": "not met", "unknown": "unknown", "needs_review": "needs review"},
}
HEAD = {
    "ar": {"conditions": "الشروط", "documents": "المستندات المطلوبة", "steps": "الخطوات", "deadline": "الموعد النهائي",
           "days_left": "متبقٍ {n} يومًا", "expired": "انتهت المهلة", "alternatives": "البدائل المتاحة",
           "sources": "المصادر", "effective": "سريان من", "sample": "تنبيه: هذه قاعدة تجريبية وليست نصًا قانونيًا."},
    "en": {"conditions": "Conditions", "documents": "Required documents", "steps": "Steps", "deadline": "Deadline",
           "days_left": "{n} days left", "expired": "expired", "alternatives": "Available alternatives",
           "sources": "Sources", "effective": "effective from",
           "sample": "Note: this is a test rule, not legal text."},
}


@dataclass
class ReplyTemplate:
    text: str
    rule_id: str
    rule_version: int
    status: str
    citations: list[dict] = field(default_factory=list)
    degraded: bool = False
    validator_fallback: bool = False


def clean_facts(raw: dict[str, Any], vocab: FactVocabulary) -> dict[str, Any]:
    """Keep only facts and values from facts.json (the checklist never accepts free values)."""
    out: dict[str, Any] = {}
    for fid, v in raw.items():
        f = vocab.get(fid)
        if f is None:
            continue
        if v == "unknown":
            out[fid] = "unknown"
            continue
        parsed = f.parse_value(v)
        if parsed is not None:
            out[fid] = parsed
    return out


def evaluate_one(registry: RuleRegistry, rule_id: str, facts: dict, as_of: date) -> RuleEvaluation | None:
    res = evaluate(registry.rules, facts, as_of, rule_ids=[rule_id]).results
    return res[0] if res else None


def render(ev: RuleEvaluation, summary: str, explanations: dict[str, str], hits: list[SearchHit], lang: str) -> str:
    en = lang == "en"
    h = HEAD["en" if en else "ar"]
    lines = [summary.strip(), ""]
    if ev.is_sample:
        lines += [h["sample"], ""]
    lines.append(f"{h['conditions']}:")
    for c in ev.conditions:
        label = (c.label_en or c.label_ar) if en else c.label_ar
        expl = explanations.get(c.id) or ((c.explanation_en if en else c.explanation_ar) or "")
        lines.append(f"- {label}: {RESULT['en' if en else 'ar'][c.result.value]}" + (f" — {expl}" if expl else ""))
    docs: list[str] = []
    for d in (ev.documents_en if en else ev.documents_ar) + [
            x for c in ev.conditions for x in (c.documents_en if en else c.documents_ar)]:
        if d not in docs:
            docs.append(d)
    if docs:
        lines += ["", f"{h['documents']}:"] + [f"- {d}" for d in docs]
    steps = ev.steps_en if en else ev.steps_ar
    if steps:
        lines += ["", f"{h['steps']}:"] + [f"{i}. {s}" for i, s in enumerate(steps, 1)]
    if ev.deadline.date:
        state = h["expired"] if (ev.deadline.expired or ev.expired) else h["days_left"].format(n=ev.deadline.days_left)
        lines += ["", f"{h['deadline']}: {ev.deadline.date.isoformat()} ({state})"]
    if ev.alternatives:
        lines += ["", f"{h['alternatives']}:"] + [f"- {a.title_en if en else a.title_ar}" for a in ev.alternatives]
    lines += ["", f"{h['sources']}:"]
    c = ev.citation
    lines.append(f"- {c.title} — {c.article} — {c.url} ({h['effective']} {c.effective_date.isoformat()})")
    for hit in hits:
        if hit.url and hit.source_id and hit.title != c.title:
            d = hit.effective_date or hit.published_date
            lines.append(f"- {hit.title} — {hit.article or ''} — {hit.url}" + (f" ({d.isoformat()})" if d else ""))
    lines += ["", DISCLAIMER["en" if en else "ar"]]
    return "\n".join(lines)


def build_reply(ev: RuleEvaluation, vocab: FactVocabulary, llm: LLMProvider | None, lang: str,
                index: KnowledgeIndex | None = None, embedder: Embedder | None = None,
                min_score: float = 0.5) -> ReplyTemplate:
    lang = "en" if lang == "en" else "ar"
    hits: list[SearchHit] = []
    if index is not None:
        query = ev.title_en if lang == "en" else ev.title_ar
        hits = [h for h in index.search(query, embedder, k=3) if h.phrase_match or h.vector_score >= min_score]
    summary, explanations, llm_failed, fallback = compose_validated(
        llm, ev, hits, ev.title_en if lang == "en" else ev.title_ar, lang, vocab)
    c = ev.citation
    citations = [{"title": c.title, "article": c.article, "url": c.url, "effective_date": c.effective_date.isoformat()}]
    return ReplyTemplate(text=render(ev, summary, explanations, hits, lang), rule_id=ev.rule_id,
                         rule_version=ev.rule_version, status=ev.status.value, citations=citations,
                         degraded=llm is None or llm_failed, validator_fallback=fallback)
