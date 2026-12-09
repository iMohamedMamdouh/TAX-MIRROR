"""Check that every rule's source_spans quote can be found in the ingested official text.

    python -m app.knowledge.spans            # exit code 1 if any span is missing
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.knowledge.models import KnowledgeChunk
from app.rules.schema import Rule
from app.shield.normalize import normalize_for_search

SpanStatus = Literal["ok", "ocr_only", "article_mismatch", "quote_not_found", "source_not_ingested"]
FAILING: set[str] = {"quote_not_found", "source_not_ingested"}

_PUNCT = re.compile(r"[^\w%]+", re.UNICODE)


class SpanCheck(BaseModel):
    rule_id: str
    rule_version: int
    source_id: str
    article: str
    quote_ar: str
    status: SpanStatus
    found_in_articles: list[str] = []

    @property
    def failing(self) -> bool:
        return self.status in FAILING


def _fold(text: str) -> str:
    return " ".join(_PUNCT.sub(" ", normalize_for_search(text)).split())


def _article_key(label: str | None) -> str:
    if not label:
        return ""
    digits = re.findall(r"\d+", label)
    if digits:
        return digits[0] + (" مكرر" if "مكرر" in label else "")
    return _fold(label).replace("الماده", "").replace("ماده", "").strip()


def check_spans(db: Session, rules: list[Rule]) -> list[SpanCheck]:
    by_source: dict[str, list[KnowledgeChunk]] = defaultdict(list)
    for ch in db.scalars(select(KnowledgeChunk).order_by(KnowledgeChunk.source_id, KnowledgeChunk.chunk_index)):
        by_source[ch.source_id].append(ch)

    results = []
    for rule in rules:
        for span in rule.source_spans:
            base = dict(rule_id=rule.id, rule_version=rule.version, source_id=span.source_id,
                        article=span.article, quote_ar=span.quote_ar)
            chunks = by_source.get(span.source_id)
            if not chunks:
                results.append(SpanCheck(**base, status="source_not_ingested"))
                continue
            quote = _fold(span.quote_ar)
            hits = [c for c in chunks if quote and quote in _fold(c.text)]
            if not hits:
                results.append(SpanCheck(**base, status="quote_not_found"))
                continue
            articles = sorted({c.article for c in hits if c.article})
            if all(not c.numbers_reliable for c in hits):
                status = "ocr_only"
            elif articles and _article_key(span.article) not in {_article_key(a) for a in articles}:
                status = "article_mismatch"
            else:
                status = "ok"
            results.append(SpanCheck(**base, status=status, found_in_articles=articles))
    return results


def main() -> int:
    from app.core.db import SessionLocal
    from app.rules.service import get_registry

    with SessionLocal() as db:
        checks = check_spans(db, get_registry().rules)
    if not checks:
        print("no source_spans defined in rules")
        return 0
    for c in checks:
        mark = "FAIL" if c.failing else ("WARN" if c.status != "ok" else "ok  ")
        print(f"{mark} {c.rule_id} v{c.rule_version} {c.source_id} [{c.article}] {c.status} "
              f"{c.found_in_articles or ''} :: {c.quote_ar[:60]}")
    failing = [c for c in checks if c.failing]
    print(f"{len(checks)} spans, {len(failing)} failing")
    return 1 if failing else 0


if __name__ == "__main__":
    sys.exit(main())
