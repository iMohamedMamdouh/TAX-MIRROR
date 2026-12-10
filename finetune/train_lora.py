"""LoRA / QLoRA fine-tuning of a SMALL open-source model for the understanding layer (intent + facts only).

The organizers allow fine-tuning only for small models; this script refuses bases above --max-params-b
(default 4B parameters). The loss is computed on the assistant JSON only (the prompt is masked).

    python finetune/train_lora.py --base Qwen/Qwen2.5-1.5B-Instruct --data finetune/data --out finetune/out/run1
    python finetune/train_lora.py ... --qlora          # 4-bit base (needs CUDA + bitsandbytes)

The adapter is saved to <out>/adapter with training_meta.json (base model, data manifest, prompt hash).
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_jsonl, serving_context  # noqa: E402

DEFAULT_BASE = "Qwen/Qwen2.5-1.5B-Instruct"
DEFAULT_MAX_PARAMS_B = 4.0


class TooLargeModel(ValueError):
    pass


def check_size(n_params: int, max_params_b: float = DEFAULT_MAX_PARAMS_B) -> None:
    """Organizer rule: only small models are fine-tuned."""
    if n_params > max_params_b * 1e9:
        raise TooLargeModel(f"base model has {n_params / 1e9:.2f}B parameters; the limit is {max_params_b}B "
                            "(fine-tuning is allowed for small models only)")


def count_params(base: str) -> int:
    """Count parameters from the config without downloading or allocating the weights."""
    import torch
    from transformers import AutoConfig, AutoModelForCausalLM

    config = AutoConfig.from_pretrained(base)
    with torch.device("meta"):
        model = AutoModelForCausalLM.from_config(config)
    return sum(p.numel() for p in model.parameters())


def encode(tokenizer, messages: list[dict], max_len: int) -> dict | None:
    """Token ids for the whole chat; labels = -100 on the prompt so only the assistant JSON is learned."""
    prompt = tokenizer.apply_chat_template(messages[:-1], tokenize=False, add_generation_prompt=True)
    full = tokenizer.apply_chat_template(messages, tokenize=False)
    if not full.startswith(prompt):
        raise ValueError("chat template does not extend the prompt with the assistant turn")
    p_ids = tokenizer(prompt, add_special_tokens=False)["input_ids"]
    f_ids = tokenizer(full, add_special_tokens=False)["input_ids"]
    if len(f_ids) > max_len:
        return None
    labels = [-100] * len(p_ids) + f_ids[len(p_ids):]
    return {"input_ids": f_ids, "labels": labels}


def _batches(rows: list[dict], size: int, pad_id: int, shuffle: bool, rng: random.Random):
    import torch

    order = list(range(len(rows)))
    if shuffle:
        rng.shuffle(order)
    for i in range(0, len(order), size):
        chunk = [rows[j] for j in order[i:i + size]]
        width = max(len(r["input_ids"]) for r in chunk)
        ids = torch.full((len(chunk), width), pad_id)
        labels = torch.full((len(chunk), width), -100)
        mask = torch.zeros((len(chunk), width), dtype=torch.long)
        for k, r in enumerate(chunk):
            n = len(r["input_ids"])
            ids[k, :n] = torch.tensor(r["input_ids"])
            labels[k, :n] = torch.tensor(r["labels"])
            mask[k, :n] = 1
        yield ids, labels, mask


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--data", type=Path, default=Path(__file__).resolve().parent / "data")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--epochs", type=float, default=3)
    ap.add_argument("--max-steps", type=int, default=0, help="stop after N optimizer steps (smoke tests)")
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--grad-accum", type=int, default=4)
    ap.add_argument("--max-len", type=int, default=2048)
    ap.add_argument("--r", type=int, default=16)
    ap.add_argument("--alpha", type=int, default=32)
    ap.add_argument("--dropout", type=float, default=0.05)
    ap.add_argument("--gradient-checkpointing", action="store_true", help="less memory, slower")
    ap.add_argument("--qlora", action="store_true", help="4-bit NF4 base (CUDA + bitsandbytes)")
    ap.add_argument("--max-params-b", type=float, default=DEFAULT_MAX_PARAMS_B)
    ap.add_argument("--allow-unreviewed-data", action="store_true",
                    help="accept a dataset built with --allow-unreviewed (smoke tests; the adapter is marked)")
    ap.add_argument("--seed", type=int, default=13)
    args = ap.parse_args(argv)

    manifest = json.loads((args.data / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("allow_unreviewed") and not args.allow_unreviewed_data:
        print("refusing: the dataset contains unreviewed labels (rebuild without --allow-unreviewed, or pass "
              "--allow-unreviewed-data for a smoke test)", file=sys.stderr)
        return 2
    from datetime import date

    current = serving_context(date.fromisoformat(manifest["as_of"])).prompt_sha256
    if current != manifest["prompt_sha256"]:
        print("refusing: the serving prompt changed since the dataset was built; rebuild it", file=sys.stderr)
        return 2

    n_params = count_params(args.base)
    check_size(n_params, args.max_params_b)

    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    random.seed(args.seed)
    torch.manual_seed(args.seed)
    rng = random.Random(args.seed)
    cuda = torch.cuda.is_available()
    tokenizer = AutoTokenizer.from_pretrained(args.base)
    pad_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else tokenizer.eos_token_id

    kwargs: dict = {}
    if args.qlora:
        if not cuda:
            print("--qlora needs CUDA", file=sys.stderr)
            return 2
        from transformers import BitsAndBytesConfig

        kwargs["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                           bnb_4bit_compute_dtype=torch.bfloat16,
                                                           bnb_4bit_use_double_quant=True)
    else:
        kwargs["dtype"] = torch.bfloat16 if cuda else torch.float32
    model = AutoModelForCausalLM.from_pretrained(args.base, **kwargs)
    if args.qlora:
        from peft import prepare_model_for_kbit_training

        model = prepare_model_for_kbit_training(model)
    if args.gradient_checkpointing:
        model.gradient_checkpointing_enable()
        model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(r=args.r, lora_alpha=args.alpha, lora_dropout=args.dropout,
                                             target_modules="all-linear", task_type="CAUSAL_LM"))
    device = torch.device("cuda" if cuda else "cpu")
    if not args.qlora:
        model.to(device)
    model.print_trainable_parameters()

    def load(split: str) -> list[dict]:
        rows = [encode(tokenizer, r["messages"], args.max_len) for r in read_jsonl(args.data / f"{split}.jsonl")]
        kept = [r for r in rows if r is not None]
        if len(kept) < len(rows):
            print(f"{split}: skipped {len(rows) - len(kept)} rows longer than --max-len")
        return kept

    train, val = load("train"), load("val")
    if not train:
        print("empty training split", file=sys.stderr)
        return 1
    steps_per_epoch = math.ceil(len(train) / args.batch / args.grad_accum)
    total = args.max_steps or max(1, math.ceil(steps_per_epoch * args.epochs))
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr, weight_decay=0.0)
    warmup = max(1, total // 10)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1.0, (s + 1) / warmup) * max(0.0, (total - s) / max(1, total - warmup)))

    def val_loss() -> float | None:
        if not val:
            return None
        model.eval()
        tot = n = 0.0
        with torch.no_grad():
            for ids, labels, mask in _batches(val, args.batch, pad_id, False, rng):
                out = model(input_ids=ids.to(device), attention_mask=mask.to(device), labels=labels.to(device))
                tot += out.loss.item()
                n += 1
        model.train()
        return tot / n

    log: list[dict] = []
    step = 0
    best: float | None = None
    adapter_dir = args.out / "adapter"
    t0 = time.time()
    model.train()
    while step < total:
        micro = 0
        for ids, labels, mask in _batches(train, args.batch, pad_id, True, rng):
            out = model(input_ids=ids.to(device), attention_mask=mask.to(device), labels=labels.to(device))
            (out.loss / args.grad_accum).backward()
            micro += 1
            if micro % args.grad_accum:
                continue
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad()
            step += 1
            log.append({"step": step, "loss": round(out.loss.item(), 4), "s": round(time.time() - t0, 1)})
            print(log[-1], flush=True)
            if step >= total:
                break
        if micro % args.grad_accum:  # leftover gradients at the end of the epoch
            opt.step()
            sched.step()
            opt.zero_grad()
            step += 1
        vl = val_loss()
        log.append({"step": step, "val_loss": vl})
        print(log[-1], flush=True)
        if best is None or (vl is not None and vl < best) or not val:
            best = vl
            model.save_pretrained(adapter_dir)
            tokenizer.save_pretrained(adapter_dir)

    meta = {
        "base_model": args.base, "base_params": n_params, "method": "qlora" if args.qlora else "lora",
        "lora": {"r": args.r, "alpha": args.alpha, "dropout": args.dropout, "target_modules": "all-linear"},
        "steps": step, "best_val_loss": best, "seed": args.seed, "train_rows": len(train), "val_rows": len(val),
        "dataset_manifest": manifest, "prompt_sha256": manifest["prompt_sha256"],
        "task": "understanding layer only: intent + facts from facts.json (never eligibility or numbers)",
        "smoke_test_only": bool(manifest.get("allow_unreviewed")), "log": log,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "training_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (adapter_dir / "training_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"adapter saved to {adapter_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
