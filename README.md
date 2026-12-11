# TAX MIRROR 4.0 — مرآة الضرائب الذكية

مساعد ضريبي ذكي بالعامية لفهم التيسيرات الضريبية في مصر. **المساعد هو الباب، والمرآة هي العقل.**

> نموذج أولي مستقل لهاكاثون (مسار TAX-02). ليس تابعًا لمصلحة الضرائب المصرية أو وزارة المالية،
> وإجاباته استرشادية ولا تُعد فتوى ضريبية.

- Project context and non-negotiable rules: [`CLAUDE.md`](CLAUDE.md)
- What is implemented vs. pending: [`docs/FEATURES_STATUS.md`](docs/FEATURES_STATUS.md)
- Tax researcher guide (Arabic): [`docs/RESEARCHER_GUIDE.md`](docs/RESEARCHER_GUIDE.md)
- Tools and accounts: [`docs/TOOLS.md`](docs/TOOLS.md)
- Production deployment (Hostinger VPS, exact commands): [`DEPLOY.md`](DEPLOY.md)
- Third-party components and model licenses: [`LICENSES.md`](LICENSES.md)

## Run locally with Docker

```bash
cp .env.example .env
docker compose up --build
```

- Frontend: http://localhost:5173
- API health: http://localhost:8000/health
- API docs (OpenAPI): http://localhost:8000/docs

## Production

One server, Docker Compose (`docker-compose.prod.yml`): Caddy with automatic HTTPS serving the built frontend
and proxying `/api`, `/admin`, `/health`, `/ready`; the backend on Gunicorn + Uvicorn workers; PostgreSQL on
an internal-only network. After the one-time setup in [`DEPLOY.md`](DEPLOY.md), every update is:

```bash
./deploy.sh
```

(git pull → build → back up → migrate → corpus sync → restart → wait for `/ready`). Nightly backups:
`deploy/backup.sh` (cron, 7-day rotation). Uptime: `/health` (process) and `/ready` (database + rules), both
UptimeRobot-compatible. Errors: Sentry when `SENTRY_DSN` is set, with personal data scrubbed before sending.

## Run without Docker

After the one-time setup below (venv, `backend/.env`, `npm install`), one command starts both parts.
Press Ctrl+C to stop them:

```bash
./start.sh
```

System tools the Docker image already has (install once on a Mac): ffmpeg for voice notes, Tesseract and Poppler
for scanned letters, Pango for the PDF report:

```bash
brew install ffmpeg tesseract tesseract-lang poppler pango
```

Backend (Python 3.12+):

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
.venv/bin/uvicorn app.main:app --reload
```

Without `DATABASE_URL`, the backend uses a local SQLite file. Run migrations with `.venv/bin/alembic upgrade head`.

Frontend (Node 22):

```bash
cd frontend
npm install
npm run dev
```

## Try the rules engine

```bash
curl -s localhost:8000/api/rules/evaluate -H 'content-type: application/json' \
  -d '{"facts":{"activity_type":"workshop"},"as_of":"2026-06-01"}'
```

The loaded rules were drafted from the official texts (Law 6/2025, Law 5/2025 + Decree 167/2025, Law 150/2026,
Law 152/2026), each with verbatim quotes from the source, and are pending review by a tax specialist
(`reviewed_by` is empty). `SAMPLE-*` files are test fixtures, loaded only when `LOAD_SAMPLE_RULES=true`.

## Knowledge base (official sources)

The official PDFs live in `backend/corpus/`, listed in `sources.json`.

```bash
cd backend
python -m app.knowledge.ingest            # extract, chunk by article, embed, store. Idempotent.
python -m app.knowledge.ingest --no-ocr   # fast: skip scanned PDFs
python -m app.knowledge.spans             # check rule source_spans against the corpus
curl -s 'localhost:8000/api/knowledge/search?q=الاستشارات%20المهنية&k=3'
```

- Text layer: poppler `pdftotext`. Scanned pages: Tesseract (ara+eng) after OpenCV cleanup.
  OCR chunks are flagged `numbers_reliable=false`.
- A human-verified transcript in `corpus/transcripts/<ID>.txt` overrides both.
- Embeddings: local `BAAI/bge-m3` on CPU, loaded once at startup. Weights are cached in the `models` volume
  (`HF_HOME`). `EMBEDDING_BACKEND=hashing` is an offline deterministic fallback, used by tests and CI.
- Search: hybrid. Cosine similarity plus BM25 over normalized Arabic (light stemming), with an exact-phrase
  bonus. Embeddings are stored in pgvector with an HNSW index.
- `POST /admin/corpus` (header `X-Admin-Token: $ADMIN_API_TOKEN`) uploads a PDF, HTML or TXT file, updates the
  manifest, and ingests it immediately with no restart. It is disabled while `ADMIN_API_TOKEN` is empty.

## Ask the assistant

```bash
curl -s localhost:8000/api/ask -H 'content-type: application/json' \
  -d '{"text":"انا عندي ورشة صغيرة ومش متسجل، ايه التسهيلات؟"}'
```

The reply follows the answer schema in `CLAUDE.md`. Send the returned `session_id` back on the next turn.
To answer a clarifying question, send `{"session_id": "...", "answer": {"fact": "...", "value": "..."}}`.
The LLM only extracts facts and explains. Eligibility, deadlines, alternatives, citations and suggestions come
from the rules engine. Numbers or dates the engine and the sources don't contain are rejected, and the answer
falls back to a template.

## Simplified-regime estimate (guided, non-binding)

```bash
curl -s localhost:8000/api/estimate -H 'content-type: application/json' \
  -d '{"annual_turnover": "400000", "facts": {"activity_type": "workshop"}}'
curl -s localhost:8000/api/estimate/brackets
```

The exact turnover stays in request memory: it is not stored, not logged and not sent to the LLM (the model gets
neither the turnover nor the amount). The rules engine first checks eligibility for the simplified regime. If a
fact is missing, the reply is a clarifying question. Above the ceiling, or when the conditions are not met, there
is no estimate, only an explanation with a citation. Invalid input returns 422 without echoing the value.

## Voice notes and documents

```bash
curl -s localhost:8000/api/ask/voice -F file=@note.webm            # → status confirm_transcript
curl -s localhost:8000/api/ask/document -F file=@letter.jpg        # → status confirm_document
```

Both return `extracted_text` already passed through the PII shield. Documents also return a `masked_preview`
with PII boxes blacked out. The user checks and edits the text, then the client sends it to `/api/ask` with
`input_source: "voice" | "document"`. Uploads are checked by type and magic bytes, size, duration, pages and
pixels, and are rate-limited. Originals are processed in memory or in a private temp file that is deleted at
once. `STT_MODE=local` runs faster-whisper on the server (`requirements-ml.txt`), so audio never leaves it.

## Chat UI

`cd frontend && npm install && npm run dev` (proxies `/api` to `VITE_BACKEND_URL`, default `http://localhost:8000`).
The public chat is Arabic RTL with an English toggle and works on phone and desktop. Routes: `/` chat, `/privacy`, `/terms`.
Without an LLM the UI shows a subtle "simplified mode" banner and answers come from engine templates.

## Staff console and handoff

Set `JWT_SECRET` (32+ random characters) and `ADMIN_EMAIL` / `ADMIN_PASSWORD` in `.env`; the admin account is
created at startup. Open `/staff`, sign in, and add staff/reviewer accounts under «المستخدمون».

- A user can ask for a specialist from any answer («تحدث مع موظف مختص»); the assistant also hands off by itself
  after two questions it cannot match. The case holds categorical facts, engine results and the question after
  the PII shield — never raw text. The staff reply appears in the user's page (same browser, no contact data).
- Console tabs: inbox (filters, auto-refresh), quick search (plain explanation beside the official text), case
  checklist + cited reply template (copy), review queue for thumbs-down ratings (reviewer), users (admin).

## Dashboard («رادار الغموض»)

Open `/dashboard` (any staff role) or the «لوحة المؤشرات» tab in `/staff`. It is built only from anonymized
insight events (no text): KPIs, daily trend, language and channel split, the 10 most frequent question groups,
uncovered topics, and the conditions most often «غير معروف» / «غير مستوفى». Groups are made by clustering the
shielded, digit-masked question samples with the embedding model; each group shows a general paraphrase (checked:
no digits, no PII, never a member's own text) or shared keywords. Nothing smaller than `INSIGHT_MIN_GROUP` (5) is
shown. Admins also see the operations panel: requests/day, tokens per answer, cost per 1000 questions (from
`LLM_PRICES`), degraded-mode rate, p95 latency, estimator use count (never amounts).

Demo data, clearly labelled «بيانات تجريبية» in the UI and removable at any time:

```bash
cd backend && .venv/bin/alembic upgrade head && .venv/bin/python -m app.insights.seed
.venv/bin/python -m app.insights.seed --clear
```

## Rule updates without a rebuild

Reviewers open `/staff` → «تحديث القواعد»:

1. **Import an official update**: upload the decision (PDF/TXT) or paste its text with the official URL. It is
   stored in the corpus and ingested at once. The LLM drafts the change as rule JSON (it is data: validated
   against the schema and `facts.json`, its quotes kept only if found verbatim in the text). Without an LLM the
   draft is a copy of the current version, with the effective date read from the text.
2. **Review**: every new date/number is marked *found in the official text*, *OCR only* or *not found*;
   side-by-side diff with the published version; impact (related rules, bracket tables, FAQ questions, staff
   templates, stored answers).
3. **Edit, then approve** with an effective date. Approval writes a new version (older versions stay); answers for
   dates on or after `effective_from` use it, on every worker within `RULES_REFRESH_SECONDS`. Unverified numbers
   need an explicit confirmation. Stored staff replies that relied on the rule are flagged «قد يكون قديمًا».
4. **Audit log**: who imported, edited, approved or rejected what, and when.

Bracket tables (`simplified_brackets.json`) go through the same draft → diff → approve flow; a real (non-SAMPLE)
table needs at least 10 hand-computed reference cases that the estimator must reproduce exactly.
`GET /api/staff/updates/export` returns every approved version as JSON (backups, or to commit to `rules_data/`).
Nothing is published without a reviewer's approval.

## Letters, reports, calendar and the widget (phase 11)

- **Letter decoder**: upload a photo/PDF of a Tax Authority letter (or paste its text). After you confirm the
  shielded text, the answer explains what the letter asks (type and recommended actions found by code), lists
  the dates and periods it mentions (OCR dates are marked "check the original"; days left are computed by code),
  and links a related facilitation when one matches, through the same pipeline and safeguards. The model only
  rewords the reading and may not write any number or date.
- **Readiness report PDF**: «تحميل تقرير الجاهزية» under an answer → `POST /api/export/report`
  (`{rule_id, session_id, lang}`). The server rebuilds it from the rules engine and the session's categorical
  facts; nothing typed by the user goes into it. Watermarked «تقرير استرشادي غير رسمي». Needs WeasyPrint +
  Pango (in the Docker image; locally `pip install -r requirements.txt` and, on macOS, `brew install pango`).
- **Calendar**: «أضف الموعد النهائي إلى التقويم» → `GET /api/export/deadline.ics?rule_id=…` (or `?date=…` for a
  date in a letter): all-day event with reminders 7 days and 1 day before.
- **Widget**: add one line to any site:

  ```html
  <script src="https://YOUR-HOST/widget.js" data-lang="ar" data-position="left" async></script>
  ```

  It opens the chat in an iframe bubble. Allow the host site in `EMBED_ALLOWED_ORIGINS` (space-separated
  origins; Caddy sends them as CSP `frame-ancestors`). Example page: `/embed-demo`.

## Listen button (text-to-speech, phase 14)

Every answer card has a «استمع» / "Listen" button that reads the summary, the clarifying question and its
options, the steps, the estimate notice and the disclaimer (dates spoken as words). The server builds that text
from its own answer and returns it as `speech: {text, lang, mode, token}`:

- `mode: "browser"` (default, `TTS_PROVIDER=browser`): the device's voice reads it; nothing leaves the device.
  If the device has no voice for the language, the button says so instead of reading with a wrong voice.
- `mode: "server"` (`TTS_PROVIDER=openai_compatible` or `piper`): `POST /api/tts {text, lang, token}` returns
  audio. Only server-signed text is accepted (HMAC), so the endpoint cannot read arbitrary text. Audio is cached
  per text and voice (memory + optional `TTS_CACHE_DIR`), and the browser keeps each answer's audio for replays.
  If the server voice fails, the device voice reads the same text.
- Answers with an estimate are never sent to a remote voice (the amount could reveal the turnover).

Keyboard: Tab to the button, Enter/Space to start or stop, Esc to stop. Screen readers hear the progress
through a polite live region. One reading plays at a time.

## Fine-tuning the understanding step (optional, phase 15)

`finetune/` holds a LoRA/QLoRA pipeline for a small open-source model (≤4B parameters, default
Qwen2.5-1.5B-Instruct) that only extracts the intent and facts.json facts. It covers the dataset builder
(reviewed labels only, PII shield, group split), training, evaluation of base vs fine-tuned, and export to vLLM.
To use the result, set `LLM_MODEL_UNDERSTANDING` (and `LLM_UNDERSTANDING_BASE_URL` for a separate server).
Answers still come from the main model, and eligibility and numbers still come from the engine. See
[`finetune/README.md`](finetune/README.md).

## Evaluation (one command)

```bash
cd backend && .venv/bin/python ../eval/run_eval.py
```

Runs the golden set (`eval/golden_set.jsonl`) through `/api/ask` for every configured LLM provider and with the LLM
off. It checks status, rule match, citations, refusals, language, expired facilitations, prompt injection, PII and
turnover leakage (captured prompts, logs, database), estimator boundaries and latency, and writes `eval/report.md`
+ `eval/report.json`. Add `--load http://localhost:8000` for a 50-user Locust test. Details: `eval/README.md`.

## LLM configuration

The primary model is open-source, served behind any OpenAI-compatible API (`LLM_BASE_URL`, `LLM_MODEL_FAST`,
`LLM_MODEL_MAIN`). Claude is an optional fallback (`LLM_FALLBACK_PROVIDER=anthropic`, `ANTHROPIC_API_KEY`).
With no model configured the app runs in template-only degraded mode.

## Model setup

The demo uses open-weight models (gpt-oss-120b / gpt-oss-20b, Whisper large-v3) served by Groq through its
OpenAI-compatible API. Licenses: [LICENSES.md](LICENSES.md).

1. **Create the key.** Sign in at https://console.groq.com, open *API Keys*, and create a key for this project.
2. **Put it on the server only.** Copy `.env.example` to `.env` on the server and set `LLM_API_KEY=` (and
   `STT_API_KEY=`, which can be the same Groq key). `.env` is git-ignored. Docker Compose reads `.env` at the repo
   root. For local runs from `backend/`, the settings are read from `backend/.env`. Never commit the key, and never paste
   it in chat, tickets or logs. The app never logs prompts, answers or keys. It logs only the model id,
   token counts, latency and HTTP status.
3. **Check the model ids** against what the provider actually serves:

   ```bash
   cd backend && .venv/bin/python -m app.llm.check_models
   ```

   With Docker: `docker compose exec backend python -m app.llm.check_models`.
   This prints the available ids and verifies `LLM_MODEL_MAIN`, `LLM_MODEL_FAST`, `STT_MODEL` and `STT_MODEL_ALT`.
   For a wrong id it prints the closest matches. Exit code 0 means all ids were found.
4. **Compare models** by running the same tests on each model (understanding JSON, answer composer,
   and STT when `eval/audio/transcripts.jsonl` exists):

   ```bash
   cd backend && .venv/bin/python ../eval/compare_models.py --models some/other-model-id
   ```

   The defaults are `openai/gpt-oss-20b` and `openai/gpt-oss-120b` at temperature 0.2. The script writes
   `eval/model_comparison.md` and `eval/model_comparison.json`. It needs a valid key and makes paid API calls
   (8 short requests per model).
5. **Switch models by editing `.env` only:** `LLM_MODEL_MAIN`, `LLM_MODEL_FAST`, `LLM_REASONING_EFFORT_*`,
   `STT_MODEL`. Then restart the backend. To self-host later, point `LLM_BASE_URL` / `STT_BASE_URL` at your own
   OpenAI-compatible server (for example vLLM, or `STT_MODE=local` for faster-whisper). No code change is needed.

Behaviour on errors:
- 429, 5xx and network errors are retried with exponential backoff, up to `LLM_MAX_RETRIES=3` times.
- `LLM_TIMEOUT_S` sets the per-request timeout.
- If the last retry fails, the answer is built from the rules-engine templates (degraded mode).
- `reasoning_effort` is sent only when set. A model that rejects it is remembered and is called without it.
- Reasoning models get extra output-token headroom for their hidden reasoning (low +1024, medium +4096,
  high +8192), so the visible JSON is not cut off.

## Layout

```
backend/   FastAPI app (app/rules = the Mirror, app/shield = PII shield, app/llm = providers),
           app/knowledge = corpus ingest + hybrid search,
           app/understanding + app/answer = /api/ask pipeline, rules_data/ (facts.json, rules/,
           simplified_brackets.json, templates/), corpus/ (official PDFs + sources.json), tests/
frontend/  React + TS + Vite + Tailwind, RTL-first
eval/      golden set + evaluation harness (phase 12)
docs/      status, researcher guide
```
