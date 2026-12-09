import { useCallback, useEffect, useState } from 'react'
import { api, fmtDate, type Rating } from './api'
import { btnGhost, btnPrimary, Card, ErrorNote, input } from './ui'

const KIND: Record<Rating['kind'], string> = { search: 'بحث سريع', template: 'قالب رد', handoff: 'ملخص إحالة' }

function Item({ r, onDone }: { r: Rating; onDone: () => void }) {
  const [note, setNote] = useState(r.reviewer_note ?? '')
  const [err, setErr] = useState<string | null>(null)
  const set = async (review_status: 'open' | 'resolved') => {
    try {
      await api(`/ratings/${r.id}`, { method: 'PATCH', body: { review_status, reviewer_note: note || null } })
      onDone()
    } catch (e) {
      setErr((e as Error).message)
    }
  }
  return (
    <Card title={<span>{KIND[r.kind]} {r.rating === 'down' ? '👎' : '🚩'}</span>}
      actions={<span className="text-xs text-slate-600">{fmtDate(r.created_at)}</span>}>
      {r.query_redacted && <p className="text-sm"><span className="font-semibold">السؤال:</span> {r.query_redacted}</p>}
      {r.rule_ids.length > 0 && <p className="text-xs text-slate-600">القواعد: {r.rule_ids.join('، ')}</p>}
      <details className="rounded-xl ring-1 ring-slate-200">
        <summary className="cursor-pointer p-3 min-h-11 text-sm font-semibold">الإجابة التي قُيّمت</summary>
        <p dir="auto" className="px-3 pb-3 text-sm whitespace-pre-wrap">{r.answer_snapshot}</p>
      </details>
      {r.note && <p className="text-sm rounded-xl bg-amber-50 p-3"><span className="font-semibold">ملاحظة الموظف:</span> {r.note}</p>}
      <label className="block text-sm font-semibold">ملاحظة المراجع
        <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={1000} className={`${input} mt-1`} />
      </label>
      <div className="flex gap-2">
        {r.review_status === 'open'
          ? <button type="button" className={btnPrimary} onClick={() => void set('resolved')}>تمت المعالجة</button>
          : <button type="button" className={btnGhost} onClick={() => void set('open')}>إعادة فتح</button>}
      </div>
      <ErrorNote text={err} />
    </Card>
  )
}

export function Reviews() {
  const [status, setStatus] = useState<'open' | 'resolved'>('open')
  const [items, setItems] = useState<Rating[]>([])
  const [err, setErr] = useState<string | null>(null)
  const load = useCallback(async () => {
    try {
      setItems((await api<{ items: Rating[] }>(`/ratings?review_status=${status}`)).items)
      setErr(null)
    } catch (e) {
      setErr((e as Error).message)
    }
  }, [status])
  useEffect(() => { const t = window.setTimeout(() => void load(), 0); return () => window.clearTimeout(t) }, [load])
  return (
    <div className="space-y-3">
      <div role="tablist" className="flex gap-2">
        {(['open', 'resolved'] as const).map((s) => (
          <button key={s} role="tab" aria-selected={status === s} type="button" onClick={() => setStatus(s)}
            className={`min-h-11 rounded-full px-4 text-sm font-semibold ring-1 ${status === s ? 'bg-navy text-white ring-navy' : 'bg-white ring-slate-300'}`}>
            {s === 'open' ? 'بانتظار المراجعة' : 'تمت معالجتها'}
          </button>
        ))}
      </div>
      <ErrorNote text={err} />
      {items.length === 0 && <p className="text-sm text-slate-600">لا توجد عناصر.</p>}
      <ul className="space-y-3">{items.map((r) => <li key={r.id}><Item r={r} onDone={() => void load()} /></li>)}</ul>
    </div>
  )
}
