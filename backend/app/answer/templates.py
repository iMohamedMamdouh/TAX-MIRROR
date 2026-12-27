"""Deterministic answer text built directly from the engine result.

Used for degraded mode (no LLM), when the composer output fails validation, and for every non-rule
answer (greeting, out of scope, clarify, handoff). Suggested questions always come from here, so they
are guaranteed to be about covered topics.
"""

from __future__ import annotations

from app.rules.evaluator import OverallStatus, RuleEvaluation
from app.rules.facts import FactVocabulary

T = {
    "ar": {
        "likely": "بناءً على المعلومات التي ذكرتها، تبدو شروط «{title}» متحققة. هذا ليس قرارًا رسميًا؛ "
                  "القرار النهائي لمصلحة الضرائب.",
        "needs_info": "لتحديد مدى انطباق «{title}» نحتاج معلومات إضافية عن: {missing}.",
        "not_supported": "وفقًا للمعلومات المذكورة، لا تبدو شروط «{title}» متحققة، بسبب: {failed}.",
        "needs_review": "بعض شروط «{title}» تحتاج مراجعة من مختص قبل الحكم عليها: {review}.",
        "expired": "تنبيه: انتهى العمل بـ «{title}» بتاريخ {date}.",
        "deadline_expired": "تنبيه: انتهى آخر موعد للاستفادة من «{title}» بتاريخ {date}.",
        "deadline_left": "متبقٍ {days} يومًا على آخر موعد ({date}).",
        "alternatives": "البدائل المتاحة حاليًا: {alts}.",
        "no_alternatives": "لا توجد بدائل مسجلة حاليًا لهذا التيسير.",
        "sample": "(ملاحظة: هذه قاعدة تجريبية للاختبار وليست نصًا قانونيًا.)",
        "pending_update": "تنبيه: نُشر نص رسمي جديد قد يعدّل هذه المعلومة، وهو قيد المراجعة من المختصين؛ "
                          "سيتحدث الرد فور اعتماده.",
        "greeting": "أهلًا بك. أنا مساعد استرشادي للتيسيرات الضريبية في مصر. اسألني عن تيسير أو شروطه أو "
                    "مستنداته أو مواعيده.",
        "out_of_scope": "عذرًا، هذا السؤال خارج نطاق المساعد. أستطيع شرح التيسيرات الضريبية وشروطها ومستنداتها "
                        "ومواعيدها، وتقديم تقدير استرشادي للنظام المبسط فقط. لتقديم الإقرارات أو السداد أو "
                        "الاستعلام عن ملفك يُرجى استخدام البوابة الإلكترونية لمصلحة الضرائب أو زيارة المأمورية المختصة.",
        "no_match": "عذرًا، لم أجد في المصادر الرسمية المتاحة لدي ما يجيب عن سؤالك بدقة. هل سؤالك عن أحد هذه الموضوعات؟",
        "law_missing": "عذرًا، «{law}» غير موجود ضمن النصوص الرسمية المتاحة لدي، لذلك لا أستطيع شرحه ولا تأكيد مضمونه. "
                       "راجع الرقم والسنة، وهل هو قانون ضريبي أم قرار من جهة أخرى.",
        "law_pick_known": "هل تقصد أحد القوانين التي أستطيع شرحها؟",
        "law_title": "{title}.",
        "law_only_mentioned": "نص «{law}» نفسه غير متاح لدي، لكن توجد لدي نصوص رسمية مرتبطة به:",
        "law_covers_one": "ما أستطيع شرحه منه: «{title}».",
        "law_covers": "ما أستطيع شرحه منه:",
        "law_related": "موضوعات مرتبطة به أستطيع شرحها:",
        "law_related_one": "موضوع مرتبط به أستطيع شرحه: «{title}».",
        "law_ask_more": "اسألني عن شروط أي موضوع منها أو مستنداته أو خطواته.",
        "law_ask_one": "اسألني عن الشروط أو المستندات أو الخطوات.",
        "law_no_rules": "النص الرسمي متاح في المصدر أدناه، لكن لا توجد لدي قاعدة منه أشرح بها الشروط أو أقيّم "
                        "انطباقها عليك.",
        "pick_option": "لا أحتاج رقمًا دقيقًا هنا، ولا أحوّل الأرقام إلى شرائح بنفسي حتى لا أخطئ في حدود القانون. "
                       "اختر من فضلك الخيار الأقرب لحالتك، أو «لا أعرف»:",
        "handoff": "عذرًا، لم أتمكن من الإجابة بدقة. أرسلتُ ملخصًا لسؤالك إلى موظف مختص دون أي بيانات شخصية، "
                   "وسيظهر رده في هذه الصفحة عند توفره.",
        "estimate_prompt": "للحصول على تقدير استرشادي لضريبة النظام المبسط، أدخل حجم أعمالك السنوي بالجنيه في خانة "
                           "الحاسبة. الرقم لا يُحفظ ولا يُرسل إلى أي نموذج ذكاء اصطناعي.",
        "estimate_unavailable": "الحاسبة الاسترشادية غير متاحة حاليًا لأن جدول شرائح النظام المبسط لهذا التاريخ لم "
                                "يُعتمد بعد من المراجع الضريبي.",
        "estimate_other_regime": "التقدير الاسترشادي متاح للنظام المبسط فقط، ولا أستطيع حساب الضريبة في الأنظمة "
                                 "الأخرى. يمكنني شرح الشروط والمستندات والمواعيد.",
        "est_bracket": "وفقًا لجدول شرائح النظام المبسط ({source}، {article})، يقع حجم أعمالك السنوي في الشريحة "
                       "{bracket}، وسعرها {rate}.",
        "est_method_whole": "يُطبَّق سعر الشريحة على كامل حجم الأعمال.",
        "est_method_marginal": "يُحسب كل جزء من حجم الأعمال بسعر الشريحة التي يقع فيها.",
        "est_amount": "الضريبة التقديرية: {amount} جنيه.",
        "est_above_ceiling": "حجم الأعمال الذي أدخلته يتجاوز سقف النظام المبسط ({ceiling} جنيه)، لذلك لا تنطبق "
                             "الحاسبة الاسترشادية. يخضع هذا الحجم من الأعمال لنظام آخر لا أقدم له حسابًا تفصيليًا.",
        "est_not_met": "لا يمكن تقديم تقدير لأن شروط النظام المبسط لا تبدو متحققة: {failed}.",
        "est_expired": "لا يمكن تقديم تقدير لأن العمل بـ«{title}» انتهى في هذا التاريخ.",
        "est_needs_info": "قبل التقدير نحتاج أن نتأكد من شروط النظام المبسط. {question}",
        "est_needs_review": "لا يمكن تقديم تقدير الآن لأن بعض شروط النظام المبسط تحتاج مراجعة مختص: {review}.",
        "est_sample": "(ملاحظة: جدول الشرائح الحالي تجريبي بأرقام وهمية للاختبار وليس من نص القانون.)",
        "q_estimate": "كم الضريبة التقديرية في النظام المبسط؟",
        "unknown_option": "لا أعرف",
        "other_topic": "موضوع آخر",
        "q_conditions": "ما شروط «{title}»؟",
        "q_documents": "ما المستندات المطلوبة لـ«{title}»؟",
        "q_steps": "ما خطوات الاستفادة من «{title}»؟",
        "q_deadline": "ما آخر موعد لـ«{title}»؟",
        "q_applies": "هل ينطبق عليّ «{title}»؟",
        "q_generic": ["ما التيسيرات الضريبية المتاحة للمشروعات الصغيرة؟", "ما هو النظام الضريبي المبسط؟",
                      "ما المستندات المطلوبة عادة للتسجيل الضريبي؟"],
        "list_sep": "، ",
    },
    "en": {
        "likely": "Based on what you told me, the conditions of “{title}” appear to be met. This is not an official "
                  "decision; the Tax Authority decides.",
        "needs_info": "To tell whether “{title}” applies, I need more information about: {missing}.",
        "not_supported": "Based on what you told me, the conditions of “{title}” do not appear to be met: {failed}.",
        "needs_review": "Some conditions of “{title}” need review by a specialist: {review}.",
        "expired": "Warning: “{title}” ended on {date}.",
        "deadline_expired": "Warning: the deadline for “{title}” passed on {date}.",
        "deadline_left": "{days} days left until the deadline ({date}).",
        "alternatives": "Currently available alternatives: {alts}.",
        "no_alternatives": "No alternative is currently registered for this facilitation.",
        "sample": "(Note: this is a test rule, not real law.)",
        "pending_update": "Note: a new official text that may change this information has been published and is "
                          "under specialist review; the answer will be updated once it is approved.",
        "greeting": "Hello. I am a guidance assistant for Egyptian tax facilitations. Ask me about a facilitation, "
                    "its conditions, documents or deadlines.",
        "out_of_scope": "Sorry, this is outside what I can help with. I explain tax facilitations, their conditions, "
                        "documents and deadlines, and give an indicative estimate for the simplified regime only. For "
                        "filing, payment or your own file, please use the Tax Authority's portal or your tax office.",
        "no_match": "Sorry, I could not find an answer in the official sources I have. Is your question about one "
                    "of these topics?",
        "law_missing": "Sorry, “{law}” is not among the official texts I have, so I cannot explain it or confirm what it "
                       "says. Please check the number and year, and whether it is a tax law or another body's decision.",
        "law_pick_known": "Do you mean one of the laws I can explain?",
        "law_title": "{title}.",
        "law_only_mentioned": "I do not hold the text of “{law}” itself, but I have official texts related to it:",
        "law_covers_one": "What I can explain from it: “{title}”.",
        "law_covers": "What I can explain from it:",
        "law_related": "Related topics I can explain:",
        "law_related_one": "A related topic I can explain: “{title}”.",
        "law_ask_more": "Ask me about the conditions, documents or steps of any of these.",
        "law_ask_one": "Ask me about its conditions, documents or steps.",
        "law_no_rules": "The official text is in the source below, but I have no rule from it to explain conditions "
                        "or check whether it applies to you.",
        "pick_option": "I don't need an exact number here, and I don't convert numbers into ranges myself so I don't "
                       "get the legal limits wrong. Please choose the option closest to your case, or \"I don't know\":",
        "handoff": "Sorry, I could not answer this precisely. I sent a summary of your question, without any personal "
                   "data, to a specialist; their reply will appear on this page when available.",
        "estimate_prompt": "For an indicative simplified-regime tax estimate, enter your annual turnover in EGP in "
                           "the estimator field. The number is not stored and is never sent to an AI model.",
        "estimate_unavailable": "The estimator is not available yet: the simplified-regime brackets for this date "
                                "have not been approved by the tax reviewer.",
        "estimate_other_regime": "The indicative estimate covers the simplified regime only; I cannot calculate tax "
                                 "under other regimes. I can explain conditions, documents and deadlines.",
        "est_bracket": "According to the simplified-regime brackets ({source}, {article}), your annual turnover falls "
                       "in the bracket {bracket}, at a rate of {rate}.",
        "est_method_whole": "The bracket's rate applies to the whole turnover.",
        "est_method_marginal": "Each part of the turnover is taxed at the rate of the bracket it falls in.",
        "est_amount": "Estimated tax: EGP {amount}.",
        "est_above_ceiling": "The turnover you entered is above the simplified-regime ceiling (EGP {ceiling}), so "
                             "the estimator does not apply. That turnover falls under another regime, for which I "
                             "do not give detailed calculations.",
        "est_not_met": "No estimate: the simplified regime's conditions do not appear to be met: {failed}.",
        "est_expired": "No estimate: “{title}” is no longer in force on this date.",
        "est_needs_info": "Before estimating, we need to check the simplified regime's conditions. {question}",
        "est_needs_review": "No estimate yet: some simplified-regime conditions need a specialist's review: {review}.",
        "est_sample": "(Note: the current bracket table is a test table with placeholder numbers, not the law.)",
        "q_estimate": "How much is the estimated simplified-regime tax?",
        "unknown_option": "I don't know",
        "other_topic": "Something else",
        "q_conditions": "What are the conditions of “{title}”?",
        "q_documents": "Which documents are needed for “{title}”?",
        "q_steps": "What are the steps for “{title}”?",
        "q_deadline": "What is the deadline for “{title}”?",
        "q_applies": "Does “{title}” apply to me?",
        "q_generic": ["Which tax facilitations are available for small businesses?",
                      "What is the simplified tax regime?", "Which documents are usually needed to register?"],
        "list_sep": ", ",
    },
}


def tr(lang: str, key: str, **kw) -> str:
    return T["en" if lang == "en" else "ar"][key].format(**kw)


def title_of(ev: RuleEvaluation, lang: str) -> str:
    return ev.title_en if lang == "en" else ev.title_ar


def _labels(ev: RuleEvaluation, lang: str, results: set[str]) -> list[str]:
    return [(c.label_en or c.label_ar) if lang == "en" else c.label_ar
            for c in ev.conditions if c.result.value in results and not (c.is_exclusion and c.result.value == "not_met")]


def summary_for(ev: RuleEvaluation, vocab: FactVocabulary, lang: str) -> str:
    sep = T[lang]["list_sep"]
    title = title_of(ev, lang)
    parts: list[str] = []
    if ev.expired:
        parts.append(tr(lang, "expired", title=title, date=ev.effective_to.isoformat() if ev.effective_to else "-"))
    elif ev.deadline.expired:
        parts.append(tr(lang, "deadline_expired", title=title, date=ev.deadline.date.isoformat()))

    if ev.expired or ev.deadline.expired:
        pass  # eligibility for an expired facilitation is moot; the warning + alternatives say it all
    elif ev.status is OverallStatus.likely_applies:
        parts.append(tr(lang, "likely", title=title))
    elif ev.status is OverallStatus.needs_info:
        missing = [(vocab.get(f).label_en if lang == "en" else vocab.get(f).label_ar) if vocab.get(f) else f
                   for f in ev.missing_facts]
        parts.append(tr(lang, "needs_info", title=title, missing=sep.join(missing)))
    elif ev.status is OverallStatus.not_supported:
        failed = _labels(ev, lang, {"not_met"}) + [
            (c.label_en or c.label_ar) if lang == "en" else c.label_ar
            for c in ev.conditions if c.is_exclusion and c.result.value == "met"]
        parts.append(tr(lang, "not_supported", title=title, failed=sep.join(failed)))
    else:
        parts.append(tr(lang, "needs_review", title=title, review=sep.join(_labels(ev, lang, {"needs_review"}))))

    if ev.expired or ev.deadline.expired:
        alts = [a.title_en if lang == "en" else a.title_ar for a in ev.alternatives]
        parts.append(tr(lang, "alternatives", alts=sep.join(alts)) if alts else tr(lang, "no_alternatives"))
    elif ev.deadline.days_left is not None and ev.deadline.days_left >= 0:
        parts.append(tr(lang, "deadline_left", days=ev.deadline.days_left, date=ev.deadline.date.isoformat()))
    if ev.is_sample:
        parts.append(tr(lang, "sample"))
    return " ".join(parts)


def suggestions(primary: RuleEvaluation | None, others: list[RuleEvaluation], lang: str, intent: str) -> list[str]:
    """Exactly three follow-up questions, all about loaded (covered) rules."""
    out: list[str] = []

    def add(q: str) -> None:
        if q not in out and len(out) < 3:
            out.append(q)

    if primary is not None:
        if primary.expired or primary.deadline.expired:
            for alt in primary.alternatives:  # the useful next step after an expired facilitation
                add(tr(lang, "q_applies", title=alt.title_en if lang == "en" else alt.title_ar))
        title = title_of(primary, lang)
        order = ["q_conditions", "q_documents", "q_steps"]
        if primary.deadline.date is not None and not primary.deadline.expired:
            order.insert(1, "q_deadline")
        asked = {"conditions": "q_conditions", "documents": "q_documents", "procedure": "q_steps",
                 "deadline": "q_deadline"}.get(intent)
        for key in order:
            if key != asked:
                add(tr(lang, key, title=title))
        for alt in primary.alternatives:
            add(tr(lang, "q_applies", title=alt.title_en if lang == "en" else alt.title_ar))
    for ev in others:
        add(tr(lang, "q_applies", title=title_of(ev, lang)))
    for q in T[lang]["q_generic"]:
        add(q)
    return out[:3]
