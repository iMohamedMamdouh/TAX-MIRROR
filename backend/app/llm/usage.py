"""Per-call usage records: tokens, latency, provider. NEVER prompt or output text."""

from __future__ import annotations

import logging
import threading
from collections import deque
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


class UsageRecorder:
    """In-memory ring buffer + structured log line. A DB sink is added in phase 9."""

    def __init__(self, maxlen: int = 5000):
        self._buf: deque[UsageRecord] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def record(self, rec: UsageRecord) -> None:
        with self._lock:
            self._buf.append(rec)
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
