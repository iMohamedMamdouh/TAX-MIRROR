"""PII shield: detect and mask personal data before ANY LLM call, log or DB write.

Findings carry only the type and a count — never the value.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from app.shield.normalize import normalize

# Token shown in place of each PII type.
TOKENS = {
    "national_id": "[رقم قومي مخفي]",
    "tax_id": "[رقم تسجيل ضريبي مخفي]",
    "phone": "[رقم هاتف مخفي]",
    "email": "[بريد إلكتروني مخفي]",
    "iban": "[رقم حساب مخفي]",
    "card": "[رقم بطاقة مخفي]",
    "long_number": "[رقم مخفي]",
    "name": "[اسم مخفي]",
    "address": "[عنوان مخفي]",
}

TYPE_LABELS = {
    "ar": {
        "national_id": "رقمًا قوميًا",
        "tax_id": "رقم تسجيل ضريبي",
        "phone": "رقم هاتف",
        "email": "بريدًا إلكترونيًا",
        "iban": "رقم حساب بنكي",
        "card": "رقم بطاقة",
        "long_number": "رقمًا طويلًا قد يكون شخصيًا",
        "name": "اسمًا شخصيًا",
        "address": "عنوانًا تفصيليًا",
    },
    "en": {
        "national_id": "a national ID number",
        "tax_id": "a tax registration number",
        "phone": "a phone number",
        "email": "an email address",
        "iban": "a bank account number",
        "card": "a card number",
        "long_number": "a long number that may be personal",
        "name": "a personal name",
        "address": "a detailed address",
    },
}


@dataclass(frozen=True)
class Finding:
    type: str
    count: int


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    type: str


# --- patterns (applied to normalized text) ---------------------------------

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){10,30}\b")
# A run of digits optionally separated by single spaces, dashes, dots or slashes.
_DIGIT_RUN = re.compile(r"(?<![\d])(?:\+|00)?\d(?:[ \-./]{0,2}\d){6,}(?![\d])")
_CURRENCY_AFTER = re.compile(
    r"^\s*(?:جنيه|جنية|ج\.م|ج م|مليون|الف|ألف|دولار|يورو|EGP|LE|L\.E|pounds?|USD|EUR|million|thousand)",
    re.IGNORECASE,
)
_CURRENCY_BEFORE = re.compile(r"(?:EGP|LE|USD|EUR|\$|€)\s*$", re.IGNORECASE)
# Turnover/amount words shortly before a number ("دخلي 250000000") mark it as an amount,
# unless an identifier cue is also there ("رقم التسجيل").
_AMOUNT_CONTEXT = re.compile(
    r"(?:دخل|إيراد|ايراد|مبيعات|بنبيع|ببيع|حجم الأعمال|حجم الاعمال|رأس المال|راس المال|أرباح|ارباح|"
    r"turnover|revenue|sales|income|profit|da5l|dakhl|mabe3at)",
    re.IGNORECASE,
)
_ID_CONTEXT = re.compile(r"(?:رقم|الرقم|قومي|تسجيل|بطاقة|هوية|\bid\b|tax|trn|ra2m|raqam|rakam)", re.IGNORECASE)

# Names after explicit cues. Captures 1–3 following words.
_AR_WORD = r"[ء-ي]{2,}"
_NAME_CUES_AR = re.compile(
    rf"(?:(?:أنا|انا)\s+)?(?:اسمي|إسمي|أسمي|اسمى|إسمى)\s+(?:هو\s+)?({_AR_WORD}(?:\s+{_AR_WORD}){{0,2}})"
)
_NAME_STOP_AR = {
    "صاحب", "عندي", "عندى", "وعندي", "و", "في", "من", "عايز", "عاوز", "بشتغل", "شغال", "وشغال",
    "وانا", "وأنا", "انا", "أنا", "عن", "على", "ليا", "لي", "هل", "ممكن",
}
# Cue is case-insensitive; the first name word may be lowercase, further words must be capitalized.
_NAME_CUES_EN = re.compile(r"(?i:\bmy name is|\bi am called|\bi'm called)\s+([A-Za-z][a-z]+(?:\s+[A-Z][a-z]+){0,2})")
# Franco-Arabic cues ("esmy Ahmed", "ana esmi mahmoud"): the name is the next 1–2 Latin words.
_NAME_CUES_FRANCO = re.compile(r"(?i:\b(?:esmy|esmi|ismi|asmy|2esmy|esmee))\s+([A-Za-z]{2,}(?:\s+[A-Z][a-z]+)?)")
_FRANCO_NAME_STOP = {"w", "wa", "we", "3andy", "3ndy", "andy", "ana", "msh", "mesh", "and", "fe", "fi"}
_ADDRESS_CUES = re.compile(
    r"(?:عنواني|عنوانى|ساكن في|ساكنة في|بسكن في|my address is|i live at|3enwany|3nwany|sakn fe|saken fi)\s+([^\n،,.؟?!]{3,60})",
    re.IGNORECASE,
)


def _classify_digits(raw: str) -> str | None:
    """Classify a digit run (with its original separators) into a PII type."""
    has_plus = raw.startswith("+") or raw.startswith("00")
    groups = [g for g in re.split(r"[ \-./]+", raw.lstrip("+")) if g]
    digits = "".join(groups)
    if digits.startswith("00"):
        digits = digits[2:]
    n = len(digits)

    # Egyptian mobile: 01[0125]xxxxxxxx, or 201[0125]xxxxxxxx (with +/00), or 1[0125]xxxxxxxx.
    if re.fullmatch(r"01[0125]\d{8}", digits):
        return "phone"
    if re.fullmatch(r"201[0125]\d{8}", digits) and (has_plus or n == 12):
        return "phone"
    if re.fullmatch(r"1[0125]\d{8}", digits) and len(groups) <= 3:
        return "phone"
    # National ID: 14 digits, century 2/3 + YYMMDD. Any separators allowed.
    if n == 14:
        if re.fullmatch(r"[23]\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{7}", digits):
            return "national_id"
        return "long_number"
    # Tax registration number: 9 digits, contiguous or 3-3-3.
    if n == 9 and ([len(g) for g in groups] in ([9], [3, 3, 3])):
        return "tax_id"
    # Card-like sequences.
    if 13 <= n <= 19 and (len(groups) == 1 or all(len(g) == 4 for g in groups[:-1])):
        return "card"
    if n >= 10 and len(groups) == 1:
        return "long_number"
    return None


_SEP = re.compile(r"[ \-./]+")


def _classify_run(norm: str, run_start: int, run: str) -> list[tuple[int, int, str]]:
    """Classify a digit run; if the whole run is not PII, try contiguous sub-runs of its groups.

    Handles a stray number glued to an ID by spaces, e.g. "fe 2 29001011234567".
    """
    groups = [(m.start() + run_start, m.end() + run_start) for m in re.finditer(r"\+?\d+", run)]
    if not groups:
        return []

    def kind_of(i: int, j: int) -> str | None:
        return _classify_digits(norm[groups[i][0] : groups[j][1]])

    def solve(i: int, j: int) -> list[tuple[int, int, str]]:
        if i > j:
            return []
        for size in range(j - i + 1, 0, -1):  # longest window first
            for a in range(i, j - size + 2):
                b = a + size - 1
                k = kind_of(a, b)
                if k:
                    return solve(i, a - 1) + [(groups[a][0], groups[b][1], k)] + solve(b + 1, j)
        return []

    return solve(0, len(groups) - 1)


def _looks_like_amount(norm: str, start: int, end: int) -> bool:
    if _CURRENCY_AFTER.match(norm[end:]) or _CURRENCY_BEFORE.search(norm[:start]):
        return True
    before = norm[max(0, start - 30) : start]
    return bool(_AMOUNT_CONTEXT.search(before)) and not _ID_CONTEXT.search(before)


def detect(text: str) -> list[Span]:
    """Return non-overlapping PII spans over normalize(text)."""
    norm = normalize(text)
    spans: list[Span] = []

    def add(start: int, end: int, kind: str) -> None:
        for s in spans:
            if start < s.end and s.start < end:
                return
        spans.append(Span(start, end, kind))

    for m in _EMAIL.finditer(norm):
        add(m.start(), m.end(), "email")
    for m in _IBAN.finditer(norm):
        if sum(ch.isdigit() for ch in m.group()) >= 10:
            add(m.start(), m.end(), "iban")
    for m in _DIGIT_RUN.finditer(norm):
        for start, end, kind in _classify_run(norm, m.start(), m.group()):
            if kind in ("tax_id", "long_number") and _looks_like_amount(norm, start, end):
                continue
            add(start, end, kind)
    for m in _NAME_CUES_AR.finditer(norm):
        words = m.group(1).split()
        kept = []
        for w in words:
            if w in _NAME_STOP_AR:
                break
            kept.append(w)
        if kept:
            start = m.start(1)
            end = start + len(" ".join(kept))
            add(start, end, "name")
    for m in _NAME_CUES_EN.finditer(norm):
        add(m.start(1), m.end(1), "name")
    for m in _NAME_CUES_FRANCO.finditer(norm):
        words = m.group(1).split()
        if words and words[0].lower() not in _FRANCO_NAME_STOP:
            kept = [words[0]] + [w for w in words[1:2] if w.lower() not in _FRANCO_NAME_STOP]
            add(m.start(1), m.start(1) + len(" ".join(kept)), "name")
    for m in _ADDRESS_CUES.finditer(norm):
        add(m.start(1), m.end(1), "address")
    return sorted(spans, key=lambda s: s.start)


def redact(text: str) -> tuple[str, list[Finding]]:
    """Mask PII. Returns (redacted_text, findings). Findings hold type+count only.

    The returned text is the normalized form (ASCII digits, no tatweel) with
    PII replaced by tokens.
    """
    if not text:
        return text, []
    norm = normalize(text)
    spans = detect(text)
    out = []
    pos = 0
    for s in spans:
        out.append(norm[pos : s.start])
        out.append(TOKENS[s.type])
        pos = s.end
    out.append(norm[pos:])
    counts = Counter(s.type for s in spans)
    findings = [Finding(type=t, count=c) for t, c in sorted(counts.items())]
    return "".join(out), findings


def redaction_notice(findings: list[Finding], lang: str = "ar") -> str | None:
    if not findings:
        return None
    lang = "en" if lang == "en" else "ar"
    labels = [TYPE_LABELS[lang][f.type] for f in findings]
    if lang == "ar":
        joined = "، و".join(labels)
        return f"لاحظنا {joined} في رسالتك وتم إخفاؤه؛ لسنا بحاجة إليه لمساعدتك."
    joined = ", and ".join(labels)
    return f"We noticed {joined} in your message and hid it; we don't need it to help you."


def contains_pii(text: str) -> bool:
    return bool(detect(text))
