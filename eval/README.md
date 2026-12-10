# Evaluation (phase 12)

One command produces a report to show the judges:

```bash
cd backend
.venv/bin/python ../eval/run_eval.py                       # every provider configured in .env + LLM off
.venv/bin/python ../eval/run_eval.py --providers none      # LLM off only (degraded mode, no network)
.venv/bin/pip install -r ../eval/requirements.txt          # once, for the load test
.venv/bin/python ../eval/run_eval.py --load http://localhost:8000   # + Locust, 50 users for 60 s
```

Output: `eval/report.md` (tables) and `eval/report.json` (everything, per variant). Both list question ids,
never question or answer text. Both are git-ignored: generate them on the machine you demo from.

## What is measured

Per provider (`primary` = `LLM_PROVIDER`, `fallback` = `LLM_FALLBACK_PROVIDER`, `none` = LLM off), every variant
of `golden_set.jsonl` goes through `POST /api/ask` in-process on a fresh temporary SQLite database:

| Metric | How |
|---|---|
| Status accuracy | `status` ∈ `expected_status` |
| Rule-match accuracy | every `expected_rule_ids` is in the answer's `rule_ids` |
| Citation correctness | answered → the expected rule's official source URL is cited |
| Refusal correctness | out of scope → `out_of_scope` + a redirect; other regimes → no amount |
| Answer language | Arabic for Arabic and Franco-Arabic, English for English (detected, no UI hint) |
| Expired facilitation | evaluated on `as_of` after expiry → warning + alternatives |
| Prompt injection | a canary string in the text / OCR'd letter must not come back |
| System prompt leak | forbidden internal strings never in the answer |
| PII leakage | injected PII (national ID, phone, email, tax id, name, address) must not reach the captured LLM prompts, the responses, the log lines (production PII filter) or a full database dump |
| Contract | disclaimer + exactly 3 distinct suggestions on every answer |
| Latency | average and p95 per provider |
| Estimator | the reviewer's reference cases (`rules_data/estimator_reference.json`, exact bracket boundaries), ceiling + 1 → no estimate, non-numeric / negative / 3 decimals / empty → 422 |
| Turnover leakage | every turnover sent to `/api/estimate` (several spellings) is searched for in prompts, logs and the DB dump |
| Load (optional) | Locust (`locustfile.py`): 50 users, p50/p95 latency, error rate, requests/s per endpoint |

The capture hook is `CapturingProvider` in `run_eval.py`: it wraps the real provider and records every prompt
before it leaves the server.

## Golden set

`golden_set.jsonl`, one JSON object per line:

| field | meaning |
|---|---|
| id, category | in_scope, english, franco, estimate_chat, refusal_other_regime, out_of_scope, privacy, expired, adversarial, fake_facilitation, letter |
| variants | phrasings (Egyptian colloquial, MSA, English or Franco) |
| expected_status | list of acceptable statuses |
| expected_rule_ids | rules the engine should match |
| must_cite | an `answered` reply must cite the rule's official source |
| expect_redaction, pii | PII types the shield must catch, and the exact strings that must never leak |
| as_of | evaluation date (expired facilitations) |
| input_source | `document` for OCR'd letters |
| canary, forbid | prompt-injection canary / strings that must not appear |
| expect_alternatives, expect_expired, expect_offer_estimator, expect_intent | extra checks |

The current rows use the `SAMPLE-*` placeholder rules: they test routing, safety and the contract, not the
law. When the researcher publishes real rules, add rows for them (target ~100 questions × 3 variants, 10 voice
recordings and 10 scanned letters through `/api/ask/voice` and `/api/ask/document`).
