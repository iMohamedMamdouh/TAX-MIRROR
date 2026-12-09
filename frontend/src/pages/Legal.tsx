import type { Lang } from '../i18n/strings'
import { strings } from '../i18n/strings'
import { navigate } from '../lib/router'

type Doc = { title: string; updated: string; sections: { h: string; p: string[] }[] }

const PRIVACY: Record<Lang, Doc> = {
  ar: {
    title: 'سياسة الخصوصية',
    updated: 'آخر تحديث: ديسمبر 2026',
    sections: [
      { h: 'لا نطلب بيانات شخصية', p: [
        'المساعد لا يحتاج إلى الرقم القومي أو رقم التسجيل الضريبي أو الاسم أو رقم الهاتف أو العنوان، ولن يطلبها.',
        'حجم الأعمال يُسأل عنه في صورة نطاقات (مثل: في حدود سقف النظام المبسط) لا أرقام دقيقة.'] },
      { h: 'درع الخصوصية', p: [
        'كل نص تكتبه، وكل تسجيل صوتي بعد تحويله إلى نص، وكل نص يُقرأ من صورة أو ملف، يمر أولًا على "درع الخصوصية" الذي يخفي الأرقام القومية وأرقام التسجيل الضريبي والهواتف والبريد الإلكتروني والحسابات البنكية، والأسماء والعناوين عندما تُذكر صراحة (مثل "اسمي…")، قبل أي معالجة أخرى. لذلك نرجو ألا تكتب بيانات شخصية أصلًا.',
        'لا يُرسل إلى نموذج الذكاء الاصطناعي إلا النص بعد الإخفاء، ولا يُكتب نصك في سجلات الخادم.'] },
      { h: 'ما الذي يُحفظ؟', p: [
        'نحفظ لمدة ساعتين فقط معلومات عامة عن المحادثة في صورة اختيارات (مثل نوع النشاط)، حتى لا نكرر عليك الأسئلة. بعدها تُحذف.',
        'نحفظ إحصاءات مجهولة بلا أي نص (مثل نوع السؤال واللغة ومدة الاستجابة) لتحسين الخدمة.',
        'لا تُحفظ نصوص الأسئلة ولا الإجابات المرتبطة بك.'] },
      { h: 'الصوت والملفات', p: [
        'التسجيلات الصوتية والصور والملفات تُعالج في ذاكرة الخادم أو في ملف مؤقت خاص يُحذف فور انتهاء المعالجة، ولا يُحتفظ بالملف الأصلي.',
        'في بيئة الإنتاج يُحوَّل الصوت إلى نص على خادمنا نفسه، فلا يخرج التسجيل إلى أي جهة أخرى. في النسخة التجريبية قد يُستخدم مزود خارجي لتحويل الصوت.',
        'نعرض لك النص المستخرج والمعاينة بعد إخفاء البيانات الشخصية لتراجعها قبل الإرسال.'] },
      { h: 'الحاسبة الاسترشادية', p: [
        'الرقم الذي تدخله في حاسبة النظام المبسط يُستخدم للحساب فقط داخل الطلب نفسه: لا يُحفظ، ولا يُسجَّل، ولا يُرسل إلى أي نموذج ذكاء اصطناعي.'] },
      { h: 'استضافة النماذج', p: [
        'النموذج اللغوي الأساسي نموذج مفتوح المصدر يعمل عبر واجهة متوافقة مع OpenAI، ونموذج البحث في المصادر الرسمية يعمل محليًا على خادمنا. قد يُستخدم مزود بديل احتياطيًا، ويصله النص بعد الإخفاء فقط.'] },
      { h: 'ملفات تعريف الارتباط والتتبع', p: [
        'لا نستخدم ملفات تعريف ارتباط للتتبع أو الإعلانات، والخطوط محمّلة من خادمنا لا من جهات خارجية.'] },
    ],
  },
  en: {
    title: 'Privacy policy',
    updated: 'Last updated: December 2026',
    sections: [
      { h: 'No personal data is requested', p: [
        'The assistant does not need, and will not ask for, your national ID, tax registration number, name, phone number or address.',
        'Turnover is asked as ranges (e.g. "within the simplified-regime ceiling"), not exact numbers.'] },
      { h: 'Privacy shield', p: [
        'Everything you type, every voice note once transcribed, and all text read from an image or file first passes through a privacy shield that hides national IDs, tax registration numbers, phone numbers, emails and bank accounts, and names and addresses when stated explicitly (e.g. "my name is…"), before anything else happens. Please avoid typing personal data at all.',
        'Only shielded text is sent to the AI model, and your text is never written to server logs.'] },
      { h: 'What is stored?', p: [
        'For two hours only, we keep general facts about the conversation as choices (e.g. type of activity) so we do not ask again. Then they are deleted.',
        'We keep anonymous statistics with no text (e.g. question type, language, response time) to improve the service.',
        'Question and answer texts linked to you are not stored.'] },
      { h: 'Voice and files', p: [
        'Voice notes, images and files are processed in server memory or a private temporary file that is deleted as soon as processing ends; the original is not kept.',
        'In production, speech is transcribed on our own server, so the recording never leaves it. The demo may use an external transcription provider.',
        'You see the extracted text and a preview with personal data hidden, to check before sending.'] },
      { h: 'The indicative estimator', p: [
        'The number you enter in the simplified-regime estimator is used only for that calculation: it is not stored, not logged and never sent to an AI model.'] },
      { h: 'Model hosting', p: [
        'The main language model is an open-source model behind an OpenAI-compatible API; the search model for official sources runs locally on our server. A fallback provider may be used and only receives shielded text.'] },
      { h: 'Cookies and tracking', p: ['We use no tracking or advertising cookies, and fonts are served from our own server.'] },
    ],
  },
}

const TERMS: Record<Lang, Doc> = {
  ar: {
    title: 'شروط الاستخدام',
    updated: 'آخر تحديث: ديسمبر 2026',
    sections: [
      { h: 'طبيعة الخدمة', p: [
        'مرآة الضرائب الذكية أداة استرشادية مستقلة تشرح التيسيرات الضريبية في مصر وشروطها ومستنداتها ومواعيدها اعتمادًا على النصوص الرسمية المنشورة.',
        'الأداة ليست تابعة لمصلحة الضرائب المصرية أو وزارة المالية ولا تمثلهما.'] },
      { h: 'ليست رأيًا ملزمًا', p: [
        'الإجابات استرشادية ولا تُعد رأيًا ملزمًا لمصلحة الضرائب أو فتوى ضريبية، ولا تغني عن الرجوع إلى المصلحة أو مختص.',
        'عبارة "تبدو الشروط متحققة" لا تعني قرارًا بالاستحقاق؛ القرار النهائي للجهة المختصة.'] },
      { h: 'التقدير الاسترشادي', p: [
        'التقدير متاح للنظام المبسط فقط وفق الشرائح المعتمدة في قانون 6 لسنة 2025، وهو تقدير غير ملزم. لا تقدم الأداة حسابًا تفصيليًا لأي نظام ضريبي آخر.'] },
      { h: 'ما لا تقدمه الأداة', p: [
        'تقديم الإقرارات، أو السداد، أو الاستعلام عن ملفك أو حالة طلبك، أو أي معاملة رسمية. لهذه الأمور استخدم البوابة الإلكترونية لمصلحة الضرائب أو المأمورية المختصة.'] },
      { h: 'المواعيد والتحديثات', p: [
        'كل قاعدة مرتبطة بتاريخ سريانها. إذا انتهت مهلة تيسير ننبهك ونعرض البدائل المتاحة إن وُجدت. قد تتغير النصوص الرسمية؛ راجِع المصدر المرفق مع كل إجابة.'] },
      { h: 'استخدامك', p: [
        'لا ترسل بيانات شخصية أو مستندات تخص غيرك. محتوى الملفات المرفوعة يُعامل كبيانات للشرح فقط.'] },
    ],
  },
  en: {
    title: 'Terms of use',
    updated: 'Last updated: December 2026',
    sections: [
      { h: 'What the service is', p: [
        'TAX MIRROR is an independent guidance tool that explains Egyptian tax facilitations, their conditions, documents and deadlines, based on published official texts.',
        'It is not affiliated with, and does not represent, the Egyptian Tax Authority or the Ministry of Finance.'] },
      { h: 'Not a binding opinion', p: [
        'Answers are guidance only. They are not a binding opinion of the Tax Authority or a tax ruling, and do not replace the Authority or a professional.',
        '"The conditions appear to be met" is not an eligibility decision; the competent authority decides.'] },
      { h: 'Indicative estimate', p: [
        'Estimates are available for the simplified regime only, per the brackets of Law 6/2025, and are non-binding. No detailed calculation is given for any other regime.'] },
      { h: 'What the tool does not do', p: [
        'Filing returns, payments, checking your file or a request status, or any official transaction. Use the Tax Authority portal or your tax office for those.'] },
      { h: 'Deadlines and updates', p: [
        'Every rule is tied to its effective date. If a facilitation has expired we warn you and show available alternatives. Official texts may change; check the source cited with each answer.'] },
      { h: 'Your use', p: [
        'Do not send personal data or other people\'s documents. Uploaded file content is treated as data to explain only.'] },
    ],
  },
}

export function LegalPage({ kind, lang }: { kind: 'privacy' | 'terms'; lang: Lang }) {
  const doc = (kind === 'privacy' ? PRIVACY : TERMS)[lang]
  const s = strings[lang]
  return (
    <article className="rounded-2xl bg-white shadow-sm ring-1 ring-slate-200 p-5 sm:p-8 space-y-5">
      <a href="/" onClick={(e) => { e.preventDefault(); navigate('/') }}
        className="inline-flex min-h-11 items-center font-semibold text-teal-800 underline underline-offset-4">
        {lang === 'ar' ? '→' : '←'} {s.back}
      </a>
      <header>
        <h2 className="text-2xl font-bold">{doc.title}</h2>
        <p className="text-sm text-slate-500">{doc.updated}</p>
      </header>
      {doc.sections.map((sec) => (
        <section key={sec.h} className="space-y-2">
          <h3 className="text-lg font-bold text-navy-700">{sec.h}</h3>
          {sec.p.map((p, i) => <p key={i} className="leading-relaxed">{p}</p>)}
        </section>
      ))}
      <p className="text-sm text-slate-500 border-t border-slate-100 pt-4">{s.disclaimer}</p>
    </article>
  )
}
