"""RFC 5545 calendar file for a deadline, with a reminder 7 days before (and one the day before).

Built from the engine's deadline (rule) or from a date read from a letter. It carries no personal data: the
summary is the facilitation title (or a generic "date in a Tax Authority letter"), the description is the
official source and the disclaimer.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

PRODID = "-//TAX MIRROR//Deadline reminder//AR"
REMINDER_DAYS = 7


def _escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace(";", "\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n"))


def _fold(line: str) -> str:
    """Fold content lines at 75 octets without splitting a UTF-8 character (RFC 5545 §3.1)."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 75:
            out.append(cur)
            cur, size = " ", 1
        cur += ch
        size += n
    out.append(cur)
    return "\r\n".join(out)


def deadline_ics(uid: str, day: date, summary: str, description: str, url: str | None = None,
                 now: datetime | None = None) -> bytes:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    alarm_text = _escape(summary)
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{PRODID}", "CALSCALE:GREGORIAN", "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        f"DTSTAMP:{stamp}",
        f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
        f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
        f"SUMMARY:{_escape(summary)}",
        f"DESCRIPTION:{_escape(description)}",
        *([f"URL:{url}"] if url else []),
        "TRANSP:TRANSPARENT",
        "BEGIN:VALARM", "ACTION:DISPLAY", f"TRIGGER:-P{REMINDER_DAYS}D", f"DESCRIPTION:{alarm_text}", "END:VALARM",
        "BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-P1D", f"DESCRIPTION:{alarm_text}", "END:VALARM",
        "END:VEVENT", "END:VCALENDAR",
    ]
    return ("\r\n".join(_fold(x) for x in lines) + "\r\n").encode("utf-8")
