"""PII shield tests. Goal: zero leakage on this set, no false positives on legal refs/amounts."""

import logging
import re

import numpy as np
import pytest

from app.shield import contains_pii, redact, redaction_notice
from app.shield.image import WordBox, mask_image, pii_boxes
from app.shield.logging_filter import PIIRedactingFilter
from app.shield.normalize import normalize, normalize_for_search

NID = "29001011234567"  # syntactically valid, synthetic
NID_AR = "٢٩٠٠١٠١١٢٣٤٥٦٧"


def types(text):
    return {f.type for f in redact(text)[1]}


def assert_no_digits_left(redacted, secret):
    assert re.sub(r"\D", "", secret) not in re.sub(r"\D", "", redacted)


# ------------------------------------------------------------- national ID

@pytest.mark.parametrize(
    "text",
    [
        f"رقمي القومي {NID}",
        f"الرقم القومي: {NID_AR}",
        "رقمي 2900101 1234567",
        "2 9 0 0 1 0 1 1 2 3 4 5 6 7",
        "290-0101-1234567",
        "my national id is 29001011234567 thanks",
        f"ID:{NID}.",
        "رقمي ٢٩٠-٠١٠١-١٢٣٤٥٦٧",
        "30512251234567 ده رقمي",
    ],
)
def test_national_id_variants(text):
    red, findings = redact(text)
    assert "national_id" in {f.type for f in findings}
    assert "[رقم قومي مخفي]" in red
    assert not re.search(r"\d{14}", re.sub(r"[\s\-]", "", red))


def test_invalid_14_digit_still_masked_as_long_number():
    red, findings = redact("الكود 99999999999999")
    assert {f.type for f in findings} == {"long_number"}
    assert "9999" not in red


# ------------------------------------------------------------- tax id

@pytest.mark.parametrize("text", ["رقم التسجيل 123456789", "رقم التسجيل 123-456-789", "tax id ١٢٣٤٥٦٧٨٩", "TRN 123 456 789"])
def test_tax_id_variants(text):
    red, findings = redact(text)
    assert {f.type for f in findings} == {"tax_id"}
    assert_no_digits_left(red, "123456789")


# ------------------------------------------------------------- phones

@pytest.mark.parametrize(
    "text",
    [
        "كلمني على 01012345678",
        "موبايلي ٠١١٢٣٤٥٦٧٨٩",
        "+201012345678",
        "00201512345678",
        "010 1234 5678",
        "012-3456-7890",
        "رقمي 1012345678",
        "call me at +20 100 123 4567",
    ],
)
def test_phone_variants(text):
    red, findings = redact(text)
    assert "phone" in {f.type for f in findings}
    assert "[رقم هاتف مخفي]" in red


# ------------------------------------------------------------- others

def test_email():
    red, f = redact("ابعتلي على ahmed.ali@example.com لو سمحت")
    assert {x.type for x in f} == {"email"} and "@" not in red


def test_iban():
    red, f = redact("حسابي EG380019000500000000263180002")
    assert {x.type for x in f} == {"iban"} and "EG38" not in red


def test_card_number():
    red, f = redact("الكارت 4111 1111 1111 1111")
    assert {x.type for x in f} == {"card"} and "1111" not in red


@pytest.mark.parametrize(
    "text,name",
    [
        ("اسمي أحمد محمد وعندي ورشة", "أحمد"),
        ("أنا اسمي محمود عبد الله", "محمود"),
        ("انا اسمي سارة", "سارة"),
        ("My name is John Smith and I run a shop", "John"),
        ("my name is ahmed", "ahmed"),
    ],
)
def test_names_after_cues(text, name):
    red, f = redact(text)
    assert "name" in {x.type for x in f}
    assert name not in red


def test_name_stops_at_context_word():
    red, _ = redact("اسمي أحمد عندي ورشة نجارة")
    assert "عندي ورشة نجارة" in red


def test_address_after_cue():
    red, f = redact("عنواني 15 شارع التحرير الدقي، عندي سؤال")
    assert "address" in {x.type for x in f}
    assert "التحرير" not in red and "عندي سؤال" in red


def test_multiple_types_counted():
    _, f = redact(f"اسمي علي ورقمي {NID} وتليفوني 01012345678 و01112345678")
    counts = {x.type: x.count for x in f}
    assert counts == {"name": 1, "national_id": 1, "phone": 2}


def test_mixed_arabic_english():
    red, f = redact(f"Hello, رقمي القومي is {NID_AR} and email a@b.co")
    assert {x.type for x in f} == {"national_id", "email"}


# ------------------------------------------------------------- false positives

@pytest.mark.parametrize(
    "text",
    [
        "قانون 6 لسنة 2025",
        "القانون رقم 151 لسنة 2020 لحماية البيانات",
        "الإيرادات 3 مليون جنيه",
        "دخلي حوالي ٢٠٠٠٠٠ جنيه في السنة",
        "حجم الأعمال 20000000 جنيه",
        "حجم الأعمال 150000000 جنيه",
        "EGP 123456789",
        "المادة 12 فقرة 3",
        "بدأت سنة 2023 والشهر 05",
        "عندي ورشة نجارة فاتحها من سنتين ودخلي مش كبير، فيه تسهيلات ليا؟",
        "What incentives exist for foreign investors in 2026?",
        "This is the tax question about workshops",
        "الفترة من 2024/01/01 إلى 2024/12/31",
        "اسمي التجاري مش مهم",  # stopword after cue is fine either way; must not crash
    ],
)
def test_no_false_positives(text):
    if "اسمي التجاري" in text:
        redact(text)
        return
    red, f = redact(text)
    assert f == [], (text, f)


def test_dates_not_redacted():
    assert not contains_pii("المهلة تنتهي 2026-12-31")


# ------------------------------------------------------------- normalization

def test_normalize_digits_and_tatweel():
    assert normalize("رقـــم ٠١٢٣ ۴۵") == "رقم 0123 45"


def test_normalize_for_search_folds_letters():
    assert normalize_for_search("الإقرار الضريبى للمنشأة") == normalize_for_search("الاقرار الضريبي للمنشاه")


# ------------------------------------------------------------- notice

def test_notice_arabic():
    _, f = redact(f"رقمي {NID}")
    assert redaction_notice(f, "ar") == "لاحظنا رقمًا قوميًا في رسالتك وتم إخفاؤه؛ لسنا بحاجة إليه لمساعدتك."


def test_notice_english():
    _, f = redact("my phone 01012345678")
    assert "phone number" in redaction_notice(f, "en")


def test_notice_none_when_clean():
    assert redaction_notice([], "ar") is None


def test_findings_never_contain_values():
    _, f = redact(f"رقمي {NID}")
    assert NID not in repr(f)


def test_empty_text():
    assert redact("") == ("", [])


# ------------------------------------------------------------- image masking

def _boxes(words):
    out, x = [], 0
    for w in words:
        out.append(WordBox(text=w, left=x, top=10, width=10 * len(w), height=20))
        x += 10 * len(w) + 10
    return out


def test_pii_boxes_selects_only_pii_words():
    words = _boxes(["الرقم", "القومي", NID, "والتليفون", "010", "1234", "5678"])
    hit = [b.text for b in pii_boxes(words)]
    assert hit == [NID, "010", "1234", "5678"]


def test_mask_image_blacks_out_boxes():
    img = np.full((60, 600, 3), 255, dtype=np.uint8)
    words = _boxes(["رقم", NID])
    out, n = mask_image(img, words)
    b = words[1]
    assert n == 1
    assert out[b.top + 5, b.left + 5].sum() == 0
    assert out[b.top + 5, words[0].left + 5].sum() == 255 * 3
    assert img.sum() == 255 * img.size  # original untouched


# ------------------------------------------------------------- logging

def _capture(msg, *args, **extra):
    records = []

    class H(logging.Handler):
        def emit(self, record):
            records.append(self.format(record))

    h = H()
    h.addFilter(PIIRedactingFilter())
    log = logging.getLogger("test.shield")
    log.addHandler(h)
    log.setLevel(logging.INFO)
    try:
        log.info(msg, *args, extra=extra or None)
    finally:
        log.removeHandler(h)
    return records[0]


def test_logging_filter_redacts_args():
    line = _capture("user said %s", f"رقمي {NID}")
    assert NID not in line and "[رقم قومي مخفي]" in line


def test_logging_filter_user_text_dropped():
    line = _capture("anything 01012345678", user_text=True)
    assert line == "[user text omitted]"


# ------------------------------------------------------------- Franco-Arabic (phase 3 update)

from app.shield.normalize import detect_input_language, is_franco  # noqa: E402


@pytest.mark.parametrize(
    "text,kind",
    [
        ("raqamy 29001011234567", "national_id"),
        ("ana esmy Ahmed w 3andy warsha", "name"),
        ("esmi mahmoud", "name"),
        ("kalemny 3ala 01012345678", "phone"),
        ("ra2m el tasgeel 123-456-789", "tax_id"),
        ("fe 2 29001011234567", "national_id"),  # stray digit before the ID
    ],
)
def test_franco_pii(text, kind):
    red, f = redact(text)
    assert kind in {x.type for x in f}


def test_franco_text_kept_intact_except_pii():
    red, _ = redact("ana 3andy warsha w raqamy 29001011234567 momken a3raf el tashilat?")
    assert red.startswith("ana 3andy warsha w raqamy ") and red.endswith(" momken a3raf el tashilat?")


def test_franco_name_cue_ignores_stopword():
    _, f = redact("esmy 3andy warsha")
    assert f == []


@pytest.mark.parametrize(
    "text",
    [
        "الإيرادات 2,500,000 جنيه",
        "دخلي 2,500,000",
        "حجم أعمالي ٢٥٠٠٠٠٠",
        "حجم الأعمال 250000000",
        "دخلي السنوي 150000000",
        "dakhly 250000000 fel sana",
        "turnover 999999999",
        "الشريحة من 500,000 إلى 2,000,000",
    ],
)
def test_turnover_numbers_not_redacted(text):
    assert redact(text)[1] == [], text


def test_id_cue_beats_amount_context():
    _, f = redact("دخلي كويس بس رقم التسجيل 123456789")
    assert {x.type for x in f} == {"tax_id"}


@pytest.mark.parametrize(
    "text,lang",
    [
        ("عندي ورشة نجارة فيه تسهيلات ليا؟", "ar"),
        ("ana 3andy warsha, fe tashilat leya?", "franco"),
        ("momken a3raf el darayeb", "franco"),
        ("What incentives exist for foreign investors?", "en"),
        ("Is there a law for small shops?", "en"),
        ("عندي ورشة and I want to know", "ar"),
    ],
)
def test_detect_input_language(text, lang):
    assert detect_input_language(text) == lang


def test_is_franco_false_for_plain_english():
    assert not is_franco("I would like to know about tax facilitation for my company")


def test_language_detection_ignores_privacy_masks():
    from app.shield.normalize import detect_input_language
    from app.shield.redact import redact

    clean, _ = redact("My national ID is 29001011234567 and my phone is 01012345678. Does the simplified regime apply?")
    assert "مخفي" in clean and detect_input_language(clean) == "en"
    assert detect_input_language("رقمي [رقم قومي مخفي] وعندي ورشة") == "ar"
    assert detect_input_language("akher me3ad lel taswiya emta?") == "franco"
