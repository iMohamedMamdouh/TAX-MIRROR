import json
import shutil
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import BACKEND_DIR, Settings
from app.core.db import Base, get_db
from app.knowledge import models  # noqa: F401  register tables
from app.knowledge.chunk import MAX_WORDS, article_label, chunk_pages
from app.knowledge.embeddings import HashingEmbedder
from app.knowledge.extract import (
    PageText,
    clean_text,
    extract_html,
    extract_pdf,
    extract_source,
    text_quality,
)
from app.knowledge.ingest import ingest_all, ingest_source
from app.knowledge.manifest import Manifest, SourceEntry, load_manifest, sha256_file
from app.knowledge.models import KnowledgeChunk, KnowledgeSource
from app.knowledge.search import KnowledgeIndex, invalidate_index, stem, tokenize
from app.knowledge.spans import check_spans
from app.main import app
from app.rules.schema import Rule
from app.rules import models as _rules_models  # noqa: F401

REAL_CORPUS = BACKEND_DIR / "corpus"
HAS_POPPLER = shutil.which("pdftotext") is not None
needs_poppler = pytest.mark.skipif(not HAS_POPPLER, reason="poppler-utils not installed")

LAW_TEXT = """قانون رقم 99 لسنة 2099 بشأن اختبار
مادة (1)
يقصد بالمشروعات الصغيرة في تطبيق أحكام هذا القانون المشروعات التي لا يتجاوز حجم أعمالها السنوي الحد المقرر.
مادة (2)
تلتزم المشروعات بتقديم الإقرار الضريبي السنوي على النموذج المعد لذلك خلال المواعيد القانونية.
المادة الثالثة
لا تسري أحكام هذا القانون على أنشطة الاستشارات المهنية التي يتحقق 90% من حجم أعمالها من عميل واحد.
"""

FAQ_HTML = """<html><head><script>var x = "مادة سرية";</script></head><body><nav>القائمة الرئيسية</nav>
<div class="field--name-body"><p>ما هو حد التسجيل في ضريبة القيمة المضافة؟</p>
<p>حد التسجيل الإلزامي هو 500 ألف جنيه.</p></div><footer>حقوق النشر</footer></body></html>"""


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    invalidate_index()
    yield session
    session.close()
    invalidate_index()


@pytest.fixture
def corpus(tmp_path: Path) -> tuple[Path, Manifest]:
    (tmp_path / "web").mkdir()
    (tmp_path / "TEST-LAW-99.txt").write_text(LAW_TEXT, encoding="utf-8")
    (tmp_path / "web" / "TEST-FAQ.html").write_text(FAQ_HTML, encoding="utf-8")
    entries = [
        SourceEntry(id="TEST-LAW-99", title="قانون اختبار 99", type="law", url="https://example.test/law99.pdf",
                    published_date=date(2099, 1, 1), file="TEST-LAW-99.txt", status="collected", text_layer="ok"),
        SourceEntry(id="TEST-FAQ", title="أسئلة شائعة", type="web_page", url="https://example.test/faq",
                    file="web/TEST-FAQ.html", status="collected", text_layer="html"),
        SourceEntry(id="TEST-MISSING", title="مصدر لم يجمع", type="law"),
    ]
    for e in entries:
        if e.file:
            e.sha256 = sha256_file(tmp_path / e.file)
    manifest = Manifest(sources=entries)
    (tmp_path / "sources.json").write_text(json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False),
                                           encoding="utf-8")
    return tmp_path, manifest


@pytest.fixture
def embedder():
    return HashingEmbedder()


@pytest.fixture
def ingested(db, corpus, embedder):
    path, manifest = corpus
    report = ingest_all(db, path, manifest, embedder)
    assert report.failed == {}
    return db


def _index(db, embedder):
    return KnowledgeIndex.build(db, embedder.name)


# ---------------------------------------------------------------- cleaning / extraction

def test_clean_text_repairs_gazette_artifacts():
    assert clean_text("مادة )‪(۳‬") == "مادة (3)"
    assert clean_text(")(٪٩٠ على الأقل") == "(90%) على الأقل"
    assert clean_text("بالمادة )\n۱۲\n(") == "بالمادة (12)"
    # presentation forms (NFKC), tatweel, private-use glyphs, bidi marks
    assert clean_text("ﻗﺎﻧﻮﻥ الضـــريبة‏") == "قانون الضريبة"


def test_text_quality_flags_broken_encoding():
    assert text_quality("قانون الضريبة على الدخل " * 5) > 0.95
    assert text_quality("ÿÿ14ÿ5ÿÿÿÿ553ÿÿ ÿ-.#/0ÿ)12345,0ÿ60704890ÿ!0-:;< " * 5) < 0.5
    assert text_quality("قصير") == 0.0


def test_extract_html_keeps_body_only(tmp_path):
    f = tmp_path / "faq.html"
    f.write_text(FAQ_HTML, encoding="utf-8")
    [page] = extract_html(f)
    assert "500 ألف جنيه" in page.text and "حد التسجيل" in page.text
    assert "سرية" not in page.text and "القائمة الرئيسية" not in page.text and "حقوق النشر" not in page.text
    assert page.method == "html" and page.numbers_reliable


def test_verified_transcript_overrides_file(corpus):
    path, _ = corpus
    (path / "transcripts").mkdir()
    (path / "transcripts" / "TEST-LAW-99.txt").write_text("مادة (1)\nنص مراجع\fمادة (2)\nصفحة ثانية",
                                                        encoding="utf-8")
    pages = extract_source(path, "TEST-LAW-99", "TEST-LAW-99.txt", "ok")
    assert [p.method for p in pages] == ["verified_transcript"] * 2
    assert [p.page for p in pages] == [1, 2]
    assert all(p.numbers_reliable for p in pages)


@needs_poppler
def test_pdftotext_keeps_numbers_in_order_on_official_pdf():
    pages = extract_pdf(REAL_CORPUS / "LAW-6-2025.pdf", allow_ocr=False)
    text = "\n".join(p.text for p in pages)
    assert "قانون رقم 6 لسنة 2025" in text
    assert "(90%)" in text  # PyMuPDF produced "09%" here
    assert "12 فبراير" in text.replace("فبرایر", "فبراير")


@needs_poppler
def test_broken_text_layer_is_not_trusted():
    # Law 206/2020's embedded text is garbage glyphs; without OCR nothing must be returned.
    assert extract_pdf(REAL_CORPUS / "LAW-206-2020.pdf", allow_ocr=False) == []


# ---------------------------------------------------------------- chunking

@pytest.mark.parametrize("line,label", [
    ("مادة (3)", "مادة 3"),
    ("مادة 12", "مادة 12"),
    ("( المادة الثانية )", "المادة الثانية"),
    ("المادة الأولى", "المادة الأولى"),
    ("مادة (56) مكررا", "مادة 56 مكررا"),
    ("ماده 7", "مادة 7"),
])
def test_article_heading_detection(line, label):
    assert article_label(line) == label


@pytest.mark.parametrize("line", ["المادة الأولى من هذا القانون تنص على كذا وكذا", "مادة خام", "نص عادي"])
def test_article_heading_rejects_sentences(line):
    assert article_label(line) is None


def test_chunks_follow_articles_and_pages():
    pages = [PageText(1, "تمهيد القانون\nمادة (1)\nنص المادة الأولى", "text_layer"),
             PageText(2, "تكملة المادة الأولى\nمادة (2)\nنص الثانية", "ocr")]
    chunks = chunk_pages(pages)
    assert [c.article for c in chunks] == [None, "مادة 1", "مادة 2"]
    assert (chunks[1].page_start, chunks[1].page_end) == (1, 2)
    assert chunks[1].numbers_reliable is False  # spans an OCR page
    assert chunks[0].numbers_reliable is True
    assert chunks[2].method == "ocr"


def test_long_article_is_windowed_with_overlap():
    body = " ".join(f"كلمة{i}" for i in range(MAX_WORDS * 2 + 10))
    chunks = chunk_pages([PageText(1, f"مادة (5)\n{body}", "text_layer")])
    assert len(chunks) >= 2 and all(c.article == "مادة 5" for c in chunks)
    first, second = chunks[0].text.split(), chunks[1].text.split()
    assert len(first) == MAX_WORDS
    assert first[-1] in second  # overlap


def test_no_headings_falls_back_to_windows():
    body = " ".join(["نص"] * (MAX_WORDS + 100))
    chunks = chunk_pages([PageText(1, body, "html")])
    assert len(chunks) == 2 and all(c.article is None for c in chunks)


# ---------------------------------------------------------------- embeddings / tokens

def test_hashing_embedder_is_deterministic_and_normalized(embedder):
    a = embedder.embed(["الحوافز الضريبية للمشروعات"])
    b = embedder.embed(["الحوافز الضريبية للمشروعات"])
    assert np.array_equal(a, b)
    assert abs(float(np.linalg.norm(a[0])) - 1.0) < 1e-5
    near = embedder.embed_one("حوافز ضريبية للمشروعات الصغيرة")
    far = embedder.embed_one("weather forecast tomorrow")
    assert float(a[0] @ near) > float(a[0] @ far)


def test_light_stemming_and_normalization():
    assert stem("والتيسيرات") == stem("التيسيرات") == stem("تيسيرات")
    assert tokenize("الإقرار الضريبى") == tokenize("الاقرار الضريبي")
    assert "في" not in tokenize("في القانون")


# ---------------------------------------------------------------- ingest + search

def test_ingest_creates_sources_and_chunks(ingested):
    src = ingested.get(KnowledgeSource, "TEST-LAW-99")
    assert src.chunk_count == 4 and src.ocr_pages == 0 and src.published_date == date(2099, 1, 1)
    arts = ingested.scalars(select(KnowledgeChunk.article).where(KnowledgeChunk.source_id == "TEST-LAW-99")
                            .order_by(KnowledgeChunk.chunk_index)).all()
    assert arts == [None, "مادة 1", "مادة 2", "المادة الثالثة"]
    assert ingested.get(KnowledgeSource, "TEST-MISSING") is None


def test_known_phrase_is_top_hit(ingested, embedder):
    hits = _index(ingested, embedder).search("تلتزم المشروعات بتقديم الإقرار الضريبي السنوي", embedder, k=3)
    assert hits[0].source_id == "TEST-LAW-99" and hits[0].article == "مادة 2"
    assert hits[0].url == "https://example.test/law99.pdf" and hits[0].title == "قانون اختبار 99"


@pytest.mark.parametrize("query,source,article", [
    ("الاستشارات المهنيه", "TEST-LAW-99", "المادة الثالثة"),  # taa-marbuta folded
    ("حد التسجيل في القيمة المضافة", "TEST-FAQ", None),
    ("حجم الأعمال السنوى للمشروعات الصغيرة", "TEST-LAW-99", "مادة 1"),
])
def test_keyword_variants_find_right_chunk_in_top3(ingested, embedder, query, source, article):
    hits = _index(ingested, embedder).search(query, embedder, k=3)
    assert any(h.source_id == source and h.article == article for h in hits)


def test_search_is_deterministic_and_filterable(ingested, embedder):
    idx = _index(ingested, embedder)
    q = "المشروعات الصغيرة"
    assert idx.search(q, embedder) == idx.search(q, embedder)
    only_faq = idx.search(q, embedder, source_ids={"TEST-FAQ"})
    assert only_faq and {h.source_id for h in only_faq} == {"TEST-FAQ"}
    assert idx.search(q, embedder, source_ids={"NOPE"}) == []
    assert idx.search("   ", embedder) == []


def test_keyword_only_when_embedding_model_differs(ingested, embedder):
    class Other(HashingEmbedder):
        name = "other-model"

    idx = KnowledgeIndex.build(ingested, "other-model")
    assert idx.vectors is None
    hits = idx.search("الاستشارات المهنية", Other(), k=1)
    assert hits[0].article == "المادة الثالثة" and hits[0].vector_score == 0.0


def test_reingest_is_skipped_unless_changed(db, corpus, embedder):
    path, manifest = corpus
    first = ingest_all(db, path, manifest, embedder)
    again = ingest_all(db, path, manifest, embedder)
    assert set(first.ingested) == {"TEST-LAW-99", "TEST-FAQ"}
    assert again.ingested == [] and "TEST-LAW-99" in again.skipped

    (path / "TEST-LAW-99.txt").write_text(LAW_TEXT + "\nمادة (4)\nيعمل بهذا القانون من اليوم التالي لنشره.",
                                          encoding="utf-8")
    third = ingest_all(db, path, manifest, embedder)
    assert third.ingested == ["TEST-LAW-99"]
    assert db.get(KnowledgeSource, "TEST-LAW-99").chunk_count == 5


def test_sources_dropped_from_manifest_are_removed(db, corpus, embedder):
    path, manifest = corpus
    ingest_all(db, path, manifest, embedder)
    manifest.sources = [s for s in manifest.sources if s.id != "TEST-FAQ"]
    ingest_all(db, path, manifest, embedder)
    assert db.get(KnowledgeSource, "TEST-FAQ") is None
    assert not db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.source_id == "TEST-FAQ")).all()


def test_missing_file_is_reported_not_raised(db, corpus, embedder):
    path, manifest = corpus
    (path / "TEST-LAW-99.txt").unlink()
    report = ingest_all(db, path, manifest, embedder)
    assert "TEST-LAW-99" in report.failed and "TEST-FAQ" in report.ingested


@needs_poppler
def test_real_law_phrase_returns_right_article(db, embedder):
    manifest = load_manifest(REAL_CORPUS / "sources.json")
    ingest_source(db, REAL_CORPUS, manifest.get("LAW-6-2025"), embedder, allow_ocr=False)
    ingest_source(db, REAL_CORPUS, manifest.get("LAW-5-2025"), embedder, allow_ocr=False)
    idx = _index(db, embedder)
    hits = idx.search("أنشطة الاستشارات المهنية التى يتحقق 90% على الأقل من حجم أعمالها", embedder, k=3)
    assert any(h.source_id == "LAW-6-2025" and h.article == "مادة 4" for h in hits)
    assert hits[0].url.startswith("https://eta.gov.eg/")


# ---------------------------------------------------------------- source_spans

def _rule_with_spans(spans):
    return Rule.model_validate({
        "id": "SAMPLE-SPANS", "version": 1, "status": "published", "regime": "simplified",
        "title_ar": "اختبار", "title_en": "test", "effective_from": "2025-01-01",
        "source": {"title": "x", "article": "1", "url": "https://example.test"},
        "conditions": [{"id": "C1", "label_ar": "x", "logic": {"fact": "a", "op": "eq", "value": "b"}}],
        "source_spans": spans,
    })


def test_span_checker_statuses(ingested):
    rule = _rule_with_spans([
        {"source_id": "TEST-LAW-99", "article": "مادة 2", "quote_ar": "تلتزم المشروعات بتقديم الإقرار الضريبى"},
        {"source_id": "TEST-LAW-99", "article": "مادة 1", "quote_ar": "أنشطة الاستشارات المهنية"},
        {"source_id": "TEST-LAW-99", "article": "مادة 2", "quote_ar": "نص غير موجود في القانون"},
        {"source_id": "TEST-MISSING", "article": "مادة 1", "quote_ar": "أي نص"},
    ])
    statuses = [c.status for c in check_spans(ingested, [rule])]
    assert statuses == ["ok", "article_mismatch", "quote_not_found", "source_not_ingested"]


def test_span_found_only_in_ocr_text_needs_review(db, embedder, tmp_path):
    db.add(KnowledgeSource(source_id="OCR-DOC", title="ممسوح", type="law", sha256="x", embedding_model="m",
                           chunk_count=1, ocr_pages=1))
    db.add(KnowledgeChunk(source_id="OCR-DOC", chunk_index=0, article="مادة 1", page_start=1, page_end=1,
                          text="يكون تقديم الطلب على النموذج", text_norm="", extraction="ocr",
                          numbers_reliable=False, embedding_model="m", embedding=[0.0]))
    db.commit()
    rule = _rule_with_spans([{"source_id": "OCR-DOC", "article": "1", "quote_ar": "تقديم الطلب"}])
    assert check_spans(db, [rule])[0].status == "ocr_only"


# ---------------------------------------------------------------- manifest

def test_real_manifest_is_valid():
    manifest = load_manifest(REAL_CORPUS / "sources.json")
    assert manifest.get("LAW-6-2025").is_available
    for s in manifest.sources:
        if s.is_available:
            assert (REAL_CORPUS / s.file).is_file(), s.id


def test_manifest_rejects_path_like_ids():
    with pytest.raises(ValueError):
        SourceEntry(id="../etc/passwd", title="x", type="law")


# ---------------------------------------------------------------- API

@pytest.fixture
def api(ingested, corpus, monkeypatch):
    path, _ = corpus
    settings = Settings(corpus_dir=str(path), admin_api_token="s3cret-token", embedding_backend="hashing",
                        embedding_preload=False)
    monkeypatch.setattr("app.api.knowledge.get_settings", lambda: settings)
    monkeypatch.setattr("app.knowledge.upload.get_settings", lambda: settings)
    app.dependency_overrides[get_db] = lambda: ingested
    yield TestClient(app), path
    app.dependency_overrides.clear()


def test_search_endpoint(api):
    client, _ = api
    r = client.get("/api/knowledge/search", params={"q": "الإقرار الضريبي السنوي", "k": 3})
    assert r.status_code == 200
    body = r.json()
    assert body["hits"][0]["article"] == "مادة 2" and body["vector_search"] is True
    assert body["query_redacted"] is False


def test_search_endpoint_shields_pii(api):
    client, _ = api
    r = client.get("/api/knowledge/search", params={"q": "رقمي القومي 29001011234567 الإقرار الضريبي"})
    assert r.status_code == 200 and r.json()["query_redacted"] is True


def test_sources_endpoint(api):
    client, _ = api
    ids = [s["source_id"] for s in client.get("/api/knowledge/sources").json()]
    assert ids == ["TEST-FAQ", "TEST-LAW-99"]


def test_admin_upload_requires_token(api, monkeypatch):
    client, _ = api
    files = {"file": ("x.txt", "مادة (1)\nنص".encode(), "text/plain")}
    data = {"source_id": "TEST-NEW-1", "title": "قرار جديد"}
    assert client.post("/admin/corpus", files=files, data=data).status_code == 401
    assert client.post("/admin/corpus", files=files, data=data,
                       headers={"X-Admin-Token": "wrong"}).status_code == 401
    disabled = Settings(admin_api_token="")
    monkeypatch.setattr("app.api.knowledge.get_settings", lambda: disabled)
    # Without ADMIN_API_TOKEN only a staff JWT (reviewer/admin) is accepted.
    assert client.post("/admin/corpus", files=files, data=data,
                       headers={"X-Admin-Token": "anything"}).status_code == 401


def test_admin_upload_ingests_without_restart(api):
    client, path = api
    text = "قرار رقم 1 لسنة 2099\nمادة (1)\nيعفى المشروع الجديد من رسم القيد في السجل الخاص بالاختبار."
    r = client.post("/admin/corpus", headers={"X-Admin-Token": "s3cret-token"},
                    files={"file": ("decree.txt", text.encode(), "text/plain")},
                    data={"source_id": "TEST-DECREE-1", "title": "قرار اختبار", "type": "ministerial_decree",
                          "published_date": "2099-02-01"})
    assert r.status_code == 200, r.text
    assert r.json()["chunks"] == 2 and r.json()["version"] == 1
    manifest = load_manifest(path / "sources.json")
    assert manifest.get("TEST-DECREE-1").status == "collected"
    assert manifest.get("TEST-DECREE-1").sha256 == sha256_file(path / "TEST-DECREE-1.txt")

    hits = client.get("/api/knowledge/search", params={"q": "رسم القيد في السجل الخاص"}).json()["hits"]
    assert hits[0]["source_id"] == "TEST-DECREE-1"

    # same id, new content -> version bump
    r2 = client.post("/admin/corpus", headers={"X-Admin-Token": "s3cret-token"},
                     files={"file": ("decree.txt", (text + " معدل").encode(), "text/plain")},
                     data={"source_id": "TEST-DECREE-1", "title": "قرار اختبار"})
    assert r2.json()["version"] == 2


@pytest.mark.parametrize("filename,content,source_id,code", [
    ("x.exe", b"MZ", "TEST-OK-1", 415),
    ("x.pdf", b"not a pdf", "TEST-OK-1", 415),
    ("x.txt", "نص".encode(), "../../evil", 422),
    ("x.txt", "نص".encode(), "lowercase-id", 422),
])
def test_admin_upload_validation(api, filename, content, source_id, code):
    client, _ = api
    r = client.post("/admin/corpus", headers={"X-Admin-Token": "s3cret-token"},
                    files={"file": (filename, content, "application/octet-stream")},
                    data={"source_id": source_id, "title": "عنوان"})
    assert r.status_code == code


def test_exact_quote_always_ranks_first_and_is_flagged(ingested, embedder):
    hits = _index(ingested, embedder).search("بتقديم الإقرار الضريبي السنوي على النموذج المعد", embedder, k=3)
    assert hits[0].article == "مادة 2" and hits[0].phrase_match
    assert not any(h.phrase_match for h in hits[1:])


def test_vector_score_is_absolute_and_bounded(ingested, embedder):
    hits = _index(ingested, embedder).search("الاستشارات المهنية", embedder, k=5)
    assert all(0.0 <= h.vector_score <= 1.0 for h in hits)
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


def test_colloquial_filler_words_are_ignored_by_keyword_search():
    assert tokenize("ينفع ايه اللي عندي") == []
