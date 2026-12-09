"""Split extracted pages into retrievable chunks, by legal article when headings are present."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.knowledge.extract import PageText

# Roughly 500 bge-m3 tokens of Arabic legal text.
MAX_WORDS = 360
OVERLAP_WORDS = 60
MIN_WORDS = 25

_ORDINALS = (
    "الأولى|الاولى|الأولي|الاولي|الثانية|الثانيه|الثالثة|الثالثه|الرابعة|الرابعه|الخامسة|الخامسه|السادسة|السادسه|"
    "السابعة|السابعه|الثامنة|الثامنه|التاسعة|التاسعه|العاشرة|العاشره|"
    "الحادية عشرة|الحاديه عشره|الثانية عشرة|الثانيه عشره|الثالثة عشرة|الثالثه عشره"
)
# A heading line such as "مادة (3)", "مادة 3 مكررا", "المادة الأولى", "( المادة الثانية )".
ARTICLE_HEADING = re.compile(
    r"^[\s()\[\]]*(?P<word>(?:ال)?ماد[ةه])[\s()\[\]]*"
    rf"(?P<num>\d+|{_ORDINALS})"
    r"(?:[\s()]*(?P<bis>مكرر[اًا]?(?:\s*\(?\s*[أ-ي]\s*\)?)?))?[\s()\[\].:-]*$"
)


@dataclass(frozen=True)
class Chunk:
    index: int
    article: str | None
    text: str
    page_start: int
    page_end: int
    numbers_reliable: bool
    method: str


def article_label(line: str) -> str | None:
    m = ARTICLE_HEADING.match(line.strip())
    if not m:
        return None
    label = f"{m.group('word').replace('ه', 'ة')} {m.group('num')}"
    if m.group("bis"):
        label += f" {re.sub(r'[()\s]+', ' ', m.group('bis')).strip()}"
    return label


def _windows(words: list[str]) -> list[tuple[int, int]]:
    if len(words) <= MAX_WORDS:
        return [(0, len(words))]
    spans, start = [], 0
    step = MAX_WORDS - OVERLAP_WORDS
    while start < len(words):
        end = min(start + MAX_WORDS, len(words))
        spans.append((start, end))
        if end == len(words):
            break
        start += step
    return spans


@dataclass
class _Section:
    article: str | None
    lines: list[tuple[int, str]]  # (page, line)


def _sections(pages: list[PageText]) -> list[_Section]:
    sections = [_Section(None, [])]
    for pg in pages:
        for line in pg.text.splitlines():
            label = article_label(line)
            if label:
                sections.append(_Section(label, [(pg.page, line.strip())]))
            elif line.strip():
                sections[-1].lines.append((pg.page, line.strip()))
    return [s for s in sections if s.lines]


def chunk_pages(pages: list[PageText]) -> list[Chunk]:
    if not pages:
        return []
    methods = {pg.page: pg.method for pg in pages}
    out: list[Chunk] = []
    for sec in _sections(pages):
        # word list keeping the page each word came from
        tagged = [(page, w) for page, line in sec.lines for w in line.split()]
        if not tagged:
            continue
        for a, b in _windows([w for _, w in tagged]):
            piece = tagged[a:b]
            if len(piece) < MIN_WORDS and out and out[-1].article == sec.article and a > 0:
                continue  # tail already covered by the overlap
            pages_used = sorted({p for p, _ in piece})
            used_methods = {methods[p] for p in pages_used}
            out.append(Chunk(
                index=len(out),
                article=sec.article,
                text=" ".join(w for _, w in piece),
                page_start=pages_used[0],
                page_end=pages_used[-1],
                numbers_reliable="ocr" not in used_methods,
                method="ocr" if "ocr" in used_methods else used_methods.pop(),
            ))
    return out
