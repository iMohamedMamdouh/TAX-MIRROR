"""Watch the official ETA / MoF pages for new or changed laws and decisions (no rebuild, nothing auto-published).

One run:
1. Fetch each page in WATCH_URLS (HTTPS, hosts in WATCH_ALLOWED_HOSTS only) and list its PDF links, plus news
   links whose text looks like a law, decree or facilitation.
2. A link never seen before → download it, store it in the corpus and ingest it at once (the chat can find and cite
   the official text right away). A PDF (law, decree, instructions) also opens a rule draft for a reviewer (LLM
   proposal if available, else the template); a news page is only listed for the reviewer.
3. A known PDF whose bytes changed → store it as a new version of the same source and open a draft for every rule
   that cites that source.
4. Everything is recorded in watched_documents and the audit log. Rules change only when a reviewer approves the
   draft in «تحديث القواعد»; every worker then picks the new version up within RULES_REFRESH_SECONDS.

Run: `python -m app.updates.watch` (cron, see deploy/crontab.example) or POST /api/staff/updates/watch/run.
Page contents are DATA: links and titles are only stored, never followed as instructions.
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from urllib.parse import unquote, urljoin, urlparse

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.knowledge.manifest import load_manifest
from app.knowledge.upload import UploadRejected, store_and_ingest
from app.llm.base import LLMProvider
from app.rules.brackets import BracketTable
from app.rules.facts import FactVocabulary
from app.rules.loader import RuleRegistry
from app.rules.models import AuditLog
from app.updates.models import RuleDraft, WatchedDocument
from app.updates.propose import propose
from app.updates.service import create_draft, load_template, source_text

log = logging.getLogger(__name__)
ACTOR = "watcher"
# Only news whose link text mentions one of these is imported (the news page also lists conferences etc.).
NEWS_CUES = ("قانون", "قرار", "تعليمات", "لائحة", "تيسير", "تسهيل", "حافز", "حوافز", "إعفاء", "اعفاء", "مد ", "مهلة",
             "النظام المبسط", "الضريبة", "ضريبة")
_LINK = re.compile(r'<a\b[^>]*href="([^"#]+)"[^>]*>(.*?)</a>', re.S | re.I)
_TAGS = re.compile(r"<[^>]+>")


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- fetching and parsing

Fetcher = Callable[[str], tuple[bytes, str]]  # url → (body, final url)


class WatchBlocked(ValueError):
    pass


def check_url(url: str, allowed_hosts: set[str]) -> str:
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme != "https" or host not in allowed_hosts:
        raise WatchBlocked(f"not an allowed official URL: {p.scheme}://{host}")
    return url


def http_fetcher(allowed_hosts: set[str], max_bytes: int, timeout: float = 30.0) -> Fetcher:
    import httpx

    def fetch(url: str) -> tuple[bytes, str]:
        check_url(url, allowed_hosts)
        with httpx.Client(follow_redirects=False, timeout=timeout,
                          headers={"User-Agent": "TAX-MIRROR-watch/1.0"}) as client:
            for _ in range(5):  # follow redirects by hand so every hop stays on an allowed host
                with client.stream("GET", url) as r:
                    if r.is_redirect:
                        url = check_url(urljoin(url, r.headers.get("location", "")), allowed_hosts)
                        continue
                    r.raise_for_status()
                    body = bytearray()
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > max_bytes:
                            raise WatchBlocked(f"larger than {max_bytes // (1024 * 1024)} MB")
                    return bytes(body), url
        raise WatchBlocked("too many redirects")

    return fetch


@dataclass(frozen=True)
class Link:
    url: str
    title: str
    kind: str  # pdf | news
    found_on: str


def _text(fragment: str) -> str:
    return " ".join(html.unescape(_TAGS.sub(" ", fragment)).split())


def extract_links(page: str, page_url: str, allowed_hosts: set[str]) -> list[Link]:
    """PDF links, and news links whose text names a law/decree/facilitation. Deterministic order, no duplicates."""
    out: dict[str, Link] = {}
    for href, inner in _LINK.findall(page):
        url = urljoin(page_url, html.unescape(href.strip()))
        try:
            check_url(url, allowed_hosts)
        except WatchBlocked:
            continue
        path = urlparse(url).path.lower()
        title = _text(inner)[:300]
        if path.endswith(".pdf"):
            kind = "pdf"
            title = title or unquote(path.rsplit("/", 1)[-1])
        elif "/news/" in path and any(c in unicodedata.normalize("NFKC", title) for c in NEWS_CUES):
            kind = "news"
        else:
            continue
        key = _canonical(url)
        if key not in out:
            out[key] = Link(url, title, kind, page_url)
    return list(out.values())


def _canonical(url: str) -> str:
    p = urlparse(url)
    host = (p.hostname or "").lower().removeprefix("www.")
    return f"{host}{unquote(p.path)}"


def source_id_for(link: Link) -> str:
    """A stable corpus id from the file name or news slug, e.g. law.no_.154.of_.2026.pdf → AUTO-LAW-NO-154-OF-2026."""
    stem = unquote(urlparse(link.url).path.rstrip("/").rsplit("/", 1)[-1])
    stem = re.sub(r"\.pdf$", "", stem, flags=re.I)
    slug = re.sub(r"[^A-Z0-9]+", "-", stem.upper()).strip("-")
    if not slug:
        slug = hashlib.sha256(link.url.encode()).hexdigest()[:12].upper()
    prefix = "AUTO-NEWS-" if link.kind == "news" else "AUTO-"
    return (prefix + slug)[:64].rstrip("-")


def doc_type(link: Link) -> str:
    name = (link.url + " " + link.title).lower()
    if link.kind == "news":
        return "news"
    if "law" in name or "قانون" in name:
        return "law"
    if any(k in name for k in ("qarar", "decision", "decree", "قرار")):
        return "decision"
    if "instruction" in name or "تعليمات" in name:
        return "instructions"
    return "guide"


# ---------------------------------------------------------------- one run

class WatchItem(BaseModel):
    url: str
    title: str
    kind: str
    status: str
    source_id: str | None = None
    draft_ids: list[str] = []
    error: str | None = None


class WatchReport(BaseModel):
    started_at: datetime
    pages: dict[str, str]  # page url → "ok" | error
    new: list[WatchItem] = []
    changed: list[WatchItem] = []
    failed: list[WatchItem] = []
    known: int = 0
    skipped: int = 0
    duration_ms: int = 0


@dataclass
class WatchDeps:
    registry: RuleRegistry
    tables: list[BracketTable]
    vocab: FactVocabulary
    llm: LLMProvider | None
    fetch: Fetcher
    pages: list[str]
    allowed_hosts: set[str]
    max_new: int = 10
    today: date = field(default_factory=date.today)


def _rules_citing(registry: RuleRegistry, source_id: str, url: str) -> list[str]:
    key = _canonical(url)
    ids = []
    for r in registry.rules:
        if r.is_sample:
            continue
        if _canonical(r.source.url) == key or any(s.source_id == source_id for s in r.source_spans):
            if r.id not in ids:
                ids.append(r.id)
    return ids


def _draft(db: Session, deps: WatchDeps, target_id: str | None, sid: str, link: Link, now: datetime) -> RuleDraft:
    src = source_text(db, sid)
    p = propose("rule", target_id, src.text if src else "", deps.registry, deps.tables, deps.vocab, deps.llm,
                load_template(), source={"title": link.title, "url": link.url, "article": None}, source_id=sid)
    return create_draft(db, None, "rule", p.target_id, p.payload, p.proposed_by, p.base_version, source_id=sid,
                        quotes=p.quotes, rationale=p.rationale, now=now,
                        details={"watch_url": link.url, "numbers_reliable": bool(src and src.numbers_reliable),
                                 "dropped_quotes": p.dropped_quotes})


def run_watch(db: Session, deps: WatchDeps, now: datetime | None = None) -> WatchReport:
    started = time.perf_counter()
    now = now or _now()
    report = WatchReport(started_at=now, pages={})
    settings = get_settings()
    manifest = load_manifest(settings.manifest_path)
    by_url = {_canonical(s.url): s for s in manifest.sources if s.url}
    links: list[Link] = []
    for page in deps.pages:
        try:
            body, final = deps.fetch(page)
            links += extract_links(body.decode("utf-8", "replace"), final, deps.allowed_hosts)
            report.pages[page] = "ok"
        except Exception as exc:  # noqa: BLE001 — one page down must not stop the others
            report.pages[page] = f"error: {type(exc).__name__}"
            log.warning("watch page failed %s: %s", page, type(exc).__name__)
    seen: set[str] = set()
    imported = 0
    for link in links:
        key = _canonical(link.url)
        if key in seen:
            continue
        seen.add(key)
        row = db.scalar(select(WatchedDocument).where(WatchedDocument.url == link.url))
        known = by_url.get(key)
        if link.kind == "news" and (known is not None or (row is not None and row.status != "failed")):
            if row is not None:
                row.last_checked = now
            report.known += 1
            continue  # a news page is imported once; it explains a law, it does not change it
        if row is None and known is None and imported >= deps.max_new:
            report.skipped += 1
            continue
        try:
            body, _ = deps.fetch(link.url)
        except Exception as exc:  # noqa: BLE001
            _record(db, row, link, "failed", now, error=type(exc).__name__)
            report.failed.append(WatchItem(url=link.url, title=link.title, kind=link.kind, status="failed",
                                           error=type(exc).__name__))
            continue
        digest = hashlib.sha256(body).hexdigest()
        if known is not None:
            if known.sha256 == digest:
                _record(db, row, link, "known", now, sha=digest, source_id=known.id)
                report.known += 1
                continue
            sid, status = known.id, "changed"
            targets: list[str | None] = list(_rules_citing(deps.registry, known.id, link.url)) or [None]
        elif row is not None and row.sha256 == digest and row.status != "failed":
            row.last_checked = now
            db.commit()
            report.known += 1
            continue
        else:
            sid = row.source_id if row is not None and row.source_id else source_id_for(link)
            status = "changed" if row is not None and row.status in ("new", "changed") else "new"
            targets = (list(_rules_citing(deps.registry, sid, link.url)) or [None]) if status == "changed" else [None]
        suffix = ".pdf" if link.kind == "pdf" else ".html"
        try:
            store_and_ingest(db, body, suffix, sid, link.title or sid, doc_type(link), link.url, None, None, ACTOR)
            # A news page explains a law; it is searchable at once and listed for the reviewer, without a rule draft.
            drafts = [] if link.kind == "news" else [_draft(db, deps, target, sid, link, now).id for target in targets]
        except Exception as exc:  # noqa: BLE001 — recorded as failed, the run goes on
            db.rollback()
            msg = str(exc)[:300] if isinstance(exc, UploadRejected) else type(exc).__name__
            _record(db, row, link, "failed", now, sha=digest, error=msg)
            report.failed.append(WatchItem(url=link.url, title=link.title, kind=link.kind, status="failed", error=msg))
            continue
        imported += 1
        _record(db, row, link, status, now, sha=digest, source_id=sid, drafts=drafts)
        db.add(AuditLog(actor=ACTOR, action=f"watch_{status}", entity_type="knowledge_source", entity_id=sid,
                        details={"url": link.url, "drafts": drafts, "sha256": digest}))
        db.commit()
        item = WatchItem(url=link.url, title=link.title, kind=link.kind, status=status, source_id=sid, draft_ids=drafts)
        (report.new if status == "new" else report.changed).append(item)
    db.add(AuditLog(actor=ACTOR, action="watch_run", entity_type="watch", entity_id=now.strftime("%Y%m%d%H%M%S"),
                    details={"pages": report.pages, "new": len(report.new), "changed": len(report.changed),
                             "failed": len(report.failed), "known": report.known, "skipped": report.skipped}))
    db.commit()
    report.duration_ms = int((time.perf_counter() - started) * 1000)
    return report


def _record(db: Session, row: WatchedDocument | None, link: Link, status: str, now: datetime, *, sha: str | None = None,
            source_id: str | None = None, drafts: list[str] | None = None, error: str | None = None) -> None:
    if row is None:
        row = WatchedDocument(url=link.url, kind=link.kind, title=link.title or link.url, found_on=link.found_on,
                              first_seen=now)
        db.add(row)
    row.status, row.last_checked, row.error = status, now, error
    if sha:
        row.sha256 = sha
    if source_id:
        row.source_id = source_id
    if drafts:
        row.draft_ids = ",".join(drafts)
    db.commit()


def pending_update_rule_ids(db: Session, rule_ids: list[str]) -> set[str]:
    """Rules with an open draft from an imported official text (watcher or manual import): shown as «قيد المراجعة»."""
    if not rule_ids:
        return set()
    rows = db.scalars(select(RuleDraft.target_id).where(RuleDraft.target_id.in_(rule_ids),
                                                        RuleDraft.status == "draft",
                                                        RuleDraft.source_id.is_not(None)))
    return set(rows)


def default_deps(db: Session) -> WatchDeps:
    from app.api.ask import get_llm
    from app.rules.service import get_brackets, get_facts, get_registry

    s = get_settings()
    hosts = {h.strip().lower() for h in s.watch_allowed_hosts.split(",") if h.strip()}
    pages = [u.strip() for u in s.watch_urls.split(",") if u.strip()]
    return WatchDeps(registry=get_registry(), tables=get_brackets(), vocab=get_facts(), llm=get_llm(),
                     fetch=http_fetcher(hosts, s.max_upload_mb * 1024 * 1024), pages=pages, allowed_hosts=hosts,
                     max_new=s.watch_max_new)


def main() -> None:  # pragma: no cover — thin CLI
    import argparse
    import json

    from app.core.db import SessionLocal

    ap = argparse.ArgumentParser(description="Check the official ETA/MoF pages for new or changed laws.")
    ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    with SessionLocal() as db:
        report = run_watch(db, default_deps(db))
    print(json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2))


if __name__ == "__main__":  # pragma: no cover
    main()
