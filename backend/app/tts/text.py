"""What the «استمع» button reads, built deterministically from the answer the server already produced.

Read: the summary, the clarifying question and its options, the steps, the estimate notice and the
disclaimer (rule 5: every answer ends with it, spoken too). Never read: extracted/OCR text, transcripts,
citations' URLs, anything the user typed. Dates are written out in words so a voice does not spell
"2026-07-15" digit by digit. The result passes the PII shield once more (defence in depth).

The text is signed (HMAC) so POST /api/tts only ever synthesizes text this server built: the endpoint is
not a free "speak anything" proxy, and no user input reaches a TTS provider.
"""

from __future__ import annotations

import hashlib
import hmac
import re

from app.answer.schema import ESTIMATE_NOTICE, Answer
from app.shield.redact import redact

SPEAKABLE_STATUSES = {"answered", "clarify", "handoff", "out_of_scope"}

_MONTHS = {
    "ar": ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر",
           "ديسمبر"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"],
}
_ORDINALS_AR = ["الأولى", "الثانية", "الثالثة", "الرابعة", "الخامسة", "السادسة", "السابعة", "الثامنة", "التاسعة",
                "العاشرة"]
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_URL = re.compile(r"https?://\S+")
_MARKUP = re.compile(r"[*_#`>|•●▪◦]+")
_ISOLATES = re.compile("[⁦-⁩‎‏‪-‮]")
_SPACES = re.compile(r"[ \t]+")
_SENTENCE_END = re.compile(r"[.!?؟。]\s")
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([.,،؛:!?؟])")


def _date_words(m: re.Match, lang: str) -> str:
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return m.group(0)
    return f"{d} {_MONTHS[lang][mo - 1]} {y}"


def clean(text: str, lang: str) -> str:
    text = _ISOLATES.sub("", text)
    text = _URL.sub("", text)
    text = _ISO_DATE.sub(lambda m: _date_words(m, lang), text)
    text = _MARKUP.sub(" ", text)
    if lang == "ar":
        text = text.replace("EGP", "جنيه").replace("%", " في المئة")
    lines = [_SPACE_BEFORE_PUNCT.sub(r"\1", _SPACES.sub(" ", ln)).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _sentence(text: str) -> str:
    text = text.strip()
    return text if not text or text[-1] in ".!?؟:،," else text + "."


def _step_label(i: int, lang: str) -> str:
    if lang == "ar":
        return f"الخطوة {_ORDINALS_AR[i]}" if i < len(_ORDINALS_AR) else f"الخطوة {i + 1}"
    return f"Step {i + 1}"


def _truncate(body: str, limit: int) -> str:
    if len(body) <= limit:
        return body
    cut = body[:limit]
    ends = [m.end() for m in _SENTENCE_END.finditer(cut + " ")]
    return (cut[:ends[-1]] if ends else cut).rstrip()


def build_speech_text(a: Answer, max_chars: int = 1500) -> str | None:
    """The speakable text of an answer, or None when there is nothing to read (confirmation steps)."""
    if a.status not in SPEAKABLE_STATUSES:
        return None
    lang = a.language
    parts: list[str] = []
    if a.summary.strip():
        parts.append(_sentence(a.summary))
    q = a.clarifying_question
    if q and q.text.strip() and q.text.strip() not in a.summary:
        parts.append(_sentence(q.text))
    if q and q.options:
        label = "الاختيارات" if lang == "ar" else "Options"
        parts.append(_sentence(f"{label}: " + ("، " if lang == "ar" else ", ").join(q.options)))
    if a.steps:
        parts.append("الخطوات:" if lang == "ar" else "Steps:")
        parts += [f"{_step_label(i, lang)}: {_sentence(s)}" for i, s in enumerate(a.steps) if s.strip()]
    if a.estimate:
        parts.append(_sentence(a.estimate.notice or ESTIMATE_NOTICE[lang]))
    disclaimer = clean(a.disclaimer, lang)
    body = clean("\n".join(parts), lang)
    body = _truncate(body, max(0, max_chars - len(disclaimer) - 1))
    text = f"{body}\n{disclaimer}".strip()
    text, _ = redact(text)
    return text or None


def signing_key(secret: str, explicit: str = "") -> bytes:
    if explicit:
        return explicit.encode()
    return hmac.new(secret.encode(), b"tax-mirror/tts/v1", hashlib.sha256).digest()


def sign(key: bytes, text: str, lang: str) -> str:
    return hmac.new(key, f"v1|{lang}|{text}".encode(), hashlib.sha256).hexdigest()[:40]


def verify(key: bytes, text: str, lang: str, token: str) -> bool:
    return hmac.compare_digest(sign(key, text, lang), token or "")
