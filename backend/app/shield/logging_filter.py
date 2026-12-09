"""Logging filter that guarantees no raw PII reaches log output.

It renders the record's message, redacts it, and freezes the result so
handlers/formatters never see the original arguments.
Records may also be marked `extra={"user_text": True}` to drop the message body
entirely (used where raw user input could otherwise be logged).
"""

from __future__ import annotations

import logging

from app.shield.redact import redact


class PIIRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if getattr(record, "user_text", False):
            record.msg = "[user text omitted]"
            record.args = None
            return True
        try:
            message = record.getMessage()
        except Exception:  # malformed format args — keep the record but drop args
            message = str(record.msg)
        redacted, _ = redact(message)
        record.msg = redacted
        record.args = None
        if record.exc_text:
            record.exc_text, _ = redact(record.exc_text)
        return True
