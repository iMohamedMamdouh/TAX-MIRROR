"""Check that the configured model ids exist on the hosting provider.

    python -m app.llm.check_models

Calls GET {LLM_BASE_URL}/models with LLM_API_KEY, prints the available ids, and verifies LLM_MODEL_MAIN,
LLM_MODEL_FAST, STT_MODEL and STT_MODEL_ALT. Speech models are checked on the STT endpoint (STT_BASE_URL or the
provider default) with STT_API_KEY when it differs from the LLM endpoint. Unknown ids get the closest matches.
Exit code 0 = all present, 1 = something missing, 2 = endpoint not configured or unreachable.
The API key is never printed.
"""

from __future__ import annotations

import difflib
import sys
from dataclasses import dataclass

import httpx

from app.core.config import Settings, get_settings
from app.media.stt import PROVIDER_DEFAULTS


@dataclass
class Check:
    setting: str
    model_id: str
    endpoint: str
    found: bool
    suggestions: list[str]


def list_models(base_url: str, api_key: str, transport: httpx.BaseTransport | None = None,
                timeout_s: float = 20.0) -> list[str]:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    with httpx.Client(timeout=timeout_s, transport=transport) as c:
        r = c.get(f"{base_url.rstrip('/')}/models", headers=headers)
    if r.status_code >= 400:
        raise RuntimeError(f"GET /models returned HTTP {r.status_code}"
                           + (" (check the API key)" if r.status_code in (401, 403) else ""))
    data = r.json()
    items = data.get("data", data) if isinstance(data, dict) else data
    return sorted({str(m.get("id")) for m in items if isinstance(m, dict) and m.get("id")})


def closest(model_id: str, available: list[str], n: int = 3) -> list[str]:
    tail = {a.split("/")[-1]: a for a in available}
    hits = difflib.get_close_matches(model_id, available, n=n, cutoff=0.4)
    hits += [tail[t] for t in difflib.get_close_matches(model_id.split("/")[-1], list(tail), n=n, cutoff=0.4)]
    return list(dict.fromkeys(hits))[:n]


def stt_endpoint(s: Settings) -> tuple[str, str]:
    base = s.stt_base_url or PROVIDER_DEFAULTS.get(s.stt_provider, ("", ""))[0]
    return base, s.stt_api_key or s.llm_api_key


def run(s: Settings, transport: httpx.BaseTransport | None = None, out=print) -> int:
    if not s.llm_base_url:
        out("LLM_BASE_URL is not set (.env). Nothing to check.")
        return 2
    endpoints: dict[str, tuple[str, str]] = {"llm": (s.llm_base_url, s.llm_api_key)}
    stt_base, stt_key = stt_endpoint(s)
    if s.stt_mode == "api" and stt_base:
        endpoints["stt"] = (stt_base, stt_key)
    wanted = [("LLM_MODEL_MAIN", s.llm_model_main, "llm"), ("LLM_MODEL_FAST", s.llm_model_fast, "llm")]
    stt_ep = "stt" if "stt" in endpoints else "llm"
    default_stt = PROVIDER_DEFAULTS.get(s.stt_provider, ("", ""))[1]
    wanted += [("STT_MODEL", s.stt_model or default_stt, stt_ep), ("STT_MODEL_ALT", s.stt_model_alt, stt_ep)]

    available: dict[str, list[str]] = {}
    for name, (base, key) in endpoints.items():
        if name == "stt" and (base.rstrip("/"), key) == (s.llm_base_url.rstrip("/"), s.llm_api_key):
            available["stt"] = available["llm"]
            continue
        try:
            available[name] = list_models(base, key, transport)
        except (httpx.HTTPError, RuntimeError, ValueError) as e:
            out(f"[{name}] {base}: cannot list models — {e if isinstance(e, RuntimeError) else type(e).__name__}")
            return 2
        out(f"[{name}] {base} — {len(available[name])} models available:")
        for m in available[name]:
            out(f"    {m}")

    checks: list[Check] = []
    for setting, model_id, ep in wanted:
        if not model_id:
            out(f"  -    {setting}: not set")
            continue
        ids = available[ep]
        ok = model_id in ids
        checks.append(Check(setting, model_id, ep, ok, [] if ok else closest(model_id, ids)))
    out("")
    for c in checks:
        if c.found:
            out(f"  OK   {c.setting} = {c.model_id}")
        else:
            hint = f" — closest: {', '.join(c.suggestions)}" if c.suggestions else ""
            out(f"  MISSING {c.setting} = {c.model_id}{hint}")
    missing = [c for c in checks if not c.found]
    out("" if not missing else "\nFix the ids in .env (no rebuild needed), then run this again.")
    return 1 if missing else 0


def main() -> None:
    sys.exit(run(get_settings()))


if __name__ == "__main__":
    main()
