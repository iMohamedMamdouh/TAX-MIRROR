import { useEffect } from 'react'

/** /embed-demo: a sample third-party page that adds the chat with ONE script tag (public/widget.js). */
export function EmbedDemo() {
  const snippet = `<script src="${window.location.origin}/widget.js" data-lang="ar" data-position="left" async></script>`

  useEffect(() => {
    document.documentElement.lang = 'ar'
    document.documentElement.dir = 'rtl'
    document.title = 'مثال تضمين المساعد — TAX MIRROR'
    if (document.querySelector('script[data-tm-demo]')) return
    const s = document.createElement('script')
    s.src = '/widget.js'
    s.async = true
    s.dataset.lang = 'ar'
    s.dataset.position = 'left'
    s.dataset.tmDemo = ''
    document.body.appendChild(s)
  }, [])

  return (
    <div className="min-h-dvh bg-white text-slate-900">
      <header className="border-b border-slate-200">
        <div className="mx-auto max-w-4xl px-4 py-4 flex items-center justify-between">
          <span className="text-lg font-bold text-slate-700">موقع جهة خارجية (مثال)</span>
          <nav className="flex gap-4 text-sm text-slate-500" aria-label="روابط وهمية">
            <span>الرئيسية</span><span>خدماتنا</span><span>تواصل معنا</span>
          </nav>
        </div>
      </header>
      <main className="mx-auto max-w-4xl px-4 py-10 space-y-6">
        <h1 className="text-3xl font-bold">مثال: إضافة مساعد التيسيرات الضريبية إلى أي موقع</h1>
        <p className="leading-relaxed text-slate-700">
          هذه صفحة تجريبية تمثّل موقعًا خارجيًا (مثل غرفة تجارية أو جمعية لأصحاب المشروعات الصغيرة). الزر في أسفل الصفحة
          يفتح المحادثة داخل نافذة صغيرة (iframe). لا يقرأ المساعد أي شيء من الصفحة المضيفة، ولا تصل الصفحة المضيفة إلى
          المحادثة.
        </p>
        <section className="rounded-2xl bg-slate-50 ring-1 ring-slate-200 p-5 space-y-3">
          <h2 className="font-bold">كود التضمين — سطر واحد قبل &lt;/body&gt;</h2>
          <pre dir="ltr" className="overflow-x-auto rounded-xl bg-slate-900 p-4 text-sm text-teal-100"><code>{snippet}</code></pre>
          <ul className="list-disc ps-5 text-sm text-slate-700 space-y-1">
            <li><code dir="ltr">data-lang</code>: لغة الواجهة <code dir="ltr">ar</code> أو <code dir="ltr">en</code>.</li>
            <li><code dir="ltr">data-position</code>: مكان الزر <code dir="ltr">left</code> أو <code dir="ltr">right</code>.</li>
            <li><code dir="ltr">data-label</code>: نص الزر (اختياري).</li>
            <li>يجب أن يكون نطاق الموقع المضيف ضمن <code dir="ltr">EMBED_ALLOWED_ORIGINS</code> على الخادم.</li>
          </ul>
        </section>
        <p className="text-sm text-slate-500">هذه أداة استرشادية مستقلة وليست تابعة لمصلحة الضرائب المصرية أو وزارة المالية.</p>
      </main>
    </div>
  )
}
