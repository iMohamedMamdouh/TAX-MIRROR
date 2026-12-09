import { useState, type ReactNode } from 'react'
import { api, RESULT_LABEL, type Result } from './api'


const CHIP: Record<Result, string> = {
  met: 'bg-emerald-50 text-emerald-800 ring-emerald-300',
  not_met: 'bg-red-50 text-red-800 ring-red-300',
  unknown: 'bg-slate-100 text-slate-700 ring-slate-300',
  needs_review: 'bg-amber-50 text-amber-900 ring-amber-300',
}

export function ResultChip({ result }: { result: Result }) {
  return (
    <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-bold ring-1 ${CHIP[result]}`}>
      {RESULT_LABEL[result]}
    </span>
  )
}

export function Card({ title, children, actions }: { title?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="rounded-2xl bg-white ring-1 ring-slate-200 shadow-sm p-4 space-y-3">
      {(title || actions) && (
        <div className="flex flex-wrap items-center justify-between gap-2">
          {title && <h2 className="font-bold">{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  )
}

export const btn = 'min-h-11 rounded-xl px-4 font-semibold disabled:opacity-50 disabled:cursor-not-allowed'
export const btnPrimary = `${btn} bg-navy text-white hover:bg-navy-700`
export const btnGhost = `${btn} ring-1 ring-slate-300 bg-white hover:bg-slate-50`
export const input = 'min-h-11 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 focus:border-teal-700'

export function ErrorNote({ text }: { text: string | null }) {
  return text ? <p role="alert" className="rounded-xl bg-red-50 text-red-900 ring-1 ring-red-200 px-3 py-2 text-sm">{text}</p> : null
}

export function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false)
  return (
    <button type="button" className={btnGhost} onClick={async () => {
      try {
        await navigator.clipboard.writeText(text)
      } catch {
        const t = document.createElement('textarea')
        t.value = text
        document.body.appendChild(t)
        t.select()
        document.execCommand('copy')
        t.remove()
      }
      setDone(true)
      window.setTimeout(() => setDone(false), 1500)
    }}>{done ? 'تم النسخ ✓' : 'نسخ'}</button>
  )
}

/** Thumbs up/down on an assistant output. Thumbs down asks for a short note and goes to the reviewer queue. */
export function Rate({ kind, answerText, ruleIds = [], query, handoffId }: {
  kind: 'search' | 'template' | 'handoff'
  answerText: string
  ruleIds?: string[]
  query?: string
  handoffId?: string
}) {
  const [state, setState] = useState<'idle' | 'note' | 'sent'>('idle')
  const [note, setNote] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const send = async (rating: 'up' | 'down') => {
    setErr(null)
    try {
      await api('/ratings', { method: 'POST', body: { kind, rating, answer_text: answerText.slice(0, 8000),
        rule_ids: ruleIds, query: query ?? null, handoff_id: handoffId ?? null, note: note.trim() || null } })
      setState('sent')
    } catch (e) {
      setErr((e as Error).message)
    }
  }
  if (state === 'sent') return <p className="text-sm text-teal-800" role="status">شكرًا، تم تسجيل تقييمك.</p>
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="text-slate-600">هل كانت الإجابة دقيقة؟</span>
        <button type="button" aria-label="تقييم إيجابي" onClick={() => void send('up')}
          className="min-h-11 min-w-11 rounded-xl ring-1 ring-slate-300 hover:bg-emerald-50">👍</button>
        <button type="button" aria-label="تقييم سلبي" onClick={() => setState('note')}
          className="min-h-11 min-w-11 rounded-xl ring-1 ring-slate-300 hover:bg-red-50">👎</button>
      </div>
      {state === 'note' && (
        <div className="space-y-2">
          <label className="block text-sm font-semibold">ما المشكلة؟ (تذهب إلى قائمة المراجعة)
            <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={1000}
              className={`${input} mt-1`} />
          </label>
          <button type="button" className={btnPrimary} onClick={() => void send('down')}>إرسال للمراجعة</button>
        </div>
      )}
      <ErrorNote text={err} />
    </div>
  )
}
