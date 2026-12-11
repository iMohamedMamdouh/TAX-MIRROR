"""Review packs for the tax researcher: the official text next to an EMPTY rule form.

For each planned rule this writes docs/review/<pack>.md with:
  - the sources (title, URL, publication date, file, sha256),
  - the text of each source, extracted from the collected file (verified transcript > text layer > OCR;
    OCR text is marked: its numbers and dates are unreliable and must be read from the PDF),
  - a form with every field the rule (or bracket table) needs, left blank.

Nothing here fills a value: the reviewer copies each condition, date, number and article from the official
text (CLAUDE.md: never from the internet or from an LLM).

    python -m app.knowledge.review_pack [--out ../docs/review]
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from app.core.config import get_settings
from app.knowledge.extract import PageText, extract_source
from app.knowledge.manifest import Manifest, load_manifest


@dataclass(frozen=True)
class SourceRef:
    source_id: str
    pages: tuple[int, int] | None = None  # inclusive page range; None = whole source
    why: str = ""


@dataclass(frozen=True)
class Pack:
    key: str
    title: str
    form: str  # "rule" | "brackets"
    sources: tuple[SourceRef, ...]
    questions: tuple[str, ...] = field(default_factory=tuple)


PACKS: tuple[Pack, ...] = (
    Pack("01-simplified-regime", "النظام الضريبي المبسط — قانون 6 لسنة 2025", "rule", (
        SourceRef("LAW-6-2025", why="النص الملزم: النطاق والشروط والاستثناءات والإقرارات"),
        SourceRef("DECREE-420-2025", why="نماذج وسجلات المحاسبة المبسطة (ممسوح ضوئيًا)"),
        SourceRef("NEWS-DECREE-420-2025", why="ملخص رسمي لمواد قرار 420 بنص مقروء (يقارن بالقرار)"),
        SourceRef("ETA-SERVICES-GUIDE-V2", (247, 253), "خدمة «طلب المحاسبة وفق النظام المبسط»: المستندات والخطوات"),
        SourceRef("NEWS-SIMPLIFIED-EINVOICE", why="خبر: الفاتورة/الإيصال الإلكتروني شرط"),
        SourceRef("NEWS-SIMPLIFIED-PERMANENT", why="خبر: النظام فرصة دائمة"),
        SourceRef("NEWS-SIMPLIFIED-JOIN", why="خبر: الانضمام للنظام"),
    ), (
        "تاريخ السريان (مادة النشر/العمل بالقانون) وهل للانضمام موعد نهائي؟",
        "حد حجم الأعمال ونطاقه بالضبط (شامل/غير شامل الحد) وأي فئات مستبعدة (مادة 4).",
        "هل الأنشطة المهنية مشمولة؟ وما شرط الـ 90% في الاستشارات؟",
        "ما فئات facts.json اللازمة (annual_revenue_range، activity_type، registration_status، …) وهل تكفي؟",
    )),
    Pack("02-simplified-brackets", "شرائح الضريبة في النظام المبسط — قانون 6 لسنة 2025", "brackets", (
        SourceRef("LAW-6-2025", why="المادة التي تحدد الأسعار والشرائح"),
    ), (
        "هل السعر يطبق على كامل حجم الأعمال (whole_turnover) أم بالشرائح المتدرجة (marginal)؟",
        "عند الحد بين شريحتين: أي شريحة تنطبق؟ (upper_inclusive / lower_inclusive)",
        "هل الأساس حجم الأعمال أم صافي الربح؟ وهل توجد أسعار مختلفة لفئات معينة؟",
        "10 حالات مرجعية على الأقل (حجم أعمال → الضريبة) محسوبة يدويًا من النص لملف estimator_reference.json.",
    )),
    Pack("03-settlement-law-5", "تسوية أوضاع الممولين والمكلفين — قانون 5 لسنة 2025", "rule", (
        SourceRef("LAW-5-2025", why="النص الملزم: الفئات والمهل والتسوية"),
        SourceRef("DECREE-167-2025", why="مد مدة الثلاثة شهور في المادتين 2 و6 (ممسوح ضوئيًا)"),
        SourceRef("DECISION-90-2025", why="نماذج التسهيلات (ممسوح ضوئيًا)"),
        SourceRef("INSTR-17-2025", why="تعليمات تنفيذية (ممسوح ضوئيًا)"),
        SourceRef("INSTR-25-2025", why="تعليمات تنفيذية (ممسوح ضوئيًا)"),
        SourceRef("NEWS-SETTLEMENT-DEADLINE", why="خبر عن قرب انتهاء مواعيد التقديم"),
    ), (
        "كل مهلة في القانون: تاريخ بدايتها ونهايتها من النص، ومدة المد بقرار 167 لسنة 2025 (اقرأ الرقم من ملف PDF لا من OCR).",
        "إذا انتهت المهلة: ما البديل المتاح الآن (rule.alternatives)؟ مثل النظام المبسط أو إنهاء المنازعات (قانون 152/2026).",
        "هل تقسم إلى أكثر من قاعدة (تسجيل متأخر / إقرارات لم تقدم / إقرارات معدلة)؟",
        "هل يمس قانون 150 لسنة 2026 (تعديل قانون الإجراءات) أي حكم هنا؟",
    )),
    Pack("04-temp-tax-card", "البطاقة الضريبية المؤقتة لمدة 8 أشهر", "rule", (
        SourceRef("ANN-TEMP-TAX-CARD", why="المصدر الوحيد المتاح: خبر رسمي من المصلحة"),
    ), (
        "هل يوجد قرار أو تعليمات منشورة تنظم البطاقة المؤقتة؟ الخبر لا يذكر رقم قرار، و«قائمة الأنشطة المستحقة» "
        "قيد التحديد. بدونه تُكتب القاعدة كـ needs_review أو تُحال للموظف.",
        "ما الحقائق اللازمة (نوع النشاط، وجود سند الحيازة/التراخيص)؟ قد يلزم إضافة حقيقة جديدة إلى facts.json.",
        "تاريخ السريان: تاريخ الخبر 2026-09-02 ليس تاريخ سريان قانونيًا.",
    )),
    Pack("05-whitelist", "القائمة البيضاء وكارت التميز الضريبي", "rule", (
        SourceRef("ANN-WHITELIST", why="خبر رسمي من المصلحة: القائمة والكارت وفئاته"),
        SourceRef("NEWS-SHUKRAN-2", why="خبر مؤتمر «شكرًا 2» (2026-12-03)"),
    ), (
        "الاختيار «آليًا دون تدخل بشري» بمعايير المخاطر: لا يتقدم الممول بطلب ولا معايير منشورة. هل تكون "
        "إجابة تعريفية فقط (بلا شروط يقيمها المحرك)؟",
        "هل صدر قرار ينظم القائمة؟ مؤتمر «شكرًا 2» انعقد (خبر 2026-12-03): هل يذكر معايير أو آلية الحصول على الكارت؟",
    )),
)


def _form(kind: str) -> str:
    if kind == "brackets":
        return """```text
id:                      (مثال: SIMPLIFIED-BRACKETS-2025)
source.title / article / url:
effective_from:          (من نص القانون)            effective_to:
regime_ceiling_egp:
basis:                   (حجم الأعمال السنوي؟)
method:                  whole_turnover | marginal
boundary:                upper_inclusive | lower_inclusive
eligibility_rule_ids:    (رقم قاعدة النظام المبسط من الحزمة 01)
amount_rounding_egp:
brackets (من - إلى - السعر %):
  1)
  2)
  3)
  4)
  5)
exclusions_ar:
reference cases (≥10: حجم الأعمال → الضريبة، محسوبة يدويًا):
  1)
  ...
reviewed_by:             reviewed_at:
```"""
    return """```text
id:                      (مثال: LAW6-2025-SIMPLIFIED)        topic:
title_ar:                                                     title_en:
summary_ar:                                                   summary_en:
source.title / article / url:
published_date:          effective_from:          effective_to:
deadline:                (تاريخ من النص أو «لا يوجد»)
required_facts:          (من facts.json فقط؛ اذكر أي حقيقة ناقصة)
conditions (لكل شرط: النص + المادة + المنطق fact/op/value + المستندات):
  C1)
  C2)
  C3)
exclusions (لكل استثناء: النص + المادة):
  E1)
documents_ar / documents_en:
steps_ar / steps_en:
official_service_url:
alternatives (عند انتهاء القاعدة أو المهلة: رقم القاعدة + السبب):
source_spans (اقتباس حرفي قصير من النص لكل شرط/رقم/تاريخ):
keywords (كلمات يستخدمها الناس، عامية/فرانكو/إنجليزي):
reviewed_by:             reviewed_at:
```"""


def _pages(pages: list[PageText], rng: tuple[int, int] | None) -> list[PageText]:
    return [p for p in pages if rng is None or rng[0] <= p.page <= rng[1]]


def render_pack(pack: Pack, manifest: Manifest, corpus_dir: Path, extract=extract_source) -> str:
    out = [f"# حزمة مراجعة: {pack.title}", "",
           f"أُعدت تلقائيًا في {date.today().isoformat()} من الملفات الرسمية المجمعة في `backend/corpus/`. "
           "**لا توجد أي قيمة مملوءة**: الباحث ينقل كل شرط ورقم وتاريخ ومادة من النص الرسمي، ويقارن النص "
           "المستخرج أدناه بالملف الأصلي (الاستخراج قد يقلب ترتيب الأرقام أو علامات الترقيم).", "",
           "## المصادر", "", "| المعرف | العنوان | النشر | الرابط | الحالة | لماذا |", "|---|---|---|---|---|---|"]
    for ref in pack.sources:
        s = manifest.get(ref.source_id)
        if s is None:
            out.append(f"| {ref.source_id} | **غير موجود في sources.json** | | | | {ref.why} |")
            continue
        rng = f" (ص {ref.pages[0]}–{ref.pages[1]})" if ref.pages else ""
        out.append(f"| {s.id}{rng} | {s.title} | {s.published_date or '—'} | {s.url or '—'} | {s.status} | {ref.why} |")
    out += ["", "## أسئلة يجب أن يجيب عنها الباحث من النص", ""]
    out += [f"{i}. {q}" for i, q in enumerate(pack.questions, 1)]
    out += ["", "## النموذج (يُملأ من النص الرسمي فقط)", "", _form(pack.form), "", "## النصوص", ""]
    for ref in pack.sources:
        s = manifest.get(ref.source_id)
        if s is None or not s.is_available:
            out += [f"### {ref.source_id}", "", "> ⚠️ الملف غير مجمع بعد.", ""]
            continue
        try:
            pages = _pages(extract(corpus_dir, s.id, s.file, s.text_layer), ref.pages)
        except Exception as e:  # noqa: BLE001 — a broken file must not stop the other packs
            out += [f"### {s.id}", "", f"> ⚠️ تعذر استخراج النص: {type(e).__name__}", ""]
            continue
        out += [f"### {s.id} — {s.title}", ""]
        for p in pages:
            warn = ""
            if not p.numbers_reliable:
                warn = " — ⚠️ نص OCR: الأرقام والتواريخ غير موثوقة، اقرأها من ملف PDF"
            out += [f"#### صفحة {p.page} ({p.method}){warn}", "", "```text", p.text.strip(), "```", ""]
    return "\n".join(out) + "\n"


def write_packs(out_dir: Path, manifest: Manifest, corpus_dir: Path, extract=extract_source) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for pack in PACKS:
        path = out_dir / f"{pack.key}.md"
        path.write_text(render_pack(pack, manifest, corpus_dir, extract), encoding="utf-8")
        paths.append(path)
    return paths


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[3] / "docs" / "review")
    args = ap.parse_args(argv)
    corpus = Path(get_settings().corpus_dir)
    for p in write_packs(args.out, load_manifest(corpus / "sources.json"), corpus):
        print(p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
