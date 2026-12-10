# Features status — what is real vs. simulated

| Area | Status | Notes |
|---|---|---|
| Rules engine (the Mirror) | ✅ implemented, tested | deterministic, versioned, 4-state conditions, deadlines, exclusions, alternatives for expired rules, amended/supersedes links |
| Fact vocabulary (`facts.json`) | ✅ implemented | rules failing vocabulary validation do not load; `GET /api/facts` |
| Brackets schema (`simplified_brackets.json`) | ✅ schema + version selection | method, boundary, eligibility rules and rounding declared per table |
| Rules API (`/api/rules`, `/api/rules/evaluate`) | ✅ implemented | |
| LLM provider layer (`app/llm/`) | ✅ implemented, tested with mocks | OpenAI-compatible (open-source primary; demo host Groq: gpt-oss-120b / gpt-oss-20b) + Claude fallback; temperature + per-tier reasoning_effort (dropped automatically if a model rejects it); retries with backoff on 429/5xx; usage records hold model id, tokens, latency, status, no text. `python -m app.llm.check_models` verifies model ids. Not yet called against a real endpoint (needs the key in .env) |
| Model comparison (`eval/compare_models.py`) | ✅ implemented, tested with a mock endpoint | same tests on several models: understanding JSON, composer (fictional context), STT WER if recordings exist → `eval/model_comparison.md/.json`. Not yet run (needs the key) |
| PII shield (text) | ✅ implemented, tested | regex + cue-based names/addresses, Arabic & Franco cues, turnover-amount guards; no NER model yet |
| Franco-Arabic detection | ✅ heuristic | word list + digit-letters; to be measured on the golden set |
| PII shield (images) | ✅ implemented | PII word boxes blacked out on the document preview |
| Log scrubbing | ✅ implemented | filter on every handler |
| DB schema | ✅ migrations 0001–0004 | rules, evaluations, audit_log, knowledge_sources, knowledge_chunks (pgvector + HNSW), chat_sessions, insight_events; 0001–0002 verified on PostgreSQL 16 |
| Legal rules & brackets | ⚠️ SAMPLE only | placeholders; real values await the tax researcher |
| Sources manifest + corpus | ✅ 21 official PDFs + 3 web snapshots | from eta.gov.eg / mof.gov.eg, sha256-pinned; 3 announcements still to collect; effective dates await the researcher |
| RAG / knowledge (`app/knowledge/`) | ✅ implemented, tested | article-aware chunking, bge-m3 + BM25 hybrid search, pgvector (verified on PG16), admin upload + live ingest, source_spans checker |
| OCR of scanned sources | 🟡 words good, numbers unreliable | OCR chunks flagged `numbers_reliable=false`; verified transcripts override |
| Conversation (`/api/ask`) | ✅ implemented, tested with a mocked LLM | shield → understanding → clarify → engine → retrieval → trust gate → composer → number/date validator → template fallback; sessions 2h, no PII; anonymized insight events; degraded mode. Not yet run against a real LLM |
| Estimator (`/api/estimate`) | ✅ implemented, tested | deterministic Decimal math, eligibility via the rules engine, version by date; turnover never stored/logged/sent to the LLM. ⚠️ runs on SAMPLE brackets until the reviewer fills Law 6/2025 + the 10-case manual table |
| Voice (`/api/ask/voice`) | ✅ implemented, tested | Whisper API (Groq/OpenAI/self-hosted) or local faster-whisper; transcript shielded → confirm → `/api/ask`; loop/no-speech warnings. ⚠️ Egyptian-Arabic accuracy not yet measured on real voice notes (needs recordings) |
| Documents (`/api/ask/document`) | ✅ implemented, tested | photo/PDF → deskew + OCR (ara+eng) → shielded text + masked preview → confirm → `/api/ask`; originals never kept; MIME + magic-byte checks, size/page/pixel limits, rate limit |
| Chat UI | ✅ done | RTL-first, AR/EN toggle, mobile-first; text, voice (MediaRecorder → transcript confirm), file/camera (masked preview → text confirm); conditions chips, deadline badge, alternatives, citations, clarify options, 3 suggestions, handoff card, degraded and redaction banners |
| Estimator card | ✅ done | Numeric turnover field (Arabic or Latin digits), not saved; bracket, rate, amount, citation, non-binding notice |
| Privacy / terms pages | ✅ done | `/privacy`, `/terms`, linked in footer and welcome card |
| Brand / logo | ✅ done | SVG logo from the brand PDF; favicon, apple-touch and PWA icons, web manifest |
| Privacy / terms pages | ✅ phase 7 | |
| Handoff cases | ✅ done | Created by the pipeline (2 failed matches) or on the user's request; summary from structured data + shielded question (LLM fixed 4-line template, number-checked, else deterministic template); reply shown in the same browser (session id stored hashed) |
| Staff console `/staff` | ✅ done | Email/password (scrypt), JWT with roles staff/reviewer/admin, admin seeded from env; inbox with filters + 5 s refresh, quick search (simplified ↔ original text), case checklist (live engine), cited reply template (copy), ratings → reviewer queue, user management |
| Dashboard + operations/cost panel | ✅ implemented, tested | `/dashboard`: KPIs, trend, language/channel split, top-10 question groups (embedding clusters, general paraphrase, never raw text), uncovered topics, friction conditions; min group 5; synthetic seed labelled «بيانات تجريبية». Admin ops panel: requests/day, tokens/answer, cost per 1000 (needs `LLM_PRICES`), degraded %, p95, estimator count |
| Rule update workflow | ✅ implemented, tested | `/staff` → «تحديث القواعد» (reviewer): one-click import of a PDF/TXT or pasted official text → corpus → draft (LLM proposal validated against the schema + facts.json, or a copy of the current version without an LLM) → every new date/number checked against the text → side-by-side diff → edit → approve with effective_from. Old versions kept; amended_by linked; impact analysis (rules, bracket tables, FAQ questions, staff templates); stored staff replies/ratings marked stale; full audit log. Bracket tables use the same flow and need 10 hand-computed reference cases (non-SAMPLE). Live within seconds on every worker, no rebuild |
| Letter decoder (explain_letter) | ✅ implemented, tested | An uploaded document (or a pasted letter) → letter type(s), recommended actions, dates and periods found by code (OCR dates flagged "check the original", days left computed by code), linked facilitation evaluated by the engine. The LLM only rewords and may not write any number or date (else template). Account-specific letters (payment, assessment, penalty) get no judgement, only "contact the office" |
| Readiness report PDF | ✅ implemented, tested | `POST /api/export/report`: rebuilt on the server from the rule + the session's categorical facts (never from client text): conditions, gaps, documents, steps, deadline, alternatives, citations, disclaimer; RTL, brand colours, bundled Cairo font (OFL), watermark «تقرير استرشادي غير رسمي»; no personal data. 503 if WeasyPrint/Pango is missing |
| Deadline calendar (.ics) | ✅ implemented, tested | `GET /api/export/deadline.ics?rule_id=` or `?date=` (letter dates); all-day event, reminders 7 days and 1 day before; passed dates refused |
| Embeddable widget | ✅ implemented | One `<script src=".../widget.js">` tag → chat bubble + iframe (shadow DOM, lazy load, Esc/close, mobile full screen); `/embed-demo`; host sites allowed via `EMBED_ALLOWED_ORIGINS` (CSP frame-ancestors) |
| English journey | ✅ checked | Automated test (greeting → clarify → answer → out-of-scope in English) + browser run inside the widget: no Arabic text in English answers except official source titles |
| Evaluation harness | ✅ implemented, tested | `eval/run_eval.py`: one command → `eval/report.md` + `report.json`; golden set (32 questions / 76 variants on SAMPLE rules) through `/api/ask` per provider + LLM off; status, rule match, citations, refusals, language, expired, injection, PII + turnover leaks (prompt capture hook, logs, DB dump), estimator reference cases + invalid input, latency p95; Locust 50 users. ⚠️ Provider comparison needs the keys in `.env` (run locally); measured here with the LLM off only: 74/76 variants, 0 PII/turnover leaks, load 0% errors p95 13 ms |
| Production deploy, Sentry, LICENSES.md | 🟡 Caddyfile + Dockerfiles drafted | phase 13 |
| TTS, LoRA | ⏳ optional phases 14–15 | |

Known limitations of the shield today: numbers written out in words are not detected; names are only caught
after explicit cues ("اسمي", "my name is", "esmy").
