# TAX MIRROR 4.0 — مرآة الضرائب الذكية

مساعد ضريبي ذكي بالعامية لفهم التيسيرات الضريبية في مصر. **المساعد هو الباب، والمرآة هي العقل.**

> نموذج أولي مستقل لهاكاثون (مسار TAX-02). ليس تابعًا لمصلحة الضرائب المصرية أو وزارة المالية،
> وإجاباته استرشادية ولا تُعد فتوى ضريبية.

- Project context and non-negotiable rules: [`CLAUDE.md`](CLAUDE.md)
- What is implemented vs. pending: [`docs/FEATURES_STATUS.md`](docs/FEATURES_STATUS.md)
- Tax researcher guide (Arabic): [`docs/RESEARCHER_GUIDE.md`](docs/RESEARCHER_GUIDE.md)
- Tools and accounts: [`docs/TOOLS.md`](docs/TOOLS.md)

## Run locally with Docker

```bash
cp .env.example .env
docker compose up --build
```

- Frontend: http://localhost:5173
- API health: http://localhost:8000/health
- API docs (OpenAPI): http://localhost:8000/docs

## Run without Docker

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

Every rule currently loaded is a `SAMPLE-*` fixture with placeholder values. They are not law.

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

## LLM configuration

The primary model is open-source, served behind any OpenAI-compatible API (`LLM_BASE_URL`, `LLM_MODEL_FAST`,
`LLM_MODEL_MAIN`). Claude is an optional fallback (`LLM_FALLBACK_PROVIDER=anthropic`, `ANTHROPIC_API_KEY`).
With no model configured the app runs in template-only degraded mode.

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
