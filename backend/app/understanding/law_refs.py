"""Laws and decrees named by number in a question ("قانون رقم 6 لسنة 2025", "قانون 6/2025", "law 6 of 2025", or spelled
out as speech-to-text writes it: "قانون ستة لسنة الفين خمسة وعشرين").

Deterministic: numbers are parsed, never guessed, so a question about one law is never answered with another.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.shield.normalize import normalize_for_search


@dataclass(frozen=True)
class LawRef:
    kind: str  # law | decree
    number: int
    year: int | None = None


# ---------------------------------------------------------------- spelled-out numbers (Egyptian + standard forms)

_WORDS: dict[int, str] = {
    1: "واحد", 2: "اتنين اثنين اثنان", 3: "تلاته ثلاثه تلات ثلاث", 4: "اربعه اربع", 5: "خمسه خمس", 6: "سته ست",
    7: "سبعه سبع", 8: "تمانيه ثمانيه تمن ثماني ثمان", 9: "تسعه تسع", 10: "عشره عشر",
    11: "حداشر", 12: "اتناشر", 13: "تلتاشر تلاتاشر", 14: "اربعتاشر", 15: "خمستاشر", 16: "ستاشر", 17: "سبعتاشر",
    18: "تمنتاشر", 19: "تسعتاشر",
    20: "عشرين عشرون", 30: "تلاتين ثلاثين ثلاثون", 40: "اربعين اربعون", 50: "خمسين خمسون", 60: "ستين ستون",
    70: "سبعين سبعون", 80: "تمانين ثمانين ثمانون", 90: "تسعين تسعون",
    100: "ميه مايه", 200: "ميتين مايتين مايتان", 300: "تلتميه تلاتميه ثلاثمايه", 400: "ربعميه اربعميه اربعمايه",
    500: "خمسميه خمسمايه", 600: "ستميه ستمايه", 700: "سبعميه سبعمايه", 800: "تمنميه تمانميه ثمانمايه",
    900: "تسعميه تسعمايه", 1000: "الف", 2000: "الفين الفان",
}
_VALUE = {w: n for n, words in _WORDS.items() for w in words.split()}


def _word_value(token: str) -> int | None:
    if token in _VALUE:
        return _VALUE[token]
    return _VALUE.get(token[1:]) if token.startswith("و") else None


def _magnitude(n: int) -> int:
    return 1 if n < 20 else 10 if n < 100 else 100 if n < 1000 else 1000


def digits_for_words(norm: str) -> str:
    """Replace runs of number words with digits: "ميتين اربعه وستين" → "264". One run holds at most one word per
    magnitude (units may come before or after the tens), so two numbers in a row are not added together."""
    out: list[str] = []
    total, seen = 0, set()

    def flush() -> None:
        nonlocal total, seen
        if seen:
            out.append(str(total))
        total, seen = 0, set()

    for tok in norm.split():
        value = _word_value(tok)
        if value is None:
            flush()
            out.append(tok)
            continue
        mag = _magnitude(value)
        if mag in seen or (mag >= 100 and any(m < mag for m in seen)):
            flush()
        total += value
        seen.add(mag)
    flush()
    return " ".join(out)


# ---------------------------------------------------------------- references

_LAW = r"[وفبلك]?(?:ال|لل)?(?:قانون|قوانين)|law|act|[ka2q]anoo?n|2anoon"
_DECREE = r"[وفبلك]?(?:ال|لل)?(?:قرار|تعليمات)|decree|decision|instructions?"
_KIND = rf"(?<!\w)(?:(?P<law>{_LAW})|(?P<decree>{_DECREE}))(?!\w)"
_YEAR_WORD = r"(?:لسنه|سنه|لعام|عام|بتاع سنه|of|for|lesanet|lsanet|lesanat|sanat|sanet)"
# Up to five words may stand between the kind and the number ("قرار وزير المالية رقم 420"), but no digit and no
# second kind word.
_GAP = rf"(?:\s+(?!(?:{_LAW}|{_DECREE})(?!\w))[^\s\d]+){{0,5}}?\s+"
_WITH_YEAR = re.compile(rf"{_KIND}{_GAP}(?P<n>\d{{1,4}})\s*(?:{_YEAR_WORD}\s*|/\s*)(?P<y>\d{{4}}|\d{{2}})(?![\d.,/]?\d)")
_NO_YEAR = re.compile(rf"{_KIND}\s+(?:(?:رقم|number|no\.?|ra2am)\s+)?(?P<n>\d{{1,4}})(?![\d.,/%]*\d)(?!\s*(?:%|مليون|الف|الاف|"
                      rf"جنيه|في الميه|million|percent|egp|{_YEAR_WORD}(?!\w)))(?!\w)")


def _year(raw: str) -> int:
    y = int(raw)
    if y >= 100:
        return y
    return 2000 + y if y < 50 else 1900 + y


def find_law_refs(text: str) -> list[LawRef]:
    """References in reading order, without duplicates. A reference without a year counts only for "قانون N"."""
    norm = digits_for_words(normalize_for_search(text).replace("،", " ").replace("؟", " "))
    found: list[tuple[int, LawRef]] = []
    taken: list[tuple[int, int]] = []
    for m in _WITH_YEAR.finditer(norm):
        year = _year(m["y"])
        if 1900 <= year <= 2100:
            found.append((m.start(), LawRef("law" if m["law"] else "decree", int(m["n"]), year)))
            taken.append(m.span())
    for m in _NO_YEAR.finditer(norm):
        if m["law"] and not any(a <= m.start() < b for a, b in taken):
            found.append((m.start(), LawRef("law", int(m["n"]))))
    return list(dict.fromkeys(ref for _, ref in sorted(found, key=lambda f: f[0])))
