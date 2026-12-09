"""Per-call usage records: tokens, latency, provider. NEVER prompt or output text."""

from __future__ import annotations

import contextvars
import logging
import threading
from collections import deque
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

log = logging.getLogger("tax_mirror.llm.usage")


@dataclass(frozen=True)
class UsageRecord:
    provider: str
    model: str
    mode: str  # json | text
    purpose: str  # e.g. "understand", "compose"
    input_tokens: int
    output_tokens: int
    latency_ms: int
    ok: bool
    error: str | None
    status: int | None = None  # HTTP status of the last call, when known
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


_request_bucket: contextvars.ContextVar[list | None] = contextvars.ContextVar("llm_usage_bucket", default=None)


@contextmanager
def collect_usage():
    """Collect the usage records made inside this block (one user request) so they can be stored with its
    anonymized insight event. Tokens, model and latency only."""
    bucket: list[UsageRecord] = []
    token = _request_bucket.set(bucket)
    try:
        yield bucket
    finally:
        _request_bucket.reset(token)


def current_usage() -> list[UsageRecord]:
    return list(_request_bucket.get() or [])


def summarize_usage(records: list[UsageRecord]) -> dict[str, list[int]]:
    """{model: [calls, input_tokens, output_tokens, failed_calls]}"""
    out: dict[str, list[int]] = {}
    for r in records:
        row = out.setdefault(r.model, [0, 0, 0, 0])
        row[0] += 1
        row[1] += r.input_tokens
        row[2] += r.output_tokens
        row[3] += 0 if r.ok else 1
    return out


class UsageRecorder:
    """In-memory ring buffer + structured log line. Per-request totals are stored on insight events."""

    def __init__(self, maxlen: int = 5000):
        self._buf: deque[UsageRecord] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def record(self, rec: UsageRecord) -> None:
        with self._lock:
            self._buf.append(rec)
        bucket = _request_bucket.get()
        if bucket is not None:
            bucket.append(rec)
        log.info("llm_usage %s", asdict(rec))

    def records(self) -> list[UsageRecord]:
        with self._lock:
            return list(self._buf)

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()


_recorder = UsageRecorder()


def get_recorder() -> UsageRecorder:
    return _recorder
