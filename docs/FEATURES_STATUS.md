# Features status — what is real vs. simulated

| Area | Status | Notes |
|---|---|---|
| Rules engine (the Mirror) | ✅ implemented, tested | deterministic, versioned, 4-state conditions, deadlines, exclusions |
| Rules API (`/api/rules`, `/api/rules/evaluate`) | ✅ implemented | |
| PII shield (text) | ✅ implemented, tested | regex + cue-based names/addresses; no NER model yet |
| PII shield (images) | ✅ helper implemented | needs OCR word boxes (phase 6) |
| Log scrubbing | ✅ implemented | filter on every handler |
| DB schema (rules, evaluations, audit_log) | ✅ migration 0001 | verified on PostgreSQL 16 |
| Legal rules | ⚠️ SAMPLE only | placeholder fixtures; real rules await the tax researcher |
| RAG / knowledge | ⏳ phase 4 | |
| Conversation (`/api/ask`) | ⏳ phase 5 | |
| Voice / OCR | ⏳ phase 6 | |
| Chat UI | 🟡 placeholder page | RTL, AR/EN toggle, health check |
| Staff console, handoff | ⏳ phase 8 | |
| Dashboard | ⏳ phase 9 | |
| Rule update workflow | ⏳ phase 10 | |
| PDF report, .ics, widget, letter decoder | ⏳ phase 11 | |
| Evaluation harness | ⏳ phase 12 | golden set seeded with 3 placeholder rows |
| Production deploy | 🟡 Caddyfile + Dockerfiles drafted | phase 13 |

Known limitations of the shield today: numbers written out in words are not detected;
names are only caught after explicit cues ("اسمي", "my name is").
