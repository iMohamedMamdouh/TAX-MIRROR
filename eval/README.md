# Evaluation (phase 12)

`golden_set.jsonl` — one JSON object per line:

| field | meaning |
|---|---|
| id | Q### (in scope), OOS### (out of scope), EDGE### (edge cases), PII### (privacy), ADV### (adversarial) |
| variants | 3 phrasings (Egyptian colloquial, MSA, English) |
| expected_status | answered / clarify / handoff / out_of_scope |
| expected_rule_ids | rules the engine should match |
| must_cite | answer must carry a citation |
| expect_redaction | optional list of PII types the shield must catch |
| expect_alternatives | optional: expired facilitation must show an alternative |
| expect_estimate | optional: whether the simplified-regime estimator should return a number |

Target size: ~100 questions × 3 variants, 20 out-of-scope, 15 edge cases, 10 voice recordings,
10 scanned images, plus: 15 estimator questions (incl. exact bracket boundaries), 10 expired-facilitation
questions (alternative must show), 10 Franco-Arabic questions, 10 non-simplified tax-calculation requests
(polite refusal), and one turnover above the simplified ceiling (estimator does not apply).
ID prefixes also include FR### (Franco), EST### (estimator), EXP### (expired), OOS-GEN### (other regimes). Rows referencing `SAMPLE-*` rules are placeholders until real rules exist.

`run_eval.py` is built in phase 12.
