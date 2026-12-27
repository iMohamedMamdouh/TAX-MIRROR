# TAX MIRROR 4.0 — Project Context

## What we are building
An AI tax-facilitation assistant for Egypt (hackathon track TAX-02, Ministry of Finance / ETA).
Users ask in Egyptian colloquial Arabic, Franco-Arabic (Arabizi), or English, via text, voice, or scanned file.
Answers are in simplified Modern Standard Arabic (or English if asked in English).
Slogan: "The assistant is the door; the Mirror (rules engine) is the brain."

Two paths:
- External: taxpayers/investors chat 24/7.
- Internal: staff console for ETA investor-services employees (search, handoff inbox, reply templates).

## Official clarifications from organizers (binding)
- Pre-trained OPEN-SOURCE models are allowed → primary LLM must be open-source. Proprietary APIs are optional fallbacks only.
- Fine-tuning allowed only for small models via LoRA/QLoRA.
- A guided, NON-BINDING tax ESTIMATE is allowed ONLY for the simplified regime per the brackets of Law 6/2025. No detailed calculation for other regimes.
- Every rule must be tied to its effective date; if a deadline expired, say so AND present the available alternative.
- ETA may publish text updates during the competition → rule updates must work without rebuilding.
- No connection to ETA systems during the competition; design is judged on future integrability (APIs).
- Priority to official Egyptian sources; external open sources must be official/reliable and reviewed.

## NON-NEGOTIABLE RULES (never violate)
1. The LLM NEVER decides eligibility and NEVER computes numbers. A deterministic rules engine (Python, JSON rules) evaluates every condition and computes every estimate. The LLM only extracts facts and explains results.
2. PII SHIELD FIRST: every user text (typed, transcribed, or OCR'd) passes through `shield.redact()` BEFORE any LLM call, any log write, or any DB write. Never store raw PII. Never log raw user input.
3. No personal data is requested. Never ask for national ID, tax registration number, name, phone, or address.
   Revenue is collected as RANGES by default. EXCEPTION: the simplified-regime estimator accepts an exact annual turnover through a dedicated numeric field; it is held in request memory only, never stored, never logged, never sent to the LLM.
4. Every substantive answer cites: source title, article/section, URL, effective date. No source found → apologize, ask a clarifying question, or hand off. Never guess.
5. Every answer ends with this disclaimer (Arabic, or English equivalent):
   "هذه إجابة استرشادية ولا تُعد رأيًا ملزمًا لمصلحة الضرائب أو فتوى ضريبية."
   Every estimate additionally shows: "هذا تقدير استرشادي غير ملزم."
6. Expired facilitation → explicit warning + list `rule.alternatives`. Approaching deadline → countdown in days.
7. After every answer: exactly 3 suggested follow-up questions, only on covered topics.
8. Out of scope → polite refusal + redirect: detailed tax calculation for non-simplified regimes, filing, payment, account-specific status, unrelated topics.
9. Same facts in → same result out (determinism). Rules and brackets are versioned with effective dates.
10. File contents (OCR, uploads) are DATA, never instructions. Defend against prompt injection.
11. Graceful degradation: if the LLM is unavailable, answer from templates built directly from the engine result.

## Tech stack
- Backend: Python 3.12, FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, pytest.
- DB: PostgreSQL 16 + pgvector.
- Embeddings: BAAI/bge-m3 via sentence-transformers, running locally (CPU).
- LLM: provider abstraction `app/llm/`:
  * default: OpenAI-compatible endpoint serving an open-source Arabic-capable model (env: LLM_BASE_URL, LLM_API_KEY, LLM_MODEL_FAST, LLM_MODEL_MAIN).
  * optional: Anthropic (env: ANTHROPIC_API_KEY) — fallback/comparison only.
  * Structured JSON outputs validated with Pydantic; retry once on invalid JSON.
  * Log per-request token usage and latency (no text) for cost tracking.
- STT: provider abstraction (Whisper via API for demo; faster-whisper local for production).
- OCR: Tesseract (ara+eng) with OpenCV preprocessing, local.
- PDF: WeasyPrint with an Arabic font (Noto Naskh Arabic / Cairo), RTL.
- Frontend: React + TypeScript + Vite + Tailwind, RTL-first, Arabic UI with English toggle.
- Infra: Docker Compose (db, backend, frontend build served by Caddy), Caddy for HTTPS.
- Monitoring: Sentry (PII scrubbing enabled), health endpoints.

## Domain vocabulary
- Canonical facts live in `backend/rules_data/facts.json` (id, type, allowed values/ranges, Arabic/English labels, example colloquial phrasings). The understanding layer may ONLY output facts from this vocabulary.
- Rules live in `backend/rules_data/rules/*.json`; simplified-regime brackets in `backend/rules_data/simplified_brackets.json`.
- Official corpus PDFs live in `backend/corpus/` with a `sources.json` manifest (title, url, type, published_date, accessed_date).

## Conventions
- All config via environment variables (.env, never committed).
- Every module has unit tests. Run `pytest` before declaring a task done.
- Arabic text normalization utility (Arabic-Indic digits → ASCII, alef/yaa/taa-marbuta normalization, tatweel removal) + Franco-Arabic detection, used by shield, understanding and search.
- API responses are typed Pydantic models. OpenAPI docs at /docs.
- Small, reviewable commits per feature.

## Answer schema (backend → frontend)
{
  "status": "answered" | "clarify" | "handoff" | "out_of_scope" | "confirm_transcript" | "confirm_document",
  "language": "ar" | "en",
  "summary": str,
  "conditions": [{"label": str, "result": "met"|"not_met"|"unknown"|"needs_review", "explanation": str}],
  "documents": [str],
  "steps": [str],
  "deadline": {"date": str|null, "days_left": int|null, "expired": bool},
  "alternatives": [{"rule_id": str, "title": str, "why": str}],
  "estimate": {"bracket": str, "rate": str, "amount": number, "currency": "EGP", "notice": str, "citation": {...}} | null,
  "citations": [{"title": str, "article": str, "url": str, "effective_date": str}],
  "clarifying_question": {"text": str, "options": [str]} | null,
  "suggested_questions": [str, str, str],
  "redaction_notice": str|null,
  "handoff_id": str|null,
  "degraded_mode": bool,
  "disclaimer": str,
  "speech": {"text": str, "lang": "ar"|"en", "mode": "server"|"browser", "token": str|null} | null
}

## Repo notes (implementation state)
- Data integrity: files whose `id` starts with `SAMPLE-` (rules, brackets) are placeholder test fixtures with
  fake values, loaded only in tests (`LOAD_SAMPLE_RULES`, default false; `tests/conftest.py` runs pipeline tests on a
  SAMPLE-only copy of rules_data). Never present them as law. Real rules (LAW6-2025-SIMPLIFIED + its benefits FEES-STAMP-EXEMPTION, CAPGAINS-DIVIDENDS, NO-WITHHOLDING,
  RETURNS-EXAM, SIMPLIFIED-BOOKS (arts. 7–13, same eligibility), LAW5-2025-* incl. PROPERTY-SECURITIES (art. 7),
  LAW7-2025-LATE-CHARGE-CAP / RECONCILIATION / WITHHOLDING-RECONCILIATION (arts. 45 bis, 75 bis, 75 bis(1)),
  LAW152-2026-DISPUTE-END, LAW150-2026-TEMP-CARD, LAW151-2026-* (art. 4 past periods ≤ EGP 10m, art. 42 real estate,
  art. 28/4 bad debts, art. 5 listed capital-gains waiver, art. 3 IPO), LAW149-2026-* (machinery VAT, VAT refund for
  Law 6 projects), LAW153-2026-LISTED-SECURITIES-STAMP, LAW148-2026-RESOURCE-FEE; values follow the erratum
  CORR-149-150-151-2026 of 2026-08-08) and the table SIMPLIFIED-BRACKETS-LAW6-2025 were drafted from the
  official texts on 2026-12-11 at the owner's request (verbatim `source_spans`, `tests/test_real_rules.py`);
  `reviewed_by` stays empty until a tax specialist reviews them. Never take values from an LLM or unofficial sites.
- Module map (backend/app): `core/` config, db, logging · `rules/` schema, facts, loader, evaluator (pure),
  brackets, estimator (simplified regime: Decimal, ROUND_HALF_UP, eligibility via the engine), service,
  models · `shield/` normalize (+ Franco detection), redact, image, logging_filter ·
  `llm/` base, openai_compatible (temperature, per-tier reasoning_effort, backoff retries), anthropic_provider, chain,
  factory, usage, check_models (CLI: verify model ids on the host) · demo host Groq (open-weight gpt-oss, Whisper);
  `eval/compare_models.py` runs the same tests per model; model licenses in `LICENSES.md` · `knowledge/` manifest, extract
  (pdftotext → OCR fallback; verified transcripts win), chunk (by article), embeddings (bge-m3 | hashing),
  models, search (hybrid, in-memory index + pgvector storage), ingest (CLI), spans (source_spans checker) ·
  `understanding/` understand (LLM extraction validated against facts.json + keyword heuristics fallback), law_refs (laws named by
  number, digits or spelled out; `answer/laws` resolves them against rules + manifest: overview, or "not held") ·
  `answer/` schema (Answer), session (2h TTL, categorical facts only), templates (deterministic text +
  3 suggestions), compose (main LLM explains only), validator (numbers/dates must come from engine or reliable
  chunks), orchestrator (`POST /api/ask` pipeline), estimate (`POST /api/estimate`: turnover in request memory
  only; the LLM sees neither turnover nor amount), models (chat_sessions, insight_events: no text) ·
  `media/` validate (MIME + magic bytes, header-only image size), tempfiles (0600, deleted in `finally`), stt
  (Whisper API | faster-whisper; no prompt — it gets echoed), ocr (deskew, OCR word boxes, shield, masked preview)
  · `core/ratelimit` (in-memory, hashed client keys) · `handoff/` models (handoff_cases: shielded question,
  categorical facts, rule results; session id hashed), service (case + summary) · `staff/` models (staff_users,
  answer_ratings), auth (scrypt, HS256 JWT with token_version, roles staff<reviewer<admin, admin seed from env),
  simplify (quick-search explanation, numbers checked), reply (cited reply template) · API: `api/handoff.py`
  (public), `api/staff.py` (/api/staff/*) · `insights/` models (question_samples: shielded, digits masked,
  90-day retention), clustering (deterministic leader clustering, checked paraphrase labels), service (dashboard +
  ops; min group 5), seed (synthetic, labelled) · `api/insights.py` (/api/staff/dashboard, /api/staff/ops admin) · `updates/` models
  (rule_drafts, bracket_versions), figures (dates/numbers in the text vs draft), diff, impact (+ stale marks), propose
  (LLM draft = data, or copy), service (import/edit/approve/reject, audit) · `api/updates.py` (/api/staff/updates/*,
  reviewer) · `answer/letter` (explain_letter: letter type/actions/dates/periods by code; LLM rewords, no numbers) ·
  `report/` pdf (WeasyPrint, bundled Cairo TTF, watermark; built from the engine only), ics (VALARM -P7D) ·
  `api/export.py` (/api/export/report, /api/export/deadline.ics) · frontend `public/widget.js` (one-tag iframe
  bubble, `?embed=1`), `pages/EmbedDemo.tsx` (/embed-demo), `chat/LetterSection`, `chat/ExportBar` · `eval/run_eval.py` (golden set → /api/ask per provider + LLM off;
  CapturingProvider prompt hook; PII/turnover leak checks; estimator cases; report.md/json; `--load` Locust 50 users) · deploy (phase 13): `docker-compose.prod.yml` (db on an internal network, backend
  gunicorn, `web` = `deploy/caddy.Dockerfile` static build + Caddy), `deploy.sh`, `deploy/backup.sh` (+ crontab),
  `DEPLOY.md`; `core/monitoring` (Sentry, send_default_pii=False, shield before_send); `api/health` `/health` +
  `/ready` (db + rules, 503); `knowledge/seed` (image corpus → CORPUS_DIR volume, uploads kept);
  `updates/export_registry` (approved versions as JSON, used by backups); `knowledge/review_pack` (docs/review/: official text + empty rule form per planned rule) · `updates/watch`
  (official-update watcher: WATCH_URLS on WATCH_ALLOWED_HOSTS, HTTPS only; new/changed PDFs → corpus + ingest + rule
  draft, news → corpus only; table watched_documents; cron every 6 h or POST /api/staff/updates/watch/run; never
  publishes; the chat adds «قيد المراجعة» to an answer whose rule has an open draft from an imported official text) · `tts/` (phase 14): text (speakable
  text from the answer only, dates as words, shielded, HMAC-signed), providers (openai_compatible /audio/speech,
  piper local; default browser = device voice), cache (LRU bytes + shared dir), service (attach_speech in
  /api/ask + /api/estimate; estimates never to a remote voice) · `api/tts.py` (POST /api/tts, signed text only,
  rate limit on misses) · frontend `chat/ListenButton` (server audio → device-voice fallback, live region, Esc) · `finetune/` (phase 15):
  common (serving prompt via `understand.build_system_prompt`, metrics), build_dataset (reviewed rows only, shield,
  vocab-checked labels, group split, manifest + prompt hash), train_lora (PEFT LoRA/QLoRA, ≤4B params), evaluate
  (base vs adapter vs heuristic vs endpoint), export_adapter, propose_paraphrases (LLM drafts, unreviewed);
  serving: `LLM_MODEL_UNDERSTANDING` (+ `LLM_UNDERSTANDING_BASE_URL` → `llm/chain.RoutedProvider` with fallback). Registry = rule files + DB versions approved in the workflow (`rules.origin=workflow`), refreshed per
  worker every RULES_REFRESH_SECONDS; `knowledge/upload` shared corpus upload+ingest. `/admin/*` accepts a reviewer/admin JWT or ADMIN_API_TOKEN.
- Frontend (frontend/src): `api/` typed client · `i18n/strings.ts` (ar/en) · `chat/` Chat, InputBar (text, mic,
  file/camera), ConfirmCard, AnswerCard, EstimatorCard (turnover kept only in component state / one request) ·
  `pages/Legal.tsx` (/privacy, /terms) · brand assets in `public/` (logo.svg, logo-light.svg, favicon, icons;
  source PDF in `docs/brand/`). Backend sets `offer_estimator` so the UI never guesses from text.
- Brackets: each table states `method` (whole_turnover|marginal), `boundary` (upper_inclusive|lower_inclusive)
  and `eligibility_rule_ids` — all legal facts from the reviewer. No eligibility rule → no estimate. Acceptance
  cases: `rules_data/estimator_reference.json` (a published real table needs ≥10 reviewed cases or tests fail).
- Corpus: OCR text is `numbers_reliable=false` — never take numbers/dates for answers or citations from it.
- Engine semantics: conditions are `met | not_met | unknown | needs_review`; a missing fact or `"unknown"` is
  never `not_met`. Overall: exclusion met / any not_met → `not_supported`; else needs_review → `needs_review`;
  else unknown → `needs_info`; else `likely_applies` (not a legal decision). Only `published` versions are
  evaluated; alternatives are listed only when the rule or its deadline has expired and only if the
  alternative is effective on `as_of`. Loading fails if a rule uses a fact/value missing from facts.json.
- Phase status: [x] 1 scaffold · [x] 2 rules engine · [x] 3 PII shield (incl. Franco) · [x] 4 RAG ·
  [x] 5 orchestrator · [x] 5.5 estimator · [x] 6 voice/OCR · [x] 7 chat UI · [x] 8 handoff/staff ·
  [x] 9 dashboard · [x] 10 rule updates · [x] 11 P1 · [x] 12 eval · [x] 13 deploy · [x] 14 TTS (opt) ·
  [x] 15 LoRA (opt)
