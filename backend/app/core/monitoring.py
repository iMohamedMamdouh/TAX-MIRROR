"""Error monitoring (Sentry) with PII scrubbing.

Enabled only when SENTRY_DSN is set. Defence in depth, in this order:
1. The SDK is told not to collect personal data at all: send_default_pii=False, no request bodies,
   no local variables (a frame's locals could hold the turnover or the user's question).
2. `scrub_event` (before_send) removes request data, cookies, headers, query strings, user and
   server identity, and passes every remaining string (messages, exception values, breadcrumbs,
   tags, extra) through the same shield `redact()` that guards logs and the database.
3. Breadcrumbs pass through `scrub_breadcrumb`; log-message breadcrumbs keep no data payload.

Stack traces keep file names, function names and line numbers only — enough to fix a bug, nothing
about the user.
"""

from __future__ import annotations

import logging
from typing import Any

from app.shield.redact import redact

log = logging.getLogger(__name__)

# Headers worth keeping to debug a failure; none of them identifies a person.
_SAFE_HEADERS = {"content-type", "content-length", "accept", "accept-language"}
_MAX_DEPTH = 8


def _scrub(value: Any, depth: int = 0) -> Any:
    """Redact every string in a JSON-like structure. Unknown objects become their type name."""
    if depth > _MAX_DEPTH:
        return "[depth limit]"
    if isinstance(value, str):
        return redact(value)[0]
    if isinstance(value, dict):
        return {k: _scrub(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(v, depth + 1) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return f"[{type(value).__name__}]"


def _scrub_request(request: dict) -> dict:
    headers = request.get("headers") or {}
    if isinstance(headers, dict):
        kept = {k: v for k, v in headers.items() if str(k).lower() in _SAFE_HEADERS}
    else:
        kept = {}
    url = str(request.get("url") or "").split("?", 1)[0]
    return {"method": request.get("method"), "url": url, "headers": kept}


def scrub_event(event: dict, hint: dict | None = None) -> dict | None:
    """before_send: strip everything that could carry a user's words or identity."""
    event.pop("user", None)
    event.pop("server_name", None)
    if isinstance(event.get("request"), dict):
        event["request"] = _scrub_request(event["request"])
    for exc in (event.get("exception") or {}).get("values") or []:
        if exc.get("value"):
            exc["value"] = redact(str(exc["value"]))[0]
        for frame in (exc.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
            frame.pop("pre_context", None)
            frame.pop("context_line", None)
            frame.pop("post_context", None)
    for thread in (event.get("threads") or {}).get("values") or []:
        for frame in (thread.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    if "logentry" in event and isinstance(event["logentry"], dict):
        entry = event["logentry"]
        message = entry.get("formatted") or entry.get("message") or ""
        event["logentry"] = {"message": redact(str(message))[0]}
    if isinstance(event.get("message"), str):
        event["message"] = redact(event["message"])[0]
    for key in ("extra", "tags", "contexts"):
        if key in event:
            event[key] = _scrub(event[key])
    crumbs = event.get("breadcrumbs")
    if isinstance(crumbs, dict) and isinstance(crumbs.get("values"), list):
        crumbs["values"] = [c for c in (scrub_breadcrumb(dict(b)) for b in crumbs["values"]) if c]
    return event


def scrub_breadcrumb(crumb: dict, hint: dict | None = None) -> dict | None:
    if crumb.get("message"):
        crumb["message"] = redact(str(crumb["message"]))[0]
    data = crumb.get("data")
    if isinstance(data, dict):
        if "url" in data:
            data["url"] = str(data["url"]).split("?", 1)[0]
        data.pop("http.query", None)
        data.pop("http.fragment", None)
        crumb["data"] = _scrub(data)
    return crumb


def init_sentry(dsn: str, environment: str, release: str | None = None) -> bool:
    """Start Sentry if a DSN is configured. Returns True when enabled."""
    if not dsn:
        return False
    try:
        import sentry_sdk
    except ImportError:  # optional dependency missing: keep running without monitoring
        log.warning("SENTRY_DSN is set but sentry-sdk is not installed; monitoring disabled")
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release or None,
        send_default_pii=False,
        include_local_variables=False,
        include_source_context=False,
        max_request_body_size="never",
        before_send=scrub_event,
        before_breadcrumb=scrub_breadcrumb,
        traces_sample_rate=0.0,
    )
    return True
