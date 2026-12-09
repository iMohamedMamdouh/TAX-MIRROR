"""Seed the dashboard with SYNTHETIC data (labelled "بيانات تجريبية" in the UI).

    python -m app.insights.seed             # add ~30 days of synthetic events + question samples
    python -m app.insights.seed --clear     # delete synthetic rows only (real data is never touched)

Every row written here has synthetic=True. The questions are invented sample phrasings with no personal data.
Condition outcomes come from the real rules engine run on random categorical facts, so the "ambiguity radar"
shows real rule/condition names. Deterministic: the same --seed gives the same data.
"""

from __future__ import annotations

import argparse
import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.answer.models import InsightEvent
from app.answer.orchestrator import condition_results, topic_infos
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.insights.models import QuestionSample, mask_sample
from app.rules.evaluator import evaluate
from app.rules.service import get_facts, get_registry

# (topic or None for uncovered, intent, input_language, phrasings). Invented examples, no personal data.
GROUPS: list[tuple[str | None, str, str, list[str]]] = [
    ("sme_simplified", "conditions", "ar", [
        "هل أقدر أنضم للنظام المبسط وأنا عندي ورشة صغيرة؟",
        "عندي ورشة صغيرة ينفع أدخل النظام المبسط؟",
        "ورشة صغيرة تقدر تنضم للنظام المبسط ولا لأ؟",
        "هل النظام المبسط ينفع لورشة صغيرة زي ورشتي؟",
        "أنا صاحب ورشة صغيرة، النظام المبسط ينطبق عليا؟",
        "ينفع ورشة نجارة صغيرة تنضم للنظام المبسط؟",
    ]),
    ("sme_simplified", "documents", "ar", [
        "إيه الأوراق المطلوبة للتسجيل في النظام المبسط؟",
        "الأوراق المطلوبة علشان أسجل في النظام المبسط إيه؟",
        "محتاج أوراق إيه للتسجيل في النظام المبسط؟",
        "ما هي الأوراق المطلوبة للتسجيل في النظام المبسط؟",
        "عايز أعرف الأوراق المطلوبة للنظام المبسط",
    ]),
    ("time_limited", "deadline", "ar", [
        "إمتى آخر ميعاد لتسوية الملفات القديمة؟",
        "آخر ميعاد للتسوية إمتى؟",
        "هو آخر ميعاد لتسوية الملف إمتى بالظبط؟",
        "لسه فيه وقت على آخر ميعاد التسوية؟",
        "عايز أعرف آخر ميعاد لتسوية ملفي القديم",
    ]),
    ("sme_simplified", "estimate_tax", "ar", [
        "هدفع ضريبة كام في النظام المبسط؟",
        "الضريبة في النظام المبسط هدفع فيها كام؟",
        "عايز أعرف هدفع ضريبة كام لو دخلت النظام المبسط",
        "كام الضريبة اللي هدفعها في النظام المبسط؟",
        "النظام المبسط هدفع فيه ضريبة كام تقريبا؟",
    ]),
    ("sme_simplified", "discover", "franco", [
        "3ayez a3raf el nezam el mobasat yenfa3ny wala la2",
        "el nezam el mobasat yenfa3 le warsha soghayara?",
        "momken a3raf el nezam el mobasat da eh?",
        "ana 3andy warsha, el nezam el mobasat yenfa3ny?",
        "el nezam el mobasat yenfa3ny wala la2?",
    ]),
    ("sme_simplified", "documents", "en", [
        "What documents do I need for the simplified regime?",
        "Which documents are needed to join the simplified regime?",
        "What documents are required for the simplified tax regime?",
        "Documents needed for the simplified regime?",
        "What are the documents for joining the simplified regime?",
    ]),
    (None, "discover", "ar", [
        "إزاي أطلع بطاقة ضريبية جديدة؟",
        "عايز أطلع بطاقة ضريبية جديدة أعمل إيه؟",
        "خطوات استخراج بطاقة ضريبية جديدة إيه؟",
        "استخراج بطاقة ضريبية جديدة بياخد قد إيه؟",
        "البطاقة الضريبية الجديدة بتطلع إزاي؟",
    ]),
    (None, "discover", "ar", [
        "هل فيه إعفاء ضريبي للمشروعات في المنطقة الحرة؟",
        "المشروعات في المنطقة الحرة ليها إعفاء ضريبي؟",
        "إعفاء المنطقة الحرة الضريبي بيشمل إيه؟",
        "عايز أعرف الإعفاء الضريبي في المنطقة الحرة",
        "المنطقة الحرة فيها إعفاء ضريبي للمصانع؟",
    ]),
]

STATUS_WEIGHTS = {"answered": 0.62, "clarify": 0.22, "out_of_scope": 0.09, "handoff": 0.07}
MODES = {"text": 0.8, "voice": 0.15, "document": 0.05}


def _pick(rng: random.Random, weights: dict[str, float]) -> str:
    return rng.choices(list(weights), weights=list(weights.values()))[0]


def clear_synthetic(db: Session) -> tuple[int, int]:
    s = db.execute(delete(QuestionSample).where(QuestionSample.synthetic.is_(True))).rowcount or 0
    e = db.execute(delete(InsightEvent).where(InsightEvent.synthetic.is_(True))).rowcount or 0
    db.commit()
    return e, s


def seed(db: Session, days: int = 30, per_day: int = 25, seed_value: int = 7,
         now: datetime | None = None) -> tuple[int, int]:
    rng = random.Random(seed_value)
    now = now or datetime.now(timezone.utc)
    registry, vocab = get_registry(), get_facts()
    topics, by_topic = topic_infos(registry, now.date())
    known_topics = {t.topic for t in topics}
    s = get_settings()
    fast = s.llm_model_fast or "openai/gpt-oss-20b"
    main = s.llm_model_main or "openai/gpt-oss-120b"
    n_events = n_samples = 0
    for d in range(days, -1, -1):
        day_start = now - timedelta(days=d)
        for _ in range(max(1, int(per_day * rng.uniform(0.6, 1.4)))):
            topic, intent, in_lang, phrasings = rng.choice(GROUPS)
            if topic is not None and topic not in known_topics:
                continue
            created = day_start.replace(hour=rng.randint(7, 22), minute=rng.randint(0, 59))
            if created > now:
                created = now - timedelta(minutes=rng.randint(1, 600))
            if topic is None:
                status = "handoff" if rng.random() < 0.3 else "clarify"
                gate = "handoff" if status == "handoff" else "no_match"
            else:
                status = _pick(rng, STATUS_WEIGHTS)
                status = "answered" if status == "handoff" else status
                gate = {"answered": "answered", "clarify": "clarify_fact", "out_of_scope": "out_of_scope"}[status]
            results = []
            if gate == "answered" and topic:
                facts = {f.id: rng.choice(f.values) for f in vocab.facts if rng.random() < 0.6}
                ids = [r.id for r in by_topic.get(topic, [])]
                results = condition_results(evaluate(registry.rules, facts, created.date(), rule_ids=ids).results)
            degraded = rng.random() < 0.04
            usage = {} if degraded else {
                fast: [1, rng.randint(900, 1400), rng.randint(60, 400), 0],
                **({main: [1, rng.randint(1800, 2600), rng.randint(250, 900), 0]} if gate == "answered" else {}),
            }
            event = InsightEvent(
                intent=intent, language="en" if in_lang == "en" else "ar", input_language=in_lang, status=status,
                gate=gate, topics=[topic] if topic else [], rule_ids=[], redacted_types=[], degraded=degraded,
                validator_fallback=rng.random() < 0.03, understanding_source="heuristic" if degraded else "llm",
                retrieval_top_score=None, latency_ms=int(rng.lognormvariate(7.6, 0.45)),
                input_mode=_pick(rng, MODES) if in_lang != "en" else "text", condition_results=results,
                llm_usage=usage, synthetic=True, created_at=created)
            db.add(event)
            db.flush()
            n_events += 1
            if event.input_mode in ("text", "voice"):
                db.add(QuestionSample(event_id=event.id, text_masked=mask_sample(rng.choice(phrasings)),
                                      language=event.language, intent=intent, gate=gate, topics=event.topics,
                                      synthetic=True, created_at=created))
                n_samples += 1
        if rng.random() < 0.4:  # a few estimator uses per day (counts only, never an amount)
            db.add(InsightEvent(intent="estimate_tax", language="ar", input_language="ar", status="answered",
                                gate="estimate_estimated", topics=[], rule_ids=[], redacted_types=[],
                                understanding_source="form", latency_ms=rng.randint(40, 300), input_mode="form",
                                synthetic=True, created_at=day_start))
            n_events += 1
    db.commit()
    return n_events, n_samples


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Seed the dashboard with synthetic (labelled) data.")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--per-day", type=int, default=25)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--clear", action="store_true", help="delete synthetic rows only")
    args = p.parse_args(argv)
    with SessionLocal() as db:
        if args.clear:
            e, s = clear_synthetic(db)
            print(f"Deleted {e} synthetic events and {s} synthetic samples. Real data untouched.")
            return 0
        e, s = seed(db, args.days, args.per_day, args.seed)
        print(f"Added {e} synthetic events and {s} synthetic question samples (labelled بيانات تجريبية). "
              f"Remove with: python -m app.insights.seed --clear")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

