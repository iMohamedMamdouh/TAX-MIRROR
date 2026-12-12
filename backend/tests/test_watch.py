"""Official-update watcher: new/changed official texts are stored, ingested and drafted — never published."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.answer import models as _answer_models  # noqa: F401
from app.answer.orchestrator import AskIn, Deps, handle_ask
from app.core.config import Settings
from app.core.db import Base
from app.knowledge import models as _knowledge_models  # noqa: F401
from app.knowledge.manifest import Manifest, SourceEntry, load_manifest, save_manifest
from app.knowledge.models import KnowledgeSource
from app.rules import models as _rules_models  # noqa: F401
from app.rules.facts import load_facts
from app.rules.loader import load_rules
from app.rules.models import AuditLog, RuleVersion
from app.rules.service import get_brackets, get_facts, get_registry
from app.staff import models as _staff_models  # noqa: F401
from app.updates.models import RuleDraft, WatchedDocument
from app.updates.watch import (
    Link,
    WatchBlocked,
    WatchDeps,
    _rules_citing,
    check_url,
    extract_links,
    pending_update_rule_ids,
    run_watch,
    source_id_for,
)

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
HOSTS = {"eta.gov.eg", "www.eta.gov.eg"}
PAGE = "https://eta.gov.eg/ar/content/incentives"
NEWS = "https://eta.gov.eg/ar/news"
NEW_PDF = "https://eta.gov.eg/sites/default/files/2026-12/law.no_.160.of_.2026.pdf"
KNOWN_PDF = "https://www.eta.gov.eg/sites/default/files/2025-02/law_no.6.of_.2025.pdf"
NEWS_LAW = "https://eta.gov.eg/ar/news/qrar-wzyr-almalyt-rqm-500"


def make_pdf(text: str) -> bytes:
    """A minimal one-page PDF with a text layer (Latin text, enough for pdftotext)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{off:010d} 00000 n \n".encode() for off in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


LISTING = f"""<html><body>
<a href="/sites/default/files/2026-12/law.no_.160.of_.2026.pdf">قانون رقم 160 لسنة 2026</a>
<a href="{KNOWN_PDF}">قانون رقم 6 لسنة 2025</a>
<a href="https://evil.example.com/sites/default/files/law.pdf">ملف خارجي</a>
<a href="http://eta.gov.eg/sites/default/files/plain.pdf">بدون تشفير</a>
<a href="/ar/about">من نحن</a>
</body></html>"""
NEWS_PAGE = f"""<html><body>
<a href="{NEWS_LAW}"><span>قرار وزير المالية رقم 500 لسنة 2026 بشأن مد مهلة التسوية</span></a>
<a href="/ar/news/mwtmr-sanwy">انطلاق المؤتمر السنوي للمنتدى الأفريقي</a>
</body></html>"""


class FakeWeb:
    def __init__(self, pages: dict[str, bytes]):
        self.pages, self.calls = dict(pages), []

    def __call__(self, url: str) -> tuple[bytes, str]:
        self.calls.append(url)
        check_url(url, HOSTS)
        if url not in self.pages:
            raise OSError("404")
        return self.pages[url], url


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    known = make_pdf("Law 6 of 2025 original text " * 5)
    (tmp_path / "LAW-6-2025.pdf").write_bytes(known)
    import hashlib
    save_manifest(Manifest(sources=[SourceEntry(
        id="LAW-6-2025", title="قانون رقم 6 لسنة 2025", type="law", url=KNOWN_PDF, published_date=date(2025, 2, 12),
        accessed_date=date(2026, 12, 1), version=1, file="LAW-6-2025.pdf", sha256=hashlib.sha256(known).hexdigest(),
        status="collected")]), tmp_path / "sources.json")
    settings = Settings(corpus_dir=str(tmp_path), embedding_backend="hashing", embedding_preload=False)
    monkeypatch.setattr("app.knowledge.upload.get_settings", lambda: settings)
    monkeypatch.setattr("app.updates.watch.get_settings", lambda: settings)
    return SimpleNamespace(path=tmp_path, known=known)


def web(corpus, **extra) -> FakeWeb:
    return FakeWeb({PAGE: LISTING.encode(), NEWS: NEWS_PAGE.encode(),
                    NEW_PDF: make_pdf("Law 160 of 2026 new facilitation text " * 5),
                    KNOWN_PDF: corpus.known,
                    NEWS_LAW: "<html><body><h1>قرار وزير المالية رقم 500</h1><p>مد مهلة التسوية.</p></body></html>".encode(),
                    **extra})


def deps(fetch, pages=(PAGE, NEWS), max_new=10) -> WatchDeps:
    return WatchDeps(registry=get_registry(), tables=get_brackets(), vocab=get_facts(), llm=None, fetch=fetch,
                     pages=list(pages), allowed_hosts=HOSTS, max_new=max_new)


# ---------------------------------------------------------------- parsing and URL safety

def test_links_are_official_https_pdfs_and_law_news_only():
    links = extract_links(LISTING, PAGE, HOSTS) + extract_links(NEWS_PAGE, NEWS, HOSTS)
    assert [(lk.kind, lk.url) for lk in links] == [("pdf", NEW_PDF), ("pdf", KNOWN_PDF), ("news", NEWS_LAW)]
    assert links[2].title.startswith("قرار وزير المالية رقم 500")


@pytest.mark.parametrize("url", ["http://eta.gov.eg/x.pdf", "https://eta.gov.eg.evil.com/x.pdf",
                                 "https://169.254.169.254/latest", "file:///etc/passwd"])
def test_only_https_on_allowed_hosts(url):
    with pytest.raises(WatchBlocked):
        check_url(url, HOSTS)


def test_source_ids_are_stable_and_valid():
    assert source_id_for(Link(NEW_PDF, "", "pdf", PAGE)) == "AUTO-LAW-NO-160-OF-2026"
    assert source_id_for(Link(NEWS_LAW, "", "news", NEWS)) == "AUTO-NEWS-QRAR-WZYR-ALMALYT-RQM-500"


# ---------------------------------------------------------------- runs

def test_new_law_is_stored_ingested_and_drafted_never_published(db, corpus):
    fetch = web(corpus)
    rules_before = db.scalar(select(func.count()).select_from(RuleVersion))
    report = run_watch(db, deps(fetch), NOW)
    assert report.pages == {PAGE: "ok", NEWS: "ok"}
    assert {i.url for i in report.new} == {NEW_PDF, NEWS_LAW} and report.known == 1 and not report.failed
    assert "https://evil.example.com/sites/default/files/law.pdf" not in fetch.calls
    m = load_manifest(corpus.path / "sources.json")
    assert m.get("AUTO-LAW-NO-160-OF-2026").url == NEW_PDF and m.get("AUTO-LAW-NO-160-OF-2026").type == "law"
    assert db.get(KnowledgeSource, "AUTO-LAW-NO-160-OF-2026") is not None  # searchable by the chat at once
    drafts = db.scalars(select(RuleDraft)).all()  # one draft for the law; the news item is only listed
    assert [d.source_id for d in drafts] == ["AUTO-LAW-NO-160-OF-2026"] and drafts[0].status == "draft"
    assert db.scalar(select(WatchedDocument).where(WatchedDocument.url == NEWS_LAW)).draft_ids is None
    assert db.scalar(select(func.count()).select_from(RuleVersion)) == rules_before  # nothing published
    row = db.scalar(select(WatchedDocument).where(WatchedDocument.url == NEW_PDF))
    assert row.status == "new" and row.draft_ids and row.sha256
    assert db.scalar(select(AuditLog).where(AuditLog.action == "watch_run")).details["new"] == 2

    # Second run: nothing new, nothing re-imported.
    again = run_watch(db, deps(web(corpus)), NOW)
    assert not again.new and not again.changed and again.known == 3
    assert db.scalar(select(func.count()).select_from(RuleDraft)) == 1


def test_changed_official_file_becomes_a_new_version_with_a_draft(db, corpus):
    fetch = web(corpus, **{KNOWN_PDF: make_pdf("Law 6 of 2025 amended text " * 5)})
    report = run_watch(db, deps(fetch, pages=(PAGE,)), NOW)
    changed = [i for i in report.changed if i.url == KNOWN_PDF]
    assert changed and changed[0].source_id == "LAW-6-2025" and changed[0].draft_ids
    assert load_manifest(corpus.path / "sources.json").get("LAW-6-2025").version == 2


def test_rules_citing_a_source_are_found():
    data = Path(__file__).resolve().parents[1] / "rules_data"  # the shipped rules, not the SAMPLE copy
    real = load_rules(data / "rules", include_samples=False, facts=load_facts(data / "facts.json"))
    ids = _rules_citing(real, "LAW-153-2026", "https://www.eta.gov.eg/sites/default/files/2026-08/law.no_.153.of_.2026.pdf")
    assert ids == ["LAW153-2026-LISTED-SECURITIES-STAMP"]
    assert "LAW6-2025-SIMPLIFIED" in _rules_citing(real, "LAW-6-2025", KNOWN_PDF)


def test_a_page_or_file_failure_does_not_stop_the_run(db, corpus):
    fetch = web(corpus)
    del fetch.pages[NEWS]
    del fetch.pages[NEW_PDF]
    report = run_watch(db, deps(fetch), NOW)
    assert report.pages[NEWS].startswith("error") and report.pages[PAGE] == "ok"
    assert [i.url for i in report.failed] == [NEW_PDF]
    assert db.scalar(select(WatchedDocument).where(WatchedDocument.url == NEW_PDF)).status == "failed"


def test_import_limit_per_run(db, corpus):
    report = run_watch(db, deps(web(corpus), max_new=1), NOW)
    assert len(report.new) == 1 and report.skipped == 1


# ---------------------------------------------------------------- the chat says an update is under review

def test_chat_flags_a_rule_with_an_official_update_under_review(db):
    d = Deps(llm=None, embedder=None, index=None, registry=get_registry(), vocab=get_facts())
    q = "عندي ورشة ومش متسجل وإيرادي أقل من 20 مليون، عايز أعرف عن النظام المبسط"

    def answered(text):
        a = handle_ask(db, AskIn(text=text), d, as_of=date(2026, 6, 1), now=NOW)
        while a.status == "clarify" and a.clarifying_question and a.clarifying_question.fact:
            cq = a.clarifying_question
            a = handle_ask(db, AskIn(session_id=a.session_id, answer={"fact": cq.fact, "value": cq.values[0]}), d,
                           as_of=date(2026, 6, 1), now=NOW)
        return a

    first = answered(q)
    assert first.status == "answered", first.summary
    rid = first.rule_ids[0]
    assert "قيد المراجعة" not in first.summary
    db.add(RuleDraft(id="DTEST1", kind="rule", target_id=rid, base_version=1, source_id="AUTO-LAW-NO-160-OF-2026",
                     proposed_by="template", payload={}, quotes=[], reference_cases=[], status="draft"))
    db.commit()
    assert pending_update_rule_ids(db, [rid]) == {rid}
    second = answered(q)
    assert "قيد المراجعة" in second.summary and second.status == "answered"
    db.get(RuleDraft, "DTEST1").status = "approved"
    db.commit()
    assert pending_update_rule_ids(db, [rid]) == set()


# ---------------------------------------------------------------- staff API (reviewer only)

def test_watch_api_lists_documents_and_runs_for_reviewers(db, corpus, monkeypatch):
    from fastapi.testclient import TestClient

    from app.api import staff as staff_api
    from app.core.db import get_db
    from app.main import app
    from app.staff import auth
    from app.staff.models import StaffUser
    from app.updates import watch as watch_mod

    for role in ("staff", "reviewer"):
        db.add(StaffUser(email=f"{role}@example.com", display_name=role, role=role,
                         password_hash=auth.hash_password("correct-horse-battery")))
    db.commit()
    monkeypatch.setattr(watch_mod, "default_deps", lambda _db: deps(web(corpus)))
    staff_api._login_limiter.reset()
    app.dependency_overrides[get_db] = lambda: db
    try:
        c = TestClient(app)

        def h(role):
            r = c.post("/api/staff/login", json={"email": f"{role}@example.com", "password": "correct-horse-battery"})
            return {"Authorization": f"Bearer {r.json()['token']}"}

        assert c.post("/api/staff/updates/watch/run", headers=h("staff")).status_code == 403
        r = c.post("/api/staff/updates/watch/run", headers=h("reviewer"))
        assert r.status_code == 200 and len(r.json()["new"]) == 2
        rows = c.get("/api/staff/updates/watch?status=new", headers=h("reviewer")).json()
        assert {x["url"] for x in rows} == {NEW_PDF, NEWS_LAW}
        assert next(x for x in rows if x["url"] == NEW_PDF)["draft_ids"]
    finally:
        app.dependency_overrides.clear()
