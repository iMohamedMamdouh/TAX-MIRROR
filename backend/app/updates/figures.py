"""Dates and numbers in an official text, and a check of every date/number a draft introduces.

Deterministic: the reviewer sees which values in the draft were found in the source text, which only in OCR
text (numbers unreliable), and which were not found at all (must be checked by hand before approval).
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel

from app.shield.normalize import to_ascii_digits

MONTHS = {
    "يناير": 1, "فبراير": 2, "مارس": 3, "ابريل": 4, "أبريل": 4, "إبريل": 4, "مايو": 5, "يونيو": 6, "يونية": 6,
    "يوليو": 7, "يولية": 7, "اغسطس": 8, "أغسطس": 8, "سبتمبر": 9, "اكتوبر": 10, "أكتوبر": 10, "نوفمبر": 11,
    "ديسمبر": 12,
}
_MONTH_ALT = "|".join(sorted(MONTHS, key=len, reverse=True))
_DMY = re.compile(r"(?<!\d)(\d{1,2})\s*[/\-.]\s*(\d{1,2})\s*[/\-.]\s*(\d{4})(?!\d)")
_YMD = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_WORD_DATE = re.compile(rf"(?<!\d)(\d{{1,2}})\s+(?:من\s+)?({_MONTH_ALT})\s+(?:سنة\s+|عام\s+)?(\d{{4}})")
_NUMBER = re.compile(r"(?<![\d.])(\d{1,3}(?:[,٬]\d{3})+|\d+)(?:[.٫](\d+))?")
_SCALE = re.compile(r"^\s*(مليون|مليار|ألف|الف)")
_PERCENT = re.compile(r"^\s*(%|٪|في\s*الما[ئي]ة|بالما[ئي]ة)")
_SCALES = {"مليون": Decimal(10**6), "مليار": Decimal(10**9), "ألف": Decimal(1000), "الف": Decimal(1000)}

DATE_FIELDS = {"effective_from", "effective_to", "deadline", "published_date"}
NUMBER_FIELDS = {"from_egp", "to_egp", "rate_percent", "regime_ceiling_egp", "amount_rounding_egp"}
SKIP_FIELDS = {"version", "id", "status", "reviewed_by", "reviewed_at", "accessed_at", "url", "official_service_url"}

FigureStatus = Literal["in_source", "ocr_only", "not_in_source"]


class Figure(BaseModel):
    kind: Literal["date", "number", "percent"]
    value: str  # ISO date or normalized decimal
    raw: str
    context: str
    reliable: bool = True


class DraftFigure(BaseModel):
    path: str
    kind: Literal["date", "number"]
    value: str
    status: FigureStatus
    context: str | None = None


def _context(text: str, start: int, end: int, width: int = 60) -> str:
    return " ".join(text[max(0, start - width): end + width].split())


def _norm_decimal(value: Any) -> str | None:
    try:
        d = Decimal(str(value).replace(",", "").replace("٬", ""))
    except (InvalidOperation, ValueError):
        return None
    d = d.normalize()
    return format(d, "f") if d == d.to_integral() else str(d)


def _safe_date(y: int, m: int, d: int) -> str | None:
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def extract_figures(text: str, reliable: bool = True) -> list[Figure]:
    """All dates, percentages and numbers in `text` (Arabic-Indic digits accepted)."""
    t = to_ascii_digits(text or "")
    out: list[Figure] = []
    taken: list[tuple[int, int]] = []

    def add(kind, value, m_start, m_end):
        if value is None:
            return
        taken.append((m_start, m_end))
        out.append(Figure(kind=kind, value=value, raw=t[m_start:m_end], context=_context(t, m_start, m_end),
                          reliable=reliable))

    for m in _WORD_DATE.finditer(t):
        add("date", _safe_date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1))), m.start(), m.end())
    for m in _DMY.finditer(t):
        add("date", _safe_date(int(m.group(3)), int(m.group(2)), int(m.group(1))), m.start(), m.end())
    for m in _YMD.finditer(t):
        add("date", _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3))), m.start(), m.end())
    for m in _NUMBER.finditer(t):
        if any(a <= m.start() < b for a, b in taken):
            continue
        raw = m.group(1) + (f".{m.group(2)}" if m.group(2) else "")
        value = Decimal(raw.replace(",", "").replace("٬", ""))
        end = m.end()
        tail = t[end:end + 20]
        scale = _SCALE.match(tail)
        if scale:
            value *= _SCALES[scale.group(1)]
            end += scale.end()
        kind = "percent" if _PERCENT.match(t[end:end + 15]) else "number"
        add(kind, _norm_decimal(value), m.start(), end)
    # A scale word on its own ("مليون جنيه") is one of that unit.
    for m in re.finditer(r"(?<!\d)(?<!\d )(مليون|مليار)\s+جني", t):
        add("number", _norm_decimal(_SCALES[m.group(1)]), m.start(1), m.end(1))
    return out


def _leaves(obj: Any, path: str = ""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _leaves(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            key = v.get("id") if isinstance(v, dict) and isinstance(v.get("id"), str) else str(i)
            yield from _leaves(v, f"{path}[{key}]")
    else:
        yield path, obj


def _field(path: str) -> str:
    return re.sub(r"\[[^\]]*\]", "", path).rsplit(".", 1)[-1]


def draft_figures(payload: dict, base: dict | None) -> list[tuple[str, str, str]]:
    """(path, kind, value) for every date/number the draft introduces or changes compared with `base`."""
    before = dict(_leaves(base)) if base else {}
    out = []
    for path, value in _leaves(payload):
        name = _field(path)
        if name in SKIP_FIELDS or value is None or isinstance(value, bool):
            continue
        if before.get(path) == value:
            continue
        if name in DATE_FIELDS and isinstance(value, str):
            out.append((path, "date", value[:10]))
        elif name in NUMBER_FIELDS or isinstance(value, (int, float)) or (".logic" in path and _norm_decimal(value)):
            norm = _norm_decimal(value)
            if norm is not None:
                out.append((path, "number", norm))
    return out


def check_figures(payload: dict, base: dict | None, figures: list[Figure]) -> list[DraftFigure]:
    found: dict[tuple[str, str], list[Figure]] = {}
    for f in figures:
        key = ("date" if f.kind == "date" else "number", f.value)
        found.setdefault(key, []).append(f)
    out = []
    for path, kind, value in draft_figures(payload, base):
        hits = found.get((kind, value), [])
        if any(h.reliable for h in hits):
            status: FigureStatus = "in_source"
            ctx = next(h.context for h in hits if h.reliable)
        elif hits:
            status, ctx = "ocr_only", hits[0].context
        else:
            status, ctx = "not_in_source", None
        out.append(DraftFigure(path=path, kind=kind, value=value, status=status, context=ctx))
    return out
