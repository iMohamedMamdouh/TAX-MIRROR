# Phase 15 (optional): LoRA fine-tuning of the understanding layer

The goal is a **small** open-source model that does one job: it reads the user's question (Egyptian colloquial
Arabic, Franco-Arabic or English) and returns the intent plus facts from `backend/rules_data/facts.json`. It
never decides eligibility and never computes numbers: the rules engine still does both (CLAUDE.md rule 1).
Answers are still written by `LLM_MODEL_MAIN`. Organizer rule: only small models are fine-tuned.
`train_lora.py` refuses any base above 4B parameters (`--max-params-b`).

## Pipeline

```
data_src/ (labels, reviewed by a person)
  golden_labels.jsonl  labels for each eval/golden_set.jsonl variant (the text stays in the golden set)
  templates.jsonl      sentence templates × slot fillers ({activity_type} → a facts.json value)
  paraphrases.jsonl    LLM-drafted paraphrases (propose_paraphrases.py), used only once reviewed
        │ build_dataset.py   reviewed only · shield.redact · labels checked against facts.json + intents
        ▼                    · split by group 80/10/10 · exact serving prompt
data/{train,val,test}.jsonl + manifest.json
        │ train_lora.py      PEFT LoRA (r 16, α 32, all linear layers) or --qlora; loss on the JSON only
        ▼
out/<run>/adapter + training_meta.json
        │ evaluate.py        base vs fine-tuned (+ heuristic, + any OpenAI-compatible endpoint)
        ▼
out/<run>/eval/report.md     intent accuracy, fact P/R/F1, exact match, JSON validity, invented facts
        │ export_adapter.py  adapter copy (or --merge) + SERVING.txt
        ▼
vLLM / any OpenAI-compatible server → LLM_MODEL_UNDERSTANDING
```

## Commands

```bash
pip install -r backend/requirements.txt -r finetune/requirements.txt
cd backend   # scripts import the app (the prompt, facts.json, the shield)
python ../finetune/build_dataset.py                       # → finetune/data/
python ../finetune/train_lora.py --base Qwen/Qwen2.5-1.5B-Instruct --out ../finetune/out/run1
python ../finetune/evaluate.py --base Qwen/Qwen2.5-1.5B-Instruct --adapter ../finetune/out/run1/adapter \
    --heuristic --out ../finetune/out/run1/eval
python ../finetune/export_adapter.py --run ../finetune/out/run1 --dest ../export/tm-understanding
```

On a GPU, `--qlora` loads the base in 4 bits (needs `bitsandbytes`). On a CPU, use `--batch 1
--gradient-checkpointing`. With those settings a 0.5B model peaked at about 5 GB of RAM, at about one minute per
step of 4 examples. Without gradient checkpointing it ran out of memory on a 15 GB machine.

## Smoke run (2026-12-10, CPU, unreviewed labels: pipeline check only)

The full report is in `reports/smoke_2026-12-10.md`. The base was Qwen2.5-0.5B-Instruct, trained for 1 epoch
(46 steps), with val loss 0.093. On 57 test rows:

| | intent acc. | fact F1 | exact match | invented facts |
|---|---|---|---|---|
| keyword heuristic (no LLM) | 0.93 | 0.96 | 0.86 | 0 |
| base 0.5B | 0.14 | 0.00 | 0.04 | 76 |
| base 0.5B + LoRA | 0.42 | 0.50 | 0.18 | 3 |

How to read this:
- The pipeline works end to end, and LoRA clearly moves the model toward the vocabulary (invented facts went
  from 76 to 3).
- A 0.5B model after one CPU epoch is not useful yet.
- The heuristic scores high here because the draft labels and the test sentences are close to its own keywords.
  That is no proof it generalises to free text.
- The real run should use reviewed labels and reviewed paraphrases, the 1.5B base on a GPU for 3 epochs, and
  `--holdout-golden`.

## Rules for the data

- **Review first.** Rows with `"reviewed": false` are skipped. `--allow-unreviewed` exists only for smoke
  tests. The manifest then carries a warning, `train_lora.py` refuses the data unless
  `--allow-unreviewed-data` is passed, and `export_adapter.py` refuses the adapter unless `--allow-smoke` is
  passed. **Every label shipped today is an assistant draft (`labelled_by`) and still needs review.**
- **No PII.** Every input goes through `shield.redact()`, exactly as in the app. A row in which the shield still
  detects PII after redaction is dropped. Labels never hold personal data. facts.json has no such fact.
- **Same prompt as serving.** The system prompt comes from `build_system_prompt()` + `json_instructions()`,
  and the user turn from `wrap_user_text()`, which are the functions the app calls. A test checks that it is
  byte-for-byte what `OpenAICompatibleProvider` sends. The manifest records the prompt hash. Training refuses a
  dataset built with a different prompt, so rebuild after any change to facts.json, intents or published rules.
- **Topics are not learned as knowledge.** The topic list in the prompt comes from the published rules, and
  the target topics come from the rules' keywords. Rules change without retraining, and the app drops any topic
  that is not in the current list.
- **Contamination.** Golden-set variants are also eval/run_eval.py's test questions. Use `--holdout-golden` to
  put all of them in the test split when you want an honest comparison with the end-to-end eval.
- **Paraphrases.** `propose_paraphrases.py` asks the configured LLM for drafts (shielded input, PII-checked
  output) and copies the parent's labels. A reviewer checks the meaning, fixes labels where needed and sets
  `reviewed: true`.

## Serving

`export_adapter.py` writes `SERVING.txt`. The recommended setup is vLLM with the adapter as a named LoRA module:

```bash
vllm serve Qwen/Qwen2.5-1.5B-Instruct --enable-lora --max-lora-rank 64 --lora-modules tm-understanding=export/tm-understanding
```

```dotenv
LLM_MODEL_UNDERSTANDING=tm-understanding
# only if it is not the LLM_BASE_URL server:
LLM_UNDERSTANDING_BASE_URL=http://nlu-host:8000/v1
LLM_UNDERSTANDING_API_KEY=
```

- On the same server, the provider uses this model for `purpose="understand"` only.
- On a separate server, `RoutedProvider` sends only the understanding step there and falls back to the normal
  chain on any error, then to the keyword heuristics.
- The output is validated exactly as before: unknown facts and values are dropped, never invented.
- Compare in production conditions with `evaluate.py --endpoint http://host:8000/v1 --model tm-understanding`.

## Base model

The default base is `Qwen/Qwen2.5-1.5B-Instruct`. It is Apache-2.0 per its Hugging Face card (checked
2026-12-10), Arabic-capable and has 1.5B parameters. `Qwen/Qwen2.5-0.5B-Instruct` (also Apache-2.0) is used
for CPU smoke tests. Record the license of any other base in `LICENSES.md` before use.
