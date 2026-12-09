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

## LLM configuration

The primary model is open-source, served behind any OpenAI-compatible API (`LLM_BASE_URL`, `LLM_MODEL_FAST`,
`LLM_MODEL_MAIN`). Claude is an optional fallback (`LLM_FALLBACK_PROVIDER=anthropic`, `ANTHROPIC_API_KEY`).
With no model configured the app runs in template-only degraded mode.

## Layout

```
backend/   FastAPI app (app/rules = the Mirror, app/shield = PII shield, app/llm = providers),
           rules_data/ (facts.json, rules/, simplified_brackets.json, templates/), corpus/ (sources.json), tests/
frontend/  React + TS + Vite + Tailwind, RTL-first
eval/      golden set + evaluation harness (phase 12)
docs/      status, researcher guide
```
