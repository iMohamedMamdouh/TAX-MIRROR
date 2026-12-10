"""Readiness report PDF (WeasyPrint, Arabic RTL, brand colours, bundled Cairo font).

The report is rebuilt on the server from the rules engine (rule + the session's categorical facts), never from
text the client sends: conditions, gaps, documents, steps, deadline, alternatives, citations, disclaimer. It
contains no personal data and is watermarked "تقرير استرشادي غير رسمي" on every page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from html import escape
from pathlib import Path

HERE = Path(__file__).parent
FONTS = HERE / "fonts"
LOGO = HERE / "logo.svg"

NAVY, TEAL, GOLD = "#0b1f3a", "#14b8a6", "#d4a017"

WATERMARK = {"ar": "تقرير استرشادي غير رسمي", "en": "Unofficial guidance report"}
T = {
    "ar": {
        "title": "تقرير الجاهزية", "generated": "تاريخ الإنشاء", "facilitation": "التيسير",
        "assessment": "الخلاصة", "conditions": "الشروط", "gaps": "ما ينقص لاستكمال الجاهزية",
        "no_gaps": "لا توجد نواقص وفق المعلومات المذكورة.", "documents": "المستندات المطلوبة",
        "steps": "الخطوات", "deadline": "الموعد النهائي", "days_left": "متبقٍ {n} يومًا",
        "expired": "انتهى الموعد", "alternatives": "البدائل المتاحة", "sources": "المصادر الرسمية",
        "article": "المادة/البند", "effective": "تاريخ السريان", "result": "الحالة",
        "status_met": "متحقق", "status_not_met": "غير متحقق", "status_unknown": "غير معروف بعد",
        "status_needs_review": "يحتاج مراجعة", "missing": "معلومة لم تُذكر: {label}",
        "privacy": "لا يحتوي هذا التقرير على أي بيانات شخصية.",
        "independent": "TAX MIRROR أداة استرشادية مستقلة وليست جهة حكومية.",
        "sample": "تنبيه: هذه قاعدة تجريبية للاختبار وليست نصًا قانونيًا.",
        "estimate": "هذا تقدير استرشادي غير ملزم.",
    },
    "en": {
        "title": "Readiness report", "generated": "Generated on", "facilitation": "Facilitation",
        "assessment": "Summary", "conditions": "Conditions", "gaps": "What is still missing",
        "no_gaps": "Nothing is missing based on the information given.", "documents": "Required documents",
        "steps": "Steps", "deadline": "Deadline", "days_left": "{n} days left", "expired": "Deadline passed",
        "alternatives": "Available alternatives", "sources": "Official sources", "article": "Article/section",
        "effective": "Effective date", "result": "Status", "status_met": "Met", "status_not_met": "Not met",
        "status_unknown": "Not known yet", "status_needs_review": "Needs review",
        "missing": "Information not given: {label}", "privacy": "This report contains no personal data.",
        "independent": "TAX MIRROR is an independent guidance tool, not a government body.",
        "sample": "Note: this is a test rule, not real law.",
        "estimate": "This is a non-binding, indicative estimate.",
    },
}
CHIP = {"met": ("#ecfdf5", "#065f46"), "not_met": ("#fef2f2", "#991b1b"), "unknown": ("#f1f5f9", "#334155"),
        "needs_review": ("#fffbeb", "#92400e")}


class ReportUnavailable(RuntimeError):
    """WeasyPrint or its system libraries (Pango) are not installed."""


@dataclass
class ReportData:
    lang: str
    title: str
    summary: str
    conditions: list[dict]  # label, result, explanation
    gaps: list[str]
    documents: list[str]
    steps: list[str]
    deadline: dict  # date, days_left, expired
    alternatives: list[dict]  # title, why
    citations: list[dict]  # title, article, url, effective_date
    disclaimer: str
    generated: date
    is_sample: bool = False
    extra_notes: list[str] = field(default_factory=list)


def _fonts_css() -> str:
    """Cairo (SIL OFL), Arabic and Latin subsets as two families so their embedded subsets never collide."""
    faces = []
    for weight in (400, 700):
        for subset, family in (("arabic", "Cairo Arabic"), ("latin", "Cairo Latin")):
            path = (FONTS / f"cairo-{subset}-{weight}.ttf").as_uri()
            faces.append(f"@font-face{{font-family:'{family}';font-weight:{weight};src:url('{path}');}}")
    return "\n".join(faces)


FONT_STACK = "'Cairo Arabic', 'Cairo Latin', sans-serif"


def _list(items: list[str], ordered: bool = False) -> str:
    tag = "ol" if ordered else "ul"
    return f"<{tag}>" + "".join(f"<li>{escape(x)}</li>" for x in items) + f"</{tag}>"


def render_html(r: ReportData) -> str:
    t = T["en" if r.lang == "en" else "ar"]
    rtl = r.lang != "en"
    e = escape
    rows = "".join(
        f"<tr><td>{e(c['label'])}</td><td><span class='chip' style='background:{CHIP[c['result']][0]};"
        f"color:{CHIP[c['result']][1]}'>{e(t['status_' + c['result']])}</span></td>"
        f"<td class='muted'>{e(c.get('explanation') or '')}</td></tr>"
        for c in r.conditions)
    dl = r.deadline or {}
    deadline_html = ""
    if dl.get("date") or dl.get("expired"):
        state = t["expired"] if dl.get("expired") else (
            t["days_left"].format(n=dl["days_left"]) if dl.get("days_left") is not None else "")
        deadline_html = (f"<section><h2>{t['deadline']}</h2><p class='deadline {'expired' if dl.get('expired') else ''}'>"
                         f"<bdi>{e(dl.get('date') or '—')}</bdi>{' — ' + e(state) if state else ''}</p></section>")
    alts = "".join(f"<li><b>{e(a['title'])}</b>{(' — ' + e(a['why'])) if a.get('why') else ''}</li>"
                   for a in r.alternatives)
    cites = "".join(
        f"<li><b>{e(c['title'])}</b>{(' — ' + t['article'] + ': ' + e(c['article'])) if c.get('article') else ''}"
        f"<br><span class='muted'>{t['effective']}: <bdi>{e(c.get('effective_date') or '')}</bdi></span>"
        f"{('<br><bdi class=url>' + e(c['url']) + '</bdi>') if c.get('url') else ''}</li>"
        for c in r.citations)
    logo = LOGO.read_text(encoding="utf-8") if LOGO.exists() else ""
    notes = ([t["sample"]] if r.is_sample else []) + r.extra_notes
    css = f"""
{_fonts_css()}
@page {{ size: A4; margin: 22mm 16mm 20mm 16mm;
  @bottom-center {{ content: "{WATERMARK['en' if r.lang == 'en' else 'ar']} · " counter(page) " / " counter(pages);
    font-family: {FONT_STACK}; font-size: 8pt; color: #64748b; }} }}
html {{ direction: {'rtl' if rtl else 'ltr'}; }}
body {{ font-family: {FONT_STACK}; font-size: 10.5pt; color: #0f172a; line-height: 1.6; }}
.wm {{ position: fixed; top: 42%; left: -10%; width: 120%; text-align: center; transform: rotate(-30deg);
  font-size: 46pt; font-weight: 700; color: rgba(11,31,58,0.07); z-index: -1; }}
header {{ display: flex; align-items: center; gap: 10pt; border-bottom: 3pt solid {TEAL}; padding-bottom: 8pt; }}
header svg {{ width: 42pt; height: 42pt; }}
header h1 {{ margin: 0; color: {NAVY}; font-size: 18pt; }}
header .sub {{ color: #475569; font-size: 9pt; }}
.banner {{ background: {NAVY}; color: white; border-radius: 6pt; padding: 8pt 10pt; margin-top: 10pt; }}
.banner b {{ color: {GOLD}; }}
h2 {{ color: {NAVY}; font-size: 12pt; margin: 14pt 0 5pt; border-inline-start: 4pt solid {GOLD};
  padding-inline-start: 6pt; }}
table {{ width: 100%; border-collapse: collapse; }}
td, th {{ border-bottom: 0.5pt solid #e2e8f0; padding: 4pt; vertical-align: top; text-align: start; }}
th {{ color: #475569; font-size: 9pt; }}
.chip {{ border-radius: 8pt; padding: 1pt 6pt; font-weight: 700; font-size: 9pt; white-space: nowrap; }}
.muted {{ color: #475569; font-size: 9.5pt; }}
.deadline {{ font-weight: 700; color: {NAVY}; }} .deadline.expired {{ color: #b91c1c; }}
.url {{ font-size: 8.5pt; color: #0f766e; word-break: break-all; }}
.notes {{ margin-top: 14pt; padding: 8pt; background: #f8fafc; border: 0.5pt solid #cbd5e1; border-radius: 6pt;
  font-size: 9pt; }}
.disclaimer {{ font-weight: 700; color: {NAVY}; }}
"""
    return f"""<!DOCTYPE html><html lang="{e(r.lang)}" dir="{'rtl' if rtl else 'ltr'}"><head><meta charset="utf-8">
<title>{e(t['title'])} — {e(r.title)}</title><style>{css}</style></head><body>
<div class="wm">{e(WATERMARK['en' if r.lang == 'en' else 'ar'])}</div>
<header>{logo}<div><h1>{e(t['title'])}</h1>
<div class="sub">TAX MIRROR · {t['generated']}: <bdi>{r.generated.isoformat()}</bdi></div></div></header>
<div class="banner">{t['facilitation']}: <b>{e(r.title)}</b></div>
<section><h2>{t['assessment']}</h2><p>{e(r.summary)}</p></section>
{f"<section><h2>{t['conditions']}</h2><table><tr><th>{t['conditions']}</th><th>{t['result']}</th><th></th></tr>{rows}</table></section>" if rows else ""}
<section><h2>{t['gaps']}</h2>{_list(r.gaps) if r.gaps else f"<p>{t['no_gaps']}</p>"}</section>
{f"<section><h2>{t['documents']}</h2>{_list(r.documents)}</section>" if r.documents else ""}
{f"<section><h2>{t['steps']}</h2>{_list(r.steps, ordered=True)}</section>" if r.steps else ""}
{deadline_html}
{f"<section><h2>{t['alternatives']}</h2><ul>{alts}</ul></section>" if alts else ""}
{f"<section><h2>{t['sources']}</h2><ul>{cites}</ul></section>" if cites else ""}
<div class="notes">{''.join(f'<p>{e(n)}</p>' for n in notes)}
<p class="disclaimer">{e(r.disclaimer)}</p><p>{t['privacy']} {t['independent']}</p></div>
</body></html>"""


_ISO_DATE = re.compile(r"(?<![\d\u2066])(\d{4}-\d{2}-\d{2})(?!\d)")


def _isolate_ltr(html: str) -> str:
    """Wrap ISO dates and URLs in Unicode LTR isolates: inside Arabic text they keep their order (no <bdi>)."""
    html = re.sub(r"<bdi( class=url)?>(.*?)</bdi>", lambda m: f"<span{m.group(1) or ''}>\u2066{m.group(2)}\u2069</span>",
                  html)
    return _ISO_DATE.sub("\u2066\\1\u2069", html)


def render_pdf(r: ReportData) -> bytes:
    try:
        from weasyprint import HTML  # heavy import + needs Pango: loaded only when a report is requested
    except (ImportError, OSError) as exc:
        raise ReportUnavailable(str(exc)) from None
    return HTML(string=_isolate_ltr(render_html(r)), base_url=str(HERE)).write_pdf()
