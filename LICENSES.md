# Licenses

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
| Qwen 3.8 27B | candidate only, not used yet | Qwen (Alibaba) | **TO BE VERIFIED** from its model card before use | https://huggingface.co/Qwen/Qwen3.8-27B |

Notes (checked 2026-12-09):
- gpt-oss: the Hugging Face model cards list `apache-2.0`.
- Whisper: the code and model weights in the openai/whisper repository are under the MIT License (its `LICENSE`
  file). The Hugging Face card for whisper-large-v3 lists `apache-2.0`, and the large-v3-turbo card lists no
  license. Both licenses are permissive. A reviewer should confirm which text applies before production.
- bge-m3: the Hugging Face model card lists `license: mit`.
- Qwen 3.8 27B: the model page exists, but its license was not checked. Do not use it until a reviewer
  records the license from the model card.
- Hosting: when Groq serves a model, Groq's terms of service also apply to that use. Self-hosting removes
  that dependency.
- The licenses above cover the model weights. They do not cover the content of answers, which comes from the
  rules engine and official sources.

## Fonts and libraries bundled for the PDF report

| Item | Use | License | Source |
|---|---|---|---|
| Cairo (Arabic + Latin subsets, regular/bold) | readiness report PDF (`backend/app/report/fonts/`, converted from the fontsource WOFF files to TTF and renamed "Cairo Arabic"/"Cairo Latin" internally so the two subsets do not collide) | SIL Open Font License 1.1 (text in `backend/app/report/fonts/OFL.txt`; no Reserved Font Name) | https://github.com/Gue3bara/Cairo |
| WeasyPrint | HTML → PDF | BSD-3-Clause | https://github.com/Kozea/WeasyPrint |
