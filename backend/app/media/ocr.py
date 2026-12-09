"""Document intake: photo or PDF → shielded text + a masked preview, for the user to confirm.

Images are decoded from memory and never written to disk. A PDF is written to a private temp file only
for poppler, and deleted as soon as it has been read. Text layers (pdftotext) are used when they are good;
otherwise pages are rasterized and OCR'd.

OCR pipeline: grayscale → upscale small photos → denoise → flatten uneven lighting → deskew (projection
profile) → Otsu threshold → Tesseract ara+eng with word boxes. The shield then runs on the text, and every
word box that belongs to a PII match is blacked out on the preview image.

The raw (unshielded) text never leaves this module: `process_document` returns shielded text only.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field

import cv2
import numpy as np

from app.knowledge.extract import clean_text, pdf_page_count, pdftotext_page, text_quality
from app.media.tempfiles import ephemeral_dir, ephemeral_file
from app.media.validate import UploadRejected, image_size
from app.shield.image import WordBox, pii_boxes
from app.shield.redact import Finding, redact

TARGET_WIDTH = 1800
PREVIEW_MAX_WIDTH = 1000
MIN_CONFIDENCE = 30
MAX_TEXT_CHARS = 2000


@dataclass
class OCRWord:
    box: WordBox
    conf: float
    line_key: tuple[int, int, int, int]


@dataclass
class DocumentResult:
    text: str  # shielded
    findings: list[Finding]
    preview_png: bytes | None  # masked, downscaled; first page only
    pages: int
    method: str  # text_layer | ocr
    mean_confidence: float | None
    masked_boxes: int
    truncated: bool = False
    warnings: list[str] = field(default_factory=list)

    def preview_data_url(self) -> str | None:
        if self.preview_png is None:
            return None
        return "data:image/png;base64," + base64.b64encode(self.preview_png).decode("ascii")


# ---------------------------------------------------------------- image preprocessing

def _deskew_angle(binary_inv: np.ndarray, limit: float = 15.0, step: float = 0.5) -> float:
    """Angle (degrees) that maximizes the variance of row sums: text lines become sharp peaks."""
    small = binary_inv
    if small.shape[1] > 800:
        f = 800 / small.shape[1]
        small = cv2.resize(small, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    h, w = small.shape
    centre = (w / 2, h / 2)
    best, best_score = 0.0, -1.0
    for angle in np.arange(-limit, limit + step / 2, step):
        m = cv2.getRotationMatrix2D(centre, float(angle), 1.0)
        rotated = cv2.warpAffine(small, m, (w, h), flags=cv2.INTER_NEAREST, borderValue=0)
        score = float(np.var(rotated.sum(axis=1, dtype=np.float64)))
        if score > best_score:
            best, best_score = float(angle), score
    return best


def _rotate(img: np.ndarray, angle: float) -> np.ndarray:
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(img, m, (nw, nh), flags=cv2.INTER_CUBIC, borderValue=255)


def preprocess(gray: np.ndarray) -> tuple[np.ndarray, float]:
    """→ (binary image ready for OCR, deskew angle applied)."""
    if gray.shape[1] < TARGET_WIDTH * 0.75:
        f = TARGET_WIDTH / gray.shape[1]
        gray = cv2.resize(gray, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    gray = cv2.fastNlMeansDenoising(gray, h=10)
    # flatten shadows / uneven phone lighting: divide by a heavily blurred background
    k = max(31, (min(gray.shape) // 20) | 1)
    background = cv2.medianBlur(cv2.dilate(gray, np.ones((7, 7), np.uint8)), min(k, 255))
    flat = cv2.divide(gray, background, scale=255)
    _, binary = cv2.threshold(flat, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    angle = _deskew_angle(255 - binary)
    if abs(angle) >= 0.5:
        binary = _rotate(binary, angle)
    return binary, angle


def ocr_words(binary: np.ndarray) -> list[OCRWord]:
    import pytesseract

    d = pytesseract.image_to_data(binary, lang="ara+eng", config="--psm 3",
                                  output_type=pytesseract.Output.DICT)
    words: list[OCRWord] = []
    for i, raw in enumerate(d["text"]):
        text = clean_text(raw or "").strip()
        conf = float(d["conf"][i])
        if not text or conf < 0:
            continue
        words.append(OCRWord(WordBox(text, d["left"][i], d["top"][i], d["width"][i], d["height"][i]), conf,
                             (d["page_num"][i], d["block_num"][i], d["par_num"][i], d["line_num"][i])))
    return words


def words_to_text(words: list[OCRWord]) -> str:
    lines: list[str] = []
    current: tuple | None = None
    block: tuple | None = None
    for w in words:
        if w.line_key != current:
            if block is not None and w.line_key[:3] != block:
                lines.append("")
            lines.append(w.box.text)
            current, block = w.line_key, w.line_key[:3]
        else:
            lines[-1] += " " + w.box.text
    return "\n".join(lines).strip()


def _preview(binary: np.ndarray, words: list[OCRWord]) -> tuple[bytes, int]:
    hits = pii_boxes([w.box for w in words])
    img = cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)
    h, w = img.shape[:2]
    for b in hits:
        cv2.rectangle(img, (max(0, b.left - 3), max(0, b.top - 3)),
                      (min(w - 1, b.left + b.width + 3), min(h - 1, b.top + b.height + 3)), (0, 0, 0), -1)
    if w > PREVIEW_MAX_WIDTH:
        f = PREVIEW_MAX_WIDTH / w
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", img)
    return (buf.tobytes() if ok else b""), len(hits)


def _ocr_gray(gray: np.ndarray) -> tuple[str, list[OCRWord], np.ndarray]:
    binary, _angle = preprocess(gray)
    words = ocr_words(binary)
    return words_to_text(words), words, binary


# ---------------------------------------------------------------- entry points

def _decode_image(data: bytes, fmt: str, max_pixels: int) -> np.ndarray:
    size = image_size(data, fmt)
    if size is None:
        raise UploadRejected("unreadable_image", 422)
    if size[0] * size[1] > max_pixels:
        raise UploadRejected("image_too_large", 413)
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)  # applies EXIF orientation
    if img is None:
        raise UploadRejected("unreadable_image", 422)
    return img


def _finish(raw_text: str, words_per_page: list[list[OCRWord]], preview: tuple[bytes, int] | None, pages: int,
            method: str) -> DocumentResult:
    raw_text = raw_text.strip()
    truncated = len(raw_text) > MAX_TEXT_CHARS
    if truncated:
        raw_text = raw_text[:MAX_TEXT_CHARS]
    shielded, findings = redact(raw_text)  # nothing unshielded leaves this function
    confs = [w.conf for ws in words_per_page for w in ws]
    warnings = []
    if not shielded.strip():
        warnings.append("no_text")
    mean = round(sum(confs) / len(confs), 1) if confs else None
    if mean is not None and mean < 60:
        warnings.append("low_confidence")
    return DocumentResult(text=shielded, findings=findings, preview_png=preview[0] if preview else None,
                          pages=pages, method=method, mean_confidence=mean,
                          masked_boxes=preview[1] if preview else 0, truncated=truncated, warnings=warnings)


def process_image(data: bytes, fmt: str, max_pixels: int) -> DocumentResult:
    gray = _decode_image(data, fmt, max_pixels)
    text, words, binary = _ocr_gray(gray)
    return _finish(text, [words], _preview(binary, words), 1, "ocr")


def process_pdf(data: bytes, max_pages: int, dpi: int = 200) -> DocumentResult:
    import subprocess

    with ephemeral_file(data, ".pdf") as path:  # deleted when the block ends, errors included
        try:
            pages = pdf_page_count(path)
        except Exception as exc:  # noqa: BLE001
            raise UploadRejected("unreadable_pdf", 422) from exc
        if pages < 1:
            raise UploadRejected("unreadable_pdf", 422)
        if pages > max_pages:
            raise UploadRejected("too_many_pages", 413)
        layer = [clean_text(pdftotext_page(path, p)) for p in range(1, pages + 1)]
        joined = "\n\n".join(layer)
        if joined.strip() and text_quality(joined) >= 0.85:
            return _finish(joined, [], None, pages, "text_layer")
        texts, all_words, preview = [], [], None
        with ephemeral_dir() as d:
            subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-png", str(path), str(d / "p")],
                           check=True, capture_output=True, timeout=120)
            for img_path in sorted(d.glob("p*.png")):
                gray = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
                img_path.unlink()
                if gray is None:
                    continue
                text, words, binary = _ocr_gray(gray)
                texts.append(text)
                all_words.append(words)
                if preview is None:
                    preview = _preview(binary, words)
        return _finish("\n\n".join(texts), all_words, preview, pages, "ocr")


def process_document(data: bytes, fmt: str, max_pixels: int, max_pages: int) -> DocumentResult:
    if fmt == "pdf":
        return process_pdf(data, max_pages)
    return process_image(data, fmt, max_pixels)
