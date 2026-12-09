import { useState } from 'react'
import { api, type SearchOut } from './api'
import { btnPrimary, Card, ErrorNote, input, Rate } from './ui'

/** Quick search: the simplified explanation next to the original legal text it explains. */
export function Search() {
  const [q, setQ] = useState('')
  const [out, setOut] = useState<SearchOut | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const run = async (e: React.FormEvent) => {
    e.preventDefault()
    if (q.trim().length < 2) return
    setBusy(true); setErr(null)
    try {
      setOut(await api<SearchOut>('/search', { method: 'POST', body: { query: q.trim(), k: 5 } }))
    } catch (ex) {
      setErr((ex as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-4">
      <form onSubmit={run} className="flex flex-wrap gap-2" role="search">
        <label htmlFor="staff-q" className="sr-only">ابحث في المصادر الرسمية</label>
        <input id="staff-q" dir="auto" value={q} onChange={(e) => setQ(e.target.value)} maxLength={500}
          placeholder="مثال: شروط النظام المبسط للمشروعات الصغيرة" className={`${input} flex-1 min-w-60`} />
        <button type="submit" className={btnPrimary} disabled={busy || q.trim().length < 2}>{busy ? 'جارٍ البحث…' : 'بحث'}</button>
      </form>
      <ErrorNote text={err} />
      {out?.query_redacted && <p className="text-sm text-teal-800">أُخفيت بيانات شخصية من نص البحث قبل استخدامه.</p>}
      {out?.degraded && <p className="text-sm text-slate-600">التبسيط الآلي غير متاح حاليًا؛ يظهر النص الرسمي فقط.</p>}
      {out && out.hits.length === 0 && <p className="text-sm text-slate-600">لا نتائج في المصادر المتاحة.</p>}
      <ul className="space-y-4" data-testid="search-results">
        {out?.hits.map((h) => (
          <li key={h.chunk_id}>
            <Card title={<span>{h.title}{h.article ? ` — ${h.article}` : ''}</span>}
              actions={h.url ? <a href={h.url} target="_blank" rel="noopener noreferrer" className="text-sm font-semibold text-teal-800 underline">فتح المصدر</a> : null}>
              <div className="grid gap-3 md:grid-cols-2">
                <div className="rounded-xl bg-teal/5 ring-1 ring-teal/30 p-3">
                  <p className="text-xs font-bold text-teal-800 mb-1">شرح مبسط</p>
                  <p className="text-sm leading-relaxed whitespace-pre-wrap">{h.simplified ?? '— غير متاح لهذا المقطع —'}</p>
                </div>
                <div className="rounded-xl bg-surface ring-1 ring-slate-200 p-3">
                  <p className="text-xs font-bold text-slate-700 mb-1">النص الرسمي</p>
                  <p dir="auto" className="text-sm leading-relaxed whitespace-pre-wrap max-h-72 overflow-auto">{h.text}</p>
                </div>
              </div>
              <p className="text-xs text-slate-600">
                {h.effective_date ? `سريان: ${h.effective_date}` : h.published_date ? `نشر: ${h.published_date}` : ''}
                {!h.numbers_reliable && ' · نص مقروء آليًا (OCR): تحقق من الأرقام والتواريخ من الأصل'}
              </p>
              {h.related_rules.length > 0 && (
                <p className="text-xs">قواعد مرتبطة: {h.related_rules.map((r) => r.title_ar).join('، ')}</p>
              )}
              {h.simplified && <Rate kind="search" answerText={h.simplified} query={q} ruleIds={h.related_rules.map((r) => r.rule_id)} />}
            </Card>
          </li>
        ))}
      </ul>
    </div>
  )
}
