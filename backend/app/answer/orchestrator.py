"""Conversation orchestrator: POST /api/ask.

Strict order:
 1. shield.redact(text)                       → nothing raw goes further
 2. understanding (LLM fast tier, validated)  → intent, facts (facts.json only), topics
 3. missing required fact                     → ONE clarifying question with options (+ "I don't know")
 4. rules engine                              → deterministic evaluation
 5. retrieval                                 → supporting official chunks
 6. trust gate                                → out_of_scope / clarify / handoff when nothing reliable matches
 7. composer (LLM main tier)                  → explanation of the engine result only
 8. number validator                          → regenerate once, then templated answer
 9. disclaimer + anonymized insight event (no text)
The LLM never decides eligibility and never computes numbers; without an LLM every step still works from
templates (degraded_mode=true).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.answer import templates as tpl
from app.answer.compose import compose_validated
from app.answer.laws import LawMatch, covered_laws, match_law, missing_text, overview
from app.answer.letter import analyze_letter, explain_letter, related_line
from app.answer.models import ChatSession, InsightEvent
from app.answer.schema import (
    DISCLAIMER,
    AlternativeOut,
    Answer,
    CitationOut,
    ClarifyingQuestion,
    ConditionOut,
    DeadlineOut,
)
from app.answer.session import load_session, merge_facts
from app.handoff.service import CaseInput, create_case
from app.knowledge.embeddings import Embedder
from app.knowledge.manifest import SourceEntry
from app.knowledge.search import KnowledgeIndex, SearchHit
from app.insights.models import QuestionSample, mask_sample
from app.llm.base import LLMProvider
from app.llm.usage import collect_usage, current_usage, summarize_usage
from app.rules.brackets import BracketTable, select_table
from app.shield.normalize import to_ascii_digits
from app.rules.evaluator import ConditionResult, OverallStatus, RuleEvaluation, evaluate, select_versions
from app.rules.facts import FactVocabulary
from app.rules.loader import RuleRegistry
from app.rules.schema import Rule
from app.shield.normalize import detect_input_language
from app.shield.redact import redact, redaction_notice
from app.understanding.law_refs import find_law_refs
from app.understanding.understand import TopicInfo, Understanding, heuristic_understand, understand


class ClarifyAnswer(BaseModel):
    fact: str = Field(max_length=64)
    value: str | bool


class AskIn(BaseModel):
    session_id: str | None = Field(None, max_length=64)
    text: str = Field("", max_length=2000)
    lang: str | None = Field(None, pattern="^(ar|en)$")
    # Structured reply to a clarifying question (chosen option), so no free text is needed.
    answer: ClarifyAnswer | None = None
    # Where the text came from: typed, a confirmed voice transcript, or confirmed text read from an upload.
    # Uploaded-document text is wrapped as data for the LLM (prompt-injection defense).
    input_source: Literal["text", "voice", "document"] = "text"


@dataclass
class Deps:
    llm: LLMProvider | None
    embedder: Embedder | None
    index: KnowledgeIndex | None
    registry: RuleRegistry
    vocab: FactVocabulary
    min_retrieval_score: float = 0.5
    retrieval_k: int = 4
    brackets: list[BracketTable] = field(default_factory=list)
    sources: list[SourceEntry] = field(default_factory=list)  # official sources manifest (laws asked for by number)


# ---------------------------------------------------------------- helpers

def topic_infos(registry: RuleRegistry, as_of: date) -> tuple[list[TopicInfo], dict[str, list[Rule]]]:
    by_topic: dict[str, list[Rule]] = {}
    infos: dict[str, TopicInfo] = {}
    for rule, _expired in select_versions(registry.rules, as_of):
        topic = rule.topic or rule.id
        by_topic.setdefault(topic, []).append(rule)
        if topic not in infos:
            infos[topic] = TopicInfo(topic, rule.title_ar, rule.title_en, tuple(rule.keywords))
        else:
            old = infos[topic]
            infos[topic] = TopicInfo(topic, old.title_ar, old.title_en, old.keywords + tuple(rule.keywords))
    return list(infos.values()), by_topic


def _rules_from_hits(hits: list[SearchHit], by_topic: dict[str, list[Rule]], min_score: float) -> list[str]:
    """Topics whose rules cite (source_spans) a strongly retrieved source."""
    strong = {h.source_id for h in hits if h.phrase_match or h.vector_score >= min_score}
    return [t for t, rules in by_topic.items() if any(s.source_id in strong for r in rules for s in r.source_spans)]


def _estimate_topics(brackets: list[BracketTable], by_topic: dict[str, list[Rule]], as_of: date) -> list[str]:
    """Topics of the eligibility rules of the bracket table in force (empty when there is no table)."""
    table = select_table(brackets, as_of)
    ids = set(table.eligibility_rule_ids) if table else set()
    return [t for t, rules in by_topic.items() if any(r.id in ids for r in rules)]


_AMOUNT_WORDS = {"جنيه", "ج", "جم", "ج.م", "الف", "ألف", "الاف", "آلاف", "مليون", "مليار", "حوالي", "تقريبا",
                 "تقريبًا", "في", "حدود", "egp", "le", "k", "about", "around", "approx", "approximately", "pounds"}


def looks_like_bare_amount(text: str) -> bool:
    """True for a reply that is just an amount ("240,000", "حوالي ٢٤٠ ألف جنيه", "about 240k")."""
    norm = to_ascii_digits(text or "").strip().lower()
    if not re.search(r"\d", norm):
        return False
    words = re.sub(r"\d+(?:[.,]\d+)*", " ", norm).split()
    return all(w.strip("؟?.!,،") in _AMOUNT_WORDS or not w.strip("؟?.!,،") for w in words) and len(words) <= 4


def _pending_fact(session) -> str | None:
    """The last fact we asked about and still have no value for."""
    asked = list(session.asked_facts or [])
    known = session.facts or {}
    return asked[-1] if asked and asked[-1] not in known else None


def _clarify_question(fact_id: str, vocab: FactVocabulary, lang: str) -> ClarifyingQuestion | None:
    fact = vocab.get(fact_id)
    if fact is None:
        return None
    values = [v for v in fact.values if v != "unknown"] + ["unknown"]
    text = (fact.question_en if lang == "en" else fact.question_ar) or (fact.label_en if lang == "en" else fact.label_ar)
    return ClarifyingQuestion(text=text, options=[fact.label(v, lang) for v in values], fact=fact.id, values=values)


def _citation_date(h: SearchHit) -> str:
    d = h.effective_date or h.published_date
    return d.isoformat() if d else ""


def _source_citations(hits: list[SearchHit], min_score: float, limit: int = 2) -> list[CitationOut]:
    out, seen = [], set()
    for h in hits:
        if not (h.phrase_match or h.vector_score >= min_score):
            continue
        key = (h.source_id, h.article)
        if key in seen or not h.url:
            continue
        seen.add(key)
        out.append(CitationOut(title=h.title, article=h.article or "", url=h.url, effective_date=_citation_date(h)))
        if len(out) >= limit:
            break
    return out


def _engine_parts(ev: RuleEvaluation, lang: str, explanations: dict[str, str]) -> dict[str, Any]:
    en = lang == "en"
    conditions = [
        ConditionOut(
            label=(c.label_en or c.label_ar) if en else c.label_ar,
            result=c.result.value,
            explanation=explanations.get(c.id) or ((c.explanation_en if en else c.explanation_ar) or ""),
        )
        for c in ev.conditions
    ]
    docs: list[str] = []
    for d in (ev.documents_en if en else ev.documents_ar) + [
            x for c in ev.conditions for x in (c.documents_en if en else c.documents_ar)]:
        if d not in docs:
            docs.append(d)
    return {
        "conditions": conditions,
        "documents": docs,
        "steps": ev.steps_en if en else ev.steps_ar,
        "deadline": DeadlineOut(date=ev.deadline.date.isoformat() if ev.deadline.date else None,
                                days_left=ev.deadline.days_left, expired=ev.deadline.expired or ev.expired),
        "alternatives": [AlternativeOut(rule_id=a.rule_id, title=a.title_en if en else a.title_ar,
                                        why=(a.why_en if en else a.why_ar) or "") for a in ev.alternatives],
        "citations": [CitationOut(title=ev.citation.title, article=ev.citation.article, url=ev.citation.url,
                                  effective_date=ev.citation.effective_date.isoformat())],
    }


engine_parts = _engine_parts  # public name for exports (report PDF)


# ---------------------------------------------------------------- main entry

def handle_ask(db: Session, req: AskIn, deps: Deps, as_of: date, now: datetime) -> Answer:
    with collect_usage():  # tokens per request, stored on the insight event (no text)
        return _handle_ask(db, req, deps, as_of, now)


def _handle_ask(db: Session, req: AskIn, deps: Deps, as_of: date, now: datetime) -> Answer:
    started = time.perf_counter()
    session = load_session(db, req.session_id, now)

    # 1. shield — nothing below sees the raw text
    clean, findings = redact(req.text) if req.text.strip() else ("", [])
    input_lang = detect_input_language(clean) if clean else "ar"

    topics, by_topic = topic_infos(deps.registry, as_of)

    # 2. understanding
    degraded = deps.llm is None
    if clean:
        und, und_degraded = understand(clean, deps.vocab, topics, deps.llm, req.lang,
                                      source=req.input_source)
        degraded = degraded or und_degraded
    else:
        und = Understanding("conditions", "en" if (req.lang or session.language) == "en" else "ar",
                            source="heuristic")
    lang = req.lang or (und.language if clean else session.language) or "ar"
    lang = "en" if lang == "en" else "ar"

    new_facts = dict(und.facts)
    asked = list(session.asked_facts or [])
    if req.answer is not None:
        fact = deps.vocab.get(req.answer.fact)
        if fact is not None:
            value = fact.parse_value(req.answer.value)
            new_facts[fact.id] = value if value is not None else "unknown"
    facts = merge_facts(session.facts or {}, new_facts)
    picked = und.topics or ([] if und.intent in ("greeting", "out_of_scope") else list(session.topics or []))
    if und.intent == "estimate_tax" and not picked:
        # "How much tax do I pay?" with no topic: the only estimate offered is the simplified regime's, so explain that
        # regime (the engine still checks its conditions) instead of failing to match.
        picked = _estimate_topics(deps.brackets, by_topic, as_of)

    ctx = _Ctx(db, session, deps, lang, input_lang, und, findings, degraded, started, facts, asked, now)
    ctx.input_mode = req.input_source
    ctx.clean = clean

    # A bare amount typed in reply to a pending range question ("240,000") is an answer attempt, not an
    # off-topic message: ask again with the options. The amount is never mapped to a range (legal limits).
    pending = _pending_fact(session)
    if pending and req.answer is None and pending not in new_facts and looks_like_bare_amount(clean):
        q = _clarify_question(pending, deps.vocab, lang)
        if q is not None:
            return ctx.finish(Answer(status="clarify", language=lang, summary=f"{tpl.tr(lang, 'pick_option')} {q.text}",
                                     clarifying_question=q,
                                     suggested_questions=tpl.suggestions(None, ctx.evals_for(by_topic, topics, as_of),
                                                                         lang, "conditions"),
                                     disclaimer=DISCLAIMER[lang]), gate="clarify_repeat",
                              topics=list(session.topics or []))

    # An uploaded document is a letter to explain (explain_letter), whatever else the model thought it was.
    letter_mode = bool(clean.strip()) and (und.intent == "explain_letter" or req.input_source == "document")
    if letter_mode:
        und.intent = "explain_letter"
        return _handle_letter(ctx, deps, clean, picked, topics, by_topic, as_of, lang, req.input_source)

    # A law or decree named by number: resolve it exactly, before any similarity search can suggest another one.
    law_rule_ids: set[str] | None = None
    missing_note = ""
    law_refs = find_law_refs(clean) if clean else []
    if law_refs:
        current = [r for rules in by_topic.values() for r in rules]
        matches = [match_law(ref, deps.sources, current) for ref in law_refs]
        known = [m for m in matches if m.found]
        missing = [m.ref for m in matches if not m.found]
        kw_intent, _, kw_topics = heuristic_understand(clean, deps.vocab, topics)
        if missing:
            if not known and not kw_topics:
                # Only words of the question itself may route it; the model may not guess what a missing law says.
                return _handle_missing_law(ctx, missing_text(missing, lang), current, by_topic, topics, as_of, lang)
            missing_note = missing_text(missing, lang)
        if known:
            law_rules = list({r.id: r for m in known for r in (m.rules or m.related)}.values())
            general = und.intent == "discover" or (und.intent == "out_of_scope" and kw_intent == "discover")
            if (general and not und.facts) or (not law_rules and und.intent != "out_of_scope" and not kw_topics):
                return _handle_law_overview(ctx, known, missing_note, topics, by_topic, as_of, lang)
            if law_rules and und.intent != "out_of_scope":
                # The question's own words may narrow a law to one of its topics ("المنازعات في قانون 5").
                law_rules = [r for r in law_rules if (r.topic or r.id) in und.topics] or law_rules
                law_rule_ids = {r.id for r in law_rules}
                picked = list(dict.fromkeys(r.topic or r.id for r in law_rules))
        elif kw_topics and und.intent != "out_of_scope":
            picked = kw_topics

    if und.intent == "greeting" and not picked:
        return ctx.finish(Answer(status="answered", language=lang, summary=tpl.tr(lang, "greeting"),
                                 suggested_questions=tpl.suggestions(None, ctx.evals_for(by_topic, topics, as_of),
                                                                     lang, und.intent),
                                 disclaimer=DISCLAIMER[lang]), gate="greeting", topics=[])
    if und.intent == "out_of_scope":
        return ctx.finish(Answer(status="out_of_scope", language=lang, summary=tpl.tr(lang, "out_of_scope"),
                                 suggested_questions=tpl.suggestions(None, ctx.evals_for(by_topic, topics, as_of),
                                                                     lang, und.intent),
                                 disclaimer=DISCLAIMER[lang]), gate="out_of_scope", topics=[])

    # 5 (early). retrieval — also routes to a rule when the question quotes its official source
    query = clean or " ".join(t.title_ar for t in topics if t.topic in picked)
    hits: list[SearchHit] = []
    if deps.index is not None and query.strip():
        hits = deps.index.search(query, deps.embedder, k=deps.retrieval_k)
    if not picked:
        picked = _rules_from_hits(hits, by_topic, deps.min_retrieval_score)
    strong_hits = [h for h in hits if h.phrase_match or h.vector_score >= deps.min_retrieval_score]

    # 6. trust gate
    if not picked:
        session.failures = (session.failures or 0) + 1
        if session.failures >= 2:
            # Handoff card for staff: structured facts + the SHIELDED question only (no raw text, no PII).
            case = create_case(db, session, CaseInput(
                reason="no_match", language=lang, topics=list(session.topics or []), facts=dict(facts),
                question_redacted=clean.strip() or None, redacted_types=sorted({f.type for f in findings})),
                deps.registry, deps.vocab, None if degraded else deps.llm, as_of, now, commit=False)
            return ctx.finish(Answer(status="handoff", language=lang, summary=tpl.tr(lang, "handoff"),
                                     handoff_id=case.id,
                                     suggested_questions=tpl.suggestions(None, ctx.evals_for(by_topic, topics, as_of),
                                                                         lang, und.intent),
                                     disclaimer=DISCLAIMER[lang]), gate="handoff", topics=[], keep_failures=True,
                              hits=hits)
        options = [t.title_en if lang == "en" else t.title_ar for t in topics][:4] + [tpl.tr(lang, "other_topic")]
        return ctx.finish(Answer(status="clarify", language=lang, summary=tpl.tr(lang, "no_match"),
                                 clarifying_question=ClarifyingQuestion(
                                     text=tpl.tr(lang, "no_match"), options=options, fact=None, values=[]),
                                 citations=_source_citations(strong_hits, deps.min_retrieval_score),
                                 suggested_questions=tpl.suggestions(None, ctx.evals_for(by_topic, topics, as_of),
                                                                     lang, und.intent),
                                 disclaimer=DISCLAIMER[lang]), gate="no_match", topics=[], keep_failures=True,
                          hits=hits)

    # 4. rules engine (deterministic)
    rule_ids = [r.id for t in picked for r in by_topic.get(t, []) if law_rule_ids is None or r.id in law_rule_ids]
    result = evaluate(deps.registry.rules, facts, as_of, rule_ids=rule_ids)
    order = {rid: i for i, rid in enumerate(rule_ids)}
    # A rule the user's own facts rule out goes after the ones that may still apply; among the rest, a rule
    # whose conditions the user's facts already meet goes first (deterministic, stable).
    evals = sorted(result.results, key=lambda e: (e.status is OverallStatus.not_supported and not e.expired,
                                                  not any(c.result is ConditionResult.met for c in e.conditions),
                                                  order.get(e.rule_id, 999)))
    primary, others = evals[0], evals[1:]

    # A tax calculation for a non-simplified regime is refused, not clarified (organizer rule).
    other_regime_estimate = und.intent == "estimate_tax" and primary.regime != "simplified"
    # The estimator asks its own eligibility questions and takes the exact turnover, so no range question here.
    estimator_ready = (und.intent == "estimate_tax" and not other_regime_estimate
                       and select_table(deps.brackets, as_of) is not None)

    # 3. one clarifying question for the first missing fact not asked before
    if (primary.status is OverallStatus.needs_info and not (primary.expired or primary.deadline.expired)
            and not other_regime_estimate and not estimator_ready):
        for fid in primary.missing_facts:
            if fid in asked or facts.get(fid) == "unknown":
                continue
            q = _clarify_question(fid, deps.vocab, lang)
            if q is None:
                continue
            ctx.asked.append(fid)
            text = f"{missing_note} {q.text}" if missing_note else q.text
            return ctx.finish(Answer(status="clarify", language=lang, summary=text, clarifying_question=q,
                                     suggested_questions=tpl.suggestions(primary, others, lang, und.intent),
                                     disclaimer=DISCLAIMER[lang], rule_ids=[e.rule_id for e in evals]),
                              gate="clarify_fact", topics=picked, hits=hits, evals=evals)

    # 7–8. compose + validate (or template)
    summary, explanations, validator_fallback = _compose_validated(ctx, primary, strong_hits, clean or query, lang)
    if und.intent == "estimate_tax":
        # The estimate itself comes from POST /api/estimate (numeric field, never through chat or the LLM).
        if other_regime_estimate:
            key = "estimate_other_regime"
        elif select_table(deps.brackets, as_of) is None:
            key = "estimate_unavailable"
        else:
            key = "estimate_prompt"
        summary = f"{tpl.tr(lang, key)} {summary}"

    # An official text imported for this rule (watcher or reviewer) is waiting for approval: say so, change nothing.
    from app.updates.watch import pending_update_rule_ids

    if pending_update_rule_ids(db, [primary.rule_id]):
        summary = f"{summary} {tpl.tr(lang, 'pending_update')}"

    if missing_note:
        summary = f"{missing_note} {summary}"

    parts = _engine_parts(primary, lang, explanations)
    parts["citations"] += [c for c in _source_citations(strong_hits, deps.min_retrieval_score)
                           if c not in parts["citations"]]
    answer = Answer(status="answered", language=lang, summary=summary, **parts,
                    suggested_questions=tpl.suggestions(primary, others, lang, und.intent),
                    disclaimer=DISCLAIMER[lang], rule_ids=[e.rule_id for e in evals],
                    offer_estimator=estimator_ready)
    return ctx.finish(answer, gate="answered", topics=picked, hits=hits, validator_fallback=validator_fallback,
                      evals=evals)


def _handle_missing_law(ctx: "_Ctx", text: str, rules: list[Rule], by_topic: dict[str, list[Rule]],
                        topics: list[TopicInfo], as_of: date, lang: str) -> Answer:
    """The law is not in our sources: say so and offer the ones we hold. Counted as an uncovered question (dashboard)."""
    question = tpl.tr(lang, "law_pick_known")
    options = covered_laws(rules, lang)[:9] + [tpl.tr(lang, "other_topic")]
    return ctx.finish(Answer(status="clarify", language=lang, summary=f"{text} {question}",
                             clarifying_question=ClarifyingQuestion(text=question, options=options, fact=None, values=[]),
                             suggested_questions=tpl.suggestions(None, ctx.evals_for(by_topic, topics, as_of), lang,
                                                                 "discover"),
                             disclaimer=DISCLAIMER[lang]), gate="no_match", topics=[], keep_failures=True)


def _handle_law_overview(ctx: "_Ctx", known: list[LawMatch], missing_note: str, topics: list[TopicInfo],
                         by_topic: dict[str, list[Rule]], as_of: date, lang: str) -> Answer:
    """"What is Law N?" → the text's title, what we cover of it, expiry warnings and citations. Template only."""
    from app.updates.watch import pending_update_rule_ids

    texts, citations, evals = [missing_note] if missing_note else [], [], []
    for m in known:
        ids = [r.id for r in (m.rules or m.related)]
        found = evaluate(ctx.deps.registry.rules, ctx.facts, as_of, rule_ids=ids).results if ids else []
        found = sorted(found, key=lambda e: (e.topic or e.rule_id) not in ctx.und.topics)  # named topics first, stable
        text, cites = overview(m, found, lang)
        texts.append(text)
        citations += [c for c in cites if c not in citations]
        evals += [e for e in found if e.rule_id not in {x.rule_id for x in evals}]
    if evals and pending_update_rule_ids(ctx.db, [e.rule_id for e in evals]):
        texts.append(tpl.tr(lang, "pending_update"))
    en = lang == "en"
    alternatives = {a.rule_id: AlternativeOut(rule_id=a.rule_id, title=a.title_en if en else a.title_ar,
                                              why=(a.why_en if en else a.why_ar) or "")
                    for e in evals for a in e.alternatives}
    suggested = (tpl.suggestions(None, evals, lang, "discover") if len(evals) > 1 else
                 tpl.suggestions(evals[0], [], lang, "discover") if evals else
                 tpl.suggestions(None, ctx.evals_for(by_topic, topics, as_of), lang, "discover"))
    return ctx.finish(Answer(status="answered", language=lang, summary="\n\n".join(texts), citations=citations,
                             alternatives=list(alternatives.values()), suggested_questions=suggested,
                             disclaimer=DISCLAIMER[lang], rule_ids=[e.rule_id for e in evals]),
                      gate="answered", topics=list(dict.fromkeys(e.topic or e.rule_id for e in evals)), evals=evals)


def _handle_letter(ctx: "_Ctx", deps: Deps, clean: str, picked: list[str], topics: list[TopicInfo],
                   by_topic: dict[str, list[Rule]], as_of: date, lang: str, source: str) -> Answer:
    """explain_letter: deterministic reading of the letter + the linked facilitation, if any (engine result).

    No clarifying question here: the letter is explained in one answer; unknown conditions stay "unknown"."""
    letter = analyze_letter(clean, as_of, lang, reliable=source != "document")
    llm = None if ctx.degraded else deps.llm
    explanation, failed = explain_letter(llm, clean, letter, lang)
    if failed:
        ctx.degraded = True
    hits: list[SearchHit] = []
    if deps.index is not None:
        hits = deps.index.search(clean[:1000], deps.embedder, k=deps.retrieval_k)
    if not picked:
        picked = _rules_from_hits(hits, by_topic, deps.min_retrieval_score)
    strong_hits = [h for h in hits if h.phrase_match or h.vector_score >= deps.min_retrieval_score]
    rule_ids = [r.id for t in picked for r in by_topic.get(t, [])]
    if not rule_ids:
        summary = f"{explanation}\n\n{related_line(None, lang)}"
        return ctx.finish(Answer(status="answered", language=lang, summary=summary, letter=letter,
                                 citations=_source_citations(strong_hits, deps.min_retrieval_score),
                                 suggested_questions=tpl.suggestions(None, ctx.evals_for(by_topic, topics, as_of),
                                                                     lang, "explain_letter"),
                                 disclaimer=DISCLAIMER[lang]), gate="letter", topics=[], hits=hits)
    result = evaluate(deps.registry.rules, ctx.facts, as_of, rule_ids=rule_ids)
    order = {rid: i for i, rid in enumerate(rule_ids)}
    evals = sorted(result.results, key=lambda e: order.get(e.rule_id, 999))
    primary, others = evals[0], evals[1:]
    rule_summary, explanations, validator_fallback = _compose_validated(ctx, primary, strong_hits, clean[:1000], lang)
    parts = _engine_parts(primary, lang, explanations)
    parts["citations"] += [c for c in _source_citations(strong_hits, deps.min_retrieval_score)
                           if c not in parts["citations"]]
    summary = f"{explanation}\n\n{related_line(tpl.title_of(primary, lang), lang)} {rule_summary}"
    return ctx.finish(Answer(status="answered", language=lang, summary=summary, letter=letter, **parts,
                             suggested_questions=tpl.suggestions(primary, others, lang, "explain_letter"),
                             disclaimer=DISCLAIMER[lang], rule_ids=[e.rule_id for e in evals]),
                      gate="letter", topics=picked, hits=hits, validator_fallback=validator_fallback, evals=evals)


def _compose_validated(ctx: "_Ctx", ev: RuleEvaluation, hits: list[SearchHit], question: str,
                       lang: str) -> tuple[str, dict[str, str], bool]:
    llm = None if ctx.degraded else ctx.deps.llm
    summary, explanations, llm_failed, fallback = compose_validated(llm, ev, hits, question, lang, ctx.deps.vocab)
    if llm_failed:
        ctx.degraded = True
    return summary, explanations, fallback


# Gates whose (shielded, digit-masked) question is kept as a sample for the dashboard clusters.
SAMPLE_GATES = ("answered", "clarify_fact", "no_match", "handoff", "out_of_scope")


def condition_results(evals: list[RuleEvaluation] | None) -> list[list[str]]:
    return [[ev.rule_id, c.id, c.result.value] for ev in (evals or []) for c in ev.conditions]


class _Ctx:
    def __init__(self, db: Session, session: ChatSession, deps: Deps, lang: str, input_lang: str,
                 und: Understanding, findings, degraded: bool, started: float, facts: dict, asked: list,
                 now: datetime):
        self.db, self.session, self.deps, self.lang, self.input_lang = db, session, deps, lang, input_lang
        self.und, self.findings, self.degraded, self.started = und, findings, degraded, started
        self.facts, self.asked, self.now = facts, asked, now
        self.input_mode = "text"
        self.clean = ""

    def evals_for(self, by_topic: dict[str, list[Rule]], topics: list[TopicInfo], as_of: date) -> list[RuleEvaluation]:
        ids = [r.id for t in topics for r in by_topic.get(t.topic, [])]
        return evaluate(self.deps.registry.rules, {}, as_of, rule_ids=ids).results if ids else []

    def finish(self, answer: Answer, gate: str, topics: list[str], hits: list[SearchHit] | None = None,
               keep_failures: bool = False, validator_fallback: bool = False,
               evals: list[RuleEvaluation] | None = None) -> Answer:
        s = self.session
        s.facts = self.facts
        s.asked_facts = self.asked
        if topics:
            s.topics = topics
        s.language = self.lang
        s.turns = (s.turns or 0) + 1
        if not keep_failures:
            s.failures = 0
        s.updated_at = self.now
        answer.session_id = s.id
        answer.intent = self.und.intent
        answer.degraded_mode = self.degraded
        answer.redaction_notice = redaction_notice(self.findings, self.lang)
        top = max((h.vector_score for h in hits), default=None) if hits else None
        event = InsightEvent(
            intent=self.und.intent, language=self.lang, input_language=self.input_lang, status=answer.status,
            gate=gate, topics=topics, rule_ids=answer.rule_ids,
            redacted_types=sorted({f.type for f in self.findings}), degraded=self.degraded,
            validator_fallback=validator_fallback, understanding_source=self.und.source,
            retrieval_top_score=int(top * 1000) if top is not None else None,
            latency_ms=int((time.perf_counter() - self.started) * 1000), input_mode=self.input_mode,
            condition_results=condition_results(evals) if gate in ("answered", "letter") else [],
            llm_usage=summarize_usage(current_usage()),
        )
        self.db.add(event)
        if self.clean.strip() and gate in SAMPLE_GATES and self.input_mode in ("text", "voice"):
            self.db.flush()
            self.db.add(QuestionSample(event_id=event.id, text_masked=mask_sample(self.clean), language=self.lang,
                                       intent=self.und.intent, gate=gate, topics=list(topics)))
        self.db.commit()
        return answer
