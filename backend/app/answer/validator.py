"""Citation/number validator for composed answers.

Every number (including the parts of a date) in the model's text must appear in the engine output or in a
retrieved chunk whose numbers are reliable (not OCR). Arabic-Indic digits and thousands separators are
normalized first. Spelled-out quantities ("خمس سنوات", "مليون") must also appear in the sources.
"""

from __future__ import annotations

import json
import re

from app.shield.normalize import to_ascii_digits

_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# Spelled-out quantities the composer must not use instead of digits.
_SPELLED = re.compile(
    r"(?<!\w)(?:ثلاث|اربع|أربع|خمس|ست|سبع|ثمان|تسع|عشر|عشرين|ثلاثين|اربعين|أربعين|خمسين|ستين|سبعين|ثمانين|تسعين|"
    r"مائة|مئة|مائتي|ألف|الف|آلاف|مليون|ملايين|مليار)(?:ة|ون|ين|ا)?(?!\w)"
)


def canonical_numbers(text: str) -> set[str]:
    out: set[str] = set()
    for m in _NUMBER.finditer(to_ascii_digits(text)):
        tok = m.group(0)
        # 20,000,000 → 20000000 ; 1.5 stays 1.5 ; 1,5 (decimal comma) → 1.5
        if re.fullmatch(r"\d{1,3}(?:,\d{3})+", tok):
            tok = tok.replace(",", "")
        elif re.fullmatch(r"\d+,\d+", tok):
            tok = tok.replace(",", ".")
        out.add(tok.lstrip("0") or "0")
        # date parts: 2025-12-31 is matched as three numbers by the regex already
    return out


def allowed_numbers(engine_payload: object, chunk_texts: list[str]) -> set[str]:
    text = json.dumps(engine_payload, ensure_ascii=False, default=str) + "\n" + "\n".join(chunk_texts)
    return canonical_numbers(text) | {m.group(0) for m in _SPELLED.finditer(text)}


def find_violations(texts: list[str], allowed: set[str]) -> list[str]:
    bad: list[str] = []
    for t in texts:
        for n in sorted(canonical_numbers(t)):
            if n not in allowed:
                bad.append(n)
        for m in _SPELLED.finditer(t):
            if m.group(0) not in allowed:
                bad.append(m.group(0))
    return bad
