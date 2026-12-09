"""Text extraction from official PDFs/HTML.

Order of trust for a source's text:
1. ``corpus/transcripts/<SOURCE_ID>.txt`` — a human-verified transcription (pages split by form feed).
2. The PDF text layer via poppler ``pdftotext`` (keeps numbers in the right order; PyMuPDF reversed
   Arabic-Indic numbers such as ``٢٠٢٥`` → ``٥٢٠٢`` on the official gazette PDFs).
3. Tesseract OCR (ara) after OpenCV preprocessing, for scanned pages or a broken text layer.

OCR reads Arabic words well but misreads Arabic-Indic digits, so OCR text is flagged
``numbers_reliable=False``: it can be retrieved and quoted as wording, never as a source of numbers.
"""

from __future__ import annotations

import html as html_lib
import re
import shutil
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.shield.normalize import to_ascii_digits

Method = Literal["text_layer", "ocr", "html", "verified_transcript"]


@dataclass(frozen=True)
class PageText:
    page: int  # 1-based
    text: str
    method: Method

    @property
    def numbers_reliable(self) -> bool:
        return self.method != "ocr"


class ExtractionError(RuntimeError):
    pass


# ---------------------------------------------------------------- cleaning

_BIDI = re.compile(r"[​-‏‪-‮⁦-⁩﻿؜]")
_PUA = re.compile(r"[-]")
_TATWEEL = "ـ"
_ARABIC_LETTER = re.compile(r"[ء-ي]")
_LATIN_LETTER = re.compile(r"[A-Za-z]")
_SPACES = re.compile(r"[ \t ]+")
# "(3)" stored visually as ")3(" or ") (3" in RTL gazette PDFs.
_MIRRORED_NUM = re.compile(r"\)\s*\(?\s*(\d+%?)\s*\(")
_OPEN_PAREN_NUM = re.compile(r"\)\s*\((\d+%?)")
_PERCENT_FIRST = re.compile(r"[٪%]\s*(\d+(?:[.,]\d+)?)")
# Removing direction marks can glue a number to the next word ("6لسنة").
_DIGIT_LETTER = re.compile(r"(\d)([\u0621-\u064a])")
_LETTER_DIGIT = re.compile(r"([\u0621-\u064a])(\d)")


def clean_text(raw: str) -> str:
    """Display-safe cleanup: NFKC (folds Arabic presentation forms), drop bidi/private-use marks,
    tatweel, ASCII digits, repair mirrored parentheses and leading percent signs, tidy spaces."""
    t = unicodedata.normalize("NFKC", raw)
    t = _BIDI.sub("", t)
    t = _PUA.sub("", t)
    t = t.replace(_TATWEEL, "")
    t = to_ascii_digits(t)
    t = _DIGIT_LETTER.sub(r"\1 \2", t)
    t = _LETTER_DIGIT.sub(r"\1 \2", t)
    t = _PERCENT_FIRST.sub(r"\1%", t)
    t = _MIRRORED_NUM.sub(r"(\1)", t)
    t = _OPEN_PAREN_NUM.sub(r"(\1)", t)
    lines = [_SPACES.sub(" ", ln).strip() for ln in t.splitlines()]
    out: list[str] = []
    for ln in lines:
        if ln or (out and out[-1]):
            out.append(ln)
    return "\n".join(out).strip()


def text_quality(text: str) -> float:
    """Share of letters that are Arabic or Latin. Broken font encodings score near 0."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 40:
        return 0.0
    good = sum(1 for c in letters if _ARABIC_LETTER.match(c) or _LATIN_LETTER.match(c))
    return good / len(letters)


def arabic_share(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if _ARABIC_LETTER.match(c)) / len(letters)


# ---------------------------------------------------------------- PDF

def _require(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise ExtractionError(f"{binary} not found; install poppler-utils / tesseract-ocr")
    return path


def pdf_page_count(path: Path) -> int:
    out = subprocess.run([_require("pdfinfo"), str(path)], capture_output=True, text=True, check=True).stdout
    m = re.search(r"^Pages:\s+(\d+)", out, re.M)
    if not m:
        raise ExtractionError(f"cannot read page count of {path.name}")
    return int(m.group(1))


def pdftotext_page(path: Path, page: int) -> str:
    res = subprocess.run(
        [_require("pdftotext"), "-q", "-enc", "UTF-8", "-f", str(page), "-l", str(page), str(path), "-"],
        capture_output=True, check=True,
    )
    return res.stdout.decode("utf-8", errors="replace")


def _preprocess(image_path: Path):
    import cv2  # local import: optional heavy dependency

    img = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise ExtractionError(f"cannot read rendered page {image_path.name}")
    img = cv2.fastNlMeansDenoising(img, h=10)
    _, img = cv2.threshold(img, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return img


def ocr_page(path: Path, page: int, dpi: int = 300) -> str:
    import pytesseract

    _require("tesseract")
    with tempfile.TemporaryDirectory() as tmp:
        prefix = Path(tmp) / "p"
        subprocess.run(
            [_require("pdftoppm"), "-r", str(dpi), "-f", str(page), "-l", str(page), "-png", str(path), str(prefix)],
            capture_output=True, check=True,
        )
        images = sorted(Path(tmp).glob("p*.png"))
        if not images:
            raise ExtractionError(f"pdftoppm rendered nothing for page {page}")
        return pytesseract.image_to_string(_preprocess(images[0]), lang="ara+eng", config="--psm 6")


def extract_pdf(path: Path, force_ocr: bool = False, allow_ocr: bool = True, dpi: int = 300) -> list[PageText]:
    pages: list[PageText] = []
    for p in range(1, pdf_page_count(path) + 1):
        text = "" if force_ocr else clean_text(pdftotext_page(path, p))
        if text and text_quality(text) >= 0.85:
            pages.append(PageText(p, text, "text_layer"))
            continue
        if not allow_ocr:
            continue
        pages.append(PageText(p, clean_text(ocr_page(path, p, dpi)), "ocr"))
    return [pg for pg in pages if pg.text]


# ---------------------------------------------------------------- HTML

_DROP_BLOCKS = re.compile(r"<(script|style|noscript|header|footer|nav|svg|form)\b.*?</\1>", re.S | re.I)
_BLOCK_TAGS = re.compile(r"</?(p|div|br|li|tr|h[1-6]|section|article|table)\b[^>]*>", re.I)
_TAG = re.compile(r"<[^>]+>")
_BODY_MARKERS = ("field--name-body", "<article", "<main")


def _main_region(html: str) -> str:
    for marker in _BODY_MARKERS:
        i = html.find(marker)
        if i != -1:
            return html[html.rfind("<", 0, i + 1):]
    return html


def extract_html(path: Path) -> list[PageText]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    region = _DROP_BLOCKS.sub(" ", _main_region(raw))
    text = _TAG.sub(" ", _BLOCK_TAGS.sub("\n", region))
    text = clean_text(html_lib.unescape(text))
    return [PageText(1, text, "html")] if text else []


# ---------------------------------------------------------------- dispatcher

def transcript_path(corpus_dir: Path, source_id: str) -> Path:
    return corpus_dir / "transcripts" / f"{source_id}.txt"


def extract_source(
    corpus_dir: Path,
    source_id: str,
    file: str,
    text_layer: str | None,
    allow_ocr: bool = True,
    dpi: int = 300,
) -> list[PageText]:
    tp = transcript_path(corpus_dir, source_id)
    if tp.is_file():
        parts = tp.read_text(encoding="utf-8").split("\f")
        return [PageText(i, clean_text(t), "verified_transcript") for i, t in enumerate(parts, 1) if t.strip()]
    path = corpus_dir / file
    if not path.is_file():
        raise ExtractionError(f"missing corpus file {file}")
    suffix = path.suffix.lower()
    if suffix in (".html", ".htm"):
        return extract_html(path)
    if suffix == ".pdf":
        return extract_pdf(path, force_ocr=text_layer == "needs_ocr", allow_ocr=allow_ocr, dpi=dpi)
    if suffix == ".txt":
        return [PageText(1, clean_text(path.read_text(encoding="utf-8")), "text_layer")]
    raise ExtractionError(f"unsupported corpus file type {suffix}")
