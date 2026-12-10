"""Export a trained adapter for serving behind the same OpenAI-compatible interface the app already uses.

    python finetune/export_adapter.py --run finetune/out/run1 --dest export/tm-understanding           # adapter only
    python finetune/export_adapter.py --run finetune/out/run1 --dest export/tm-understanding-merged --merge

Adapter only (recommended): serve the base with vLLM and load the adapter as a named LoRA module:
    vllm serve <base> --enable-lora --max-lora-rank 64 --lora-modules tm-understanding=<dest>
Then in .env:  LLM_MODEL_UNDERSTANDING=tm-understanding   (+ LLM_UNDERSTANDING_BASE_URL if it is another server)

--merge writes full merged weights (any OpenAI-compatible server can then serve it as a plain model).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

SERVE_NAME = "tm-understanding"


def serving_instructions(base: str, dest: Path, merged: bool) -> str:
    if merged:
        serve = f"vllm serve {dest} --served-model-name {SERVE_NAME}"
    else:
        serve = f"vllm serve {base} --enable-lora --max-lora-rank 64 --lora-modules {SERVE_NAME}={dest}"
    return (f"# Serve (OpenAI-compatible):\n{serve}\n\n"
            f"# App (.env): only the understanding step uses it; answers keep LLM_MODEL_MAIN.\n"
            f"LLM_MODEL_UNDERSTANDING={SERVE_NAME}\n"
            f"# If it runs on a different server than LLM_BASE_URL:\n"
            f"# LLM_UNDERSTANDING_BASE_URL=http://<host>:8000/v1\n"
            f"# On any failure the app falls back to the main chain, then to keyword heuristics.\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", type=Path, required=True, help="training output dir (contains adapter/)")
    ap.add_argument("--dest", type=Path, required=True)
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--allow-smoke", action="store_true", help="export an adapter trained on unreviewed data")
    args = ap.parse_args(argv)

    adapter = args.run / "adapter"
    meta = json.loads((adapter / "training_meta.json").read_text(encoding="utf-8"))
    if meta.get("smoke_test_only") and not args.allow_smoke:
        print("refusing: this adapter was trained on unreviewed labels (smoke test only)", file=sys.stderr)
        return 2
    base = meta["base_model"]
    if args.dest.exists():
        print(f"refusing: {args.dest} exists", file=sys.stderr)
        return 2
    if args.merge:
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer

        model = AutoModelForCausalLM.from_pretrained(base, dtype=torch.bfloat16)
        model = PeftModel.from_pretrained(model, str(adapter)).merge_and_unload()
        model.save_pretrained(args.dest)
        AutoTokenizer.from_pretrained(adapter).save_pretrained(args.dest)
    else:
        shutil.copytree(adapter, args.dest)
    (args.dest / "training_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    text = serving_instructions(base, args.dest, args.merge)
    (args.dest / "SERVING.txt").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
