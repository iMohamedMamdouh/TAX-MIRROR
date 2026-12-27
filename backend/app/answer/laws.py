"""Questions that name a law or decree by number: which text is it, do we hold it, and which of its rules are covered?

Everything here comes from the rule files and the official sources manifest. A law we do not hold is said to be
missing, with the laws we do hold; it is never described and never replaced by a similar one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.answer.schema import CitationOut
from app.answer.templates import tr
from app.knowledge.manifest import SourceEntry
from app.rules.evaluator import RuleEvaluation
from app.rules.schema import Rule
from app.understanding.law_refs import LawRef, find_law_refs

# Manifest types whose title starts with the text's own number; news and guides only mention other texts.
_PRIMARY_TYPES = {"law", "ministerial_decree", "eta_decision", "eta_instructions"}


@dataclass
class LawMatch:
    ref: LawRef
    source: SourceEntry | None = None  # the text itself
    mentions: list[SourceEntry] = field(default_factory=list)  # texts whose title names it (e.g. amending laws)
    rules: list[Rule] = field(default_factory=list)  # covered rules drawn from the text itself
    related: list[Rule] = field(default_factory=list)  # covered rules of other laws that amend, cite or quote it

    @property
    def held(self) -> bool:
        return self.source is not None or bool(self.rules)

    @property
    def found(self) -> bool:
        return self.held or bool(self.mentions) or bool(self.related)


def _same(a: LawRef, b: LawRef) -> bool:
    return a.number == b.number and (a.year is None or a.year == b.year)


def match_law(ref: LawRef, sources: list[SourceEntry], rules: list[Rule]) -> LawMatch:
    m = LawMatch(ref)
    own: list[tuple[LawRef, SourceEntry]] = []
    for s in sources:
        if not s.is_available:
            continue
        refs = find_law_refs(s.title)
        if s.type in _PRIMARY_TYPES and refs and _same(ref, refs[0]):
            own.append((refs[0], s))
        elif any(_same(ref, r) for r in refs):
            m.mentions.append(s)
    # People say "قانون" for a decree too: prefer the same kind, accept the other. No year → the newest.
    own.sort(key=lambda p: (p[0].kind != ref.kind, -(p[0].year or 0), p[1].id))
    if own:
        m.source = own[0][1]
        m.ref = own[0][0]
    for r in rules:
        refs = find_law_refs(r.source.title)
        quoted = m.source is not None and any(s.source_id == m.source.id for s in r.source_spans)
        if refs and _same(m.ref, refs[0]):
            m.rules.append(r)
        elif quoted or any(_same(m.ref, x) for x in refs + find_law_refs(r.title_ar)):
            m.related.append(r)
    m.mentions.sort(key=lambda s: (s.type not in _PRIMARY_TYPES, s.id))
    return m


def ref_label(ref: LawRef, lang: str) -> str:
    if lang == "en":
        return f"{'Law' if ref.kind == 'law' else 'Decree'} {ref.number}" + (f"/{ref.year}" if ref.year else "")
    return f"{'قانون' if ref.kind == 'law' else 'قرار'} رقم {ref.number}" + (f" لسنة {ref.year}" if ref.year else "")


def covered_laws(rules: list[Rule], lang: str) -> list[str]:
    """Labels of the laws the loaded rules come from, newest first."""
    refs = {find_law_refs(r.source.title)[0] for r in rules if find_law_refs(r.source.title)}
    return [ref_label(r, lang) for r in sorted(refs, key=lambda r: (-(r.year or 0), r.number))]


def missing_text(refs: list[LawRef], lang: str) -> str:
    names = ("، " if lang == "ar" else ", ").join(ref_label(r, lang) for r in refs)
    return tr(lang, "law_missing", law=names)


def _source_citation(s: SourceEntry) -> CitationOut:
    d = s.effective_date or s.published_date
    return CitationOut(title=s.title, article="", url=s.url or "", effective_date=d.isoformat() if d else "")


def overview(m: LawMatch, evals: list[RuleEvaluation], lang: str) -> tuple[str, list[CitationOut]]:
    """What we hold about a law and what the assistant covers of it (no eligibility claim)."""
    en = lang == "en"
    by_id = {r.id: r for r in m.rules + m.related}
    title = m.source.title if m.source else m.rules[0].source.title if m.rules else ref_label(m.ref, lang)
    if m.held:
        parts = [tr(lang, "law_title", title=title)]
    else:
        parts = [tr(lang, "law_only_mentioned", law=ref_label(m.ref, lang))]
        parts += [f"• {s.title}" for s in m.mentions[:3]]
    if evals:
        if len(evals) == 1:
            rule = by_id[evals[0].rule_id]
            text = (rule.summary_en if en else rule.summary_ar) or ""
            parts.append(tr(lang, "law_covers_one" if m.rules else "law_related_one", title=rule.title_en if en else rule.title_ar))
            if text:
                parts.append(text)
        else:
            parts.append(tr(lang, "law_covers" if m.rules else "law_related"))
            parts += [f"• {e.title_en if en else e.title_ar}" for e in evals]
        for e in evals:
            if e.expired or e.deadline.expired:
                end = e.deadline.date if e.deadline.expired else e.effective_to
                key = "deadline_expired" if e.deadline.expired else "expired"
                parts.append(tr(lang, key, title=e.title_en if en else e.title_ar, date=end.isoformat() if end else ""))
        alts = list(dict.fromkeys((a.title_en if en else a.title_ar) for e in evals for a in e.alternatives))
        if alts:
            parts.append(tr(lang, "alternatives", alts=("; " if en else "؛ ").join(alts)))
        parts.append(tr(lang, "law_ask_more" if len(evals) > 1 else "law_ask_one"))
    elif m.held:
        parts.append(tr(lang, "law_no_rules"))

    cites = [CitationOut(title=e.citation.title, article=e.citation.article, url=e.citation.url,
                         effective_date=e.citation.effective_date.isoformat()) for e in evals]
    if not m.rules:
        cites = [_source_citation(s) for s in ([m.source] if m.source else m.mentions[:2]) if s.url] + cites
    unique = {(c.title, c.article, c.url): c for c in cites}
    return "\n".join(parts), list(unique.values())
