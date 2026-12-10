"""Compare base vs fine-tuned on the understanding task: intent accuracy and fact accuracy.

Backends (any combination, same test rows, same serving prompt):
  --base M                 local HF model M (greedy decoding)
  --base M --adapter DIR   also M + LoRA adapter (the base is evaluated with the adapter disabled)
  --endpoint URL --model N an OpenAI-compatible server (vLLM/TGI/llama.cpp), through the app's own provider
  --heuristic              the keyword fallback the app uses when no LLM is available

    python finetune/evaluate.py --data finetune/data/test.jsonl --base Qwen/Qwen2.5-1.5B-Instruct \
        --adapter finetune/out/run1/adapter --heuristic --out finetune/out/run1/eval

Writes report.md + report.json. Metrics: JSON validity, intent accuracy, fact precision/recall/F1 over
(fact, value) pairs, exact match (intent and all facts), invented facts (outside facts.json).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    Prediction,
    ServingContext,
    parse_prediction,
    read_jsonl,
    score,
    serving_context,
)

from app.understanding.understand import (  # noqa: E402
    LLMUnderstanding,
    build_system_prompt,
    heuristic_understand,
)

Backend = Callable[[dict], Prediction]


def _user_turn(row: dict) -> str:
    return next(m["content"] for m in row["messages"] if m["role"] == "user")


def _unwrap(user: str) -> str:
    body = user.split(">", 1)[1].rsplit("</user_message>", 1)[0]
    return body.strip("\n")


def heuristic_backend(ctx: ServingContext) -> Backend:
    def run(row: dict) -> Prediction:
        intent, facts, _ = heuristic_understand(_unwrap(_user_turn(row)), ctx.vocab, ctx.topics)
        return Prediction(True, intent, facts)
    return run


def endpoint_backend(ctx: ServingContext, url: str, model: str, api_key: str) -> Backend:
    """Same call as the app: OpenAICompatibleProvider.complete_json(purpose='understand')."""
    from app.llm.openai_compatible import OpenAICompatibleProvider

    provider = OpenAICompatibleProvider(url, api_key, model, model, temperature=0.0, max_retries=1)
    system = build_system_prompt(ctx.vocab, ctx.topics)

    def run(row: dict) -> Prediction:
        try:
            raw = provider.complete_json(LLMUnderstanding, system, _user_turn(row), tier="fast", max_tokens=600,
                                         purpose="understand")
        except Exception:  # noqa: BLE001 — counted as invalid output, like the app's fallback
            return Prediction(False, None)
        return parse_prediction(ctx, raw.model_dump_json())
    return run


class HFModel:
    def __init__(self, base: str, adapter: Path | None, max_new_tokens: int = 200):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.cuda = torch.cuda.is_available()
        self.tok = AutoTokenizer.from_pretrained(base)
        self.model = AutoModelForCausalLM.from_pretrained(base, dtype=torch.bfloat16 if self.cuda else torch.float32)
        if adapter is not None:
            from peft import PeftModel

            self.model = PeftModel.from_pretrained(self.model, str(adapter))
        self.model.to("cuda" if self.cuda else "cpu").eval()
        self.max_new_tokens = max_new_tokens

    def generate(self, messages: list[dict], use_adapter: bool = True) -> str:
        prompt = self.tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        ids = self.tok(prompt, return_tensors="pt", add_special_tokens=False).to(self.model.device)
        kwargs = {"max_new_tokens": self.max_new_tokens, "do_sample": False,
                  "pad_token_id": self.tok.pad_token_id or self.tok.eos_token_id}
        with self.torch.no_grad():
            if not use_adapter and hasattr(self.model, "disable_adapter"):
                with self.model.disable_adapter():
                    out = self.model.generate(**ids, **kwargs)
            else:
                out = self.model.generate(**ids, **kwargs)
        return self.tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True)


def hf_backend(ctx: ServingContext, hf: HFModel, use_adapter: bool) -> Backend:
    def run(row: dict) -> Prediction:
        return parse_prediction(ctx, hf.generate(row["messages"][:-1], use_adapter))
    return run


def evaluate(rows: list[dict], backend: Backend) -> tuple[dict, list[dict]]:
    preds, errors = [], []
    t0 = time.time()
    for row in rows:
        p = backend(row)
        preds.append(p)
        if p.intent != row["intent"] or {k: v for k, v in p.facts.items() if v != "unknown"} != row["facts"]:
            errors.append({"id": row["id"], "gold": {"intent": row["intent"], "facts": row["facts"]},
                           "pred": {"intent": p.intent, "facts": p.facts, "json_valid": p.json_valid}})
    metrics = score([{"intent": r["intent"], "facts": r["facts"]} for r in rows], preds)
    metrics["seconds_per_row"] = round((time.time() - t0) / max(1, len(rows)), 3)
    return metrics, errors


def render(results: dict[str, dict], data: Path, manifest: dict | None) -> str:
    cols = ["json_valid", "intent_accuracy", "fact_precision", "fact_recall", "fact_f1", "exact_match"]
    lines = ["# Understanding-layer evaluation", "", f"Data: `{data}` · rows: "
             f"{next(iter(results.values()))['metrics']['n'] if results else 0}"]
    if manifest and manifest.get("allow_unreviewed"):
        lines += ["", "> **Smoke test**: built from UNREVIEWED labels. Not evidence of quality."]
    lines += ["", "| backend | " + " | ".join(cols) + " | invented facts | s/row |",
              "|---" * (len(cols) + 3) + "|"]
    for name, r in results.items():
        m = r["metrics"]
        lines.append(f"| {name} | " + " | ".join(f"{m[c]:.3f}" for c in cols)
                     + f" | {m['invented_facts']} | {m['seconds_per_row']} |")
    for name, r in results.items():
        lines += ["", f"## {name}: per intent", "", "| intent | correct/total |", "|---|---|"]
        lines += [f"| {k} | {v['correct']}/{v['total']} |" for k, v in r["metrics"]["per_intent"].items()]
    lines += ["", "Rows hold only shielded text (no PII); errors are listed by row id in report.json."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=Path(__file__).resolve().parent / "data" / "test.jsonl")
    ap.add_argument("--base")
    ap.add_argument("--adapter", type=Path)
    ap.add_argument("--endpoint")
    ap.add_argument("--model", help="model name served at --endpoint (e.g. the LoRA module name)")
    ap.add_argument("--heuristic", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)

    rows = read_jsonl(args.data)
    if args.limit:
        rows = rows[: args.limit]
    manifest_path = args.data.parent / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
    ctx = serving_context(date.fromisoformat(manifest["as_of"]) if manifest else None)
    if manifest and manifest["prompt_sha256"] != ctx.prompt_sha256:
        print("warning: the serving prompt changed since the dataset was built", file=sys.stderr)

    backends: dict[str, Backend] = {}
    if args.heuristic:
        backends["heuristic (no LLM)"] = heuristic_backend(ctx)
    if args.base:
        hf = HFModel(args.base, args.adapter)
        backends[f"base: {args.base}"] = hf_backend(ctx, hf, use_adapter=False)
        if args.adapter:
            backends[f"fine-tuned: {args.adapter.name}"] = hf_backend(ctx, hf, use_adapter=True)
    if args.endpoint:
        if not args.model:
            ap.error("--endpoint needs --model")
        backends[f"endpoint: {args.model}"] = endpoint_backend(ctx, args.endpoint, args.model,
                                                               os.environ.get("LLM_UNDERSTANDING_API_KEY")
                                                               or os.environ.get("LLM_API_KEY", "none"))
    if not backends:
        ap.error("choose at least one backend")

    results = {}
    for name, backend in backends.items():
        metrics, errors = evaluate(rows, backend)
        results[name] = {"metrics": metrics, "errors": errors}
        print(name, json.dumps({k: v for k, v in metrics.items() if k != "per_intent"}), flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    (args.out / "report.md").write_text(render(results, args.data, manifest), encoding="utf-8")
    print(f"report: {args.out / 'report.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
