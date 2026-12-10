"""Phase 15: the LoRA dataset/eval pipeline (no model download) and the understanding-model routing."""

import json
import sys
from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.llm import build_llm
from app.llm.chain import FallbackProvider, RoutedProvider
from app.llm.openai_compatible import OpenAICompatibleProvider
from app.understanding.understand import INTENTS, LLMUnderstanding, wrap_user_text

FINETUNE = Path(__file__).resolve().parents[2] / "finetune"
sys.path.insert(0, str(FINETUNE))

import build_dataset as bd  # noqa: E402
import common  # noqa: E402
import export_adapter  # noqa: E402
import train_lora  # noqa: E402


@pytest.fixture(scope="module")
def ctx():
    return common.serving_context()


def ex(group, text, intent="discover", facts=None, reviewed=True, source="text"):
    return bd.Example(group, "golden", text, intent, facts or {}, source, reviewed)


# ------------------------------------------------------------- prompt parity with serving

def test_training_prompt_is_exactly_what_the_provider_sends(ctx):
    sent = {}

    def handler(req):
        sent.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"intent":"greeting"}'}}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    p = OpenAICompatibleProvider("http://x/v1", "k", "a", "b", transport=httpx.MockTransport(handler))
    from app.understanding.understand import build_system_prompt

    p.complete_json(LLMUnderstanding, build_system_prompt(ctx.vocab, ctx.topics), wrap_user_text("اهلا"),
                    purpose="understand")
    assert sent["messages"] == common.messages_for(ctx, "اهلا")


def test_target_is_valid_understanding_json(ctx):
    t = common.target_json("deadline", {"registration_status": "unregistered"}, [])
    parsed = LLMUnderstanding.model_validate_json(t)
    assert parsed.intent == "deadline" and parsed.facts[0].fact == "registration_status"


# ------------------------------------------------------------- dataset builder

def test_unreviewed_rows_are_skipped_unless_allowed(ctx):
    rows = [ex("golden:A", "عندي ورشة", reviewed=False)]
    splits, stats = bd.build(ctx, rows)
    assert not any(splits.values()) and stats["skipped_unreviewed"] == 1
    splits, _ = bd.build(ctx, rows, allow_unreviewed=True)
    assert sum(len(v) for v in splits.values()) == 1


def test_pii_is_redacted_before_it_reaches_the_dataset(ctx):
    rows = [ex("golden:P", "موبايلي 01012345678 وعندي ورشة", facts={"activity_type": "workshop"})]
    splits, stats = bd.build(ctx, rows)
    dumped = json.dumps(splits, ensure_ascii=False)
    assert "01012345678" not in dumped and stats["redacted"] == 1


def test_labels_are_checked_against_the_vocabulary(ctx):
    with pytest.raises(common.LabelError):
        bd.build(ctx, [ex("golden:X", "سؤال", intent="file_my_return")])
    with pytest.raises(common.LabelError):
        bd.build(ctx, [ex("golden:X", "سؤال", facts={"national_id": "1"})])
    with pytest.raises(common.LabelError):
        bd.build(ctx, [ex("golden:X", "سؤال", facts={"activity_type": "spaceship"})])


def test_split_is_by_group_and_deterministic(ctx):
    rows = [ex(f"golden:G{i % 7}", f"سؤال رقم {chr(0x0627 + i)}") for i in range(28)]
    splits, _ = bd.build(ctx, rows)
    where: dict[str, set] = {}
    for name, items in splits.items():
        for r in items:
            where.setdefault(r["group"], set()).add(name)
    assert all(len(s) == 1 for s in where.values())
    assert bd.split_of("golden:G1") == bd.split_of("golden:G1")
    assert bd.split_of("golden:G1", holdout_golden=True) == "test"
    assert bd.split_of("template:T1", holdout_golden=True) in bd.SPLITS


def test_duplicates_are_dropped(ctx):
    splits, stats = bd.build(ctx, [ex("golden:A", "عندي ورشة"), ex("golden:B", "عندى ورشه")])
    assert sum(len(v) for v in splits.values()) == 1 and stats["duplicates"] == 1


def test_shipped_label_files_are_valid(ctx):
    golden, missing = bd.golden_examples()
    assert missing == 0 and golden
    for e in golden + bd.template_examples() + bd.paraphrase_examples():
        common.check_label(ctx, e.intent, e.facts)
        assert e.source in common.SOURCES
    assert {e.intent for e in golden} <= set(INTENTS)


# ------------------------------------------------------------- metrics

def test_parse_and_score(ctx):
    good = common.parse_prediction(ctx, '```json\n{"intent":"deadline","facts":[{"fact":"registration_status",'
                                        '"value":"unregistered"},{"fact":"made_up","value":"x"}]}\n```')
    assert good.json_valid and good.intent == "deadline" and good.invented == 1
    bad = common.parse_prediction(ctx, "not json")
    golds = [{"intent": "deadline", "facts": {"registration_status": "unregistered"}},
             {"intent": "greeting", "facts": {}}]
    m = common.score(golds, [good, bad])
    assert m["intent_accuracy"] == 0.5 and m["json_valid"] == 0.5
    assert m["fact_precision"] == 1.0 and m["fact_recall"] == 1.0 and m["exact_match"] == 0.5


# ------------------------------------------------------------- organizer rule: small models only

def test_large_models_are_refused():
    train_lora.check_size(1_500_000_000)
    with pytest.raises(train_lora.TooLargeModel):
        train_lora.check_size(7_000_000_000)


def test_export_refuses_smoke_adapters(tmp_path):
    adapter = tmp_path / "run" / "adapter"
    adapter.mkdir(parents=True)
    (adapter / "training_meta.json").write_text(json.dumps({"base_model": "b", "smoke_test_only": True}))
    assert export_adapter.main(["--run", str(tmp_path / "run"), "--dest", str(tmp_path / "d")]) == 2
    assert export_adapter.main(["--run", str(tmp_path / "run"), "--dest", str(tmp_path / "d"), "--allow-smoke"]) == 0
    assert "LLM_MODEL_UNDERSTANDING=tm-understanding" in (tmp_path / "d" / "SERVING.txt").read_text()


# ------------------------------------------------------------- serving: route the understanding step

def _settings(**kw):
    return Settings(llm_base_url="http://main/v1", llm_model_fast="fast", llm_model_main="main", _env_file=None, **kw)


def test_understanding_model_on_the_same_endpoint():
    llm = build_llm(_settings(llm_model_understanding="tm-understanding"))
    assert llm.model_for_purpose("understand", "fast") == "tm-understanding"
    assert llm.model_for_purpose("compose", "main") == "main"


def test_no_understanding_model_keeps_the_fast_model():
    llm = build_llm(_settings())
    assert llm.model_for_purpose("understand", "fast") == "fast"


def test_separate_understanding_endpoint_is_routed_with_fallback():
    llm = build_llm(_settings(llm_model_understanding="tm-understanding",
                              llm_understanding_base_url="http://nlu/v1"))
    assert isinstance(llm, RoutedProvider)
    assert isinstance(llm.routes["understand"], FallbackProvider)
    assert llm.model_for_purpose("understand", "fast") == "tm-understanding"
    assert llm.model_for_purpose("compose", "main") == "main"


def test_routed_provider_falls_back_to_the_main_chain():
    calls = []

    def handler(req):
        calls.append(req.url.host)
        if req.url.host == "nlu":
            return httpx.Response(503)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"intent":"greeting"}'}}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})

    t = httpx.MockTransport(handler)
    main = OpenAICompatibleProvider("http://main/v1", "k", "fast", "main", transport=t, max_retries=0)
    nlu = OpenAICompatibleProvider("http://nlu/v1", "k", "tm", "tm", transport=t, max_retries=0)
    llm = RoutedProvider(main, {"understand": FallbackProvider(nlu, main)})
    out = llm.complete_json(LLMUnderstanding, "s", "u", purpose="understand")
    assert out.intent == "greeting" and calls == ["nlu", "main"]
    calls.clear()
    llm.complete_json(LLMUnderstanding, "s", "u", purpose="compose")
    assert calls == ["main"]
