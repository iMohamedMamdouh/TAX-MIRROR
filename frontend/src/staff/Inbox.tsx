import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  fmtDate,
  api, OVERALL_LABEL, REASON_LABEL, STATUS_LABEL,
  type Case, type CaseList, type CaseStatus, type ReplyOut, type RuleInfo,
} from './api'
import { btnGhost, btnPrimary, Card, ErrorNote, input, Rate, ResultChip } from './ui'

const POLL_MS = 5000
const STATUSES: CaseStatus[] = ['new', 'answered', 'needs_specialist', 'content_gap']

function CaseDetail({ c, factLabels, onSaved }: {
  c: Case
  factLabels: Map<string, { label: string; values: Map<string, string> }>
  onSaved: (c: Case) => void
}) {
  const [reply, setReply] = useState(c.reply ?? '')
  const [note, setNote] = useState(c.staff_note ?? '')
  const [status, setStatus] = useState<CaseStatus>(c.status)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)

  const save = async () => {
    setBusy(true); setErr(null); setSaved(false)
    try {
      const body: Record<string, string> = { reply, staff_note: note }
      if (status !== c.status) body.status = status
      const out = await api<Case>(`/handoffs/${c.id}`, { method: 'PATCH', body })
      setStatus(out.status)
      setReply(out.reply ?? '')
      setSaved(true)
      onSaved(out)
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const fromTemplate = async () => {
    const rule = c.rules_checked[0]
    if (!rule) return
    setBusy(true); setErr(null)
    try {
      const out = await api<ReplyOut>('/reply-template', { method: 'POST',
        body: { rule_id: rule.rule_id, facts: c.facts, lang: c.language } })
      setReply(out.text)
    } catch (e) {
      setErr((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="space-y-4" data-testid="case-detail">
      <Card title={<span>الحالة <bdi dir="ltr">{c.id}</bdi></span>}
        actions={<span className="text-xs text-slate-600">{fmtDate(c.created_at)} · {c.language === 'en' ? 'السائل يكتب بالإنجليزية' : 'عربي'}</span>}>
        {c.stale_at && (
          <p role="status" className="rounded-xl bg-amber-50 text-amber-900 ring-1 ring-amber-300 px-3 py-2 text-sm">
            قد يكون الرد المرسل قديمًا: {c.stale_reason}. راجعه وأرسل ردًا محدّثًا إن لزم.
          </p>
        )}
        <p className="text-sm"><span className="font-semibold">سبب الإحالة:</span> {REASON_LABEL[c.reason]}</p>
        <div className="rounded-xl bg-surface p-3">
          <p className="text-xs font-semibold text-slate-600 mb-1">الملخص {c.summary_source === 'llm' ? '(صياغة آلية من بيانات منظّمة)' : '(قالب ثابت)'}</p>
          <p className="whitespace-pre-wrap leading-relaxed text-sm">{c.summary}</p>
        </div>
        {c.question_redacted && (
          <div>
            <p className="text-xs font-semibold text-slate-600 mb-1">سؤال السائل بعد إخفاء البيانات الشخصية</p>
            <p dir="auto" className="rounded-xl ring-1 ring-slate-200 p-3 text-sm whitespace-pre-wrap">{c.question_redacted}</p>
            {c.redacted_types.length > 0 && <p className="mt-1 text-xs text-slate-600">أُخفي: {c.redacted_types.join('، ')}</p>}
          </div>
        )}
        {Object.keys(c.facts).length > 0 && (
          <div>
            <p className="text-xs font-semibold text-slate-600 mb-1">المعلومات المستخلصة</p>
            <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-4 gap-y-1 text-sm">
              {Object.entries(c.facts).map(([k, v]) => {
                const f = factLabels.get(k)
                return (
                  <div key={k} className="flex gap-2">
                    <dt className="text-slate-600">{f?.label ?? k}:</dt>
                    <dd className="font-semibold">{v === 'unknown' ? 'لا يعرف' : f?.values.get(String(v)) ?? String(v)}</dd>
                  </div>
                )
              })}
            </dl>
          </div>
        )}
        {c.rules_checked.map((r) => (
          <div key={r.rule_id} className="rounded-xl ring-1 ring-slate-200 p-3 space-y-2">
            <p className="font-semibold text-sm">{r.title} {r.is_sample && <span className="text-xs text-amber-800">(تجريبية)</span>}</p>
            <p className="text-sm text-slate-700">{OVERALL_LABEL[r.status] ?? r.status}{r.deadline ? ` · الموعد ${r.deadline}${r.expired ? ' (انتهى)' : ''}` : ''}</p>
            <ul className="space-y-1">
              {r.conditions.map((cd) => (
                <li key={cd.id} className="flex flex-wrap items-center gap-2 text-sm">
                  <ResultChip result={cd.result} />{cd.is_exclusion && <span className="text-xs text-slate-500">استثناء:</span>}{cd.label}
                </li>
              ))}
            </ul>
          </div>
        ))}
        <Rate kind="handoff" answerText={c.summary} handoffId={c.id} ruleIds={c.rules_checked.map((r) => r.rule_id)} />
      </Card>

      <Card title="الرد على السائل">
        <p className="text-xs text-slate-600">يظهر الرد للسائل في نفس الصفحة عند تحديد «تم الرد». تُخفى أي بيانات شخصية تلقائيًا.</p>
        {c.rules_checked.length > 0 && (
          <button type="button" className={btnGhost} disabled={busy} onClick={() => void fromTemplate()}>
            إنشاء رد من القالب
          </button>
        )}
        <label className="block text-sm font-semibold">نص الرد
          <textarea dir="auto" value={reply} onChange={(e) => setReply(e.target.value)} rows={8} maxLength={6000}
            className={`${input} mt-1 leading-relaxed`} data-testid="case-reply" />
        </label>
        <label className="block text-sm font-semibold">ملاحظة داخلية (لا تظهر للسائل)
          <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={2000} className={`${input} mt-1`} />
        </label>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-sm font-semibold">الحالة
            <select value={status} onChange={(e) => setStatus(e.target.value as CaseStatus)} className={`${input} mt-1 w-auto`}
              data-testid="case-status">
              {STATUSES.map((st) => <option key={st} value={st}>{STATUS_LABEL[st]}</option>)}
            </select>
          </label>
          <button type="button" className={btnPrimary} disabled={busy} onClick={() => void save()} data-testid="case-save">حفظ</button>
          {saved && <span role="status" className="text-sm text-teal-800">تم الحفظ ✓</span>}
        </div>
        <ErrorNote text={err} />
      </Card>
    </div>
  )
}

export function Inbox() {
  const [data, setData] = useState<CaseList | null>(null)
  const [status, setStatus] = useState<CaseStatus | ''>('new')
  const [reason, setReason] = useState('')
  const [language, setLanguage] = useState('')
  const [selected, setSelected] = useState<string | null>(null)
  const [detail, setDetail] = useState<Case | null>(null)
  const [rules, setRules] = useState<RuleInfo[]>([])
  const [err, setErr] = useState<string | null>(null)

  const load = useCallback(async () => {
    const q = new URLSearchParams()
    if (status) q.set('status', status)
    if (reason) q.set('reason', reason)
    if (language) q.set('language', language)
    try {
      setData(await api<CaseList>(`/handoffs?${q}`))
      setErr(null)
    } catch (e) {
      setErr((e as Error).message)
    }
  }, [status, reason, language])

  useEffect(() => {
    const first = window.setTimeout(() => void load(), 0)
    const t = window.setInterval(() => { if (!document.hidden) void load() }, POLL_MS)
    return () => { window.clearTimeout(first); window.clearInterval(t) }
  }, [load])

  useEffect(() => { void api<RuleInfo[]>('/rules').then(setRules).catch(() => setRules([])) }, [])

  useEffect(() => {
    if (!selected) return
    let alive = true
    void api<Case>(`/handoffs/${selected}`).then((c) => { if (alive) setDetail(c) }).catch((e) => setErr((e as Error).message))
    return () => { alive = false }
  }, [selected])

  const factLabels = useMemo(() => {
    const m = new Map<string, { label: string; values: Map<string, string> }>()
    for (const r of rules) for (const f of r.facts) m.set(f.id, { label: f.label, values: new Map(f.options.map((o) => [String(o.value), o.label])) })
    return m
  }, [rules])

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <div className="space-y-3">
        <div role="tablist" aria-label="حالة الطلب" className="flex flex-wrap gap-2">
          {(['', ...STATUSES] as const).map((st) => (
            <button key={st || 'all'} role="tab" aria-selected={status === st} type="button" onClick={() => setStatus(st)}
              className={`min-h-11 rounded-full px-3 text-sm font-semibold ring-1 ${status === st ? 'bg-navy text-white ring-navy' : 'bg-white ring-slate-300'}`}>
              {st ? STATUS_LABEL[st] : 'الكل'}
              {st && data ? <span className="ms-1 opacity-80">({data.counts[st] ?? 0})</span> : null}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          <select aria-label="سبب الإحالة" value={reason} onChange={(e) => setReason(e.target.value)} className={`${input} w-auto`}>
            <option value="">كل الأسباب</option>
            {Object.entries(REASON_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <select aria-label="اللغة" value={language} onChange={(e) => setLanguage(e.target.value)} className={`${input} w-auto`}>
            <option value="">كل اللغات</option><option value="ar">عربي</option><option value="en">إنجليزي</option>
          </select>
        </div>
        <ErrorNote text={err} />
        <ul className="space-y-2" data-testid="inbox-list" aria-live="polite">
          {data?.items.length === 0 && <li className="text-sm text-slate-600 p-3">لا توجد طلبات.</li>}
          {data?.items.map((c) => (
            <li key={c.id}>
              <button type="button" onClick={() => setSelected(c.id)} aria-current={selected === c.id}
                className={`w-full text-start rounded-2xl p-3 ring-1 bg-white hover:ring-teal ${selected === c.id ? 'ring-2 ring-teal' : 'ring-slate-200'}`}>
                <span className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
                  <bdi dir="ltr" className="font-mono">{c.id}</bdi>
                  <span>{fmtDate(c.created_at)}</span>
                </span>
                <span className="mt-1 block text-sm font-semibold">{REASON_LABEL[c.reason]} · {STATUS_LABEL[c.status]}
                  {c.stale_at && <span className="ms-2 rounded-full bg-amber-100 px-2 py-0.5 text-xs text-amber-900">رد قد يكون قديمًا</span>}</span>
                <span className="mt-1 block text-sm text-slate-700 line-clamp-2">{c.summary.split('\n')[0]}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
      <div>
        {detail && detail.id === selected
          ? <CaseDetail key={detail.id} c={detail} factLabels={factLabels}
              onSaved={(c) => { setDetail(c); void load() }} />
          : <p className="text-sm text-slate-600 p-3">اختر طلبًا لعرض تفاصيله.</p>}
      </div>
    </div>
  )
}
