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


# ---------------------------------------------------------------- Franco-Arabic (Arabizi)

_LATIN_WORD = re.compile(r"[A-Za-z0-9']+")
# Digits used as Arabic letters inside Latin words: 2=ء 3=ع 5=خ 6=ط 7=ح 8=ق 9=ص
_FRANCO_DIGIT_WORD = re.compile(r"^(?=.*[A-Za-z])(?=.*[235679])[A-Za-z235679']{2,}$")
_FRANCO_WORDS = {
    "ana", "enta", "enty", "inta", "ezay", "ezzay", "izay", "leh", "lih", "msh", "mesh", "mish", "mosh",
    "momken", "mumkin", "keda", "kda", "kaman", "bas", "ya3ni", "yani", "3ayez", "3awez", "ayez", "awez",
    "3andy", "3ndy", "andy", "3andi", "fe", "fi", "feh", "fih", "eh", "ehh", "aih", "el", "elly", "elli",
    "law", "lw", "wala", "walla", "tab", "tayeb", "7aga", "haga", "ma3", "m3", "bta3", "beta3", "betaa",
    "darayeb", "dareeba", "dariba", "dareebeya", "tashilat", "tasheelat", "warsha", "ma7al", "sherka",
    "esmy", "esmi", "ismi", "ra2am", "ra2my", "raqamy", "rakamy", "3enwany", "da5ly", "dakhly",
    "akher", "akhir", "emta", "imta", "lel", "lil", "taswiya", "taswya", "nezam", "nizam", "mobasat", "mubasat",
    "shroot", "shorot", "soghayar", "soghayara", "sogayar", "metsagel", "mesagel", "negara", "nagara", "wara2",
    "ma3ad", "me3ad", "mi3ad", "yenfa3", "yenfa3ny", "a2adem", "aqadem", "ezzay", "dlwa2ty", "delwa2ty",
}


def is_franco(text: str) -> bool:
    """Heuristic: Latin-script Egyptian Arabic. Mixed Arabic/Franco also counts."""
    words = [w.lower() for w in _LATIN_WORD.findall(text) if not w.isdigit()]
    if not words:
        return False
    hits = sum(1 for w in words if w in _FRANCO_WORDS or _FRANCO_DIGIT_WORD.match(w))
    return hits >= 2 or (hits == 1 and len(words) <= 3)


_MASK = re.compile(r"\[[^\[\]]{0,40}مخفي[^\[\]]{0,10}\]")


def detect_input_language(text: str) -> str:
    """'ar' for Arabic script, 'franco' for Arabizi, 'en' otherwise. Answer language: ar for ar/franco."""
    t = _MASK.sub(" ", normalize(text))  # the shield's Arabic masks ("[رقم قومي مخفي]") are not the user's language
    arabic_words = len(re.findall(r"[\u0621-\u064A]{2,}", t))
    latin = sum(len(w) for w in _LATIN_WORD.findall(t) if not w.isdigit())
    # Egyptians often mix English words into Arabic; foreign investors rarely type Arabic script.
    if arabic_words >= 2 or (arabic_words and not latin):
        return "ar"
    if is_franco(t):
        return "franco"
    return "en" if latin else "ar"
