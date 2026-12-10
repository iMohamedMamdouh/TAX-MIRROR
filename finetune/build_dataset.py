"""Build the understanding-layer dataset (intent + facts) for LoRA fine-tuning.

Sources (all under finetune/data_src/):
  golden_labels.jsonl  labels for eval/golden_set.jsonl variants (text comes from the golden set)
  templates.jsonl      sentence templates × slot fillers ({activity_type} → facts.json value)
  paraphrases.jsonl    synthetic paraphrases (from propose_paraphrases.py), each reviewed by a person

Only rows marked `"reviewed": true` are used. `--allow-unreviewed` exists for smoke tests; the manifest then
says so and the output must not be used to train a model that will be served.

Every input passes through shield.redact() and is rejected if PII is still detected afterwards. Labels are
checked against facts.json and the app's intents. The split is by group (a golden row id, a template id, a
paraphrase group) so paraphrases of one question never land in two splits.

    python finetune/build_dataset.py [--allow-unreviewed] [--holdout-golden] [--per-template 6]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (  # noqa: E402
    FINETUNE,
    ROOT,
    SOURCES,
    LabelError,
    ServingContext,
    check_label,
    keyword_topics,
    messages_for,
    read_jsonl,
    serving_context,
    sha256_file,
    target_json,
    write_jsonl,
)

from app.shield.normalize import normalize_for_search  # noqa: E402
from app.shield.redact import TOKENS, contains_pii, redact  # noqa: E402

SRC = FINETUNE / "data_src"
GOLDEN = ROOT / "eval" / "golden_set.jsonl"
SPLITS = ("train", "val", "test")


@dataclass
class Example:
    group: str
    origin: str  # golden | template | paraphrase
    text: str
    intent: str
    facts: dict[str, Any]
    source: str = "text"
    reviewed: bool = False


def _without_placeholders(text: str) -> str:
    for mask in TOKENS.values():
        text = text.replace(mask, " ")
    return text


def split_of(group: str, holdout_golden: bool = False) -> str:
    """Deterministic 80/10/10 by group hash (same input → same split on every machine)."""
    if holdout_golden and group.startswith("golden:"):
        return "test"
    bucket = int(hashlib.sha256(group.encode()).hexdigest(), 16) % 10
    return "train" if bucket < 8 else ("val" if bucket == 8 else "test")


def golden_examples(golden_path: Path = GOLDEN, labels_path: Path = SRC / "golden_labels.jsonl") -> tuple[list[Example], int]:
    texts = {row["id"]: row["variants"] for row in read_jsonl(golden_path)}
    out, missing = [], 0
    for lab in read_jsonl(labels_path):
        variants = texts.get(lab["id"])
        if variants is None or lab["variant"] >= len(variants):
            missing += 1
            continue
        out.append(Example(f"golden:{lab['id']}", "golden", variants[lab["variant"]], lab["intent"], lab["facts"],
                           lab.get("source", "text"), bool(lab.get("reviewed"))))
    return out, missing


def template_examples(path: Path = SRC / "templates.jsonl", per_template: int = 6) -> list[Example]:
    rows = read_jsonl(path)
    fillers = next((r for r in rows if r.get("kind") == "slot_fillers"), {})
    fillers_reviewed = bool(fillers.get("reviewed"))
    out: list[Example] = []
    for t in rows:
        if t.get("kind") != "template":
            continue
        reviewed = bool(t.get("reviewed")) and ("{activity_type}" not in t["text"] or fillers_reviewed)
        if "{activity_type}" not in t["text"]:
            out.append(Example(f"template:{t['id']}", "template", t["text"], t["intent"], dict(t["facts"]),
                               t.get("source", "text"), reviewed))
            continue
        pool = [(value, phrase) for value, phrases in sorted(fillers.get("activity_type", {}).get(t["lang"], {}).items())
                for phrase in phrases]
        # Deterministic sample: order by hash(template id + phrase), take the first N.
        pool.sort(key=lambda vp: hashlib.sha256(f"{t['id']}|{vp[1]}".encode()).hexdigest())
        for value, phrase in pool[:per_template]:
            facts = {**t["facts"], "activity_type": value}
            out.append(Example(f"template:{t['id']}", "template", t["text"].replace("{activity_type}", phrase),
                               t["intent"], facts, t.get("source", "text"), reviewed))
    return out


def paraphrase_examples(path: Path = SRC / "paraphrases.jsonl") -> list[Example]:
    return [Example(f"paraphrase:{p.get('group') or p['id']}", "paraphrase", p["text"], p["intent"], p["facts"],
                    p.get("source", "text"), bool(p.get("reviewed"))) for p in read_jsonl(path)]


def build(ctx: ServingContext, examples: list[Example], allow_unreviewed: bool = False,
          holdout_golden: bool = False) -> tuple[dict[str, list[dict]], Counter]:
    stats: Counter = Counter()
    seen: set[str] = set()
    splits: dict[str, list[dict]] = {s: [] for s in SPLITS}
    for ex in examples:
        if not ex.reviewed and not allow_unreviewed:
            stats["skipped_unreviewed"] += 1
            continue
        if ex.source not in SOURCES:
            raise LabelError(f"{ex.group}: unknown source {ex.source!r}")
        text, findings = redact(ex.text)  # PII shield first, exactly as the app does before understanding
        if findings:
            stats["redacted"] += 1
        if contains_pii(_without_placeholders(text)):
            stats["dropped_pii"] += 1
            continue
        key = normalize_for_search(text)
        if key in seen:
            stats["duplicates"] += 1
            continue
        seen.add(key)
        facts = check_label(ctx, ex.intent, ex.facts)
        target = target_json(ex.intent, facts, keyword_topics(ctx, text))
        split = split_of(ex.group, holdout_golden)
        splits[split].append({
            "id": hashlib.sha256(f"{ex.group}|{key}".encode()).hexdigest()[:16], "group": ex.group,
            "origin": ex.origin, "source": ex.source, "reviewed": ex.reviewed, "intent": ex.intent, "facts": facts,
            "messages": [*messages_for(ctx, text, ex.source), {"role": "assistant", "content": target}],
        })
        stats[f"{split}"] += 1
    return splits, stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=FINETUNE / "data")
    ap.add_argument("--allow-unreviewed", action="store_true", help="smoke tests only; marked in the manifest")
    ap.add_argument("--holdout-golden", action="store_true",
                    help="put every golden-set row in test (the honest comparison with eval/run_eval.py)")
    ap.add_argument("--per-template", type=int, default=6)
    ap.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    args = ap.parse_args(argv)

    ctx = serving_context(args.as_of)
    golden, missing = golden_examples()
    examples = golden + template_examples(per_template=args.per_template) + paraphrase_examples()
    splits, stats = build(ctx, examples, args.allow_unreviewed, args.holdout_golden)
    for name, rows in splits.items():
        write_jsonl(args.out / f"{name}.jsonl", rows)
    manifest = {
        "built_on": date.today().isoformat(), "as_of": args.as_of.isoformat(),
        "allow_unreviewed": args.allow_unreviewed, "holdout_golden": args.holdout_golden,
        "prompt_sha256": ctx.prompt_sha256, "golden_labels_missing_text": missing,
        "counts": {s: len(r) for s, r in splits.items()},
        "intents": {s: dict(Counter(r["intent"] for r in rows)) for s, rows in splits.items()},
        "stats": dict(stats),
        "sources": {p.name: sha256_file(p) for p in (GOLDEN, *sorted(SRC.glob("*.jsonl")))},
    }
    if args.allow_unreviewed:
        manifest["warning"] = "contains unreviewed labels: for pipeline smoke tests only, never for a served model"
    (args.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("counts", "stats", "allow_unreviewed")}, ensure_ascii=False))
    if not any(splits.values()):
        print("no examples: mark reviewed rows in finetune/data_src/ (or pass --allow-unreviewed for a smoke test)",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
