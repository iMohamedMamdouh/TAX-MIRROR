"""Arabic text normalization shared by the shield and search."""

from __future__ import annotations

import re

_DIGIT_MAP = {ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")}
_DIGIT_MAP.update({ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")})

TATWEEL = "ـ"
_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭ]")
_INVISIBLE = re.compile(r"[​-‏‪-‮⁦-⁩﻿]")


def to_ascii_digits(text: str) -> str:
    return text.translate(_DIGIT_MAP)


def normalize(text: str) -> str:
    """Length-preserving-ish normalization for PII detection.

    Converts Arabic-Indic/Persian digits to ASCII, removes tatweel and
    invisible direction marks. Spaces between digits are handled by the
    detector patterns rather than removed here, so redaction can map
    matches back onto the user's text.
    """
    text = to_ascii_digits(text)
    text = text.replace(TATWEEL, "")
    text = _INVISIBLE.sub("", text)
    return text


def normalize_for_search(text: str) -> str:
    """Aggressive folding for keyword search (not for display)."""
    text = normalize(text)
    text = _DIACRITICS.sub("", text)
    text = re.sub("[إأآٱ]", "ا", text)
    text = text.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()
