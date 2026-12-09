# Features status — what is real vs. simulated

| Area | Status | Notes |
|---|---|---|
| Rules engine (the Mirror) | ✅ implemented, tested | deterministic, versioned, 4-state conditions, deadlines, exclusions, alternatives for expired rules, amended/supersedes links |
| Fact vocabulary (`facts.json`) | ✅ implemented | rules failing vocabulary validation do not load; `GET /api/facts` |
| Brackets schema (`simplified_brackets.json`) | ✅ schema + version selection | estimator itself is phase 5.5 |
| Rules API (`/api/rules`, `/api/rules/evaluate`) | ✅ implemented | |
| LLM provider layer (`app/llm/`) | ✅ implemented, tested with mocks | OpenAI-compatible (open-source primary) + Claude fallback; usage records hold no text. Not yet called against a real endpoint |
| PII shield (text) | ✅ implemented, tested | regex + cue-based names/addresses, Arabic & Franco cues, turnover-amount guards; no NER model yet |
| Franco-Arabic detection | ✅ heuristic | word list + digit-letters; to be measured on the golden set |
| PII shield (images) | ✅ helper implemented | needs OCR word boxes (phase 6) |
| Log scrubbing | ✅ implemented | filter on every handler |
| DB schema (rules, evaluations, audit_log) | ✅ migration 0001 | verified on PostgreSQL 16 |
| Legal rules & brackets | ⚠️ SAMPLE only | placeholders; real values await the tax researcher |
| Sources manifest | 🟡 15 entries | URLs only where given in the project docs; rest to collect |
| RAG / knowledge | ⏳ phase 4 | |
| Conversation (`/api/ask`) | ⏳ phase 5 | |
| Estimator | ⏳ phase 5.5 | |
| Voice / OCR | ⏳ phase 6 | |
| Chat UI | 🟡 placeholder page | RTL, AR/EN toggle, health check |
| Privacy / terms pages | ⏳ phase 7 | |
| Staff console, handoff | ⏳ phase 8 | |
| Dashboard + operations/cost panel | ⏳ phase 9 | usage records already captured in memory |
| Rule update workflow | ⏳ phase 10 | |
| PDF report, .ics, widget, letter decoder | ⏳ phase 11 | |
| Evaluation harness | ⏳ phase 12 | golden set seeded with placeholder rows |
| Production deploy, Sentry, LICENSES.md | 🟡 Caddyfile + Dockerfiles drafted | phase 13 |
| TTS, LoRA | ⏳ optional phases 14–15 | |

Known limitations of the shield today: numbers written out in words are not detected; names are only caught
after explicit cues ("اسمي", "my name is", "esmy").
