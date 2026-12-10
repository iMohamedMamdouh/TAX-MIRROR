"""Shared by the fine-tuning scripts: the serving prompt (byte-for-byte what the app sends), targets, parsing
and metrics. The fine-tuned model learns ONLY the understanding step: intent + facts (facts.json vocabulary).
It never decides eligibility or computes anything (CLAUDE.md rule 1).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FINETUNE = ROOT / "finetune"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
# Building prompts never needs the 2 GB embedding model.
os.environ.setdefault("EMBEDDING_BACKEND", "hashing")
os.environ.setdefault("EMBEDDING_PRELOAD", "false")

from app.answer.orchestrator import topic_infos  # noqa: E402
from app.llm.base import json_instructions  # noqa: E402
from app.rules.facts import FactVocabulary  # noqa: E402
from app.rules.service import get_facts, get_registry  # noqa: E402
from app.understanding.understand import (  # noqa: E402
    INTENTS,
    LLMUnderstanding,
    TopicInfo,
    build_system_prompt,
    heuristic_understand,
    validate_llm_output,
    wrap_user_text,
)

SOURCES = ("text", "voice", "document")


@dataclass
class ServingContext:
    vocab: FactVocabulary
    topics: list[TopicInfo]
    system: str  # system prompt + JSON instructions, exactly as OpenAICompatibleProvider sends it

    @property
    def prompt_sha256(self) -> str:
        return hashlib.sha256(self.system.encode()).hexdigest()


def serving_context(as_of: date | None = None) -> ServingContext:
    vocab = get_facts()
    topics, _ = topic_infos(get_registry(), as_of or date.today())
    system = f"{build_system_prompt(vocab, topics)}\n\n{json_instructions(LLMUnderstanding)}"
    return ServingContext(vocab, topics, system)


def messages_for(ctx: ServingContext, text: str, source: str = "text") -> list[dict[str, str]]:
    return [{"role": "system", "content": ctx.system}, {"role": "user", "content": wrap_user_text(text, source)}]


# ---------------------------------------------------------------- labels

class LabelError(ValueError):
    pass


def check_label(ctx: ServingContext, intent: str, facts: dict[str, Any]) -> dict[str, Any]:
    """Labels must use the same vocabulary the app enforces. Returns facts with parsed values."""
    if intent not in INTENTS:
        raise LabelError(f"unknown intent {intent!r}")
    out: dict[str, Any] = {}
    for fid, raw in facts.items():
        fact = ctx.vocab.get(fid)
        if fact is None:
            raise LabelError(f"unknown fact {fid!r}")
        value = fact.parse_value(raw)
        if value is None:
            raise LabelError(f"value {raw!r} not allowed for {fid}")
        out[fid] = value
    return out


def target_json(intent: str, facts: dict[str, Any], topics: list[str]) -> str:
    """The assistant turn the model learns to produce (LLMUnderstanding JSON, stable key order)."""
    return json.dumps({"intent": intent, "facts": [{"fact": k, "value": facts[k]} for k in sorted(facts)],
                       "topics": topics, "out_of_scope_reason": None}, ensure_ascii=False)


def keyword_topics(ctx: ServingContext, text: str) -> list[str]:
    """Topic labels come from the rules' keywords (rules change; the model only learns to echo them)."""
    return heuristic_understand(text, ctx.vocab, ctx.topics)[2]


# ---------------------------------------------------------------- parsing + metrics

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.S)


@dataclass
class Prediction:
    json_valid: bool
    intent: str | None
    facts: dict[str, Any] = field(default_factory=dict)
    invented: int = 0  # facts or values outside the vocabulary (dropped by the app's validator)


def parse_prediction(ctx: ServingContext, text: str) -> Prediction:
    try:
        raw = LLMUnderstanding.model_validate(json.loads(_FENCE.sub("", text.strip())))
    except Exception:  # noqa: BLE001 — invalid JSON or schema
        return Prediction(False, None)
    intent, facts, _ = validate_llm_output(raw, ctx.vocab, ctx.topics)
    invented = sum(1 for f in raw.facts if ctx.vocab.get(f.fact) is None or facts.get(f.fact) == "unknown")
    return Prediction(True, intent if raw.intent in INTENTS else None, facts, invented)


def _norm_facts(facts: dict[str, Any]) -> set[tuple[str, str]]:
    return {(k, json.dumps(v)) for k, v in facts.items() if v != "unknown"}


def score(golds: list[dict], preds: list[Prediction]) -> dict[str, Any]:
    """Intent accuracy, fact precision/recall/F1 over (fact, value) pairs, exact match, JSON validity."""
    n = len(golds)
    tp = fp = fn = 0
    intent_ok = exact = valid = invented = 0
    per_intent: dict[str, list[int]] = {}
    for g, p in zip(golds, preds, strict=True):
        gf, pf = _norm_facts(g["facts"]), _norm_facts(p.facts)
        tp += len(gf & pf)
        fp += len(pf - gf)
        fn += len(gf - pf)
        ok = p.intent == g["intent"]
        intent_ok += ok
        exact += ok and gf == pf
        valid += p.json_valid
        invented += p.invented
        per_intent.setdefault(g["intent"], [0, 0])
        per_intent[g["intent"]][0] += ok
        per_intent[g["intent"]][1] += 1
    prec = tp / (tp + fp) if tp + fp else 1.0
    rec = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"n": n, "json_valid": valid / n if n else 0.0, "intent_accuracy": intent_ok / n if n else 0.0,
            "fact_precision": prec, "fact_recall": rec, "fact_f1": f1, "exact_match": exact / n if n else 0.0,
            "invented_facts": invented,
            "per_intent": {k: {"correct": v[0], "total": v[1]} for k, v in sorted(per_intent.items())}}


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
