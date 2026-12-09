"""Dashboard ("رادار الغموض") and operations/cost panel, computed from anonymized events only.

Privacy rules applied here:
- No group smaller than INSIGHT_MIN_GROUP is shown: question groups, friction points, language/channel buckets
  and per-day status breakdowns are hidden (counted as "hidden") until they reach it.
- Question groups are labelled by an LLM paraphrase (checked: no digits, no PII, not a member's own text) or by
  keywords shared by most members. A member's text is never returned.
- Synthetic (seed) data is flagged per item so the UI can label it "بيانات تجريبية".
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.answer.models import InsightEvent
from app.insights.clustering import cluster, default_threshold, paraphrase, shared_keywords
from app.insights.models import QuestionSample
from app.knowledge.embeddings import Embedder
from app.llm.base import LLMProvider
from app.rules.loader import RuleRegistry

UNCOVERED_GATES = ("no_match", "handoff")
MAX_SAMPLES = 3000
_vec_cache: dict[tuple[str, int], np.ndarray] = {}

INTENT_AR = {
    "discover": "التيسيرات المتاحة", "conditions": "الشروط", "documents": "المستندات", "deadline": "المواعيد",
    "procedure": "خطوات التقديم", "explain_letter": "شرح خطاب", "out_of_scope": "خارج النطاق",
    "greeting": "تحية", "estimate_tax": "تقدير الضريبة", "alternatives": "البدائل بعد انتهاء المهلة",
}
INTENT_EN = {
    "discover": "available facilitations", "conditions": "conditions", "documents": "documents",
    "deadline": "deadlines", "procedure": "how to apply", "explain_letter": "explaining a letter",
    "out_of_scope": "out of scope", "greeting": "greeting", "estimate_tax": "tax estimate",
    "alternatives": "alternatives after a deadline",
}


# ---------------------------------------------------------------- output models

class Kpis(BaseModel):
    total_questions: int
    answered_pct: float  # answered without a human
    clarify_pct: float
    handoff_pct: float
    out_of_scope_pct: float
    avg_latency_ms: int
    estimator_uses: int


class DayRow(BaseModel):
    day: str
    total: int
    answered: int | None  # None = hidden (day total below the minimum group size)
    clarify: int | None
    handoff: int | None
    out_of_scope: int | None
    synthetic: bool


class Bucket(BaseModel):
    key: str
    count: int


class Split(BaseModel):
    buckets: list[Bucket]
    hidden: int  # events in buckets below the minimum group size


class QuestionGroup(BaseModel):
    label: str
    label_source: str  # llm | keywords | topic
    count: int
    share_pct: float
    topics: list[str]
    intent: str
    keywords: list[str]
    synthetic: bool  # most members are seed data


class FrictionPoint(BaseModel):
    rule_id: str
    rule_title: str
    condition_id: str
    condition_label: str
    evaluated: int
    unknown: int
    not_met: int
    needs_review: int
    friction_pct: float
    synthetic: bool


class Dashboard(BaseModel):
    window_days: int
    since: str
    min_group: int
    synthetic_events: int
    real_events: int
    kpis: Kpis
    trend: list[DayRow]
    languages: Split
    channels: Split
    top_questions: list[QuestionGroup]
    uncovered: list[QuestionGroup]
    friction: list[FrictionPoint]


class ModelUsage(BaseModel):
    model: str
    calls: int
    failed_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None


class Ops(BaseModel):
    window_days: int
    requests: int
    requests_per_day: list[Bucket]
    avg_tokens_per_answer: float
    cost_per_1000_questions_usd: float | None
    unpriced_models: list[str]
    degraded_pct: float
    validator_fallback_pct: float
    llm_error_pct: float
    avg_latency_ms: int
    p95_latency_ms: int
    estimator_uses: int
    models: list[ModelUsage]
    synthetic_events: int


# ---------------------------------------------------------------- helpers

def _pct(n: int, total: int) -> float:
    return round(100.0 * n / total, 1) if total else 0.0


def _local_day(dt: datetime, tz: ZoneInfo) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz).date().isoformat()


def p95(values: list[int]) -> int:
    if not values:
        return 0
    s = sorted(values)
    return int(s[min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)])


def parse_prices(raw: str) -> dict[str, tuple[float, float]]:
    """LLM_PRICES='{"model": [input_per_million, output_per_million]}' → {model: (in, out)}. Bad input → {}."""
    try:
        data = json.loads(raw) if raw.strip() else {}
        return {str(k): (float(v[0]), float(v[1])) for k, v in data.items()}
    except (ValueError, TypeError, IndexError, AttributeError):
        return {}


def _events(db: Session, since: datetime, include_synthetic: bool) -> list[InsightEvent]:
    q = select(InsightEvent).where(InsightEvent.created_at >= since)
    if not include_synthetic:
        q = q.where(InsightEvent.synthetic.is_(False))
    return list(db.scalars(q.order_by(InsightEvent.id)))


def _split(counter: Counter, min_group: int) -> Split:
    shown = [Bucket(key=k, count=n) for k, n in counter.most_common() if n >= min_group]
    return Split(buckets=shown, hidden=sum(n for n in counter.values() if n < min_group))


def _vectors(embedder: Embedder, samples: list[QuestionSample]) -> np.ndarray:
    missing = [s for s in samples if (embedder.name, s.id) not in _vec_cache]
    if missing:
        vecs = embedder.embed([s.text_masked for s in missing])
        if len(_vec_cache) > 50_000:
            _vec_cache.clear()
        for s, v in zip(missing, vecs):
            _vec_cache[(embedder.name, s.id)] = v
    if not samples:
        return np.zeros((0, 1), dtype=np.float32)
    return np.stack([_vec_cache[(embedder.name, s.id)] for s in samples])


def _groups(samples: list[QuestionSample], embedder: Embedder, threshold: float, min_group: int, limit: int,
            llm: LLMProvider | None, topic_titles: dict[str, str], lang: str) -> list[QuestionGroup]:
    if not samples:
        return []
    clusters = [c for c in cluster(_vectors(embedder, samples), threshold) if len(c.members) >= min_group]
    clusters.sort(key=lambda c: (-len(c.members), c.members[0]))
    total = len(samples)
    out = []
    for c in clusters[:limit]:
        members = [samples[i] for i in c.members]
        texts = [m.text_masked for m in members]
        topics = Counter(t for m in members for t in (m.topics or []))
        intent = Counter(m.intent for m in members).most_common(1)[0][0]
        keywords = shared_keywords(texts)
        label, source = paraphrase(llm, texts, lang), "llm"
        if not label:
            intents = INTENT_EN if lang == "en" else INTENT_AR
            top_topic = topic_titles.get(topics.most_common(1)[0][0], "") if topics else ""
            sep = ", " if lang == "en" else "، "
            if top_topic:
                label = f"{intents.get(intent, intent)}: {top_topic}"
                label, source = (label + (f" ({sep.join(keywords[:2])})" if keywords else ""), "topic")
            elif keywords:
                label, source = (sep.join(keywords), "keywords")
            else:
                label, source = (intents.get(intent, intent), "topic")
        out.append(QuestionGroup(
            label=label, label_source=source, count=len(members), share_pct=_pct(len(members), total),
            topics=[topic_titles.get(t, t) for t, _ in topics.most_common(3)], intent=intent, keywords=keywords,
            synthetic=sum(m.synthetic for m in members) * 2 > len(members)))
    return out


def _friction(events: list[InsightEvent], registry: RuleRegistry, min_group: int, lang: str,
              limit: int = 10) -> list[FrictionPoint]:
    counts: dict[tuple[str, str], Counter] = defaultdict(Counter)
    synth: Counter = Counter()
    for e in events:
        for rule_id, cond_id, result in e.condition_results or []:
            counts[(rule_id, cond_id)][result] += 1
            counts[(rule_id, cond_id)]["_all"] += 1
            synth[(rule_id, cond_id)] += 1 if e.synthetic else 0
    latest = {}
    for r in sorted(registry.rules, key=lambda r: r.version):
        latest[r.id] = r
    out = []
    for (rule_id, cond_id), c in counts.items():
        if c["_all"] < min_group:
            continue
        rule = latest.get(rule_id)
        cond = next((x for x in (rule.conditions + rule.exclusions) if x.id == cond_id), None) if rule else None
        en = lang == "en"
        out.append(FrictionPoint(
            rule_id=rule_id, condition_id=cond_id,
            rule_title=((rule.title_en if en else rule.title_ar) if rule else rule_id),
            condition_label=(((cond.label_en or cond.label_ar) if en else cond.label_ar) if cond else cond_id),
            evaluated=c["_all"], unknown=c["unknown"], not_met=c["not_met"], needs_review=c["needs_review"],
            friction_pct=_pct(c["unknown"] + c["not_met"] + c["needs_review"], c["_all"]),
            synthetic=synth[(rule_id, cond_id)] * 2 > c["_all"]))
    out = [f for f in out if f.unknown + f.not_met + f.needs_review > 0]
    out.sort(key=lambda f: (-(f.unknown + f.not_met + f.needs_review), f.rule_id, f.condition_id))
    return out[:limit]


# ---------------------------------------------------------------- entry points

def build_dashboard(db: Session, now: datetime, days: int, include_synthetic: bool, embedder: Embedder,
                    llm: LLMProvider | None, registry: RuleRegistry, topic_titles: dict[str, str],
                    min_group: int = 5, cluster_threshold: float = 0.0, tz: str = "Africa/Cairo",
                    lang: str = "ar") -> Dashboard:
    zone = ZoneInfo(tz)
    since = now - timedelta(days=days)
    events = _events(db, since, include_synthetic)
    chat = [e for e in events if e.input_mode != "form"]
    status = Counter(e.status for e in chat)
    n = len(chat)

    by_day: dict[str, list[InsightEvent]] = defaultdict(list)
    for e in chat:
        by_day[_local_day(e.created_at, zone)].append(e)
    trend = []
    start = since.astimezone(zone).date()
    for i in range(days + 1):
        day = (start + timedelta(days=i)).isoformat()
        rows = by_day.get(day, [])
        c = Counter(e.status for e in rows)
        show = len(rows) >= min_group
        trend.append(DayRow(day=day, total=len(rows), synthetic=any(e.synthetic for e in rows),
                            **{k: (c[k] if show else None) for k in ("answered", "clarify", "handoff", "out_of_scope")}))

    q = select(QuestionSample).where(QuestionSample.created_at >= since)
    if not include_synthetic:
        q = q.where(QuestionSample.synthetic.is_(False))
    samples = list(db.scalars(q.order_by(QuestionSample.id.desc()).limit(MAX_SAMPLES)))[::-1]
    threshold = default_threshold(embedder, cluster_threshold)
    covered = [s for s in samples if s.gate not in UNCOVERED_GATES and s.intent != "out_of_scope"]
    uncovered = [s for s in samples if s.gate in UNCOVERED_GATES]

    return Dashboard(
        window_days=days, since=since.isoformat(), min_group=min_group,
        synthetic_events=sum(e.synthetic for e in events), real_events=sum(not e.synthetic for e in events),
        kpis=Kpis(total_questions=n, answered_pct=_pct(status["answered"], n), clarify_pct=_pct(status["clarify"], n),
                  handoff_pct=_pct(status["handoff"], n), out_of_scope_pct=_pct(status["out_of_scope"], n),
                  avg_latency_ms=int(sum(e.latency_ms for e in chat) / n) if n else 0,
                  estimator_uses=sum(1 for e in events if e.input_mode == "form")),
        trend=trend,
        languages=_split(Counter(e.input_language for e in chat), min_group),
        channels=_split(Counter(e.input_mode for e in chat), min_group),
        top_questions=_groups(covered, embedder, threshold, min_group, 10, llm, topic_titles, lang),
        uncovered=_groups(uncovered, embedder, threshold, min_group, 10, llm, topic_titles, lang),
        friction=_friction([e for e in chat if e.gate == "answered"], registry, min_group, lang),
    )


def build_ops(db: Session, now: datetime, days: int, include_synthetic: bool, prices_raw: str,
              tz: str = "Africa/Cairo") -> Ops:
    zone = ZoneInfo(tz)
    events = _events(db, now - timedelta(days=days), include_synthetic)
    chat = [e for e in events if e.input_mode != "form"]
    prices = parse_prices(prices_raw)
    per_model: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    for e in events:
        for model, row in (e.llm_usage or {}).items():
            acc = per_model[model]
            for i in range(4):
                acc[i] += int(row[i]) if i < len(row) else 0
    models, total_cost, unpriced = [], 0.0, []
    for model, (calls, tin, tout, failed) in sorted(per_model.items()):
        price = prices.get(model)
        cost = (tin * price[0] + tout * price[1]) / 1_000_000 if price else None
        if cost is None:
            unpriced.append(model)
        else:
            total_cost += cost
        models.append(ModelUsage(model=model, calls=calls, failed_calls=failed, input_tokens=tin, output_tokens=tout,
                                 cost_usd=round(cost, 6) if cost is not None else None))
    calls = sum(m.calls for m in models)
    tokens = sum(m.input_tokens + m.output_tokens for m in models)
    day_counts = Counter(_local_day(e.created_at, zone) for e in events)
    lat = [e.latency_ms for e in chat]
    return Ops(
        window_days=days, requests=len(events),
        requests_per_day=[Bucket(key=d, count=day_counts[d]) for d in sorted(day_counts)],
        avg_tokens_per_answer=round(tokens / len(events), 1) if events else 0.0,
        cost_per_1000_questions_usd=(round(total_cost / len(events) * 1000, 4)
                                     if events and models and not unpriced else None),
        unpriced_models=unpriced,
        degraded_pct=_pct(sum(e.degraded for e in events), len(events)),
        validator_fallback_pct=_pct(sum(e.validator_fallback for e in events), len(events)),
        llm_error_pct=_pct(sum(m.failed_calls for m in models), calls),
        avg_latency_ms=int(sum(lat) / len(lat)) if lat else 0, p95_latency_ms=p95(lat),
        estimator_uses=sum(1 for e in events if e.input_mode == "form"),
        models=models, synthetic_events=sum(e.synthetic for e in events),
    )


def purge_old_samples(db: Session, now: datetime, retention_days: int) -> int:
    res = db.execute(delete(QuestionSample).where(QuestionSample.created_at < now - timedelta(days=retention_days)))
    db.commit()
    return res.rowcount or 0
