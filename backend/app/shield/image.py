"""Mask PII regions on an image using OCR word boxes.

Input boxes come from Tesseract (`image_to_data`): text + left/top/width/height.
Every word that overlaps a detected PII span is blacked out.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from app.shield.redact import detect


@dataclass(frozen=True)
class WordBox:
    text: str
    left: int
    top: int
    width: int
    height: int


def pii_boxes(words: list[WordBox]) -> list[WordBox]:
    """Return the boxes whose words are part of a PII match in the joined text."""
    offsets: list[tuple[int, int]] = []
    parts: list[str] = []
    pos = 0
    for w in words:
        parts.append(w.text)
        offsets.append((pos, pos + len(w.text)))
        pos += len(w.text) + 1  # joined by single spaces
    joined = " ".join(parts)
    spans = detect(joined)
    hit: list[WordBox] = []
    for w, (a, b) in zip(words, offsets):
        if any(a < s.end and s.start < b for s in spans):
            hit.append(w)
    return hit


def mask_image(image: np.ndarray, words: list[WordBox], pad: int = 2) -> tuple[np.ndarray, int]:
    """Return a copy of `image` with PII word boxes filled black, and the count masked."""
    out = image.copy()
    boxes = pii_boxes(words)
    h, w = out.shape[:2]
    for b in boxes:
        y0, y1 = max(0, b.top - pad), min(h, b.top + b.height + pad)
        x0, x1 = max(0, b.left - pad), min(w, b.left + b.width + pad)
        out[y0:y1, x0:x1] = 0
    return out, len(boxes)
