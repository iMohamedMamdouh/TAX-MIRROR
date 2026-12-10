# Licenses

Every third-party component the project ships, runs or calls, with its license. Python and npm entries were
read from the installed packages' own metadata on 2026-12-10 (versions are those resolved at that date; the
ranges in `requirements*.txt` / `package.json` allow newer releases, whose license should be re-checked on
upgrade). System packages are the Debian packages installed in `backend/Dockerfile`. Nothing below is
modified by this project except the Cairo font conversion noted in its row.

## Models

Models are open-weight; in the demo they are served by a hosting provider (Groq); in production they can be
self-hosted on government infrastructure.

| Model | Role | Publisher | License | Source |
|---|---|---|---|---|
| gpt-oss-120b | main LLM (`LLM_MODEL_MAIN`) | OpenAI (open-weight) | Apache 2.0 | https://huggingface.co/openai/gpt-oss-120b |
| gpt-oss-20b | fast LLM (`LLM_MODEL_FAST`) | OpenAI (open-weight) | Apache 2.0 | https://huggingface.co/openai/gpt-oss-20b |
| Whisper large-v3 | speech-to-text (`STT_MODEL`) | OpenAI | MIT (see note) | https://github.com/openai/whisper · https://huggingface.co/openai/whisper-large-v3 |
| Whisper large-v3-turbo | speech-to-text, alternative (`STT_MODEL_ALT`) | OpenAI | MIT (see note) | https://github.com/openai/whisper · https://huggingface.co/openai/whisper-large-v3-turbo |
| BAAI/bge-m3 | embeddings (search), runs locally | BAAI | MIT | https://huggingface.co/BAAI/bge-m3 |
| Qwen2.5-1.5B-Instruct | optional LoRA base for the understanding step (phase 15, `finetune/`) | Qwen (Alibaba) | Apache 2.0 | https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct |
| Qwen2.5-0.5B-Instruct | CPU smoke tests of the fine-tuning pipeline only | Qwen (Alibaba) | Apache 2.0 | https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct |
| Qwen 3.8 27B | candidate only, not used yet | Qwen (Alibaba) | **TO BE VERIFIED** from its model card before use | https://huggingface.co/Qwen/Qwen3.8-27B |

Notes (checked 2026-12-09):
- gpt-oss: the Hugging Face model cards list `apache-2.0`.
- Whisper: the code and model weights in the openai/whisper repository are under the MIT License (its `LICENSE`
  file). The Hugging Face card for whisper-large-v3 lists `apache-2.0`, and the large-v3-turbo card lists no
  license. Both licenses are permissive. A reviewer should confirm which text applies before production.
- bge-m3: the Hugging Face model card lists `license: mit`.
- Qwen2.5-0.5B/1.5B-Instruct: the Hugging Face model cards list `license: apache-2.0` (checked 2026-12-10).
  A LoRA adapter trained on them is a derivative of the base: keep the base's license and notice with it.
- Qwen 3.8 27B: the model page exists, but its license was not checked. Do not use it until a reviewer
  records the license from the model card.
- Hosting: when Groq serves a model, Groq's terms of service also apply to that use. Self-hosting removes
  that dependency.
- The licenses above cover the model weights. They do not cover the content of answers, which comes from the
  rules engine and official sources.

## Text-to-speech (listen button, phase 14)

| Option | Where the voice runs | License / terms |
|---|---|---|
| Device voice (default, `TTS_PROVIDER=browser`) | the user's browser (Web Speech API); the text never leaves the device | the voices belong to the user's operating system or browser vendor; the project ships none |
| Piper (`TTS_PROVIDER=piper`) | this server, local CLI | **TO BE VERIFIED before use**: the original `rhasspy/piper` code is MIT, its successor `OHF-Voice/piper1-gpl` is GPL-3.0 (run as a separate program, not linked); each voice model has its own license on its model card |
| Any OpenAI-compatible speech server (`TTS_PROVIDER=openai_compatible`) | the configured host | the license of the model it serves and the host's terms; record them here before production use |

No TTS model is bundled or downloaded by the project.

## Fonts and libraries bundled for the PDF report

| Item | Use | License | Source |
|---|---|---|---|
| Cairo (Arabic + Latin subsets, regular/bold) | readiness report PDF (`backend/app/report/fonts/`, converted from the fontsource WOFF files to TTF and renamed "Cairo Arabic"/"Cairo Latin" internally so the two subsets do not collide) | SIL Open Font License 1.1 (text in `backend/app/report/fonts/OFL.txt`; no Reserved Font Name) | https://github.com/Gue3bara/Cairo |
| WeasyPrint | HTML → PDF | BSD-3-Clause | https://github.com/Kozea/WeasyPrint |

## Fine-tuning packages (`finetune/requirements.txt`, not used by the app)

| Package | Version checked | License |
|---|---|---|
| PyTorch | 2.15 | BSD-3-Clause (bundled parts: Apache-2.0, MIT, BSL-1.0, Zlib and others per its metadata) |
| Transformers | 5.27 | Apache 2.0 |
| PEFT | 0.22 | Apache 2.0 |
| Accelerate | 1.16 | Apache 2.0 |
| bitsandbytes (optional, QLoRA on CUDA) | not installed here | MIT per its repository; re-check on install |

## Python packages (backend, `backend/requirements*.txt`)

| Package | Version checked | License | Notes |
|---|---|---|---|
| FastAPI | 0.115 | MIT | |
| Starlette | 0.46 | BSD-3-Clause | FastAPI dependency |
| Uvicorn | 0.32 | BSD-3-Clause | ASGI worker |
| Gunicorn | 23 | MIT | process manager in production |
| Pydantic / pydantic-settings | 2.x | MIT | |
| SQLAlchemy | 2.0 | MIT | |
| Alembic | 1.14 | MIT | migrations |
| psycopg / psycopg-binary | 3.2 | LGPL-3.0-only | used unmodified as a library; the LGPL allows this in closed or open applications |
| pgvector (Python) | 0.3 | MIT | |
| NumPy | 2.x | BSD-3-Clause (+ bundled 0BSD, MIT, Zlib, CC0-1.0) | |
| python-multipart | 0.0.x | Apache-2.0 | uploads |
| httpx | 0.27 | BSD-3-Clause | OpenAI-compatible LLM / speech client |
| anthropic | 2.x | Apache-2.0 | optional fallback provider only |
| PyJWT | 2.x | MIT | staff login tokens |
| pytesseract | 0.3 | Apache-2.0 | wrapper around the Tesseract binary |
| opencv-python-headless | 4.10+ | Apache-2.0 | OCR pre-processing |
| WeasyPrint | 62+ | BSD-3-Clause | PDF report |
| sentry-sdk | 2.x | MIT | error monitoring, only when `SENTRY_DSN` is set |
| sentence-transformers | 3+ | Apache-2.0 | `requirements-ml.txt` (embeddings) |
| PyTorch (CPU wheels) | 2.x | BSD-3-Clause (+ bundled Apache-2.0, BSD-2-Clause, BSL-1.0, ISC, MIT, Zlib) | `requirements-ml.txt` |
| transformers / tokenizers / huggingface-hub | — | Apache-2.0 | sentence-transformers dependencies |
| scikit-learn | — | BSD-3-Clause | sentence-transformers dependency |
| Pillow | — | MIT-CMU (HPND) | images |
| faster-whisper | 1.1+ | MIT | local speech-to-text (production option) |
| CTranslate2 | 4.x | MIT | faster-whisper runtime |
| PyAV (av) | 11–15 | BSD-3-Clause | audio decoding |
| pytest | 8 | MIT | development only |
| Ruff | 0.8 | MIT | development only |
| Locust | 2.x | MIT | `eval/` load test only, not deployed |

## Frontend (npm, `frontend/package.json`)

| Package | License | Shipped to browsers? |
|---|---|---|
| React, React DOM | MIT | yes |
| Recharts | MIT | yes (staff dashboard) |
| @fontsource/cairo (Cairo font files) | SIL OFL 1.1 | yes (web font) |
| Tailwind CSS, @tailwindcss/vite | MIT | generated CSS only |
| Vite, @vitejs/plugin-react | MIT | build only |
| TypeScript | Apache-2.0 | build only |
| oxlint | MIT | development only |

Transitive npm dependencies are bundled by Vite into `dist/assets`; their licenses can be listed on demand
with `npx license-checker --production --summary` in `frontend/`.

## Runtime infrastructure (Docker images and system packages)

| Component | Use | License | Source |
|---|---|---|---|
| Docker Engine + Compose plugin | runs the stack on the server | Apache-2.0 | https://github.com/moby/moby |
| `python:3.12-slim` (Debian) | backend base image | Python: PSF-2.0; Debian packages: their own (mostly GPL/LGPL/BSD/MIT) | https://hub.docker.com/_/python |
| PostgreSQL 16 (`pgvector/pgvector:pg16`) | database | PostgreSQL License | https://www.postgresql.org/about/licence/ |
| pgvector (extension) | vector search | PostgreSQL License | https://github.com/pgvector/pgvector |
| Caddy 2 (`caddy:2-alpine`) | web server, automatic HTTPS | Apache-2.0 | https://github.com/caddyserver/caddy |
| Node.js 22 (`node:22-alpine`) | builds the frontend; not in the running image | MIT | https://github.com/nodejs/node |
| Tesseract OCR + `ara`/`eng` trained data | OCR of scanned letters and PDFs | Apache-2.0 | https://github.com/tesseract-ocr/tesseract |
| Poppler utils (pdftotext, pdftoppm) | PDF text and page images | GPL-2.0 / GPL-3.0 | run as separate programs, not linked |
| FFmpeg (Debian build) | audio duration / decoding | GPL-2.0-or-later (Debian build) | run as a separate program, not linked |
| Pango, HarfBuzz, fontconfig | WeasyPrint text layout | LGPL-2.1-or-later (Pango), MIT (HarfBuzz, fontconfig) | Debian packages |
| Noto fonts (`fonts-noto-core`) | fallback glyphs in the PDF | SIL OFL 1.1 | https://github.com/notofonts |

GPL programs (Poppler, FFmpeg) are invoked as separate command-line processes and are not modified or linked
into the application, so they do not change the license of the project's own code.

## External services (optional, configured by `.env`)

| Service | Use | Terms |
|---|---|---|
| Groq (demo host for the open-weight models and Whisper) | LLM and speech-to-text API | Groq terms of service; self-hosting the same open-weight models removes it |
| Anthropic API | optional fallback / comparison only (`LLM_FALLBACK_PROVIDER`) | Anthropic commercial terms |
| Sentry | error monitoring; personal data scrubbed before sending (`app/core/monitoring.py`) | Sentry terms; the SDK is MIT |
| UptimeRobot | external uptime checks of `/health` and `/ready` | UptimeRobot terms; receives no user data |
| Let's Encrypt | TLS certificates (requested by Caddy) | Let's Encrypt Subscriber Agreement |

## Official sources

The documents in `backend/corpus/` are official Egyptian legal texts and ETA publications, listed with their
URLs in `backend/corpus/sources.json`. They are public documents used for reference and citation; the project
claims no rights in them and no affiliation with the Egyptian Tax Authority or the Ministry of Finance.
