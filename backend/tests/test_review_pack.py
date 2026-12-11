"""Review packs: official text next to an empty form, nothing filled in."""

from pathlib import Path

from app.knowledge.extract import PageText
from app.knowledge.manifest import load_manifest
from app.knowledge.review_pack import PACKS, render_pack, write_packs

CORPUS = Path(__file__).resolve().parents[1] / "corpus"


def fake_extract(corpus_dir, source_id, file, text_layer):
    method = "ocr" if text_layer == "needs_ocr" else ("html" if text_layer == "html" else "text_layer")
    return [PageText(i, f"نص {source_id} صفحة {i}", method) for i in range(1, 300)]


def test_every_pack_source_is_collected_in_the_manifest():
    m = load_manifest(CORPUS / "sources.json")
    for pack in PACKS:
        for ref in pack.sources:
            s = m.get(ref.source_id)
            assert s is not None and s.is_available and (CORPUS / s.file).is_file(), ref.source_id


def test_render_marks_ocr_and_limits_page_ranges():
    m = load_manifest(CORPUS / "sources.json")
    text = render_pack(PACKS[0], m, CORPUS, fake_extract)
    assert "غير موثوقة" in text  # DECREE-420 is OCR
    assert "صفحة 247" in text and "صفحة 246" not in text.split("ETA-SERVICES-GUIDE-V2 —")[1].split("###")[0]
    assert "reviewed_by:" in text


def test_forms_are_empty(tmp_path):
    m = load_manifest(CORPUS / "sources.json")
    for p in write_packs(tmp_path, m, CORPUS, fake_extract):
        form = p.read_text(encoding="utf-8").split("## النموذج")[1].split("## النصوص")[0]
        for line in form.splitlines():
            if line.startswith(("effective_from:", "reviewed_by:", "deadline:", "method:")):
                assert "20" not in line  # no date or value pre-filled
