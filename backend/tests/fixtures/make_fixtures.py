"""Regenerate the synthetic "photographed question" used by the OCR tests (needs Pillow with raqm).

    python tests/fixtures/make_fixtures.py

The national ID and phone below are fake (checksums/prefixes only look plausible) and exist to prove masking.
"""

from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
LINES = [
    "السلام عليكم",
    "انا عندي ورشة نجارة صغيرة ومش متسجل",
    "هل ينفع استفيد من النظام المبسط؟",
    "الرقم القومي 29001011234567",
    "موبايل 01012345678",
]


def main() -> None:
    img = Image.new("L", (1400, 620), 245)
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 46)
    for i, line in enumerate(LINES):
        draw.text((1340, 40 + i * 110), line, font=font, fill=20, anchor="ra", direction="rtl", language="ar")
    a = np.array(img).astype(np.float32)
    # phone-photo look: uneven lighting, slight rotation, noise, blur, JPEG
    gradient = np.linspace(0.75, 1.0, a.shape[1])[None, :]
    a = a * gradient
    h, w = a.shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), 3.0, 1.0)
    a = cv2.warpAffine(a, m, (w, h), borderValue=230)
    rng = np.random.default_rng(7)
    a = np.clip(a + rng.normal(0, 8, a.shape), 0, 255).astype(np.uint8)
    a = cv2.GaussianBlur(a, (3, 3), 0)
    cv2.imwrite(str(HERE / "photo_question.jpg"), a, [cv2.IMWRITE_JPEG_QUALITY, 80])


if __name__ == "__main__":
    main()
